"""Tests for the shell-extension inventory, settings, manager, CLI, and API."""

from __future__ import annotations

import io
import json
from dataclasses import replace
from pathlib import Path
from typing import override

import pytest

from stayset.backends.packages import MemoryPackages, UnavailablePackages
from stayset.backends.registry import (
    Hive,
    MemoryRegistry,
    RegistryData,
    RegistryRef,
    RegKind,
)
from stayset.backends.signatures import MemorySignatures, Signature
from stayset.backends.system import Environment
from stayset.commands import CommandDispatcher
from stayset.config import AppPaths
from stayset.contract import Context
from stayset.exceptions import AccessDeniedError, InvalidValueError, UnknownSettingError
from stayset.invocation import ShellAction, ShellCommand
from stayset.models import ActionStatus, Capability, Status
from stayset.render import Palette, Renderer
from stayset.service import SettingsService
from stayset.shell.inventory import OVERLAY_LIMIT, Servers, ShellInventory, Slugs
from stayset.shell.manager import ShellFilter, ShellManager
from stayset.shell.model import Clsid, ShellEntry, ShellKind, ShellScope
from stayset.shell.settings import (
    BLOCKED_KEY,
    AbsentShellSetting,
    ShellSettingFactory,
    ShellToggleSetting,
)
from support.fakes import FakeRunner
from support.jsonview import JsonView
from support.shell import (
    ACROBAT_SHEET,
    COPY_HOOK,
    NAMESPACE,
    OVERLAY_COUNT,
    PACKAGED,
    SEVEN_ZIP,
    THUMBS,
    ShellFixture,
)

pytestmark = pytest.mark.unit

SEVEN_ZIP_ID = f"shell.clsid.{Clsid.compact(SEVEN_ZIP)}"
VSCODE_ID = "shell.verb.hkcu.files.vscode"
GIT_GUI_ID = "shell.verb.hklm.folders.git_gui"


class LockedListing(MemoryRegistry):
    """A registry whose ``*`` class key cannot be listed."""

    @override
    def subkeys(self, hive: Hive, key: str) -> list[str]:
        """Refuse one key like a protected registry key."""
        if key.endswith("Classes\\*\\shell"):
            raise AccessDeniedError("denied")
        return super().subkeys(hive, key)


@pytest.fixture
def shell_ctx(ctx: Context, environment: Environment) -> Context:
    """A context with every kind of shell registration."""
    registry = MemoryRegistry()
    ShellFixture(registry).build()
    appdata = Path(environment.variables["APPDATA"])
    ShellFixture.send_to(appdata)
    env = replace(
        environment,
        variables={**environment.variables, "SystemRoot": "C:\\Windows"},
    )
    return replace(
        ctx,
        registry=registry,
        environment=env,
        packages=ShellFixture.packages(),
        signatures=MemorySignatures(
            {"C:\\Program Files\\7-Zip\\7-zip.dll": Signature("NotSigned")}
        ),
    )


@pytest.fixture
def entries(shell_ctx: Context) -> list[ShellEntry]:
    """The default inventory of the fixture."""
    return ShellInventory(shell_ctx).scan()


@pytest.fixture
def shell_service(shell_ctx: Context, paths: AppPaths) -> SettingsService:
    """The service over the shell fixture."""
    return SettingsService(paths, paths.config, shell_ctx)


class Pick:
    """Lookups in an inventory."""

    @staticmethod
    def by_key(entries: list[ShellEntry], key: str) -> ShellEntry:
        """The entry with ``key``."""
        found = [e for e in entries if e.key == key]
        assert len(found) == 1, f"expected one {key}, got {[e.key for e in entries]}"
        return found[0]

    @staticmethod
    def kinds(entries: list[ShellEntry]) -> set[ShellKind]:
        """Kinds present."""
        return {e.kind for e in entries}


class TestClsid:
    """Tests for Clsid."""

    @pytest.mark.parametrize(
        "text",
        [
            SEVEN_ZIP,
            SEVEN_ZIP.lower(),
            SEVEN_ZIP.strip("{}"),
            " {23170f6940c1278a1000000100020000} ",
        ],
    )
    def test_parse_normalizes(self, text: str) -> None:
        """Braces, case, and dashes normalize to one form."""
        assert Clsid.parse(text) == SEVEN_ZIP

    @pytest.mark.parametrize("text", ["", "7-Zip", "{1234}", "not-a-clsid"])
    def test_parse_rejects_non_classes(self, text: str) -> None:
        """Anything else is not a class."""
        assert Clsid.parse(text) is None

    def test_compact_round_trips(self) -> None:
        """Compact ids expand back to the class."""
        compact = Clsid.compact(SEVEN_ZIP)
        assert len(compact) == 32
        assert Clsid.expand(compact) == SEVEN_ZIP
        assert Clsid.expand("abc") is None


