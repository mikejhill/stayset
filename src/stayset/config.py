"""The JSON configuration file: locations, layering, editing, and schema."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from stayset.backends.files import AtomicWriter
from stayset.catalog import Catalog
from stayset.exceptions import BackendError, ConfigurationError
from stayset.values import JsonObject, JsonShape

logger = logging.getLogger(__name__)

CONFIG_VERSION = 1
SCHEMA_FILE = "config.schema.json"
APP_DIR = "stayset"
LEGACY_APP_DIR = "machine-settings"
HOME_VARIABLE = "STAYSET_HOME"
LEGACY_HOME_VARIABLE = "MACHINE_SETTINGS_HOME"
# Former name of "includes": still read, so older files keep working.
LEGACY_INCLUDES_KEY = "extends"
TOP_LEVEL_KEYS = frozenset(
    {
        "$schema",
        "version",
        "includes",
        LEGACY_INCLUDES_KEY,
        "settings",
        "machines",
        "custom_settings",
        "cleanup",
        "backup_dir",
    }
)


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Where the tool keeps its files (all under ``~/.config/stayset``)."""

    root: Path

    @classmethod
    def default(cls, environ: Mapping[str, str] | None = None) -> AppPaths:
        """Locate the application folder.

        Order: ``$STAYSET_HOME``, the legacy ``$MACHINE_SETTINGS_HOME``, then
        ``stayset`` under ``$XDG_CONFIG_HOME`` or ``~/.config``. When only the
        legacy ``machine-settings`` folder exists there, it keeps being used so
        upgrading never loses a config or journal.
        """
        env = os.environ if environ is None else environ
        for variable in (HOME_VARIABLE, LEGACY_HOME_VARIABLE):
            override = env.get(variable)
            if override is not None and override != "":
                return cls(Path(override).expanduser())
        base = Path(env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config"))
        base = base.expanduser()
        current, legacy = base / APP_DIR, base / LEGACY_APP_DIR
        if not current.exists() and legacy.is_dir():
            logger.info("Using legacy folder %s; rename it to %s", legacy, current)
            return cls(legacy)
        return cls(current)

    @property
    def config(self) -> Path:
        """The main configuration file."""
        return self.root / "config.json"

    @property
    def schema(self) -> Path:
        """Generated JSON Schema for editor completion and validation."""
        return self.root / SCHEMA_FILE

    @property
    def plugins(self) -> Path:
        """Folder of ``*.py`` files that each export ``SETTINGS``."""
        return self.root / "plugins"

    @property
    def journal(self) -> Path:
        """Change journal used by ``history`` and ``undo``."""
        return self.root / "state" / "journal.jsonl"

    @property
    def log(self) -> Path:
        """Log file written by scheduled runs."""
        return self.root / "state" / "doctor.log"


@dataclass(frozen=True, slots=True)
class ResolvedConfig:
    """The effective desired state for one machine after layering.

    Attributes:
        desired: Setting id to desired value (``None`` means "remove").
        sources: Setting id to the layer that supplied the value.
        custom_settings: Raw custom setting definitions from every layer.
        files: Every file that contributed, in load order.
    """

    desired: dict[str, object] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    custom_settings: list[object] = field(default_factory=list)
    files: list[Path] = field(default_factory=list)
    cleanup_profiles: dict[str, object] = field(default_factory=dict)
    backup_dirs: list[str] = field(default_factory=list)

    @property
    def backup_dir(self) -> str | None:
        """The last layer's ``backup_dir``, if any layer set one."""
        return self.backup_dirs[-1] if self.backup_dirs else None


class ConfigStore:
    """Reads, layers, and edits the configuration file.

    Layers, lowest priority first:

    1. every file in ``includes``, in order (recursively; paths relative to
       the file that lists them, ``~`` is the home folder),
    2. the file's own ``settings``,
    3. ``machines.<HOSTNAME>.settings`` (hostname matched case-insensitively).

    Edits only ever touch the main file, never an included file, so a
    shared baseline (say, in a synced folder) stays clean.
    """

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        """The main configuration file."""
        return self._path

    @property
    def exists(self) -> bool:
        """Whether the main file exists."""
        return self._path.exists()

    def create(self, settings: Mapping[str, object] | None = None) -> None:
        """Write a new configuration file.

        Raises:
            ConfigurationError: If the file already exists.
        """
        if self.exists:
            raise ConfigurationError(f"{self._path} already exists")
        document: JsonObject = {
            "$schema": f"./{SCHEMA_FILE}",
            "version": CONFIG_VERSION,
            "settings": dict(sorted((settings or {}).items())),
            "machines": {},
            "custom_settings": [],
        }
        self._save(document)

    def document(self) -> JsonObject:
        """The main file's parsed content (an empty config if missing)."""
        if not self.exists:
            return {"version": CONFIG_VERSION, "settings": {}}
        return self._read(self._path)

    def resolve(self, hostname: str) -> ResolvedConfig:
        """Layer every file and machine override for ``hostname``."""
        resolved = ResolvedConfig()
        if not self.exists:
            return resolved
        self._layer(self._path, hostname, resolved, chain=())
        return resolved

    def set_values(
        self, values: Mapping[str, object], machine: str | None = None
    ) -> None:
        """Set desired values in the base section or a machine section."""
        document = self.document()
        section = self._section(document, machine)
        section.update(values)
        self._replace_section(document, machine, section)
        self._save(document)

    def unset(
        self, setting_ids: Iterable[str], machine: str | None = None
    ) -> list[str]:
        """Stop managing settings. Returns the ids that were actually removed."""
        document = self.document()
        section = self._section(document, machine)
        removed = [
            sid for sid in setting_ids if section.pop(sid, _ABSENT) is not _ABSENT
        ]
        if removed:
            self._replace_section(document, machine, section)
            self._save(document)
        return removed

    def write_schema(self, schema: JsonObject) -> Path:
        """Write the JSON Schema next to the config file."""
        target = self._path.parent / SCHEMA_FILE
        AtomicWriter.write_text(target, json.dumps(schema, indent=2) + "\n")
        return target

    def _layer(
        self, path: Path, hostname: str, out: ResolvedConfig, chain: tuple[Path, ...]
    ) -> None:
        """Merge one config file (after the files it includes) into ``out``."""
        resolved_path = path.resolve()
        if resolved_path in chain:
            cycle = " -> ".join(str(p) for p in (*chain, resolved_path))
            raise ConfigurationError(f"'includes' loop: {cycle}")
        document = self._read(path)
        for included in self._includes(document, path):
            included_path = path.parent / Path(str(included)).expanduser()
            if not included_path.exists():
                message = f"{path}: includes missing file {included_path}"
                raise ConfigurationError(message)
            self._layer(included_path, hostname, out, (*chain, resolved_path))
        out.files.append(path)
        out.custom_settings.extend(self._list(document, "custom_settings", path))
        cleanup = self._dict(document, "cleanup", path)
        out.cleanup_profiles.update(self._dict(cleanup, "profiles", path))
        backup_dir = document.get("backup_dir")
        if backup_dir is not None:
            if not isinstance(backup_dir, str) or backup_dir.strip() == "":
                message = f"{path}: 'backup_dir' must be a folder path"
                raise ConfigurationError(message)
            out.backup_dirs.append(backup_dir)
        label = "base" if path == self._path else f"includes {path.name}"
        self._merge(out, self._dict(document, "settings", path), label)
        machine = self._machine_section(document, hostname, path)
        if machine is not None:
            self._merge(out, machine, f"machine {hostname}")

    def _includes(self, document: JsonObject, path: Path) -> list[object]:
        """Return the files to include, accepting the key's former name."""
        if LEGACY_INCLUDES_KEY not in document:
            return self._list(document, "includes", path)
        if "includes" in document:
            message = f"{path}: 'extends' is the old name of 'includes'; keep only one"
            raise ConfigurationError(message)
        return self._list(document, LEGACY_INCLUDES_KEY, path)

    @staticmethod
    def _merge(out: ResolvedConfig, values: Mapping[str, object], label: str) -> None:
        """Copy values into the resolved config, recording where each came from."""
        for setting_id, value in values.items():
            out.desired[setting_id] = value
            out.sources[setting_id] = label

    def _machine_section(
        self, document: JsonObject, hostname: str, path: Path
    ) -> dict[str, object] | None:
        """Return the ``machines`` entry for this host, matched case-insensitively."""
        machines = self._dict(document, "machines", path)
        for name, entry in machines.items():
            if name.lower() != hostname.lower():
                continue
            if not isinstance(entry, dict):
                raise ConfigurationError(f"{path}: machines.{name} must be an object")
            return self._dict(entry, "settings", path, prefix=f"machines.{name}.")
        return None

    def _section(self, document: JsonObject, machine: str | None) -> dict[str, object]:
        """Return the shared or per-machine settings section."""
        if machine is None:
            return dict(self._dict(document, "settings", self._path))
        machines = self._dict(document, "machines", self._path)
        for name, entry in machines.items():
            if name.lower() == machine.lower() and isinstance(entry, dict):
                return dict(self._dict(entry, "settings", self._path))
        return {}

    def _replace_section(
        self, document: JsonObject, machine: str | None, section: dict[str, object]
    ) -> None:
        """Replace a settings section, keeping keys sorted."""
        ordered = dict(sorted(section.items()))
        if machine is None:
            document["settings"] = ordered
            return
        machines = dict(self._dict(document, "machines", self._path))
        key = next((n for n in machines if n.lower() == machine.lower()), machine)
        entry = machines.get(key)
        entry = dict(entry) if isinstance(entry, dict) else {}
        entry["settings"] = ordered
        machines[key] = entry
        document["machines"] = machines

    def _read(self, path: Path) -> JsonObject:
        """Read and parse a config file into a JSON object."""
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError as err:
            raise ConfigurationError(f"Cannot read {path}: {err}") from err
        try:
            parsed: object = json.loads(text) if text.strip() else {}
        except json.JSONDecodeError as err:
            raise ConfigurationError(
                f"{path} is not valid JSON (line {err.lineno}, column {err.colno}): "
                f"{err.msg}"
            ) from err
        document = JsonShape.as_object(parsed)
        if document is None:
            raise ConfigurationError(f"{path} must contain a JSON object")
        unknown = sorted(set(document) - TOP_LEVEL_KEYS)
        if unknown:
            raise ConfigurationError(
                f"{path}: unknown top-level keys {unknown}; "
                f"expected some of {sorted(TOP_LEVEL_KEYS)}"
            )
        version = document.get("version", CONFIG_VERSION)
        if version != CONFIG_VERSION:
            raise ConfigurationError(
                f"{path}: unsupported version {version!r}, expected {CONFIG_VERSION}"
            )
        return document

    def _save(self, document: JsonObject) -> None:
        """Write the config atomically."""
        try:
            AtomicWriter.write_text(
                self._path, json.dumps(document, indent=2, ensure_ascii=False) + "\n"
            )
        except BackendError as err:
            raise ConfigurationError(str(err)) from err
        logger.debug("Saved %s", self._path)

    @staticmethod
    def _dict(
        document: Mapping[str, object], key: str, path: Path, prefix: str = ""
    ) -> dict[str, object]:
        """Return a JSON object member, or raise if it is the wrong type."""
        value = JsonShape.as_object(document.get(key, {}))
        if value is None:
            raise ConfigurationError(f"{path}: '{prefix}{key}' must be a JSON object")
        return value

    @staticmethod
    def _list(document: Mapping[str, object], key: str, path: Path) -> list[object]:
        """Return a JSON array member, or raise if it is the wrong type."""
        value = JsonShape.as_list(document.get(key, []))
        if value is None:
            raise ConfigurationError(f"{path}: '{key}' must be a JSON array")
        return value


class ConfigSchema:
    """Generates a JSON Schema for the config file from the catalog.

    Editors such as VS Code use the ``$schema`` reference for completion,
    hover documentation, and typo detection of setting ids and values.
    """

    @staticmethod
    def build(catalog: Catalog) -> JsonObject:
        """Return the schema document."""
        properties: JsonObject = {}
        for setting in catalog:
            info = setting.info
            fragment = setting.spec.json_schema()
            properties[info.id] = {
                "anyOf": [fragment, {"type": "null"}],
                "title": info.title,
                "description": (
                    f"{info.summary}\n\nValues: {setting.spec.describe()}; "
                    "null removes any explicit value."
                    + (
                        f"\nRecommended: {json.dumps(info.recommended)}"
                        if info.recommended is not None
                        else ""
                    )
                ),
            }
        settings_schema: JsonObject = {
            "type": "object",
            "properties": properties,
            "additionalProperties": False,
        }
        return {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "title": "Stayset configuration",
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "$schema": {"type": "string"},
                "version": {"const": CONFIG_VERSION},
                "includes": {"type": "array", "items": {"type": "string"}},
                LEGACY_INCLUDES_KEY: {
                    "type": "array",
                    "items": {"type": "string"},
                    "deprecated": True,
                    "description": "Former name of 'includes'.",
                },
                "settings": settings_schema,
                "machines": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "object",
                        "properties": {"settings": settings_schema},
                        "additionalProperties": False,
                    },
                },
                "custom_settings": {"type": "array", "items": {"type": "object"}},
                "backup_dir": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Folder for backups and the clean-up quarantine. "
                    "%VARIABLES% and ~ are expanded. Default: the app's backups.",
                },
                "cleanup": {
                    "type": "object",
                    "description": "Clean-up profiles: jobs to plan or run together.",
                    "properties": {
                        "profiles": {
                            "type": "object",
                            "additionalProperties": {
                                "type": "object",
                                "properties": {
                                    "jobs": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                    },
                                    "min_age_days": {"type": "integer", "minimum": 0},
                                    "delete": {"type": "boolean"},
                                },
                                "required": ["jobs"],
                                "additionalProperties": False,
                            },
                        }
                    },
                    "additionalProperties": False,
                },
            },
        }


_ABSENT = object()
