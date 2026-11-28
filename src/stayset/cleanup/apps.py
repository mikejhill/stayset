"""Bulk uninstall: inventory, protection rules, plans, and a restore point first."""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from stayset.backends.packages import POWERSHELL, AppxApp
from stayset.backends.registry import Hive, RegistryData
from stayset.cleanup.model import (
    ItemResult,
    ItemStatus,
    JobInfo,
    JobReport,
    Plan,
    PlanItem,
    Removal,
    Skipped,
)
from stayset.contract import Context
from stayset.exceptions import AppError, ConfigurationError
from stayset.models import Capability, Risk
from stayset.values import JsonObject

logger = logging.getLogger(__name__)

UNINSTALL: Final = "Microsoft\\Windows\\CurrentVersion\\Uninstall"
SOURCES: Final = (
    (Hive.HKLM, f"SOFTWARE\\{UNINSTALL}", "hklm"),
    (Hive.HKLM, f"SOFTWARE\\WOW6432Node\\{UNINSTALL}", "hklm-32"),
    (Hive.HKCU, f"Software\\{UNINSTALL}", "hkcu"),
)
SKIPPED_RELEASES: Final = frozenset({"update", "hotfix", "security update"})
PROTECTED_NAMES: Final = (
    (r"^Microsoft Visual C\+\+", "Visual C++ runtime other apps need"),
    (r"^Microsoft \.NET|\.NET (Runtime|SDK|Desktop Runtime)", ".NET runtime"),
    (r"^Microsoft Edge", "Microsoft Edge or its WebView2 runtime"),
    (r"^Windows |^Microsoft Windows ", "part of Windows"),
    (r"\bdriver\b|\bchipset\b|\bfirmware\b", "a hardware driver"),
    (r"^Microsoft Update Health Tools", "Windows Update component"),
)
PROTECTED_PACKAGES: Final = (
    r"^MicrosoftWindows\.",
    r"^WindowsWorkload\.",
    r"^Microsoft\.Windows\.",
    r"^Microsoft\.VCLibs",
    r"^Microsoft\.UI\.Xaml",
    r"^Microsoft\.NET\.",
    r"^Microsoft\.WindowsAppRuntime",
    r"^Microsoft\.DesktopAppInstaller$",
    r"^Microsoft\.WindowsStore$",
    r"^Microsoft\.SecHealthUI$",
    r"^Microsoft\.AAD\.BrokerPlugin$",
    r"^Microsoft\.AccountsControl$",
    r"^Microsoft\.LockApp$",
)
PACKAGE_FULL_NAME: Final = re.compile(r"[A-Za-z0-9._~+-]{3,200}")
MSI_CODE: Final = re.compile(r"\{[0-9A-Fa-f-]{36}\}")
RESTORE_POINT: Final = (
    "Checkpoint-Computer -Description 'Stayset before uninstall' "
    "-RestorePointType APPLICATION_UNINSTALL -ErrorAction Stop"
)
UNINSTALL_TIMEOUT_S: Final = 1800.0
BYTES_PER_KB: Final = 1024
UNINSTALL_JOB: Final = JobInfo(
    "uninstall",
    "Uninstall apps",
    "Remove the selected apps one at a time, after a restore point.",
    risk=Risk.HIGH,
    irreversible=True,
    recovery="Use the System Restore point Stayset creates first, or reinstall.",
)