class TestServers:
    """Tests for owning-app detection."""

    @pytest.mark.parametrize(
        ("path", "app"),
        [
            ("C:\\Program Files\\7-Zip\\7-zip.dll", "7-Zip"),
            ("C:\\Program Files\\Common Files\\Adobe\\x.dll", "Adobe"),
            (
                "C:\\Users\\me\\AppData\\Local\\Microsoft\\OneDrive\\26.1.0\\a.dll",
                "OneDrive",
            ),
            ("C:\\Program Files\\WindowsApps\\Foo.Bar_1.0_x64__abc\\x.dll", "Foo.Bar"),
            ("C:\\Users\\me\\AppData\\Local\\Microsoft\\WindowsApps\\wt.exe", "wt"),
            ("C:\\Windows\\System32\\shell32.dll", "Windows"),
            ("D:\\Tools\\1.2.3\\tool.exe", "Tools"),
            ("", ""),
        ],
    )
    def test_app_of(self, environment: Environment, path: str, app: str) -> None:
        """The owning app comes from the install folder."""
        assert Servers(environment).app_of(path) == app

    @pytest.mark.parametrize(
        ("command", "path"),
        [
            ('"C:\\A B\\c.exe" "%1"', "C:\\A B\\c.exe"),
            ("C:\\A\\c.exe /x", "C:\\A\\c.exe"),
            ("%APPDATA%\\x.dll,1", "{appdata}\\x.dll"),
            ("rundll32 shell32.dll", "rundll32"),
        ],
    )
    def test_path_of(self, environment: Environment, command: str, path: str) -> None:
        """The program path is taken from a command line, variables expanded."""
        expected = path.replace("{appdata}", environment.variables["APPDATA"])
        assert Servers(environment).path_of(command) == expected

    def test_slugs(self) -> None:
        """Slugs are lowercase identifiers and never empty."""
        assert Slugs.of("010. Open in Terminal") == "010_open_in_terminal"
        assert Slugs.of("!!!") == "unnamed"


