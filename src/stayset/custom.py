"""Settings declared in JSON, so new registry or file tweaks need no Python."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

from stayset.backends.registry import Hive, RegistryRef
from stayset.codecs import (
    BoolCodec,
    ChoiceCodec,
    Codec,
    IntCodec,
    PresenceCodec,
    TextCodec,
)
from stayset.contract import Setting
from stayset.exceptions import CatalogError
from stayset.kinds.files import JsonFileSetting
from stayset.kinds.registry import RegistrySetting
from stayset.models import (
    Capability,
    Category,
    Mechanism,
    Restart,
    Risk,
    SettingInfo,
)
from stayset.values import Scalar


class CustomSettingFactory:
    r"""Turns ``custom_settings`` entries from the config file into settings.

    Example entry::

        {
            "id": "custom.menu_delay",
            "title": "Menu show delay",
            "summary": "Milliseconds before menus open.",
            "type": "registry",
            "hive": "HKCU",
            "key": "Control Panel\\Desktop",
            "name": "MenuShowDelay",
            "value": {"type": "int", "min": 0, "max": 4000, "raw": "string"},
        }
    """

    registry_fields: ClassVar[frozenset[str]] = frozenset({"hive", "key", "name"})
    file_fields: ClassVar[frozenset[str]] = frozenset({"path", "pointer"})

    def build_all(self, entries: object) -> list[Setting]:
        """Build every entry, collecting all problems before failing.

        Raises:
            CatalogError: If any entry is malformed.
        """
        if entries is None:
            return []
        if not isinstance(entries, list):
            raise CatalogError("'custom_settings' must be a list")
        settings: list[Setting] = []
        problems: list[str] = []
        for index, entry in enumerate(entries):
            try:
                settings.append(self.build(entry))
            except (CatalogError, ValueError, KeyError, TypeError) as err:
                label = entry.get("id", index) if isinstance(entry, dict) else index
                problems.append(f"custom_settings[{label}]: {err}")
        if problems:
            raise CatalogError("\n".join(problems))
        return settings

    def build(self, entry: object) -> Setting:
        """Build one setting from its JSON description.

        Raises:
            CatalogError: If the entry is malformed.
        """
        if not isinstance(entry, dict):
            raise CatalogError("each custom setting must be a JSON object")
        kind = entry.get("type")
        if kind == "registry":
            return self._registry(entry)
        if kind == "json_file":
            return self._json_file(entry)
        raise CatalogError(f"'type' must be 'registry' or 'json_file', got {kind!r}")

    def _registry(self, entry: Mapping[str, object]) -> Setting:
        """Build a custom registry setting."""
        self._require(entry, self.registry_fields)
        hive = Hive(str(entry["hive"]).upper())
        key = str(entry["key"])
        is_policy = "\\policies\\" in f"\\{key.lower()}\\"
        codec = self._codec(entry.get("value"))
        info = self._info(
            entry,
            Mechanism.POLICY if is_policy else Mechanism.REGISTRY,
            Capability.REGISTRY,
            default_admin=hive.needs_admin or is_policy,
        )
        ref = RegistryRef(hive, key, str(entry["name"]))
        return RegistrySetting(info, ref, codec, self._absent(entry))

    def _json_file(self, entry: Mapping[str, object]) -> Setting:
        """Build a custom JSON-file setting."""
        self._require(entry, self.file_fields)
        pointer = entry["pointer"]
        if isinstance(pointer, str):
            pointer = [pointer]
        if not isinstance(pointer, list) or not pointer:
            raise CatalogError("'pointer' must be a key or a non-empty list of keys")
        codec = self._codec(entry.get("value"))
        info = self._info(entry, Mechanism.JSON_FILE, Capability.FILESYSTEM)
        return JsonFileSetting(
            info,
            str(entry["path"]),
            tuple(str(key) for key in pointer),
            codec.spec,
            self._absent(entry),
        )

    def _codec(self, spec: object) -> Codec:
        """Build the codec described by a ``value`` spec."""
        if not isinstance(spec, dict):
            raise CatalogError(
                '\'value\' must describe the value, e.g. {"type": "bool"}'
            )
        kind = spec.get("type")
        if kind == "bool":
            if spec.get("raw") == "string":
                return BoolCodec(str(spec.get("on", "1")), str(spec.get("off", "0")))
            return BoolCodec(
                self._raw(spec.get("on", 1)), self._raw(spec.get("off", 0))
            )
        if kind == "presence":
            return PresenceCodec(self._raw(spec.get("marker", "")))
        if kind == "choice":
            options = spec.get("options")
            if not isinstance(options, dict) or not options:
                raise CatalogError("choice 'options' must map names to raw values")
            return ChoiceCodec({str(k): self._raw(v) for k, v in options.items()})
        if kind == "int":
            return IntCodec(int(spec.get("min", 0)), int(spec.get("max", 0xFFFFFFFF)))
        if kind == "string":
            pattern = spec.get("pattern")
            return TextCodec(None if pattern is None else str(pattern))
        raise CatalogError(
            f"value type must be bool, presence, choice, int, or string; got {kind!r}"
        )

    def _info(
        self,
        entry: Mapping[str, object],
        mechanism: Mechanism,
        capability: Capability,
        *,
        default_admin: bool = False,
    ) -> SettingInfo:
        """Build SettingInfo for a custom entry."""
        self._require(entry, frozenset({"id", "title"}))
        recommended = entry.get("recommended")
        return SettingInfo(
            id=str(entry["id"]),
            title=str(entry["title"]),
            summary=str(entry.get("summary") or entry["title"]),
            category=Category(str(entry.get("category", Category.CUSTOM.value))),
            mechanism=mechanism,
            requires=frozenset({capability}),
            app=None if entry.get("app") is None else str(entry["app"]),
            requires_admin=bool(entry.get("requires_admin", default_admin)),
            restart=Restart(str(entry.get("restart", Restart.NONE.value))),
            risk=Risk(str(entry.get("risk", Risk.LOW.value))),
            recommended=recommended
            if isinstance(recommended, bool | int | str)
            else None,
            details=str(entry.get("details", "")),
            tags=("custom",),
        )

    @staticmethod
    def _absent(entry: Mapping[str, object]) -> Scalar | None:
        """Return the entry's value-when-absent, if it is a scalar."""
        absent = entry.get("absent")
        return absent if isinstance(absent, bool | int | str) else None

    @staticmethod
    def _raw(value: object) -> int | str:
        """Return a raw registry value, rejecting non-numbers and non-strings."""
        if isinstance(value, bool) or not isinstance(value, int | str):
            raise CatalogError(f"raw values must be numbers or strings, got {value!r}")
        return value

    @staticmethod
    def _require(entry: Mapping[str, object], names: frozenset[str]) -> None:
        """Raise if any required field is missing or empty."""
        missing = sorted(name for name in names if entry.get(name) in (None, ""))
        if missing:
            raise CatalogError(f"missing {', '.join(missing)}")
