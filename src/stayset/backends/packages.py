"""Per-user AppX (Microsoft Store) package access behind a fakeable interface."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from stayset.backends.system import CommandRunner
from stayset.exceptions import BackendError, UnsupportedError
from stayset.values import JsonObject

logger = logging.getLogger(__name__)

# AppX package names: letters, digits, dots, and hyphens (no wildcards).
PACKAGE_NAME_PATTERN: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{2,49}")
POWERSHELL: Final = (
    "powershell.exe",
    "-NoLogo",
    "-NoProfile",
    "-NonInteractive",
    "-Command",
)


@dataclass(frozen=True, slots=True)
class PackageInfo:
    """An installed package for the current user."""

    name: str
    full_name: str = ""
    version: str = ""

    def to_json(self) -> JsonObject:
        """Serialize for snapshots and the sandbox file."""
        return {"name": self.name, "full_name": self.full_name, "version": self.version}


@dataclass(frozen=True, slots=True)
class PackagedCommand:
    """A Windows 11 context-menu command declared in a package manifest."""

    package: str
    item_type: str
    verb: str
    clsid: str
    server: str = ""

    @classmethod
    def from_json(cls, data: object) -> PackagedCommand:
        """Build from a JSON object with matching keys.

        Raises:
            BackendError: If a required key is missing.
        """
        if not isinstance(data, dict):
            raise BackendError(f"Unexpected packaged command: {data!r}")
        try:
            return cls(
                str(data["package"]),
                str(data["item_type"]),
                str(data["verb"]),
                str(data["clsid"]),
                str(data.get("server") or ""),
            )
        except KeyError as err:
            raise BackendError(f"Packaged command lacks {err}: {data!r}") from err


# Reads every package manifest for windows.fileExplorerContextMenus verbs and
# the COM class path that implements each one. Read-only.
EXPLORER_COMMANDS_SCRIPT: Final = r"""
$ErrorActionPreference = 'SilentlyContinue'
$found = foreach ($p in Get-AppxPackage) {
  $m = Join-Path $p.InstallLocation 'AppxManifest.xml'
  if (-not (Test-Path -LiteralPath $m)) { continue }
  [xml]$x = Get-Content -LiteralPath $m -Raw
  $classes = @{}
  foreach ($c in $x.SelectNodes("//*[local-name()='Class'][@Id]")) {
    $classes[([string]$c.Id).ToUpper()] = $c.Path
  }
  $menus = "//*[local-name()='Extension'][@Category='windows.fileExplorerContextMenus']"
  foreach ($e in $x.SelectNodes($menus)) {
    foreach ($t in $e.SelectNodes(".//*[local-name()='ItemType']")) {
      foreach ($v in $t.SelectNodes(".//*[local-name()='Verb']")) {
        $path = $classes[([string]$v.Clsid).ToUpper()]
        if ($path) { $path = Join-Path $p.InstallLocation $path }
        [pscustomobject]@{
          package = $p.Name; item_type = $t.Type; verb = $v.Id
          clsid = $v.Clsid; server = [string]$path
        }
      }
    }
  }
}
@($found) | ConvertTo-Json -Compress -Depth 3
"""


@dataclass(frozen=True, slots=True)
class AppxApp:
    """An AppX package installed for the current user, with removal facts."""

    name: str
    full_name: str
    version: str = ""
    publisher: str = ""
    is_framework: bool = False
    non_removable: bool = False
    signature_kind: str = ""

    @classmethod
    def from_json(cls, data: object) -> AppxApp:
        """Build from ``Get-AppxPackage`` JSON.

        Raises:
            BackendError: If the name or full name is missing.
        """
        if (
            not isinstance(data, dict)
            or not data.get("Name")
            or not data.get("PackageFullName")
        ):
            raise BackendError(f"Unexpected package: {data!r}")
        version = data.get("Version")
        if isinstance(version, dict):
            parts = [version.get(k, 0) for k in ("Major", "Minor", "Build", "Revision")]
            version = ".".join(str(part) for part in parts)
        return cls(
            str(data["Name"]),
            str(data["PackageFullName"]),
            str(version or ""),
            str(data.get("Publisher") or ""),
            bool(data.get("IsFramework")),
            bool(data.get("NonRemovable")),
            str(data.get("SignatureKind") or ""),
        )


USER_PACKAGES_SCRIPT: Final = (
    "Get-AppxPackage | Select-Object Name,PackageFullName,Version,Publisher,"
    "IsFramework,NonRemovable,@{n='SignatureKind';e={[string]$_.SignatureKind}} "
    "| ConvertTo-Json -Compress -Depth 3"
)


class PackageBackend(Protocol):
    """Reads and removes AppX packages for the signed-in user."""

    def installed(self, name: str) -> PackageInfo | None:
        """Return the package when it is installed for this user."""
        ...

    def remove(self, name: str) -> None:
        """Remove the package for this user (no error if it is absent)."""
        ...

    def explorer_commands(self) -> list[PackagedCommand]:
        """Windows 11 context-menu commands that installed packages declare."""
        ...

    def user_packages(self) -> list[AppxApp]:
        """Every AppX package installed for the current user."""
        ...


class PackageNames:
    """Validation shared by every package backend."""

    @staticmethod
    def check(name: str) -> str:
        """Return ``name`` when it is a plain package name.

        Raises:
            ValueError: For wildcards, quotes, or other unsafe characters.
        """
        if PACKAGE_NAME_PATTERN.fullmatch(name) is None:
            raise ValueError(f"{name!r} is not a plain AppX package name")
        return name


class PowerShellPackages:
    """Uses ``Get-AppxPackage`` and ``Remove-AppxPackage`` for the current user.

    No elevation is used or needed: both cmdlets act on the signed-in user's
    packages only.
    """

    def __init__(self, runner: CommandRunner) -> None:
        self._runner = runner

    def installed(self, name: str) -> PackageInfo | None:
        """Query the package.

        Raises:
            BackendError: If PowerShell fails or prints something unexpected.
        """
        PackageNames.check(name)
        script = (
            f"Get-AppxPackage -Name '{name}' | "
            "Select-Object Name,PackageFullName,Version | ConvertTo-Json -Compress"
        )
        result = self._runner.run([*POWERSHELL, script])
        if not result.ok:
            raise BackendError(f"Get-AppxPackage failed: {result.stderr.strip()}")
        text = result.stdout.strip()
        if not text:
            return None
        return self._parse(name, text)

    def remove(self, name: str) -> None:
        """Remove the package.

        Raises:
            BackendError: If removal fails.
        """
        PackageNames.check(name)
        script = (
            f"Get-AppxPackage -Name '{name}' | Remove-AppxPackage -ErrorAction Stop"
        )
        result = self._runner.run([*POWERSHELL, script])
        if not result.ok:
            raise BackendError(f"Remove-AppxPackage failed: {result.stderr.strip()}")
        logger.info("Removed AppX package %s for the current user", name)

    def user_packages(self) -> list[AppxApp]:
        """List the user's packages.

        Raises:
            BackendError: If PowerShell fails or prints something unexpected.
        """
        result = self._runner.run([*POWERSHELL, USER_PACKAGES_SCRIPT])
        if not result.ok:
            raise BackendError(f"Get-AppxPackage failed: {result.stderr.strip()}")
        text = result.stdout.strip()
        if not text:
            return []
        try:
            data = json.loads(text)
        except json.JSONDecodeError as err:
            raise BackendError(f"Unexpected package list: {text[:200]!r}") from err
        items = data if isinstance(data, list) else [data]
        return [AppxApp.from_json(item) for item in items]

    def explorer_commands(self) -> list[PackagedCommand]:
        """Read every manifest's context-menu verbs.

        Raises:
            BackendError: If PowerShell fails or prints something unexpected.
        """
        result = self._runner.run([*POWERSHELL, EXPLORER_COMMANDS_SCRIPT])
        if not result.ok:
            raise BackendError(f"Reading package manifests failed: {result.stderr}")
        text = result.stdout.strip()
        if not text:
            return []
        try:
            data = json.loads(text)
        except json.JSONDecodeError as err:
            raise BackendError(f"Unexpected manifest output: {text[:200]!r}") from err
        items = data if isinstance(data, list) else [data]
        return [PackagedCommand.from_json(item) for item in items]

    @staticmethod
    def _parse(name: str, text: str) -> PackageInfo:
        """Turn ``ConvertTo-Json`` output (object or array) into a package."""
        try:
            data = json.loads(text)
        except json.JSONDecodeError as err:
            raise BackendError(f"Unexpected Get-AppxPackage output: {text!r}") from err
        if isinstance(data, list):
            data = data[0] if data else {}
        if not isinstance(data, dict):
            raise BackendError(f"Unexpected Get-AppxPackage output: {text!r}")
        version = data.get("Version")
        if isinstance(version, dict):
            parts = [version.get(k, 0) for k in ("Major", "Minor", "Build", "Revision")]
            version = ".".join(str(part) for part in parts)
        return PackageInfo(
            str(data.get("Name") or name),
            str(data.get("PackageFullName") or ""),
            str(version or ""),
        )


class MemoryPackages:
    """In-memory packages for tests."""

    def __init__(self, installed: set[str] | None = None) -> None:
        self.packages: dict[str, PackageInfo] = {
            name: PackageInfo(name, f"{name}_1.0.0.0_x64__8wekyb3d8bbwe", "1.0.0.0")
            for name in installed or set()
        }
        self.removals: list[str] = []
        self.commands: list[PackagedCommand] = []
        self.apps: dict[str, AppxApp] = {}

    def installed(self, name: str) -> PackageInfo | None:
        """Return the package when present."""
        return self.packages.get(PackageNames.check(name))

    def explorer_commands(self) -> list[PackagedCommand]:
        """Commands of packages still installed."""
        return [c for c in self.commands if c.package in self.packages]

    def user_packages(self) -> list[AppxApp]:
        """Installed packages, with any extra facts set in ``apps``."""
        return [
            self.apps.get(name, AppxApp(name, info.full_name, info.version))
            for name, info in sorted(self.packages.items())
        ]

    def remove(self, name: str) -> None:
        """Forget the package."""
        PackageNames.check(name)
        self.removals.append(name)
        self.packages.pop(name, None)


class JsonFilePackages:
    """Sandbox packages: ``{"installed": [names], "explorer_commands": [...]}``."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        """The backing file."""
        return self._path

    def installed(self, name: str) -> PackageInfo | None:
        """Return the package when the file lists it."""
        PackageNames.check(name)
        return PackageInfo(name) if name in self._load() else None

    def remove(self, name: str) -> None:
        """Drop the package from the file."""
        PackageNames.check(name)
        names = self._load()
        if name in names:
            names.remove(name)
            self._path.parent.mkdir(parents=True, exist_ok=True)
            document = {**self._document(), "installed": sorted(names)}
            self._path.write_text(json.dumps(document, indent=2), encoding="utf-8")

    def user_packages(self) -> list[AppxApp]:
        """Installed packages from the file (plain facts only)."""
        return [AppxApp(name, f"{name}_sandbox") for name in sorted(self._load())]

    def explorer_commands(self) -> list[PackagedCommand]:
        """Commands listed in the file for packages it lists as installed."""
        installed = set(self._load())
        commands = self._document().get("explorer_commands", [])
        if not isinstance(commands, list):
            raise BackendError(f"{self._path}: explorer_commands must be a list")
        parsed = [PackagedCommand.from_json(item) for item in commands]
        return [c for c in parsed if c.package in installed]

    def _document(self) -> dict[str, object]:
        """The whole file (an absent file is empty)."""
        if not self._path.exists():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as err:
            raise BackendError(f"Sandbox packages file {self._path}: {err}") from err
        if not isinstance(data, dict):
            raise BackendError(f"{self._path} must hold {{'installed': [names]}}")
        return {str(key): value for key, value in data.items()}

    def _load(self) -> list[str]:
        """Read the installed names (an absent file means none)."""
        names = self._document().get("installed", [])
        if not isinstance(names, list):
            raise BackendError(f"{self._path} must hold {{'installed': [names]}}")
        return [str(item) for item in names]


class UnavailablePackages:
    """Used where AppX packages cannot be managed (non-Windows, no PowerShell)."""

    def __init__(self, reason: str = "AppX packages are not available here") -> None:
        self._reason = reason

    def installed(self, name: str) -> PackageInfo | None:
        """Raise: nothing can be queried.

        Raises:
            UnsupportedError: Always.
        """
        raise UnsupportedError(f"{self._reason} ({name})")

    def remove(self, name: str) -> None:
        """Raise: nothing can be removed.

        Raises:
            UnsupportedError: Always.
        """
        raise UnsupportedError(f"{self._reason} ({name})")

    def explorer_commands(self) -> list[PackagedCommand]:
        """Raise: no manifests can be read.

        Raises:
            UnsupportedError: Always.
        """
        raise UnsupportedError(self._reason)

    def user_packages(self) -> list[AppxApp]:
        """Raise: no packages can be listed.

        Raises:
            UnsupportedError: Always.
        """
        raise UnsupportedError(self._reason)