class TestInventory:
    """Tests for ShellInventory."""

    def test_finds_every_default_kind(self, entries: list[ShellEntry]) -> None:
        """Verbs, handlers, overlays, packaged, namespace, New, and Send To."""
        assert Pick.kinds(entries) == {
            ShellKind.VERB,
            ShellKind.CONTEXT_MENU,
            ShellKind.PROPERTY_SHEET,
            ShellKind.COPY_HOOK,
            ShellKind.DRAG_DROP,
            ShellKind.OVERLAY,
            ShellKind.PACKAGED,
            ShellKind.NAMESPACE,
            ShellKind.SHELL_NEW,
            ShellKind.SEND_TO,
        }

    def test_verb_facts(self, entries: list[ShellEntry]) -> None:
        """A verb has its readable title, scope, target, server, and app."""
        verb = Pick.by_key(entries, VSCODE_ID)
        assert (verb.title, verb.scope, verb.targets) == (
            "Open with Code",
            ShellScope.HKCU,
            ("All files",),
        )
        assert verb.server == "C:\\Program Files\\Microsoft VS Code\\Code.exe"
        assert verb.app == "Microsoft VS Code"
        assert verb.toggleable

    def test_resource_titles_fall_back_and_shift_verbs_say_so(
        self, entries: list[ShellEntry]
    ) -> None:
        """``@resource`` titles show the key name; Extended verbs are noted."""
        cmd = Pick.by_key(entries, "shell.verb.hklm.background.cmd")
        assert cmd.title == "cmd"
        assert cmd.note == "Shown only with Shift"

    def test_system_file_association_verbs(self, entries: list[ShellEntry]) -> None:
        """SystemFileAssociations verbs are found per type."""
        verb = Pick.by_key(entries, "shell.verb.hklm.sfa_stl.3d_print")
        assert verb.targets == (".stl files",)
        assert verb.system, "a %SystemRoot% command is a Windows component"

    def test_handlers_merge_across_roots(self, entries: list[ShellEntry]) -> None:
        """One class registered for files and folders is one entry."""
        handler = Pick.by_key(entries, SEVEN_ZIP_ID)
        assert handler.kind is ShellKind.CONTEXT_MENU
        assert set(handler.targets) == {"All files", "Folders"}
        assert len(handler.locations) == 2
        assert handler.app == "7-Zip"

    def test_class_named_handlers_use_the_class_name(
        self, entries: list[ShellEntry]
    ) -> None:
        """A handler key named by its class shows the class's name."""
        sheet = Pick.by_key(entries, f"shell.clsid.{Clsid.compact(ACROBAT_SHEET)}")
        assert sheet.title == "PDF properties"
        hook = Pick.by_key(entries, f"shell.clsid.{Clsid.compact(COPY_HOOK)}")
        assert hook.system

    def test_overlays_past_the_limit_are_noted(self, entries: list[ShellEntry]) -> None:
        """Explorer loads only 15 overlays; the rest say so."""
        overlays = sorted(
            (e for e in entries if e.kind is ShellKind.OVERLAY), key=lambda e: e.name
        )
        assert len(overlays) == OVERLAY_COUNT
        assert all(not e.note for e in overlays[:OVERLAY_LIMIT])
        assert all("Not loaded" in e.note for e in overlays[OVERLAY_LIMIT:])

    def test_packaged_commands_group_by_class(self, entries: list[ShellEntry]) -> None:
        """Packaged commands become one blockable entry per class."""
        packaged = Pick.by_key(entries, f"shell.clsid.{Clsid.compact(PACKAGED)}")
        assert packaged.scope is ShellScope.PACKAGE
        assert set(packaged.targets) == {".pdf", "All files"}
        assert packaged.app == "AdobeAcrobat"

    def test_read_only_kinds_explain_why(self, entries: list[ShellEntry]) -> None:
        """Namespace, New, and Send To entries are listed but not toggleable."""
        read_only = [e for e in entries if not e.toggleable]
        assert {e.kind for e in read_only} == {
            ShellKind.NAMESPACE,
            ShellKind.SHELL_NEW,
            ShellKind.SEND_TO,
        }
        assert all(e.toggle_reason and e.key.startswith("readonly.") for e in read_only)
        namespace = next(e for e in read_only if e.kind is ShellKind.NAMESPACE)
        assert (namespace.title, namespace.clsid) == ("OneDrive - Personal", NAMESPACE)
        assert {e.name for e in read_only if e.kind is ShellKind.SEND_TO} == {
            "Mail recipient.MAPIMail"
        }
        assert {e.name for e in read_only if e.kind is ShellKind.SHELL_NEW} == {
            ".txt",
            ".docx",
        }

    def test_deep_scan_adds_types_and_type_handlers(self, shell_ctx: Context) -> None:
        """A deep scan adds ProgID verbs and thumbnail handlers."""
        deep = ShellInventory(shell_ctx).scan(deep=True, packages=False)
        assert "shell.verb.hklm.type_rawfile.edit" in {e.key for e in deep}
        thumbs = Pick.by_key(deep, f"shell.clsid.{Clsid.compact(THUMBS)}")
        assert thumbs.kind is ShellKind.THUMBNAIL

    def test_unreadable_keys_and_missing_packages_are_skipped(
        self, shell_ctx: Context
    ) -> None:
        """A locked key or unavailable manifests never stop the scan."""
        locked = LockedListing()
        ShellFixture(locked).build()
        ctx = replace(shell_ctx, registry=locked, packages=UnavailablePackages())
        keys = {e.key for e in ShellInventory(ctx).scan()}
        assert VSCODE_ID not in keys, "the locked * verbs are skipped"
        assert GIT_GUI_ID in keys
        assert f"shell.clsid.{Clsid.compact(PACKAGED)}" not in keys

    def test_entry_serializes(self, entries: list[ShellEntry]) -> None:
        """to_dict carries kind, scope, menus, and toggleability."""
        data = Pick.by_key(entries, VSCODE_ID).to_dict()
        assert data["kind"] == "verb"
        assert data["menus"] == ["classic menu (Show more options)"]
        assert data["toggleable"] is True