@dataclass(frozen=True, slots=True)
class InstalledApp:
    """One app Windows lists as installed."""

    id: str
    name: str
    version: str
    publisher: str
    source: str
    location: str
    command: tuple[str, ...]
    size: int | None = None
    protected: str = ""

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output and the app."""
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "publisher": self.publisher,
            "source": self.source,
            "location": self.location,
            "command": list(self.command),
            "size": self.size,
            "protected": self.protected,
        }


class AppInventory:
    """Reads the Uninstall keys (64-bit, 32-bit, per-user) and AppX packages."""

    def __init__(self, ctx: Context) -> None:
        self._ctx = ctx

    def apps(self) -> list[InstalledApp]:
        """Every listed app, protected ones marked, sorted by name."""
        found = [*self._registry(), *self._appx()]
        return sorted(found, key=lambda a: (a.name.lower(), a.id))

    def _registry(self) -> list[InstalledApp]:
        """Entries under the three Uninstall keys."""
        apps: list[InstalledApp] = []
        for hive, base, source in SOURCES:
            try:
                names = self._ctx.registry.subkeys(hive, base)
            except AppError as err:
                logger.info("Cannot list %s: %s", base, err)
                continue
            for key in names:
                app = self._entry(hive, f"{base}\\{key}", key, source)
                if app is not None:
                    apps.append(app)
        return apps

    def _entry(
        self, hive: Hive, path: str, key: str, source: str
    ) -> InstalledApp | None:
        """One Uninstall entry, or None for hidden components and updates."""
        values = self._ctx.registry.values(hive, path)
        name = self._text(values, "DisplayName")
        if not name or self._number(values, "SystemComponent") == 1:
            return None
        if self._text(values, "ParentKeyName"):
            return None
        if self._text(values, "ReleaseType").lower() in SKIPPED_RELEASES:
            return None
        quiet = self._text(values, "QuietUninstallString")
        msi = (
            key
            if MSI_CODE.fullmatch(key) and self._number(values, "WindowsInstaller") == 1
            else ""
        )
        if quiet:
            command: tuple[str, ...] = ("cmd.exe", "/d", "/s", "/c", quiet)
        elif msi:
            command = ("msiexec.exe", "/x", msi, "/qn", "/norestart")
        else:
            command = (
                "winget",
                "uninstall",
                "--name",
                name,
                "--exact",
                "--silent",
                "--disable-interactivity",
                "--accept-source-agreements",
            )
        size_kb = self._number(values, "EstimatedSize")
        digest = hashlib.sha1(
            f"{hive.value}\\{path}".lower().encode(), usedforsecurity=False
        )
        return InstalledApp(
            id=f"app.{self._slug(name)}_{digest.hexdigest()[:6]}",
            name=name,
            version=self._text(values, "DisplayVersion"),
            publisher=self._text(values, "Publisher"),
            source=source,
            location=f"{hive.value}\\{path}",
            command=command,
            size=None if size_kb is None else size_kb * BYTES_PER_KB,
            protected=self._protected_name(name),
        )

    def _appx(self) -> list[InstalledApp]:
        """The user's AppX packages."""
        try:
            packages = self._ctx.packages.user_packages()
        except AppError as err:
            logger.info("Cannot list AppX packages: %s", err)
            return []
        return [self._package(p) for p in packages]

    def _package(self, package: AppxApp) -> InstalledApp:
        """One AppX package as an app."""
        reason = self._protected_package(package)
        valid = PACKAGE_FULL_NAME.fullmatch(package.full_name) is not None
        script = f"Remove-AppxPackage -Package '{package.full_name}' -ErrorAction Stop"
        return InstalledApp(
            id=f"appx.{self._slug(package.name)}",
            name=package.name,
            version=package.version,
            publisher=package.publisher,
            source="appx",
            location=f"AppX package {package.full_name}",
            command=(*POWERSHELL, script) if valid else (),
            protected=reason or ("" if valid else "unexpected package name"),
        )

    @staticmethod
    def _protected_name(name: str) -> str:
        """Why an Uninstall entry must stay, or ``""``."""
        for pattern, reason in PROTECTED_NAMES:
            if re.search(pattern, name, re.IGNORECASE):
                return reason
        return ""

    @staticmethod
    def _protected_package(package: AppxApp) -> str:
        """Why a package must stay, or ``""``."""
        if package.is_framework:
            return "framework other apps need"
        if package.non_removable:
            return "Windows marks it non-removable"
        if package.signature_kind.lower() == "system":
            return "part of Windows"
        if any(re.search(p, package.name) for p in PROTECTED_PACKAGES):
            return "Windows component or shared runtime"
        return ""

    @staticmethod
    def _text(values: dict[str, RegistryData], name: str) -> str:
        """A string value, trimmed, or ``""``."""
        data = values.get(name)
        return (
            data.value.strip()
            if data is not None and isinstance(data.value, str)
            else ""
        )

    @staticmethod
    def _number(values: dict[str, RegistryData], name: str) -> int | None:
        """A DWORD value, or None."""
        data = values.get(name)
        return data.value if data is not None and isinstance(data.value, int) else None

    @staticmethod
    def _slug(text: str) -> str:
        """Lowercase id fragment."""
        return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40] or "app"


