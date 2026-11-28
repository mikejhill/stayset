"""Tests for clean-up jobs: the path guard, planning, running, and restoring."""

from __future__ import annotations

import io
import json
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stayset.backends.filesystem import ChrootFileSystem, MemoryFileSystem
from stayset.backends.system import CommandResult, Environment
from stayset.cleanup.guard import PathGuard, Paths
from stayset.cleanup.jobs import FileJob, PlanContext, PlanOptions, ToolJob, ToolStep
from stayset.cleanup.model import (
    LARGE_PLAN_BYTES,
    Confirmation,
    ItemStatus,
    JobInfo,
    Plan,
    PlanItem,
    Removal,
)
from stayset.cleanup.runner import CleanupJournal, CleanupRunner, Clock, Quarantine
from stayset.cleanup.service import CleanupService, ConfirmationRequiredError, Consent
from stayset.commands import CommandDispatcher
from stayset.config import AppPaths
from stayset.contract import Context
from stayset.exceptions import ConfigurationError, JournalError
from stayset.invocation import CleanupAction, CleanupCommand
from stayset.models import Capability, Risk
from stayset.render import Palette, Renderer, Sizes
from stayset.service import SettingsService
from support.fakes import FakeRunner

pytestmark = pytest.mark.unit

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
OLD = (NOW - timedelta(days=30)).timestamp()
NEW = (NOW - timedelta(hours=1)).timestamp()
HOME = Path("C:/Users/me")
TEMP = HOME / "AppData/Local/Temp"
WINDOWS = Path("C:/Windows")
QUARANTINE = HOME / "Backups/stayset-quarantine"
VARIABLES = {
    "TEMP": str(TEMP),
    "LOCALAPPDATA": str(HOME / "AppData/Local"),
    "SystemRoot": str(WINDOWS),
    "ProgramFiles": "C:/Program Files",
    "ProgramData": "C:/ProgramData",
    "USERPROFILE": str(HOME),
    "OneDrive": str(HOME / "OneDrive"),
}
TEMP_JOB = FileJob(
    JobInfo("temp-user", "Temp", "Temp files."), ("{TEMP}",), min_age_days=7
)


class World:
    """A fake machine: files, environment, runner, and a clean-up service."""

    def __init__(self, ctx: Context, *, live: bool = True) -> None:
        self.files = MemoryFileSystem()
        caps = ctx.capabilities if live else frozenset({Capability.REGISTRY})
        env = Environment(
            "TESTBOX", is_windows=True, is_admin=True, home=HOME, variables=VARIABLES
        )
        self.ctx = replace(ctx, files=self.files, environment=env, capabilities=caps)
        runner = ctx.runner
        assert isinstance(runner, FakeRunner)
        self.runner = runner

    def env(self) -> PlanContext:
        """A planning context at NOW."""
        return PlanContext(self.ctx, self.files, NOW.timestamp(), (QUARANTINE,))

    def service(self, state: Path) -> CleanupService:
        """A clean-up service at NOW."""
        return CleanupService(self.ctx, state, lambda: QUARANTINE, Clock(NOW))


@pytest.fixture
def world(ctx: Context) -> World:
    """A fake machine with every capability."""
    return World(ctx)


class TestPaths:
    """Lexical path comparisons."""

    @pytest.mark.parametrize(
        ("child", "parent", "inside"),
        [
            ("C:/A/b", "C:/A", True),
            ("c:/a/B/c", "C:/A", True),
            ("C:/A", "C:/A", False),
            ("C:/AB", "C:/A", False),
            ("C:/A/../B", "C:/A", False),
        ],
    )
    def test_inside(self, child: str, parent: str, *, inside: bool) -> None:
        """Containment is case-insensitive, strict, and collapses ``..``."""
        assert Paths.inside(Path(child), Path(parent)) is inside