class TestShellSettings:
    """Contract checks for every toggleable fixture entry."""

    def test_every_toggleable_entry_round_trips(
        self, shell_ctx: Context, entries: list[ShellEntry]
    ) -> None:
        """Disable, verify, enable, verify, and undo restore exactly."""
        settings = ShellSettingFactory().from_entries(entries)
        assert len(settings) == len([e for e in entries if e.toggleable])
        for setting in settings:
            before = setting.read(shell_ctx)
            snapshot = json.loads(json.dumps(setting.snapshot(shell_ctx)))
            for value in ("disabled", "enabled", "disabled"):
                setting.apply(shell_ctx, value)
                assert setting.verify(shell_ctx, value).ok, f"{setting.id}={value}"
            setting.restore(shell_ctx, snapshot)
            assert setting.read(shell_ctx) == before, setting.id
            setting.apply(shell_ctx, None)
            assert setting.read(shell_ctx).value == "enabled"

    def test_verbs_use_programmatic_access_only_in_their_hive(
        self, entries: list[ShellEntry]
    ) -> None:
        """An HKCU verb is hidden in HKCU without admin; HKLM needs admin."""
        factory = ShellSettingFactory()
        user = factory.for_entry(Pick.by_key(entries, VSCODE_ID))
        machine = factory.for_entry(Pick.by_key(entries, GIT_GUI_ID))
        assert user.target.endswith("*\\shell\\VSCode\\ProgrammaticAccessOnly")
        assert user.target.startswith("HKCU")
        assert (user.info.requires_admin, machine.info.requires_admin) == (False, True)

    def test_classes_are_blocked_under_hklm(self, entries: list[ShellEntry]) -> None:
        """COM entries are listed under Shell Extensions Blocked key."""
        setting = ShellSettingFactory().for_entry(Pick.by_key(entries, SEVEN_ZIP_ID))
        assert isinstance(setting, ShellToggleSetting)
        assert setting.ref == RegistryRef(Hive.HKLM, BLOCKED_KEY, SEVEN_ZIP)
        assert "7-Zip" in str(setting.marker.value)
        assert setting.info.app == "7-Zip"

    def test_read_only_entries_have_no_setting(self, entries: list[ShellEntry]) -> None:
        """Asking for a read-only entry's setting is an error."""
        read_only = next(e for e in entries if not e.toggleable)
        with pytest.raises(ValueError, match="read-only"):
            ShellSettingFactory().for_entry(read_only)

    def test_configured_class_works_without_inventory(self, shell_ctx: Context) -> None:
        """A blocked class id is a real setting even when the app is absent."""
        setting = ShellSettingFactory().for_id(SEVEN_ZIP_ID, [])
        assert isinstance(setting, ShellToggleSetting)
        setting.apply(shell_ctx, "disabled")
        assert setting.read(shell_ctx).value == "disabled"

    def test_configured_missing_verb_counts_as_disabled(
        self, shell_ctx: Context
    ) -> None:
        """A verb that is not registered is disabled; enabling it fails clearly."""
        setting = ShellSettingFactory().for_id("shell.verb.hkcu.files.gone", [])
        assert isinstance(setting, AbsentShellSetting)
        assert setting.verify(shell_ctx, "disabled").ok
        setting.apply(shell_ctx, "disabled")
        setting.restore(shell_ctx, setting.snapshot(shell_ctx))
        with pytest.raises(Exception, match="not registered"):
            setting.apply(shell_ctx, "enabled")

    @pytest.mark.parametrize(
        "setting_id", ["edge.sidebar", "shell.clsid.xyz", "shell.other"]
    )
    def test_unrelated_ids_are_not_shell_settings(self, setting_id: str) -> None:
        """Only well-formed shell ids produce settings."""
        assert ShellSettingFactory().for_id(setting_id, []) is None


