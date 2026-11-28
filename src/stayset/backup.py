"""Backups of everything a doctor run would change, written before it runs."""

from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Final

from stayset.backends.registry import Hive, RegistryData, RegKind
from stayset.contract import Context, Setting
from stayset.exceptions import AppError, ConfigurationError
from stayset.values import JsonObject

logger = logging.getLogger(__name__)

HIVE_NAMES: Final = {Hive.HKCU: "HKEY_CURRENT_USER", Hive.HKLM: "HKEY_LOCAL_MACHINE"}
REG_HEADER: Final = "Windows Registry Editor Version 5.00"
BACKUP_DIR_VARIABLE: Final = "STAYSET_BACKUP_DIR"


class RegFile:
    """Renders registry keys in the format ``reg import`` and regedit read."""

    @staticmethod
    def render(keys: dict[tuple[Hive, str], dict[str, RegistryData]]) -> str:
        """A ``.reg`` document with every value of every key."""
        lines = [REG_HEADER, ""]
        for (hive, key), values in sorted(
            keys.items(), key=lambda i: (i[0][0].value, i[0][1].lower())
        ):
            lines.append(f"[{HIVE_NAMES[hive]}\\{key}]")
            for name in sorted(values, key=str.lower):
                label = "@" if name == "" else RegFile._quote(name)
                lines.append(f"{label}={RegFile._data(values[name])}")
            lines.append("")
        return "\r\n".join(lines) + "\r\n"

    @staticmethod
    def _quote(text: str) -> str:
        """A quoted .reg string."""
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'

    @staticmethod
    def _data(data: RegistryData) -> str:
        """One value's data in .reg syntax."""
        value = data.value
        if data.kind is RegKind.DWORD and isinstance(value, int):
            return f"dword:{value & 0xFFFFFFFF:08x}"
        if data.kind is RegKind.QWORD and isinstance(value, int):
            raw = (value & 0xFFFFFFFFFFFFFFFF).to_bytes(8, "little")
            return "hex(b):" + ",".join(f"{b:02x}" for b in raw)
        if data.kind is RegKind.SZ:
            return RegFile._quote(str(value))
        if data.kind is RegKind.EXPAND_SZ:
            raw = (str(value) + "\0").encode("utf-16-le")
            return "hex(2):" + ",".join(f"{b:02x}" for b in raw)
        items = value if isinstance(value, tuple) else (str(value),)
        raw = ("\0".join(items) + "\0\0").encode("utf-16-le")
        return "hex(7):" + ",".join(f"{b:02x}" for b in raw)


@dataclass(frozen=True, slots=True)
class BackupResult:
    """What a backup wrote."""

    folder: Path
    settings: tuple[str, ...]
    keys: int
    absent_keys: int
    packages: tuple[str, ...]
    files: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            "folder": str(self.folder),
            "settings": list(self.settings),
            "keys": self.keys,
            "absent_keys": self.absent_keys,
            "packages": list(self.packages),
            "files": list(self.files),
        }


class BackupLocations:
    """Chooses where backups go."""

    def __init__(
        self,
        variables: Mapping[str, str],
        configured: str | None,
        fallback: Path,
    ) -> None:
        self._variables = {k.upper(): v for k, v in variables.items()}
        self._configured = configured
        self._fallback = fallback

    def root(self) -> Path:
        """``$STAYSET_BACKUP_DIR``, else the config's ``backup_dir``, else the default.

        ``%VARIABLE%`` and a leading ``~`` are expanded from the environment.
        """
        chosen = self._variables.get(BACKUP_DIR_VARIABLE) or self._configured
        if chosen is None or chosen == "":
            return self._fallback
        return Path(self._expand(chosen))

    def _expand(self, text: str) -> str:
        """Expand ``%NAME%`` and a leading ``~`` (to ``USERPROFILE`` or ``HOME``)."""
        for name, value in self._variables.items():
            text = text.replace(f"%{name}%", value).replace(f"%{name.lower()}%", value)
        if text.startswith("~"):
            home = self._variables.get("USERPROFILE") or self._variables.get("HOME")
            if home is not None and home != "":
                text = home + text[1:]
        return text

    def folder(self, name: str, today: str, base: Path | None = None) -> Path:
        """A new ``<date>-<name>-backup`` folder; never an existing one."""
        slug = "".join(
            c if c.isalnum() or c == "-" else "-" for c in name.lower()
        ).strip("-")
        stem = f"{today}-{slug or 'stayset'}-backup"
        parent = base or self.root()
        candidate = parent / stem
        counter = 2
        while candidate.exists():
            candidate = parent / f"{stem}-{counter}"
            counter += 1
        return candidate


