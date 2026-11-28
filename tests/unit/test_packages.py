"""Tests for the AppX package backends and the AppX setting kind."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stayset.backends.packages import (
    JsonFilePackages,
    MemoryPackages,
    PackageNames,
    PowerShellPackages,
    UnavailablePackages,
)
from stayset.backends.system import CommandResult
from stayset.contract import Context
from stayset.exceptions import BackendError, JournalError, UnsupportedError
from stayset.kinds.packages import AppxPackageSetting
from stayset.models import Capability, Category, Mechanism, Risk, SettingInfo
from support.fakes import FakeRunner

pytestmark = pytest.mark.unit

BING = "Microsoft.BingSearch"


class Builders:
    """Factories for AppX settings."""

    @staticmethod
    def info(
        *,
        reversible: bool = False,
        risk: Risk = Risk.HIGH,
        recovery: str = "Reinstall it from the Microsoft Store.",
    ) -> SettingInfo:
        """Valid irreversible metadata; override the safety fields under test."""
        return SettingInfo(
            id="ai.test_app",
            title="Test app",
            summary="A test package.",
            category=Category.AI_FEATURES,
            mechanism=Mechanism.APPX,
            requires=frozenset({Capability.APPX}),
            risk=risk,
            reversible=reversible,
            recovery=recovery,
        )

    @classmethod
    def setting(cls) -> AppxPackageSetting:
        """An AppX setting for the Bing Search package."""
        return AppxPackageSetting(cls.info(), BING)


class TestPackageNames:
    """Tests for PackageNames."""

    @pytest.mark.parametrize("name", [BING, "Microsoft.Windows.Photos", "abc"])
    def test_check_plain_name_is_accepted(self, name: str) -> None:
        """Plain dotted names pass through unchanged."""
        assert PackageNames.check(name) == name

    @pytest.mark.parametrize(
        "name", ["", "ab", "*Bing*", "x'; Remove-Item C:\\", "a b", "a" * 51]
    )
    def test_check_unsafe_name_is_rejected(self, name: str) -> None:
        """Wildcards, quotes, spaces, and bad lengths are refused."""
        with pytest.raises(ValueError, match="not a plain AppX package name"):
            PackageNames.check(name)


class TestPowerShellPackages:
    """Tests for PowerShellPackages."""

    def test_installed_object_output_is_parsed(self, runner: FakeRunner) -> None:
        """A single JSON object becomes a PackageInfo with a dotted version."""
        runner.powershell_output = CommandResult(
            0,
            json.dumps(
                {
                    "Name": BING,
                    "PackageFullName": f"{BING}_1.2.3.4_x64__8wekyb3d8bbwe",
                    "Version": {"Major": 1, "Minor": 2, "Build": 3, "Revision": 4},
                }
            ),
        )
        found = PowerShellPackages(runner).installed(BING)
        assert found is not None
        assert (found.name, found.version) == (BING, "1.2.3.4"), f"got {found}"

    def test_installed_array_output_uses_first(self, runner: FakeRunner) -> None:
        """An array (several architectures) yields the first package."""
        runner.powershell_output = CommandResult(
            0, json.dumps([{"Name": BING, "Version": "2.0"}, {"Name": BING}])
        )
        found = PowerShellPackages(runner).installed(BING)
        assert found is not None
        assert found.version == "2.0", f"got {found}"

    def test_installed_empty_output_means_absent(self, runner: FakeRunner) -> None:
        """No output means the package is not installed."""
        runner.powershell_output = CommandResult(0, "  \n")
        assert PowerShellPackages(runner).installed(BING) is None

    @pytest.mark.parametrize("output", ["not json", "42"])
    def test_installed_garbage_output_raises(
        self, runner: FakeRunner, output: str
    ) -> None:
        """Unexpected output is a BackendError, not a guess."""
        runner.powershell_output = CommandResult(0, output)
        with pytest.raises(BackendError, match="Unexpected Get-AppxPackage output"):
            PowerShellPackages(runner).installed(BING)

    def test_installed_failure_raises(self, runner: FakeRunner) -> None:
        """A failing query reports PowerShell's error."""
        runner.powershell_output = CommandResult(1, "", "boom")
        with pytest.raises(BackendError, match="Get-AppxPackage failed: boom"):
            PowerShellPackages(runner).installed(BING)

    def test_installed_query_is_per_user_and_quoted(self, runner: FakeRunner) -> None:
        """The query names the package in single quotes and never uses -AllUsers."""
        runner.powershell_output = CommandResult(0, "")
        PowerShellPackages(runner).installed(BING)
        script = runner.calls[-1][-1]
        assert f"Get-AppxPackage -Name '{BING}'" in script, script
        assert "AllUsers" not in script, script

    def test_remove_runs_remove_appxpackage(self, runner: FakeRunner) -> None:
        """Removal pipes the user's package into Remove-AppxPackage."""
        PowerShellPackages(runner).remove(BING)
        script = runner.calls[-1][-1]
        assert "Remove-AppxPackage -ErrorAction Stop" in script, script
        assert "AllUsers" not in script, script

    def test_remove_failure_raises(self, runner: FakeRunner) -> None:
        """A failing removal raises BackendError."""
        runner.powershell_output = CommandResult(1, "", "denied")
        with pytest.raises(BackendError, match="Remove-AppxPackage failed: denied"):
            PowerShellPackages(runner).remove(BING)


