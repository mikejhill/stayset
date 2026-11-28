"""Registry backends: the real Windows registry and file/memory stand-ins."""

from __future__ import annotations

import importlib
import json
import logging
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from types import ModuleType
from typing import Protocol, override

from stayset.backends.files import AtomicWriter
from stayset.exceptions import (
    AccessDeniedError,
    BackendError,
    UnsupportedError,
)

logger = logging.getLogger(__name__)

type RegistryScalar = int | str | tuple[str, ...]


class Hive(Enum):
    """Registry root keys."""

    HKCU = "HKCU"
    HKLM = "HKLM"

    @property
    def needs_admin(self) -> bool:
        """Writes under HKLM need administrator rights."""
        return self is Hive.HKLM


class RegKind(Enum):
    """Registry value types this tool reads and writes."""

    DWORD = "REG_DWORD"
    QWORD = "REG_QWORD"
    SZ = "REG_SZ"
    EXPAND_SZ = "REG_EXPAND_SZ"
    MULTI_SZ = "REG_MULTI_SZ"


@dataclass(frozen=True, slots=True)
class RegistryRef:
    """Address of one registry value. An empty ``name`` is the key's default."""

    hive: Hive
    key: str
    name: str

    def __post_init__(self) -> None:
        """Reject absolute or slash-padded keys."""
        if not self.key or self.key.startswith("\\") or self.key.endswith("\\"):
            raise ValueError(f"Registry key must be relative, got {self.key!r}")

    @override
    def __str__(self) -> str:
        """Render the full value path, e.g. for messages."""
        return f"{self.hive.value}\\{self.key}\\{self.name or '(Default)'}"


@dataclass(frozen=True, slots=True)
class RegistryData:
    """A typed registry value."""

    kind: RegKind
    value: RegistryScalar

    def to_json(self) -> dict[str, object]:
        """Serialize to JSON-friendly data."""
        value = list(self.value) if isinstance(self.value, tuple) else self.value
        return {"kind": self.kind.value, "value": value}

    @classmethod
    def from_json(cls, data: object) -> RegistryData:
        """Deserialize data produced by :meth:`to_json`.

        Raises:
            ValueError: If ``data`` is not a serialized registry value.
        """
        if not isinstance(data, dict) or "kind" not in data or "value" not in data:
            raise ValueError(f"Not a serialized registry value: {data!r}")
        kind = RegKind(data["kind"])
        value = data["value"]
        if isinstance(value, list):
            return cls(kind, tuple(str(item) for item in value))
        if isinstance(value, bool) or not isinstance(value, int | str):
            raise ValueError(f"Unsupported registry value: {value!r}")  # noqa: TRY004 - malformed data; callers catch ValueError
        return cls(kind, value)


class RegistryBackend(Protocol):
    """Minimal registry operations settings rely on."""

    def read(self, ref: RegistryRef) -> RegistryData | None:
        """Return the value, or ``None`` when the value or key is absent."""
        ...

    def write(self, ref: RegistryRef, data: RegistryData) -> None:
        """Create or replace the value, creating keys as needed."""
        ...

    def delete(self, ref: RegistryRef) -> None:
        """Remove the value; absent values are not an error."""
        ...

    def subkeys(self, hive: Hive, key: str) -> list[str]:
        """Names of the key's direct subkeys (empty when the key is absent)."""
        ...

    def values(self, hive: Hive, key: str) -> dict[str, RegistryData]:
        """The key's values by name; ``""`` is the default value."""
        ...