class UninstallPlanner:
    """Turns selected app ids into a plan; protected apps are refused."""

    def __init__(self, apps: Sequence[InstalledApp]) -> None:
        self._apps = {app.id: app for app in apps}

    def plan(self, ids: Sequence[str]) -> Plan:
        """A plan with one uninstall item per selected app.

        Raises:
            ConfigurationError: For an unknown id.
        """
        items: list[PlanItem] = []
        skipped: list[Skipped] = []
        for app_id in ids:
            app = self._apps.get(app_id)
            if app is None:
                raise ConfigurationError(f"No installed app has id {app_id!r}")
            if app.protected or not app.command:
                skipped.append(
                    Skipped(app.name, app.protected or "no way to uninstall")
                )
                continue
            items.append(
                PlanItem(
                    app.id,
                    f"{app.name} {app.version}".strip(),
                    Removal.UNINSTALL,
                    app.size,
                    None,
                    app.command,
                )
            )
        return Plan(UNINSTALL_JOB, tuple(items), tuple(skipped))


class UninstallRunner:
    """Creates a restore point, then uninstalls one app at a time and checks it."""

    def __init__(self, ctx: Context) -> None:
        self._ctx = ctx

    def run(self, plan: Plan, run_id: str, *, restore_point: bool = True) -> JobReport:
        """Run the plan; without a restore point nothing is uninstalled."""
        if Capability.SERVICES not in self._ctx.capabilities:
            return self._all(plan, run_id, "not available with this backend")
        if restore_point:
            problem = self._restore_point()
            if problem:
                return self._all(plan, run_id, f"no restore point: {problem}")
        results = [self._uninstall(item) for item in plan.items]
        return JobReport(run_id, plan, tuple(results))

    def _restore_point(self) -> str:
        """Create a System Restore point; return a problem or ``""``."""
        if not self._ctx.environment.is_admin:
            return "needs administrator rights"
        result = self._ctx.runner.run([*POWERSHELL, RESTORE_POINT], timeout_s=600.0)
        return "" if result.ok else (result.stderr or result.stdout).strip()[:300]

    def _uninstall(self, item: PlanItem) -> ItemResult:
        """Run one uninstaller and check the app is gone."""
        try:
            result = self._ctx.runner.run(
                list(item.command), timeout_s=UNINSTALL_TIMEOUT_S
            )
        except AppError as err:
            return ItemResult(item, ItemStatus.FAILED, str(err))
        if not result.ok:
            detail = (result.stderr or result.stdout).strip()[:300]
            return ItemResult(
                item, ItemStatus.FAILED, detail or f"exit {result.returncode}"
            )
        still = any(app.id == item.key for app in AppInventory(self._ctx).apps())
        if still:
            return ItemResult(
                item,
                ItemStatus.FAILED,
                "the uninstaller finished but the app is still listed",
            )
        return ItemResult(item, ItemStatus.DONE)

    @staticmethod
    def _all(plan: Plan, run_id: str, reason: str) -> JobReport:
        """A report where every item was skipped for one reason."""
        results = tuple(ItemResult(i, ItemStatus.SKIPPED, reason) for i in plan.items)
        return JobReport(run_id, plan, results)