class TestPathGuard:
    """The guard every planned and executed path goes through."""

    def guard(self, *allowed: Path) -> PathGuard:
        """A guard for the given roots on the fake machine."""
        return PathGuard.for_environment(allowed, VARIABLES, HOME, (QUARANTINE,))

    def test_allows_files_in_temp_inside_the_profile(self) -> None:
        """A job root inside a protected root makes its contents allowed."""
        assert self.guard(TEMP).refusal(TEMP / "a.tmp") is None
        assert self.guard(WINDOWS / "Temp").refusal(WINDOWS / "Temp/x.log") is None

    @pytest.mark.parametrize(
        "path",
        [TEMP, HOME / "Documents/a.txt", WINDOWS / "System32/x.dll", Path("C:/x.txt")],
    )
    def test_refuses_roots_and_outside_paths(self, path: Path) -> None:
        """The root itself and anything outside it are refused."""
        assert self.guard(TEMP).refusal(path) is not None

    def test_refuses_protected_roots_nested_in_a_job_root(self) -> None:
        """A protected folder inside a job root stays protected."""
        nested = PathGuard((HOME,), (HOME / "Projects",))
        assert (
            nested.refusal(HOME / "Projects/repo/a.py") == "inside a protected folder"
        )

    @given(
        st.lists(
            st.text(alphabet="abcXYZ._-", min_size=1, max_size=6).filter(
                lambda s: s not in {".", ".."}
            ),
            min_size=1,
            max_size=6,
        ),
        st.sampled_from(
            ["C:/Users/me", "C:/Windows", "C:/Program Files", "D:/", "C:/"]
        ),
    )
    @settings(max_examples=300, deadline=None)
    def test_allowed_paths_never_escape_or_hit_protected(
        self, parts: list[str], base: str
    ) -> None:
        """For random paths: allowed implies inside the root and clear of others."""
        path = Path(base).joinpath(*parts)
        guard = self.guard(TEMP)
        if guard.refusal(path) is None:
            assert Paths.inside(path, TEMP), f"{path} escaped {TEMP}"
            for protected in (HOME / "Projects", HOME / "Documents", QUARANTINE):
                assert not Paths.inside(path, protected), f"{path} hit {protected}"

    @given(st.lists(st.sampled_from(["..", "a", "Temp", "x"]), min_size=1, max_size=8))
    @settings(max_examples=300, deadline=None)
    def test_dot_dot_never_escapes(self, parts: list[str]) -> None:
        """``..`` segments cannot lead an allowed path out of the root."""
        path = TEMP.joinpath(*parts)
        if self.guard(TEMP).refusal(path) is None:
            assert Paths.inside(path, TEMP)


class TestFileJob:
    """Planning file jobs."""

    def test_plans_old_files_and_explains_skips(self, world: World) -> None:
        """Old files are planned; new files, links, and repositories are not."""
        files = world.files
        files.add(TEMP / "old.tmp", 10, OLD)
        files.add(TEMP / "sub/old2.log", 20, OLD)
        files.add(TEMP / "new.tmp", 5, NEW)
        files.links.add(TEMP / "junction")
        files.add(TEMP / "repo/.git/HEAD", 1, OLD)
        files.add(TEMP / "repo/code.py", 1, OLD)
        plan = TEMP_JOB.plan(world.env(), PlanOptions())
        assert {i.key for i in plan.items} == {
            str(TEMP / "old.tmp"),
            str(TEMP / "sub/old2.log"),
        }
        assert plan.total == 30
        reasons = {s.reason for s in plan.skipped}
        assert "link or junction (not followed)" in reasons
        assert "source repository" in reasons
        assert "changed in the last 7 day(s)" in reasons

    def test_options_override_age_delete_and_caps(self, world: World) -> None:
        """Age, delete mode, and the item cap come from the options."""
        world.files.add(TEMP / "a", 1, NEW)
        world.files.add(TEMP / "b", 1, NEW)
        plan = TEMP_JOB.plan(
            world.env(), PlanOptions(min_age_days=0, delete=True, max_items=1)
        )
        assert len(plan.items) == 1
        assert plan.items[0].removal is Removal.DELETE
        assert len(plan.warnings) == 1
        assert "Stopped at 1" in plan.warnings[0]

    def test_patterns_and_missing_roots(self, world: World) -> None:
        """Only matching names are planned; missing roots are ignored."""
        job = FileJob(
            JobInfo("dumps", "D", "D."), ("{TEMP}", "{NOPE}\\x"), patterns=("*.dmp",)
        )
        world.files.add(TEMP / "a.dmp", 1, OLD)
        world.files.add(TEMP / "a.txt", 1, OLD)
        plan = job.plan(world.env(), PlanOptions())
        assert [i.path for i in plan.items] == [TEMP / "a.dmp"]
        assert any("NOPE" in s.reason or "NOPE" in s.description for s in plan.skipped)

    def test_running_browser_blocks_the_plan(self, world: World) -> None:
        """Caches of a running browser are not planned."""
        job = replace(TEMP_JOB, busy_processes=("msedge",))
        world.runner.processes.add("msedge.exe")
        world.files.add(TEMP / "cache", 1, OLD)
        plan = job.plan(world.env(), PlanOptions())
        assert plan.items == ()
        assert plan.warnings == ("Close msedge first: its files are in use",)


