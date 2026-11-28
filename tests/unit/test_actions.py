"""Tests for declared side effects: models, planning, and execution."""

from __future__ import annotations

from dataclasses import replace

import pytest

from stayset.actions import ActionPlanner, ActionRunner
from stayset.backends.system import CommandResult
from stayset.contract import Context
from stayset.models import Action, ActionKind, ActionOutcome, ActionStatus, Capability
from support.fakes import FakeRunner

pytestmark = pytest.mark.unit

STOP = Action(ActionKind.STOP_PROCESS, "ClickToDo")
RESTART = Action(ActionKind.RESTART_SERVICE, "WSearch")


class TestAction:
    """Tests for the Action model."""

    @pytest.mark.parametrize("target", ["", "a b", "x';rm", "-flag", "a" * 65])
    def test_unsafe_target_is_rejected(self, target: str) -> None:
        """Targets must be plain names, so they cannot inject commands."""
        with pytest.raises(ValueError, match="not a plain name"):
            Action(ActionKind.STOP_PROCESS, target)

    def test_describe_and_admin(self) -> None:
        """Descriptions are imperative; only service restarts need admin."""
        assert STOP.describe() == "stop the ClickToDo process"
        assert RESTART.describe() == "restart the WSearch service"
        assert (STOP.requires_admin, RESTART.requires_admin) == (False, True)

    def test_outcome_to_dict_includes_action_fields(self) -> None:
        """Serialized outcomes carry kind, target, description, and status."""
        data = ActionOutcome(STOP, ActionStatus.DONE, "ok").to_dict()
        assert data == {
            "kind": "stop-process",
            "target": "ClickToDo",
            "description": "stop the ClickToDo process",
            "status": "done",
            "message": "ok",
        }


class TestActionPlanner:
    """Tests for ActionPlanner."""

    def test_collect_deduplicates_in_first_seen_order(self) -> None:
        """Two settings sharing an action run it once."""
        planned = ActionPlanner.collect([(RESTART,), (STOP, RESTART), ()])
        assert planned == (RESTART, STOP), f"got {planned}"


class TestActionRunner:
    """Tests for ActionRunner."""

    def test_preview_marks_every_action_pending(self, ctx: Context) -> None:
        """Check runs list actions without running them."""
        outcomes = ActionRunner(ctx).preview([STOP])
        assert [o.status for o in outcomes] == [ActionStatus.PENDING]

    def test_run_without_services_capability_is_skipped(
        self, ctx: Context, runner: FakeRunner
    ) -> None:
        """The sandbox never touches real processes or services."""
        bare = replace(ctx, capabilities=frozenset({Capability.REGISTRY}))
        outcome = ActionRunner(bare).run(STOP)
        assert outcome.status is ActionStatus.SKIPPED, f"got {outcome}"
        assert runner.calls == [], f"no commands expected, got {runner.calls}"

    def test_run_restart_without_admin_is_skipped(
        self, ctx: Context, runner: FakeRunner
    ) -> None:
        """A service restart needs elevation and says so."""
        standard = replace(ctx, environment=replace(ctx.environment, is_admin=False))
        outcome = ActionRunner(standard).run(RESTART)
        assert outcome.status is ActionStatus.SKIPPED
        assert "administrator" in outcome.message, outcome.message
        assert runner.restarted == []

    def test_run_stop_running_process(self, ctx: Context, runner: FakeRunner) -> None:
        """A running process is terminated by image name."""
        runner.processes.add("ClickToDo.exe")
        outcome = ActionRunner(ctx).run(STOP)
        assert outcome.status is ActionStatus.DONE, f"got {outcome}"
        assert runner.calls[-1] == ["taskkill", "/IM", "ClickToDo.exe", "/F"]

    def test_run_stop_absent_process_is_done(self, ctx: Context) -> None:
        """The taskkill 'not found' exit (128) counts as done: nothing to stop."""
        outcome = ActionRunner(ctx).run(STOP)
        assert (outcome.status, outcome.message) == (
            ActionStatus.DONE,
            "was not running",
        )

    def test_run_restart_service(self, ctx: Context, runner: FakeRunner) -> None:
        """Restart-Service is called with the service name."""
        outcome = ActionRunner(ctx).run(RESTART)
        assert outcome.status is ActionStatus.DONE
        assert runner.restarted == ["WSearch"], f"got {runner.restarted}"

    def test_run_failure_reports_command_error(
        self, ctx: Context, runner: FakeRunner
    ) -> None:
        """A failing command becomes a FAILED outcome with its stderr."""
        runner.fail_next = CommandResult(1, "", "Access is denied.")
        outcome = ActionRunner(ctx).run(RESTART)
        assert (outcome.status, outcome.message) == (
            ActionStatus.FAILED,
            "Access is denied.",
        )

    def test_run_all_continues_after_failure(
        self, ctx: Context, runner: FakeRunner
    ) -> None:
        """One failed action never stops the next one."""
        runner.fail_next = CommandResult(1, "", "nope")
        outcomes = ActionRunner(ctx).run_all([RESTART, STOP])
        assert [o.status for o in outcomes] == [ActionStatus.FAILED, ActionStatus.DONE]
