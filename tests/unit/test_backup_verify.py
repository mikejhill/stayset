"""Tests for backups before a run and verification after it."""

from __future__ import annotations

import io
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from stayset.backends.packages import UnavailablePackages
from stayset.backends.registry import Hive, RegistryData, RegistryRef, RegKind
from stayset.backends.system import CommandResult
from stayset.backup import BackupLocations, BackupWriter, RegFile
from stayset.commands import CommandDispatcher
from stayset.contract import Context
from stayset.exceptions import ConfigurationError
from stayset.invocation import BackupCommand, VerifyCommand
from stayset.models import Action, ActionKind, Capability
from stayset.render import Palette, Renderer
from stayset.service import SettingsService
from stayset.verify import Probe, ProbeKind, Prober
from support.fakes import FakeRunner

pytestmark = pytest.mark.unit

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
AI_OFF = "copilot-plus-ai-off"


class Surface:
    """Runs CLI commands against a service."""

    @staticmethod
    def cli(
        service: SettingsService, command: BackupCommand | VerifyCommand
    ) -> tuple[int, str]:
        """Dispatch a command; return its exit code and output."""
        out = io.StringIO()
        renderer = Renderer(out, Palette(color=False, unicode=False))
        return CommandDispatcher(service, renderer).dispatch(command), out.getvalue()


class TestRegFile:
    """Tests for the .reg renderer."""

    def test_every_kind_renders_like_regedit(self) -> None:
        """Strings, numbers, expandable, and multi strings use regedit syntax."""
        text = RegFile.render(
            {
                (Hive.HKCU, "Software\\T"): {
                    "": RegistryData(RegKind.SZ, 'a "b" \\c'),
                    "D": RegistryData(RegKind.DWORD, 255),
                    "N": RegistryData(RegKind.DWORD, -1),
                    "Q": RegistryData(RegKind.QWORD, 1),
                    "E": RegistryData(RegKind.EXPAND_SZ, "%x%"),
                    "M": RegistryData(RegKind.MULTI_SZ, ("a", "b")),
                }
            }
        )
        lines = text.split("\r\n")
        assert lines[0] == "Windows Registry Editor Version 5.00"
        assert "[HKEY_CURRENT_USER\\Software\\T]" in lines
        assert '@="a \\"b\\" \\\\c"' in lines
        assert '"D"=dword:000000ff' in lines
        assert '"N"=dword:ffffffff' in lines
        assert '"Q"=hex(b):01,00,00,00,00,00,00,00' in lines
        assert '"E"=hex(2):25,00,78,00,25,00,00,00' in lines
        assert '"M"=hex(7):61,00,00,00,62,00,00,00,00,00' in lines


class TestBackupLocations:
    """Tests for choosing backup folders."""

    def test_environment_wins_over_config(self, tmp_path: Path) -> None:
        """STAYSET_BACKUP_DIR, then the config's backup_dir, then the default."""
        env = {"STAYSET_BACKUP_DIR": str(tmp_path / "env")}
        fallback = tmp_path / "app" / "backups"
        assert BackupLocations(env, "C:/cfg", fallback).root() == tmp_path / "env"
        assert BackupLocations({}, str(tmp_path / "c"), fallback).root() == (
            tmp_path / "c"
        )
        assert BackupLocations({}, None, fallback).root() == fallback

    def test_expands_variables_and_home(self, tmp_path: Path) -> None:
        """%VARIABLES% and a leading ~ come from the environment."""
        env = {"USERPROFILE": str(tmp_path), "Data": str(tmp_path / "d")}
        fallback = tmp_path / "f"
        assert BackupLocations(env, "~/b", fallback).root() == tmp_path / "b"
        assert BackupLocations(env, "%DATA%/b", fallback).root() == (
            tmp_path / "d" / "b"
        )
        assert BackupLocations({}, "~/b", fallback).root() == Path("~/b")

    def test_falls_back_and_never_reuses(self, tmp_path: Path) -> None:
        """Without a setting, the app folder is used; names never repeat."""
        fallback = tmp_path / "app" / "backups"
        locations = BackupLocations({}, None, fallback)
        first = locations.folder("AI Features", "2026-11-28")
        assert first == fallback / "2026-11-28-ai-features-backup"
        first.mkdir(parents=True)
        assert locations.folder("AI Features", "2026-11-28").name == (
            "2026-11-28-ai-features-backup-2"
        )
        assert locations.folder("!!!", "d").name == "d-stayset-backup"

    def test_config_backup_dir_is_used_and_validated(
        self, service: SettingsService, tmp_path: Path
    ) -> None:
        """backup_dir in the config moves backups and the quarantine."""
        service.store.path.parent.mkdir(parents=True, exist_ok=True)
        target = tmp_path / "elsewhere"
        service.store.path.write_text(
            json.dumps({"backup_dir": str(target)}), encoding="utf-8"
        )
        assert service.backup_root() == str(target)
        service.store.path.write_text('{"backup_dir": 3}', encoding="utf-8")
        with pytest.raises(ConfigurationError, match="backup_dir"):
            service.resolve()
        assert service.backup_root().endswith("backups")