class TestToolJob:
    """Planning tool jobs."""

    JOB = ToolJob(
        JobInfo("bin", "Bin", "Empty.", risk=Risk.MEDIUM, irreversible=True),
        (
            ToolStep(
                "Empty", ("powershell.exe", "-Command", "Clear-RecycleBin"), "SIZE"
            ),
            ToolStep("npm", ("npm", "cache", "clean")),
        ),
    )

    def test_lists_available_tools_with_sizes(self, world: World) -> None:
        """Available tools are planned with their probed size."""
        world.runner.powershell_output = CommandResult(0, "2048\n")
        plan = self.JOB.plan(world.env(), PlanOptions())
        assert [i.description for i in plan.items] == ["Empty"]
        assert plan.items[0].size == 2048
        assert plan.skipped[0].reason == "npm is not installed"
        assert plan.confirmation is Confirmation.TYPED

    def test_sandbox_lists_without_running(self, ctx: Context) -> None:
        """Without the services capability, tools are listed and never probed."""
        world = World(ctx, live=False)
        plan = self.JOB.plan(world.env(), PlanOptions())
        assert len(plan.items) == 2
        assert world.runner.calls == []


class TestPlanModel:
    """Confirmation levels and fingerprints."""

    def plan(self, removal: Removal, size: int, risk: Risk = Risk.LOW) -> Plan:
        """A one-item plan."""
        info = JobInfo("j", "J", "J.", risk=risk)
        return Plan(info, (PlanItem("k", "d", removal, size),))

    @pytest.mark.parametrize(
        ("removal", "size", "risk", "expected"),
        [
            (Removal.QUARANTINE, 1, Risk.LOW, Confirmation.SIMPLE),
            (Removal.QUARANTINE, LARGE_PLAN_BYTES, Risk.LOW, Confirmation.TYPED),
            (Removal.DELETE, 1, Risk.LOW, Confirmation.SIMPLE),
            (Removal.DELETE, 1, Risk.MEDIUM, Confirmation.TYPED),
        ],
    )
    def test_confirmation(
        self, removal: Removal, size: int, risk: Risk, expected: Confirmation
    ) -> None:
        """Irreversible risky or large plans need typing; others a yes."""
        assert self.plan(removal, size, risk).confirmation is expected

    def test_plan_id_changes_with_items(self) -> None:
        """The fingerprint changes when the plan changes."""
        assert (
            self.plan(Removal.DELETE, 1).plan_id != self.plan(Removal.DELETE, 2).plan_id
        )
        empty = Plan(JobInfo("j", "J", "J."))
        assert empty.confirmation is Confirmation.NONE