class TestShellManager:
    """Tests for ShellManager."""

    def manager(self, ctx: Context, clock: list[float]) -> ShellManager:
        """A manager with a controllable clock."""
        return ShellManager(ctx, lambda s: (s.read(ctx), ""), clock=lambda: clock[0])

    def test_inventory_is_cached_for_thirty_seconds(self, shell_ctx: Context) -> None:
        """A rescan happens after the cache expires or on refresh."""
        clock = [0.0]
        manager = self.manager(shell_ctx, clock)
        first = manager.entries()
        assert manager.entries() is first
        clock[0] = 31.0
        assert manager.entries() is not first
        second = manager.entries()
        assert manager.entries(refresh=True) is not second

    def test_filters(self, shell_ctx: Context) -> None:
        """Facets narrow by text, kind, scope, status, and app."""
        manager = self.manager(shell_ctx, [0.0])
        entries = manager.entries()
        verb = Pick.by_key(entries, VSCODE_ID)
        assert ShellFilter(text="open code").keeps(verb, "enabled")
        assert not ShellFilter(kind="icon-overlay").keeps(verb, "enabled")
        assert not ShellFilter(scope="hklm").keeps(verb, "enabled")
        assert not ShellFilter(status="disabled").keeps(verb, "enabled")
        assert ShellFilter(app="vs code").keeps(verb, "enabled")

    def test_match(self, shell_ctx: Context) -> None:
        """Globs and ids match toggleable entries; unknown patterns fail."""
        manager = self.manager(shell_ctx, [0.0])
        assert set(manager.match(["shell.verb.hkcu.*"])) == {VSCODE_ID}
        clsid = f"shell.clsid.{'0' * 32}"
        assert manager.match([clsid]) == [clsid], "configured-only classes pass"
        with pytest.raises(InvalidValueError, match="matches"):
            manager.match(["shell.verb.nothing.*"])

    def test_check_state(self) -> None:
        """Only enabled and disabled are states."""
        assert ShellManager.check_state("enabled") == "enabled"
        with pytest.raises(InvalidValueError):
            ShellManager.check_state("hidden")

    def test_find(self, shell_ctx: Context) -> None:
        """Entries are found by key; unknown keys raise."""
        manager = self.manager(shell_ctx, [0.0])
        assert manager.find(VSCODE_ID).title == "Open with Code"
        assert manager.find("shell.verb.hklm.type_rawfile.edit").title == "Edit RAW"
        with pytest.raises(UnknownSettingError):
            manager.find("shell.verb.hkcu.files.nope")

    def test_signatures_degrade_gracefully(self, shell_ctx: Context) -> None:
        """Known signatures are returned; an unavailable backend gives none."""
        manager = self.manager(shell_ctx, [0.0])
        found = manager.signatures(manager.entries())
        assert found[SEVEN_ZIP_ID]["status"] == "NotSigned"
        bare = self.manager(replace(shell_ctx, signatures=MemorySignatures()), [0.0])
        assert bare.signatures(bare.entries()) == {}

    def test_restart_explorer(self, shell_ctx: Context, runner: FakeRunner) -> None:
        """Restarting Explorer runs one PowerShell script, never in a sandbox."""
        outcome = self.manager(shell_ctx, [0.0]).restart_explorer()
        assert outcome.status is ActionStatus.DONE
        assert "Stop-Process -Name explorer" in runner.calls[-1][-1]
        sandbox = replace(shell_ctx, capabilities=frozenset({Capability.REGISTRY}))
        skipped = self.manager(sandbox, [0.0]).restart_explorer()
        assert skipped.status is ActionStatus.SKIPPED


class TestShellService:
    """Shell operations through the service facade."""

    def test_rows_carry_status_and_state(self, shell_service: SettingsService) -> None:
        """Rows show current status and, once managed, compliance."""
        rows = {r["key"]: r for r in JsonView.as_json(shell_service.shell_entries())}
        assert rows[VSCODE_ID]["status"] == "enabled"
        assert rows[VSCODE_ID]["state"] == "unmanaged"
        shell_service.shell_set([VSCODE_ID], "disabled")
        rows = {r["key"]: r for r in JsonView.as_json(shell_service.shell_entries())}
        assert rows[VSCODE_ID]["state"] == "drifted"
        read_only = next(r for r in rows.values() if r["status"] == "read-only")
        assert read_only["state"] == "read-only"

    def test_disable_apply_and_reapply_after_app_update(
        self, shell_service: SettingsService, shell_ctx: Context
    ) -> None:
        """Doctor disables an entry and disables it again after an app re-adds it."""
        shell_service.shell_set(["shell.verb.hkcu.*", SEVEN_ZIP_ID], "disabled")
        report = shell_service.doctor(fix=True)
        assert report.count(Status.FIXED) == 2, report.to_dict()
        ref = RegistryRef(
            Hive.HKCU, "Software\\Classes\\*\\shell\\VSCode", "ProgrammaticAccessOnly"
        )
        shell_ctx.registry.delete(ref)  # an app update rewrites its verb
        check = shell_service.doctor(fix=False)
        assert check.count(Status.DRIFTED) == 1
        assert shell_service.doctor(fix=True).count(Status.FIXED) == 1
        undo = shell_service.undo()
        assert undo.count(Status.FIXED) == 1
        assert shell_ctx.registry.read(ref) is None

    def test_signatures_and_single_entry(self, shell_service: SettingsService) -> None:
        """Rows can carry signatures; one entry always does."""
        rows = JsonView.as_json(shell_service.shell_entries(signatures=True))
        seven = next(r for r in rows if r["key"] == SEVEN_ZIP_ID)
        assert seven["signature"]["status"] == "NotSigned"
        assert JsonView.as_json(shell_service.shell_entry(SEVEN_ZIP_ID))["signature"]

    def test_machine_scope_and_bad_value(self, shell_service: SettingsService) -> None:
        """Machine scope lands in the machine section; bad values raise."""
        shell_service.shell_set([VSCODE_ID], "disabled", machine=True)
        assert shell_service.view(VSCODE_ID).source == "machine TESTBOX"
        with pytest.raises(InvalidValueError):
            shell_service.shell_set([VSCODE_ID], "off")