class TestBackupWriter:
    """Tests for the files a backup writes."""

    def test_writes_keys_packages_files_and_snapshots(
        self, service: SettingsService, ctx: Context, tmp_path: Path
    ) -> None:
        """A backup holds every value of each key, package facts, and file copies."""
        ref = RegistryRef(
            Hive.HKLM, "SOFTWARE\\Policies\\Microsoft\\Windows\\WindowsAI", "Other"
        )
        ctx.registry.write(ref, RegistryData(RegKind.DWORD, 7))
        settings = [
            service.catalog().get("ai.click_to_do_disabled"),
            service.catalog().get("ai.bing_search_app"),
            service.catalog().get("terminal.theme"),
        ]
        target = settings[2].files(ctx)[0]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("{}", encoding="utf-8")
        result = BackupWriter(ctx, NOW).write(settings, tmp_path / "bk")
        reg = (tmp_path / "bk" / "registry.reg").read_text(encoding="utf-16")
        assert '"Other"=dword:00000007' in reg, "every value of the key is kept"
        manifest = json.loads((tmp_path / "bk" / "manifest.json").read_text("utf-8"))
        assert manifest["packages"][0]["installed"] is True
        assert manifest["settings"][1]["snapshot"] == {"installed": True}
        assert (result.keys, result.packages) == (1, ("Microsoft.BingSearch",))
        assert result.files == (str(target),)

    def test_refuses_an_existing_folder(
        self, service: SettingsService, ctx: Context, tmp_path: Path
    ) -> None:
        """A backup never overwrites another one."""
        (tmp_path / "bk").mkdir()
        setting = service.catalog().get("ai.click_to_do_disabled")
        with pytest.raises(ConfigurationError, match="already exists"):
            BackupWriter(ctx, NOW).write([setting], tmp_path / "bk")

    def test_package_errors_are_recorded(
        self, service: SettingsService, ctx: Context, tmp_path: Path
    ) -> None:
        """An unavailable package backend is noted, not fatal."""
        broken = replace(ctx, packages=UnavailablePackages())
        setting = service.catalog().get("ai.bing_search_app")
        BackupWriter(broken, NOW).write([setting], tmp_path / "bk")
        manifest = json.loads((tmp_path / "bk" / "manifest.json").read_text("utf-8"))
        assert "not available" in manifest["packages"][0]["error"], manifest


class TestServiceBackup:
    """Choosing what to back up."""

    def test_backs_up_only_drift_by_default(
        self, service: SettingsService, tmp_path: Path
    ) -> None:
        """Only settings the next run would change are saved."""
        service.add_preset(AI_OFF)
        result = service.backup(to=str(tmp_path / "bk"))
        assert len(result.settings) == 13
        service.doctor(fix=True)
        with pytest.raises(ConfigurationError, match="Nothing would change"):
            service.backup(to=str(tmp_path / "bk2"))
        everything = service.backup(
            ["ai.*"], to=str(tmp_path / "bk3"), include_all=True
        )
        assert all(i.startswith("ai.") for i in everything.settings)

    def test_default_folder_uses_the_name(self, service: SettingsService) -> None:
        """Without --to the dated folder carries the name."""
        service.add_preset(AI_OFF)
        result = service.backup(name="ai-features")
        assert result.folder.name.endswith("-ai-features-backup")
        assert service.backup_root() == str(result.folder.parent)