class TestRunnerAndService:
    """Running, consent, quarantine, restore, and purge."""

    def test_quarantine_run_restore(self, world: World, tmp_path: Path) -> None:
        """Files move to quarantine, are journaled, and come back on restore."""
        world.files.add(TEMP / "a.tmp", 10, OLD)
        service = world.service(tmp_path)
        with pytest.raises(ConfirmationRequiredError, match="--yes"):
            service.run(["temp-user"], PlanOptions(), Consent())
        reports = service.run(["temp-user"], PlanOptions(), Consent(yes=True))
        assert reports[0].count(ItemStatus.DONE) == 1
        assert not world.files.exists(TEMP / "a.tmp")
        run = str(service.runs()[0]["run"])
        assert service.runs()[0]["quarantined"] == 1
        assert service.restore(run) == []
        assert world.files.exists(TEMP / "a.tmp")
        with pytest.raises(JournalError):
            service.restore("nope")

    def test_locked_files_are_skipped_and_delete_needs_typing(
        self, world: World, tmp_path: Path
    ) -> None:
        """In-use files are skipped; permanent deletion of a risky plan needs the id."""
        world.files.add(TEMP / "locked", 1, OLD)
        world.files.add(TEMP / "free", 1, OLD)
        world.files.locked.add(TEMP / "locked")
        service = world.service(tmp_path)
        risky = replace(TEMP_JOB, meta=replace(TEMP_JOB.meta, risk=Risk.MEDIUM))
        service._catalog = type(service._catalog)([risky])
        plan = service.plans(["temp-user"], PlanOptions(delete=True))[0]
        with pytest.raises(ConfirmationRequiredError, match=plan.plan_id):
            service.run(["temp-user"], PlanOptions(delete=True), Consent(yes=True))
        report = service.run(
            ["temp-user"],
            PlanOptions(delete=True),
            Consent(plan_ids=frozenset({plan.plan_id})),
        )[0]
        statuses = {r.item.key: r.status for r in report.results}
        assert statuses[str(TEMP / "locked")] is ItemStatus.SKIPPED
        assert statuses[str(TEMP / "free")] is ItemStatus.DONE

    def test_unattended_skips_typed_plans(self, world: World, tmp_path: Path) -> None:
        """Scheduled runs never run plans that need a person to type."""
        world.runner.powershell_output = CommandResult(0, "1\n")
        reports = world.service(tmp_path).run(
            ["recycle-bin"], PlanOptions(), Consent(unattended=True)
        )
        assert reports == []

    def test_runner_rechecks_the_guard_and_cancels(
        self, world: World, tmp_path: Path
    ) -> None:
        """A path that became unsafe is skipped; cancel stops between items."""
        items = (
            PlanItem("a", "a", Removal.DELETE, 1, HOME / "Documents/a"),
            PlanItem("b", "b", Removal.DELETE, 1, TEMP / "b"),
        )
        plan = Plan(TEMP_JOB.meta, items)
        world.files.add(HOME / "Documents/a", 1, OLD)
        guard = PathGuard.for_environment([TEMP], VARIABLES, HOME)
        runner = CleanupRunner(
            world.ctx,
            CleanupJournal(tmp_path / "j.jsonl"),
            Quarantine(QUARANTINE),
            lambda _p: guard,
        )
        results = runner.run([plan], "r1")[0].results
        assert results[0].status is ItemStatus.SKIPPED
        assert results[1].message == "already gone"
        cancel = threading.Event()
        cancel.set()
        stopped = CleanupRunner(
            world.ctx,
            CleanupJournal(tmp_path / "j2.jsonl"),
            Quarantine(QUARANTINE),
            lambda _p: guard,
            cancel=cancel,
        ).run([plan], "r2")
        assert stopped[0].cancelled

    def test_tools_run_with_a_long_timeout(self, world: World, tmp_path: Path) -> None:
        """Tool steps run through the runner and report failures."""
        world.runner.powershell_output = CommandResult(0, "5\n")
        plan = world.service(tmp_path).plans(["recycle-bin"], PlanOptions())[0]
        report = world.service(tmp_path).run(
            ["recycle-bin"], PlanOptions(), Consent(plan_ids=frozenset({plan.plan_id}))
        )[0]
        assert report.count(ItemStatus.DONE) == 1
        assert world.runner.timeouts[-1] == 1800.0

    def test_purge_old_quarantine(self, world: World, tmp_path: Path) -> None:
        """Quarantined runs older than the limit are deleted."""
        old_run = QUARANTINE / "20261101T000000.000000"
        world.files.add(old_run / "C/x", 1, OLD)
        world.files.add(QUARANTINE / "20261128T110000.000000/C/y", 1, NEW)
        purged = world.service(tmp_path).purge(7)
        assert purged == ["20261101T000000.000000"]
        assert not world.files.exists(old_run)

    def test_profiles(self, world: World, tmp_path: Path) -> None:
        """Profiles name jobs and options; unknown profiles explain."""
        service = world.service(tmp_path)
        jobs, options = service.profile(
            {"weekly": {"jobs": ["temp-user"], "min_age_days": 3, "delete": True}},
            "weekly",
        )
        assert (jobs, options.min_age_days, options.delete) == (["temp-user"], 3, True)
        with pytest.raises(ConfigurationError, match="No clean-up profile"):
            service.profile({}, "weekly")

    def test_journal_skips_corrupt_lines(self, tmp_path: Path) -> None:
        """A damaged journal line does not hide the rest."""
        path = tmp_path / "j.jsonl"
        path.write_text(
            'not json\n{"run": "r", "job": "j", "status": "done"}\n', "utf-8"
        )
        assert CleanupJournal(path).runs()[0]["done"] == 1