class BackupWriter:
    """Writes the registry keys, package facts, files, and snapshots of settings."""

    def __init__(self, ctx: Context, now: datetime) -> None:
        self._ctx = ctx
        self._now = now

    def write(self, settings: Sequence[Setting], folder: Path) -> BackupResult:
        """Create ``folder`` and write ``registry.reg``, ``manifest.json``, and files.

        Raises:
            ConfigurationError: If ``folder`` already exists or cannot be created.
        """
        try:
            folder.mkdir(parents=True, exist_ok=False)
        except FileExistsError as err:
            raise ConfigurationError(f"Backup folder {folder} already exists") from err
        except OSError as err:
            raise ConfigurationError(
                f"Cannot create backup folder {folder}: {err}"
            ) from err
        keys, absent = self._keys(settings)
        if keys:
            (folder / "registry.reg").write_text(
                RegFile.render(keys), encoding="utf-16"
            )
        packages = self._packages(settings)
        copied = self._files(settings, folder / "files")
        manifest = {
            "created": self._now.isoformat(timespec="seconds"),
            "host": self._ctx.environment.hostname,
            "backend": self._ctx.backend_name,
            "settings": [self._snapshot(s) for s in settings],
            "absent_keys": [f"{h.value}\\{k}" for h, k in absent],
            "packages": packages,
            "files": copied,
            "restore": [
                "Run `stayset undo` to revert the run that followed this backup.",
                "Or, elevated: reg import registry.reg",
                "Removed AppX packages come back only from the Microsoft Store.",
            ],
        }
        (folder / "manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )
        logger.info("Backed up %d settings to %s", len(settings), folder)
        return BackupResult(
            folder,
            tuple(s.id for s in settings),
            len(keys),
            len(absent),
            tuple(str(p["name"]) for p in packages),
            tuple(copied),
        )

    def _keys(
        self, settings: Sequence[Setting]
    ) -> tuple[dict[tuple[Hive, str], dict[str, RegistryData]], list[tuple[Hive, str]]]:
        """Every value of every key the settings write; keys that do not exist."""
        wanted = {(ref.hive, ref.key) for s in settings for ref in s.registry_refs()}
        found: dict[tuple[Hive, str], dict[str, RegistryData]] = {}
        absent: list[tuple[Hive, str]] = []
        for hive, key in sorted(wanted, key=lambda i: (i[0].value, i[1].lower())):
            try:
                values = self._ctx.registry.values(hive, key)
            except AppError as err:
                logger.warning("Cannot back up %s\\%s: %s", hive.value, key, err)
                values = {}
            if values:
                found[(hive, key)] = values
            else:
                absent.append((hive, key))
        return found, absent

    def _packages(self, settings: Sequence[Setting]) -> list[JsonObject]:
        """Installed state of every package the settings can remove."""
        result: list[JsonObject] = []
        for name in sorted({p for s in settings for p in s.package_names()}):
            try:
                info = self._ctx.packages.installed(name)
            except AppError as err:
                result.append({"name": name, "error": str(err)})
                continue
            result.append(
                {"name": name, "installed": info is not None}
                | ({} if info is None else info.to_json())
            )
        return result

    def _files(self, settings: Sequence[Setting], target: Path) -> list[str]:
        """Copies of every existing file the settings edit."""
        copied: list[str] = []
        for source in sorted({f for s in settings for f in s.files(self._ctx)}):
            if not source.is_file():
                continue
            target.mkdir(parents=True, exist_ok=True)
            destination = target / f"{len(copied) + 1:02d}-{source.name}"
            shutil.copy2(source, destination)
            copied.append(str(source))
        return copied

    def _snapshot(self, setting: Setting) -> JsonObject:
        """The setting's own undo snapshot, as the journal would record it."""
        try:
            snapshot = setting.snapshot(self._ctx)
        except AppError as err:
            return {"id": setting.id, "target": setting.target, "error": str(err)}
        return {"id": setting.id, "target": setting.target, "snapshot": snapshot}