class TestProber:
    """Tests for verification probes."""

    def test_probes_report_state(self, ctx: Context, runner: FakeRunner) -> None:
        """Processes, services, and memory are read and judged."""
        runner.processes.add("ClickToDo.exe")
        runner.memory["WorkloadsSessionHost"] = 3 * 1024 * 1024
        prober = Prober(ctx)
        absent = prober.run(Probe(ProbeKind.PROCESS_ABSENT, "ClickToDo"))
        service = prober.run(Probe(ProbeKind.SERVICE_RUNNING, "WSearch"))
        memory = prober.run(Probe(ProbeKind.PROCESS_MEMORY, "WorkloadsSessionHost"))
        assert (absent.ok, absent.detail) == (False, "1 running")
        assert (service.ok, service.detail) == (True, "Running")
        assert (memory.ok, memory.detail) == (None, "3 MB")

    def test_unavailable_and_failing_probes(
        self, ctx: Context, runner: FakeRunner
    ) -> None:
        """Without services, probes are skipped; a failing query is not a verdict."""
        probe = Probe(ProbeKind.SERVICE_RUNNING, "WSearch")
        bare = replace(ctx, capabilities=frozenset({Capability.REGISTRY}))
        assert Prober(bare).run(probe).ok is None
        runner.fail_next = CommandResult(1, "", "boom")
        assert Prober(ctx).run(probe).detail == "check failed: boom"

    def test_probe_mapping_and_validation(self) -> None:
        """Actions map to probes; unsafe targets are refused."""
        stop = Probe.for_action(Action(ActionKind.STOP_PROCESS, "ClickToDo"))
        assert stop == Probe(ProbeKind.PROCESS_ABSENT, "ClickToDo")
        assert Probe.for_action(Action(ActionKind.RESTART_EXPLORER, "explorer")) is None
        with pytest.raises(ValueError, match="plain name"):
            Probe(ProbeKind.PROCESS_ABSENT, "a b")
        plan = Prober.plan([[stop], [stop, Probe(ProbeKind.PROCESS_MEMORY, "X")]])
        assert len(plan) == 2


class TestServiceVerify:
    """Verification through the service, CLI, and API."""

    def test_verify_after_preset(
        self, service: SettingsService, runner: FakeRunner
    ) -> None:
        """After applying the preset, verify is healthy until a probe fails."""
        service.add_preset(AI_OFF)
        service.doctor(fix=True)
        report = service.verify(preset=AI_OFF)
        assert report.healthy, report.to_dict()
        assert {r.probe.target for r in report.probes} == {
            "ClickToDo",
            "WSearch",
            "WorkloadsSessionHost",
        }
        runner.processes.add("ClickToDo.exe")
        assert not service.verify(preset=AI_OFF).healthy

    def test_cli_text_and_json(self, service: SettingsService, tmp_path: Path) -> None:
        """Backup and verify report through the CLI as text and JSON."""
        service.add_preset(AI_OFF)
        code, text = Surface.cli(
            service, BackupCommand(to=str(tmp_path / "a"), name="x")
        )
        assert code == 0
        assert "Backed up 13 setting(s)" in text
        code, text = Surface.cli(
            service, BackupCommand(to=str(tmp_path / "b"), json=True)
        )
        assert json.loads(text)["keys"] >= 0
        code, text = Surface.cli(service, VerifyCommand(preset=AI_OFF))
        assert code == 3, "drift remains before doctor"
        assert "Problems remain." in text
        code, text = Surface.cli(service, VerifyCommand(json=True))
        assert json.loads(text)["healthy"] is False