class MemoryRegistry:
    """An in-memory registry for tests and previews."""

    def __init__(self, values: dict[str, RegistryData] | None = None) -> None:
        self._values: dict[str, RegistryData] = {}
        self._refs: dict[str, RegistryRef] = {}
        for address, data in (values or {}).items():
            ref = self.parse(address)
            self._values[self.address(ref)] = data
            self._refs[self.address(ref)] = ref
        self.writes = 0

    @staticmethod
    def parse(address: str) -> RegistryRef:
        r"""Turn ``HIVE\key\name`` back into a reference (names hold no ``\``).

        Raises:
            ValueError: If the address has no hive, key, and name.
        """
        hive, sep, rest = address.partition("\\")
        key, sep2, name = rest.rpartition("\\")
        if not sep or not sep2:
            raise ValueError(f"Not a registry value address: {address!r}")
        return RegistryRef(Hive(hive.upper()), key, name)

    @staticmethod
    def address(ref: RegistryRef) -> str:
        """Canonical, case-insensitive address of a value."""
        return f"{ref.hive.value}\\{ref.key}\\{ref.name}".lower()

    def read(self, ref: RegistryRef) -> RegistryData | None:
        """Return the stored value or ``None``."""
        return self._values.get(self.address(ref))

    def write(self, ref: RegistryRef, data: RegistryData) -> None:
        """Store the value."""
        self.writes += 1
        self._values[self.address(ref)] = data
        self._refs[self.address(ref)] = ref

    def delete(self, ref: RegistryRef) -> None:
        """Forget the value."""
        self.writes += 1
        self._values.pop(self.address(ref), None)
        self._refs.pop(self.address(ref), None)

    def subkeys(self, hive: Hive, key: str) -> list[str]:
        """Direct subkeys implied by stored values, in their original case."""
        prefix = key.lower() + "\\"
        found: dict[str, str] = {}
        for ref in self._refs.values():
            if ref.hive is not hive or not ref.key.lower().startswith(prefix):
                continue
            name = ref.key[len(prefix) :].split("\\", 1)[0]
            found.setdefault(name.lower(), name)
        return sorted(found.values(), key=str.lower)

    def values(self, hive: Hive, key: str) -> dict[str, RegistryData]:
        """Values stored directly under ``key``."""
        wanted = key.lower()
        return {
            ref.name: self._values[address]
            for address, ref in self._refs.items()
            if ref.hive is hive and ref.key.lower() == wanted
        }

    def snapshot(self) -> dict[str, RegistryData]:
        """Return a copy of every stored value."""
        return dict(self._values)

    def original_addresses(self) -> dict[str, RegistryData]:
        """Every value keyed by its address in the case it was written."""
        return {
            f"{ref.hive.value}\\{ref.key}\\{ref.name}": self._values[address]
            for address, ref in self._refs.items()
        }


class JsonFileRegistry(MemoryRegistry):
    """A sandbox registry persisted to a JSON file.

    Used by ``--backend sandbox:PATH`` so the whole tool (CLI, UI, doctor,
    undo) can be exercised on any OS without touching a real registry.
    """

    def __init__(self, path: Path) -> None:
        super().__init__(self._load(path))
        self._path = path

    @staticmethod
    def _load(path: Path) -> dict[str, RegistryData]:
        """Load the sandbox file, treating a missing file as empty."""
        if not path.exists():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as err:
            raise BackendError(f"Cannot read sandbox registry {path}: {err}") from err
        if not isinstance(raw, dict):
            raise BackendError(f"Sandbox registry {path} must hold a JSON object")
        try:
            return {key: RegistryData.from_json(data) for key, data in raw.items()}
        except ValueError as err:
            raise BackendError(f"Sandbox registry {path}: {err}") from err

    @override
    def write(self, ref: RegistryRef, data: RegistryData) -> None:
        """Store the value and persist."""
        super().write(ref, data)
        self._save()

    @override
    def delete(self, ref: RegistryRef) -> None:
        """Forget the value and persist."""
        super().delete(ref)
        self._save()

    def _save(self) -> None:
        """Persist the sandbox atomically, sorted for stable diffs."""
        values = sorted(self.original_addresses().items(), key=lambda i: i[0].lower())
        payload = {key: data.to_json() for key, data in values}
        AtomicWriter.write_text(self._path, json.dumps(payload, indent=2) + "\n")


class UnavailableRegistry:
    """Stands in where no registry exists; every call raises."""

    def __init__(self, reason: str) -> None:
        self._reason = reason

    def read(self, ref: RegistryRef) -> RegistryData | None:
        """Raise :class:`UnsupportedError`."""
        raise UnsupportedError(f"{self._reason} (reading {ref})")

    def write(self, ref: RegistryRef, data: RegistryData) -> None:  # noqa: ARG002 - interface method
        """Raise :class:`UnsupportedError`."""
        raise UnsupportedError(f"{self._reason} (writing {ref})")

    def delete(self, ref: RegistryRef) -> None:
        """Raise :class:`UnsupportedError`."""
        raise UnsupportedError(f"{self._reason} (deleting {ref})")

    def subkeys(self, hive: Hive, key: str) -> list[str]:
        """Raise :class:`UnsupportedError`."""
        raise UnsupportedError(f"{self._reason} (listing {hive.value}\\{key})")

    def values(self, hive: Hive, key: str) -> dict[str, RegistryData]:
        """Raise :class:`UnsupportedError`."""
        raise UnsupportedError(f"{self._reason} (listing {hive.value}\\{key})")


