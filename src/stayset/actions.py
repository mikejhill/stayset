"""Runs the side effects settings declare (stop a process, restart a service)."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from typing import Final

from stayset.backends.packages import POWERSHELL
from stayset.contract import Context
from stayset.exceptions import AppError
from stayset.models import Action, ActionKind, ActionOutcome, ActionStatus, Capability

logger = logging.getLogger(__name__)

# taskkill exits with 128 when no process matches the image name.
TASKKILL_NOT_FOUND: Final = 128
# Windows usually restarts Explorer by itself; start it only if it did not.
RESTART_EXPLORER_SCRIPT: Final = (
    "Stop-Process -Name explorer -Force -ErrorAction SilentlyContinue; "
    "Start-Sleep -Milliseconds 1500; "
    "if (-not (Get-Process explorer -ErrorAction SilentlyContinue)) "
    "{ Start-Process explorer.exe }"
)
RESTART_EXPLORER: Final = Action(ActionKind.RESTART_EXPLORER, "explorer")


class ActionPlanner:
    """Collects the distinct actions a set of settings needs, in first-seen order."""

    @staticmethod
    def collect(groups: Iterable[Sequence[Action]]) -> tuple[Action, ...]:
        """Flatten and de-duplicate actions."""
        seen: dict[Action, None] = {}
        for actions in groups:
            for action in actions:
                seen.setdefault(action, None)
        return tuple(seen)


class ActionRunner:
    """Executes actions through the context's command runner.

    Actions run only where the context grants :attr:`Capability.SERVICES`, so
    the sandbox and tests never touch real processes or services.
    """

    def __init__(self, ctx: Context) -> None:
        self._ctx = ctx

    def preview(self, actions: Sequence[Action]) -> tuple[ActionOutcome, ...]:
        """Outcomes for a check run: every action is pending."""
        return tuple(
            ActionOutcome(action, ActionStatus.PENDING, "runs after repair")
            for action in actions
        )

    def run_all(self, actions: Sequence[Action]) -> tuple[ActionOutcome, ...]:
        """Run every action; one failure never stops the others."""
        return tuple(self.run(action) for action in actions)

    def run(self, action: Action) -> ActionOutcome:
        """Run one action and report what happened."""
        if Capability.SERVICES not in self._ctx.capabilities:
            return ActionOutcome(
                action,
                ActionStatus.SKIPPED,
                "not available with this backend; do it yourself",
            )
        if action.requires_admin and not self._ctx.environment.is_admin:
            return ActionOutcome(
                action,
                ActionStatus.SKIPPED,
                "needs administrator rights; do it yourself",
            )
        try:
            return self._execute(action)
        except AppError as err:
            return ActionOutcome(action, ActionStatus.FAILED, str(err))

    def _execute(self, action: Action) -> ActionOutcome:
        """Issue the command for one action."""
        if action.kind is ActionKind.STOP_PROCESS:
            image = f"{action.target}.exe"
            result = self._ctx.runner.run(["taskkill", "/IM", image, "/F"])
            if result.returncode == TASKKILL_NOT_FOUND:
                return ActionOutcome(action, ActionStatus.DONE, "was not running")
        elif action.kind is ActionKind.RESTART_EXPLORER:
            result = self._ctx.runner.run([*POWERSHELL, RESTART_EXPLORER_SCRIPT])
        else:
            script = f"Restart-Service -Name '{action.target}' -Force -ErrorAction Stop"
            result = self._ctx.runner.run([*POWERSHELL, script])
        if not result.ok:
            detail = (result.stderr or result.stdout).strip()
            return ActionOutcome(action, ActionStatus.FAILED, detail)
        logger.info("Action done: %s", action.describe())
        return ActionOutcome(action, ActionStatus.DONE)
