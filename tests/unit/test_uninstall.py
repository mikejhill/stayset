"""Tests for bulk uninstall: inventory, protection, plans, and the restore point."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from stayset.backends.packages import AppxApp, MemoryPackages
from stayset.backends.registry import (
    Hive,
    MemoryRegistry,
    RegistryData,
    RegistryRef,
    RegKind,
)
from stayset.backends.system import CommandResult
from stayset.cleanup.apps import AppInventory, UninstallPlanner, UninstallRunner
from stayset.cleanup.model import ItemStatus, Removal
from stayset.cleanup.service import CleanupService, ConfirmationRequiredError, Consent
from stayset.contract import Context
from stayset.exceptions import ConfigurationError
from stayset.models import Capability
from support.fakes import FakeRunner

pytestmark = pytest.mark.unit

UNINSTALL = "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall"
MSI = "{12345678-1234-1234-1234-123456789ABC}"


class Apps:
    """Writes Uninstall entries into a registry."""

    def __init__(self, registry: MemoryRegistry) -> None:
        self.registry = registry

    def entry(
        self, key: str, hive: Hive = Hive.HKLM, base: str = UNINSTALL, **values: object
    ) -> str:
        """Write one Uninstall entry; return its full path."""
        path = f"{base}\\{key}"
        for name, value in values.items():
            data = (
                RegistryData(RegKind.DWORD, value)
                if isinstance(value, int)
                else RegistryData(RegKind.SZ, str(value))
            )
            self.registry.write(RegistryRef(hive, path, name), data)
        return path

    def build(self) -> None:
        """A realistic mix of apps, hidden components, and runtimes."""
        self.entry(
            "7-Zip",
            DisplayName="7-Zip 26.05",
            DisplayVersion="26.05",
            QuietUninstallString='"C:\\Program Files\\7-Zip\\Uninstall.exe" /S',
            EstimatedSize=6000,
        )
        self.entry(MSI, DisplayName="Acme Tool", WindowsInstaller=1)
        self.entry(
            "Game",
            base=UNINSTALL.replace("SOFTWARE", "SOFTWARE\\WOW6432Node"),
            DisplayName="Old Game",
        )
        self.entry(
            "Mine",
            hive=Hive.HKCU,
            base=UNINSTALL.replace("SOFTWARE", "Software"),
            DisplayName="User App",
        )
        self.entry(
            "VC", DisplayName="Microsoft Visual C++ 2015-2022 Redistributable (x64)"
        )
        self.entry("Hidden", DisplayName="Component", SystemComponent=1)
        self.entry("KB1", DisplayName="Update for X", ParentKeyName="X")
        self.entry("Hotfix", DisplayName="Security fix", ReleaseType="Security Update")
        self.entry("NoName", Publisher="nobody")


@pytest.fixture
def apps_ctx(ctx: Context) -> Context:
    """A context with Uninstall entries and AppX packages."""
    registry = MemoryRegistry()
    Apps(registry).build()
    packages = MemoryPackages({"Clipchamp.Clipchamp", "Microsoft.VCLibs.140.00", "Fw"})
    packages.apps["Fw"] = AppxApp("Fw", "Fw_1_x64__a", is_framework=True)
    return replace(ctx, registry=registry, packages=packages)


class TestInventory:
    """Tests for AppInventory."""

    def test_lists_apps_and_hides_components_and_updates(
        self, apps_ctx: Context
    ) -> None:
        """Hidden components, updates, and nameless entries are left out."""
        names = {app.name for app in AppInventory(apps_ctx).apps()}
        assert {"7-Zip 26.05", "Acme Tool", "Old Game", "User App"} <= names
        assert names.isdisjoint({"Component", "Update for X", "Security fix"})

    def test_commands_prefer_quiet_then_msi_then_winget(
        self, apps_ctx: Context
    ) -> None:
        """Quiet strings run through cmd; MSI uses msiexec; others use winget."""
        by_name = {app.name: app for app in AppInventory(apps_ctx).apps()}
        assert by_name["7-Zip 26.05"].command[:4] == ("cmd.exe", "/d", "/s", "/c")
        assert by_name["7-Zip 26.05"].size == 6000 * 1024
        assert by_name["Acme Tool"].command == (
            "msiexec.exe",
            "/x",
            MSI,
            "/qn",
            "/norestart",
        )
        assert by_name["Old Game"].command[:3] == ("winget", "uninstall", "--name")
        assert by_name["User App"].source == "hkcu"

    def test_runtimes_frameworks_and_windows_parts_are_protected(
        self, apps_ctx: Context
    ) -> None:
        """Shared runtimes and frameworks are marked protected."""
        by_name = {app.name: app for app in AppInventory(apps_ctx).apps()}
        assert (
            "Visual C++"
            in by_name["Microsoft Visual C++ 2015-2022 Redistributable (x64)"].protected
        )
        assert by_name["Microsoft.VCLibs.140.00"].protected
        assert by_name["Fw"].protected == "framework other apps need"
        assert by_name["Clipchamp.Clipchamp"].protected == ""
        assert (
            by_name["Clipchamp.Clipchamp"].command[-1].startswith("Remove-AppxPackage")
        )


class TestPlannerAndRunner:
    """Planning and running uninstalls."""

    def ids(self, ctx: Context, *names: str) -> list[str]:
        """App ids by name."""
        return [a.id for a in AppInventory(ctx).apps() if a.name in names]

    def test_plan_refuses_protected_and_unknown(self, apps_ctx: Context) -> None:
        """Protected apps are skipped; unknown ids raise."""
        apps = AppInventory(apps_ctx).apps()
        ids = self.ids(
            apps_ctx,
            "7-Zip 26.05",
            "Microsoft Visual C++ 2015-2022 Redistributable (x64)",
        )
        plan = UninstallPlanner(apps).plan(ids)
        assert [i.description for i in plan.items] == ["7-Zip 26.05 26.05"]
        assert plan.items[0].removal is Removal.UNINSTALL
        assert plan.skipped[0].reason.startswith("Visual C++")
        with pytest.raises(ConfigurationError, match="No installed app"):
            UninstallPlanner(apps).plan(["app.nope"])

    def test_restore_point_then_uninstall_and_verify(
        self, apps_ctx: Context, runner: FakeRunner
    ) -> None:
        """A restore point comes first; an app still listed afterwards fails."""
        registry = apps_ctx.registry
        assert isinstance(registry, MemoryRegistry)
        acme = f"HKLM\\{UNINSTALL}\\{MSI}"

        def uninstall(args: list[str]) -> CommandResult | None:
            if args[0] == "msiexec.exe":
                registry.delete(
                    RegistryRef(Hive.HKLM, f"{UNINSTALL}\\{MSI}", "DisplayName")
                )
                return CommandResult(0)
            if args[0] == "cmd.exe":
                return CommandResult(0)
            return None

        runner.on_command = uninstall
        ids = self.ids(apps_ctx, "Acme Tool", "7-Zip 26.05")
        plan = UninstallPlanner(AppInventory(apps_ctx).apps()).plan(ids)
        report = UninstallRunner(apps_ctx).run(plan, "r1")
        assert "Checkpoint-Computer" in runner.calls[0][-1]
        statuses = {r.item.description: r.status for r in report.results}
        assert statuses["Acme Tool"] is ItemStatus.DONE, acme
        assert statuses["7-Zip 26.05 26.05"] is ItemStatus.FAILED
        assert runner.timeouts[-1] == 1800.0

    def test_no_restore_point_no_uninstall(
        self, apps_ctx: Context, runner: FakeRunner
    ) -> None:
        """If the restore point fails, nothing is uninstalled."""
        runner.powershell_output = CommandResult(1, "", "System Protection is off")
        plan = UninstallPlanner(AppInventory(apps_ctx).apps()).plan(
            self.ids(apps_ctx, "Acme Tool")
        )
        report = UninstallRunner(apps_ctx).run(plan, "r1")
        assert report.results[0].status is ItemStatus.SKIPPED
        assert "System Protection is off" in report.results[0].message
        assert not any(c[0] == "msiexec.exe" for c in runner.calls)

    def test_sandbox_and_standard_users_never_run(self, apps_ctx: Context) -> None:
        """Without services, or without admin for the restore point, nothing runs."""
        plan = UninstallPlanner(AppInventory(apps_ctx).apps()).plan(
            self.ids(apps_ctx, "Acme Tool")
        )
        bare = replace(apps_ctx, capabilities=frozenset({Capability.REGISTRY}))
        assert (
            UninstallRunner(bare).run(plan, "r").results[0].message
            == "not available with this backend"
        )
        user = replace(
            apps_ctx, environment=replace(apps_ctx.environment, is_admin=False)
        )
        message = UninstallRunner(user).run(plan, "r").results[0].message
        assert message == "no restore point: needs administrator rights"

    def test_service_requires_the_typed_plan_id(
        self, apps_ctx: Context, tmp_path: Path
    ) -> None:
        """Uninstall always needs the plan fingerprint, even with --yes."""
        service = CleanupService(apps_ctx, tmp_path, lambda: tmp_path / "q")
        ids = self.ids(apps_ctx, "Acme Tool")
        plan = service.uninstall_plan(ids)
        with pytest.raises(ConfirmationRequiredError, match=plan.plan_id):
            service.uninstall(ids, Consent(yes=True))
        report = service.uninstall(
            ids, Consent(plan_ids=frozenset({plan.plan_id})), restore_point=False
        )
        assert len(report.results) == 1
        assert service.runs()[0]["jobs"] == ["uninstall"]