class TestJsonFilePackages:
    """Tests for JsonFilePackages."""

    def test_installed_missing_file_means_none(self, tmp_path: Path) -> None:
        """Without a file nothing is installed."""
        assert JsonFilePackages(tmp_path / "p.json").installed(BING) is None

    def test_remove_rewrites_file(self, tmp_path: Path) -> None:
        """Removing drops the name and keeps the others."""
        path = tmp_path / "p.json"
        path.write_text(json.dumps({"installed": [BING, "Other.App"]}), "utf-8")
        packages = JsonFilePackages(path)
        packages.remove(BING)
        assert packages.installed(BING) is None
        assert json.loads(path.read_text("utf-8")) == {"installed": ["Other.App"]}

    def test_remove_absent_leaves_file_alone(self, tmp_path: Path) -> None:
        """Removing a package that is not listed creates no file."""
        path = tmp_path / "p.json"
        JsonFilePackages(path).remove(BING)
        assert not path.exists(), "no file should be created"

    @pytest.mark.parametrize("content", ["{", '{"installed": 3}', "[]"])
    def test_load_malformed_file_raises(self, tmp_path: Path, content: str) -> None:
        """A malformed sandbox file is reported clearly."""
        path = tmp_path / "p.json"
        path.write_text(content, "utf-8")
        with pytest.raises(BackendError):
            JsonFilePackages(path).installed(BING)


class TestUnavailablePackages:
    """Tests for UnavailablePackages."""

    def test_every_operation_is_unsupported(self) -> None:
        """Both query and removal raise UnsupportedError."""
        packages = UnavailablePackages()
        with pytest.raises(UnsupportedError):
            packages.installed(BING)
        with pytest.raises(UnsupportedError):
            packages.remove(BING)


class TestAppxPackageSetting:
    """Tests for AppxPackageSetting."""

    def test_reversible_metadata_is_rejected(self) -> None:
        """An AppX setting must declare that it cannot be undone."""
        with pytest.raises(ValueError, match="reversible=False"):
            AppxPackageSetting(
                Builders.info(reversible=True, risk=Risk.LOW, recovery=""), BING
            )

    def test_read_installed_package(self, ctx: Context) -> None:
        """An installed package reads as 'installed' and present."""
        observation = Builders.setting().read(ctx)
        assert (observation.value, observation.present) == ("installed", True)

    def test_apply_removed_removes_package(
        self, ctx: Context, packages: MemoryPackages
    ) -> None:
        """'removed' uninstalls the package for the user."""
        Builders.setting().apply(ctx, "removed")
        assert packages.removals == [BING], f"got {packages.removals}"
        assert Builders.setting().verify(ctx, "removed").ok

    def test_apply_removed_when_absent_does_nothing(
        self, ctx: Context, packages: MemoryPackages
    ) -> None:
        """Removing an absent package issues no removal."""
        packages.packages.clear()
        Builders.setting().apply(ctx, "removed")
        assert packages.removals == [], f"got {packages.removals}"

    def test_apply_installed_when_absent_raises_with_recovery(
        self, ctx: Context, packages: MemoryPackages
    ) -> None:
        """Stayset never installs packages; it says how to get one back."""
        packages.packages.clear()
        with pytest.raises(UnsupportedError, match="Microsoft Store"):
            Builders.setting().apply(ctx, "installed")

    def test_restore_when_still_installed_is_a_no_op(self, ctx: Context) -> None:
        """Undo succeeds when nothing was removed."""
        setting = Builders.setting()
        setting.restore(ctx, setting.snapshot(ctx))
        assert setting.read(ctx).value == "installed"

    def test_restore_bad_snapshot_raises(self, ctx: Context) -> None:
        """A malformed snapshot is a JournalError."""
        with pytest.raises(JournalError, match="unexpected snapshot"):
            Builders.setting().restore(ctx, "nonsense")