class TestChrootFileSystem:
    """The sandbox maps real paths into one folder."""

    def test_round_trip(self, tmp_path: Path) -> None:
        """Paths map in and out; operations stay inside the base."""
        files = ChrootFileSystem(tmp_path)
        real = (
            Path("C:/Users/me/Temp/a.tmp") if Path("C:/").drive else Path("/data/a.tmp")
        )
        inside = files.inside(real)
        inside.parent.mkdir(parents=True)
        inside.write_text("x", encoding="utf-8")
        assert files.exists(real)
        entries = list(files.walk(real.parent))
        assert [e.path.name for e in entries] == ["a.tmp"]
        files.move(real, real.with_name("b.tmp"))
        files.delete(real.with_name("b.tmp"))
        assert not files.exists(real.with_name("b.tmp"))
        assert str(PureWindowsPath(str(inside))).startswith(
            str(PureWindowsPath(str(tmp_path)))
        )


class TestCleanupCli:
    """The cleanup command through the dispatcher."""

    def dispatch(
        self,
        service: SettingsService,
        command: CleanupCommand,
        answers: list[str] | None = None,
    ) -> tuple[int, str]:
        """Run a command with scripted answers."""
        out = io.StringIO()
        renderer = Renderer(out, Palette(color=False, unicode=True))
        ask = None if answers is None else (lambda _prompt: answers.pop(0))
        code = CommandDispatcher(service, renderer, ask).dispatch(command)
        return code, out.getvalue()

    def service(self, world: World, paths: AppPaths) -> SettingsService:
        """A settings service over the fake machine."""
        return SettingsService(paths, paths.config, world.ctx)

    def test_jobs_preview_run(self, world: World, paths: AppPaths) -> None:
        """Jobs list; preview shows totals and the plan id; run needs consent."""
        service = self.service(world, paths)
        world.files.add(TEMP / "a.tmp", 2048, OLD)
        code, text = self.dispatch(service, CleanupCommand(CleanupAction.JOBS))
        assert "temp-user" in text
        assert "irreversible" in text
        code, text = self.dispatch(
            service, CleanupCommand(CleanupAction.PREVIEW, ("temp-user",))
        )
        assert "1 item(s), 2.0 KB, reversible (quarantine)" in text
        assert "Run needs --yes." in text
        with pytest.raises(ConfirmationRequiredError, match="--yes"):
            self.dispatch(service, CleanupCommand(CleanupAction.RUN, ("temp-user",)))
        code, text = self.dispatch(
            service, CleanupCommand(CleanupAction.RUN, ("temp-user",)), answers=["y"]
        )
        assert code == 0, text
        assert "1 done" in text
        code, text = self.dispatch(service, CleanupCommand(CleanupAction.RUNS))
        assert "1 in quarantine" in text

    def test_json_and_missing_jobs(self, world: World, paths: AppPaths) -> None:
        """Preview JSON lists every item; no jobs is an error."""
        service = self.service(world, paths)
        world.files.add(TEMP / "a.tmp", 1, OLD)
        _, text = self.dispatch(
            service, CleanupCommand(CleanupAction.PREVIEW, ("temp-user",), json=True)
        )
        assert json.loads(text)[0]["count"] == 1
        with pytest.raises(Exception, match="Name jobs"):
            self.dispatch(service, CleanupCommand(CleanupAction.PREVIEW))


class TestSizes:
    """Human-readable sizes."""

    @pytest.mark.parametrize(
        ("size", "text"),
        [(0, "0 B"), (1023, "1023 B"), (2048, "2.0 KB"), (5 * 1024**3, "5.0 GB")],
    )
    def test_human(self, size: int, text: str) -> None:
        """Bytes render with one unit."""
        assert Sizes.human(size) == text