class TestShellCli:
    """The shell command through the dispatcher."""

    def run(self, service: SettingsService, command: ShellCommand) -> tuple[int, str]:
        """Dispatch one command and return its code and output."""
        out = io.StringIO()
        renderer = Renderer(out, Palette(color=False, unicode=True))
        return CommandDispatcher(service, renderer).dispatch(command), out.getvalue()

    def test_list_groups_and_counts(self, shell_service: SettingsService) -> None:
        """Listing groups by kind and ends with counts."""
        code, text = self.run(
            shell_service, ShellCommand(ShellAction.LIST, kind="verb")
        )
        assert code == 0
        assert "VERB" in text
        assert "Open with Code" in text
        assert "read-only" in text.splitlines()[-1]

    def test_list_json_and_empty(self, shell_service: SettingsService) -> None:
        """JSON output matches the API; no match says so."""
        _, text = self.run(
            shell_service, ShellCommand(ShellAction.LIST, search="code", json=True)
        )
        assert [r["key"] for r in json.loads(text)] == [VSCODE_ID]
        _, text = self.run(shell_service, ShellCommand(ShellAction.LIST, search="zzz"))
        assert text.strip() == "No shell entries match."

    def test_show(self, shell_service: SettingsService) -> None:
        """Show lists location, server, app, and signature."""
        _, text = self.run(
            shell_service, ShellCommand(ShellAction.SHOW, (SEVEN_ZIP_ID,))
        )
        assert "7-zip.dll" in text
        assert "unsigned (NotSigned)" in text
        _, text = self.run(
            shell_service, ShellCommand(ShellAction.SHOW, (VSCODE_ID,), json=True)
        )
        assert json.loads(text)["key"] == VSCODE_ID

    def test_disable_apply_enable(self, shell_service: SettingsService) -> None:
        """Disable with --apply repairs at once; enable records the value."""
        code, text = self.run(
            shell_service,
            ShellCommand(ShellAction.DISABLE, (VSCODE_ID,), apply=True),
        )
        assert code == 0, text
        assert "fixed" in text
        assert "restart File Explorer" in text
        code, text = self.run(
            shell_service, ShellCommand(ShellAction.ENABLE, (VSCODE_ID,))
        )
        assert f'{VSCODE_ID} = "enabled"' in text

    def test_restart_explorer(self, shell_service: SettingsService) -> None:
        """The restart command reports what happened."""
        code, text = self.run(shell_service, ShellCommand(ShellAction.RESTART_EXPLORER))
        assert (code, text.strip()) == (0, "Done: restart File Explorer")


class TestRegistryEnumeration:
    """Subkey and value listing in the memory and sandbox registries."""

    def test_memory_enumeration_keeps_case(self) -> None:
        """Names keep the case they were written in; lookups ignore case."""
        registry = MemoryRegistry()
        registry.write(
            RegistryRef(Hive.HKCU, "A\\Bee\\Cee", "Name"), RegistryData(RegKind.SZ, "x")
        )
        registry.write(
            RegistryRef(Hive.HKCU, "A\\Bee", ""), RegistryData(RegKind.DWORD, 1)
        )
        assert registry.subkeys(Hive.HKCU, "a") == ["Bee"]
        assert registry.subkeys(Hive.HKCU, "A\\Bee") == ["Cee"]
        assert set(registry.values(Hive.HKCU, "a\\bee")) == {""}
        assert registry.subkeys(Hive.HKLM, "A") == []

    def test_parse_rejects_bad_addresses(self) -> None:
        """Addresses need a hive, a key, and a name."""
        with pytest.raises(ValueError, match="Not a registry value address"):
            MemoryRegistry.parse("HKCU")

    def test_memory_packages_hide_removed_package_commands(self) -> None:
        """Commands disappear with their package."""
        packages = ShellFixture.packages()
        assert len(packages.explorer_commands()) == 3
        packages.remove("AdobeAcrobat")
        assert packages.explorer_commands() == []
        assert isinstance(packages, MemoryPackages)