class WindowsRegistry:  # pragma: no cover - exercised only on Windows
    """The real registry via :mod:`winreg` (64-bit view)."""

    _winreg: ModuleType
    _roots: dict[Hive, int]
    _kinds: dict[RegKind, int]
    _view: int

    def __init__(self) -> None:
        if not self.supported():
            raise UnsupportedError("The Windows registry is only available on Windows")
        winreg = importlib.import_module("winreg")
        self._winreg = winreg
        self._roots = {
            Hive.HKCU: winreg.HKEY_CURRENT_USER,
            Hive.HKLM: winreg.HKEY_LOCAL_MACHINE,
        }
        self._kinds = {
            RegKind.DWORD: winreg.REG_DWORD,
            RegKind.QWORD: winreg.REG_QWORD,
            RegKind.SZ: winreg.REG_SZ,
            RegKind.EXPAND_SZ: winreg.REG_EXPAND_SZ,
            RegKind.MULTI_SZ: winreg.REG_MULTI_SZ,
        }
        self._view = winreg.KEY_WOW64_64KEY

    @staticmethod
    def supported() -> bool:
        """Whether this process runs on Windows."""
        return sys.platform == "win32"

    def read(self, ref: RegistryRef) -> RegistryData | None:
        """Read a value; missing keys or values return ``None``."""
        winreg = self._winreg
        try:
            with winreg.OpenKey(
                self._roots[ref.hive], ref.key, 0, winreg.KEY_READ | self._view
            ) as key:
                value, kind = winreg.QueryValueEx(key, ref.name)
        except FileNotFoundError:
            return None
        except PermissionError as err:
            raise AccessDeniedError(f"Access denied reading {ref}") from err
        except OSError as err:
            raise BackendError(f"Cannot read {ref}: {err}") from err
        return self._to_data(kind, value)

    def write(self, ref: RegistryRef, data: RegistryData) -> None:
        """Create keys as needed and set the value."""
        winreg = self._winreg
        value = list(data.value) if isinstance(data.value, tuple) else data.value
        try:
            with winreg.CreateKeyEx(
                self._roots[ref.hive], ref.key, 0, winreg.KEY_SET_VALUE | self._view
            ) as key:
                winreg.SetValueEx(key, ref.name, 0, self._kinds[data.kind], value)
        except PermissionError as err:
            raise AccessDeniedError(
                f"Administrator rights are needed to change {ref}"
            ) from err
        except OSError as err:
            raise BackendError(f"Cannot write {ref}: {err}") from err

    def delete(self, ref: RegistryRef) -> None:
        """Delete a value; missing keys or values are ignored."""
        winreg = self._winreg
        try:
            with winreg.OpenKey(
                self._roots[ref.hive], ref.key, 0, winreg.KEY_SET_VALUE | self._view
            ) as key:
                winreg.DeleteValue(key, ref.name)
        except FileNotFoundError:
            return
        except PermissionError as err:
            raise AccessDeniedError(
                f"Administrator rights are needed to change {ref}"
            ) from err
        except OSError as err:
            raise BackendError(f"Cannot delete {ref}: {err}") from err

    def subkeys(self, hive: Hive, key: str) -> list[str]:
        """Enumerate subkey names; a missing key has none."""
        winreg = self._winreg
        try:
            with winreg.OpenKey(
                self._roots[hive], key, 0, winreg.KEY_READ | self._view
            ) as handle:
                count = winreg.QueryInfoKey(handle)[0]
                return [winreg.EnumKey(handle, index) for index in range(count)]
        except FileNotFoundError:
            return []
        except PermissionError as err:
            raise AccessDeniedError(
                f"Access denied listing {hive.value}\\{key}"
            ) from err
        except OSError as err:
            raise BackendError(f"Cannot list {hive.value}\\{key}: {err}") from err

    def values(self, hive: Hive, key: str) -> dict[str, RegistryData]:
        """Enumerate values; a missing key has none."""
        winreg = self._winreg
        try:
            with winreg.OpenKey(
                self._roots[hive], key, 0, winreg.KEY_READ | self._view
            ) as handle:
                count = winreg.QueryInfoKey(handle)[1]
                found: dict[str, RegistryData] = {}
                for index in range(count):
                    name, value, kind = winreg.EnumValue(handle, index)
                    found[str(name)] = self._to_data(kind, value)
                return found
        except FileNotFoundError:
            return {}
        except PermissionError as err:
            raise AccessDeniedError(
                f"Access denied listing {hive.value}\\{key}"
            ) from err
        except OSError as err:
            raise BackendError(f"Cannot list {hive.value}\\{key}: {err}") from err

    def _to_data(self, kind: int, value: object) -> RegistryData:
        """Convert a winreg kind code and value into RegistryData."""
        by_code = {code: reg_kind for reg_kind, code in self._kinds.items()}
        reg_kind = by_code.get(kind, RegKind.SZ)
        if isinstance(value, list):
            return RegistryData(reg_kind, tuple(str(item) for item in value))
        if isinstance(value, int):
            return RegistryData(reg_kind, value)
        return RegistryData(reg_kind, str(value))
