r"""Runs only on Windows: the real registry, Task Scheduler query, and CLI.

Everything here writes under HKCU\\Software\\stayset-tests and
cleans up afterwards; nothing touches real Windows settings.
"""

from __future__ import annotations

import contextlib
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from stayset.backends.registry import Hive, RegistryData, RegistryRef, RegKind
from stayset.config import AppPaths
from stayset.context import ContextFactory
from stayset.contract import Context
from stayset.models import Capability, Status
from stayset.service import SettingsService
from stayset.shell.inventory import ShellInventory
from stayset.shell.model import ShellKind

winreg = pytest.importorskip("winreg", reason="needs a real Windows machine")

pytestmark = [
    pytest.mark.windows,
    pytest.mark.skipif(sys.platform != "win32", reason="needs a real Windows machine"),
]

TEST_KEY = "Software\\stayset-tests"


@pytest.fixture
def native() -> Iterator[Context]:
    """Native context; removes the test registry key afterwards."""
    ctx = ContextFactory().create("native")
    yield ctx
    with contextlib.suppress(OSError):
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, TEST_KEY)


class TestWindowsRegistry:
    """Tests for WindowsRegistry."""

    @pytest.mark.parametrize(
        "data",
        [
            RegistryData(RegKind.DWORD, 7),
            RegistryData(RegKind.QWORD, 2**40),
            RegistryData(RegKind.SZ, "hello"),
            RegistryData(RegKind.EXPAND_SZ, "%TEMP%\\x"),
            RegistryData(RegKind.MULTI_SZ, ("a", "b")),
        ],
    )
    def test_round_trip(self, native: Context, data: RegistryData) -> None:
        """Every value kind round-trips through the real registry."""
        ref = RegistryRef(Hive.HKCU, TEST_KEY, "Value")
        native.registry.write(ref, data)
        assert native.registry.read(ref) == data
        native.registry.delete(ref)
        assert native.registry.read(ref) is None
        native.registry.delete(ref)

    def test_capabilities(self, native: Context) -> None:
        """A native context on Windows has registry, powercfg, and schtasks."""
        assert {
            Capability.REGISTRY,
            Capability.POWERCFG,
            Capability.SCHTASKS,
        } <= native.capabilities

    def test_reads_real_settings_without_error(
        self, native: Context, tmp_path: Path
    ) -> None:
        """Reads real settings without error."""
        paths = AppPaths(tmp_path)
        service = SettingsService(paths, paths.config, native)
        views = service.views()
        unreadable = [
            v.setting.id
            for v in views
            if v.state == "unavailable" and "registry" in v.problem
        ]
        assert unreadable == []


class TestCustomSettingOnRealRegistry:
    """Tests for CustomSettingOnRealRegistry."""

    def test_doctor_and_undo(self, native: Context, tmp_path: Path) -> None:
        """A custom setting can be repaired and undone on the real registry."""
        paths = AppPaths(tmp_path)
        service = SettingsService(paths, paths.config, native)
        service.init()
        document = service.store.document()
        document["custom_settings"] = [
            {
                "id": "custom.test_flag",
                "title": "Test flag",
                "type": "registry",
                "hive": "HKCU",
                "key": TEST_KEY,
                "name": "Flag",
                "value": {"type": "bool"},
            }
        ]
        service.store.path.write_text(__import__("json").dumps(document))
        service.set_desired("custom.test_flag", value=True)
        assert service.doctor(fix=True).findings[0].status is Status.FIXED
        assert service.doctor(fix=False).healthy
        service.undo()
        assert native.registry.read(RegistryRef(Hive.HKCU, TEST_KEY, "Flag")) is None


class TestScheduler:
    """Tests for Scheduler."""

    def test_status_query_works(self, native: Context, tmp_path: Path) -> None:
        """Querying Task Scheduler status works."""
        paths = AppPaths(tmp_path)
        status = SettingsService(paths, paths.config, native).schedule_status()
        assert isinstance(status.installed, bool)


class TestWindowsPackagesReadOnly:
    """Real Get-AppxPackage queries; nothing is removed."""

    def test_native_context_offers_appx(self, native: Context) -> None:
        """Windows with PowerShell grants the AppX capability."""
        assert Capability.APPX in native.capabilities

    def test_missing_package_reads_as_absent(self, native: Context) -> None:
        """An unknown package name is reported as not installed."""
        assert native.packages.installed("Stayset.NoSuch.Package") is None

    def test_installed_package_is_parsed(self, native: Context) -> None:
        """A package every Windows 11 install has parses into name and version."""
        found = native.packages.installed("Microsoft.WindowsCalculator")
        if found is None:
            pytest.skip("Calculator is not installed for this user")
        assert found.name == "Microsoft.WindowsCalculator"
        assert found.version.count(".") == 3, f"unexpected version {found.version}"


class TestShellInventoryReadOnly:
    """The real shell inventory and signatures; nothing is changed."""

    def test_inventory_reads_this_machine(self, native: Context) -> None:
        """A real machine has verbs, handlers, and namespaces, each with a key."""
        entries = ShellInventory(native).scan(packages=False)
        kinds = {entry.kind for entry in entries}
        assert {ShellKind.VERB, ShellKind.NAMESPACE} <= kinds, kinds
        assert len({entry.key for entry in entries}) == len(entries), "keys are unique"

    def test_explorer_is_signed_by_microsoft(self, native: Context) -> None:
        """Signature lookup works on a system file."""
        explorer = r"C:\Windows\explorer.exe"
        found = native.signatures.signatures([explorer])
        assert found[explorer].valid, found
