"""Shell-extension use cases: browse, filter, toggle, and restart Explorer."""

from __future__ import annotations

import fnmatch
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from stayset.actions import RESTART_EXPLORER, ActionRunner
from stayset.contract import Context, Setting
from stayset.exceptions import AppError, InvalidValueError, UnknownSettingError
from stayset.models import ActionOutcome, Observation
from stayset.shell.inventory import ShellInventory
from stayset.shell.model import ShellEntry
from stayset.shell.settings import STATES, ShellSettingFactory
from stayset.values import JsonObject

logger = logging.getLogger(__name__)

CACHE_SECONDS: Final = 30.0
READ_ONLY: Final = "read-only"


@dataclass(frozen=True, slots=True)
class ShellFilter:
    """Facets shared by the CLI and the app (philosophy rule 8)."""

    text: str = ""
    kind: str = ""
    scope: str = ""
    status: str = ""
    app: str = ""

    def keeps(self, entry: ShellEntry, status: str) -> bool:
        """Whether an entry with this status passes every facet."""
        return (
            (not self.text or entry.matches(self.text))
            and (not self.kind or entry.kind.value == self.kind)
            and (not self.scope or entry.scope.value == self.scope)
            and (not self.status or status == self.status)
            and (not self.app or self.app.lower() in entry.app.lower())
        )


class ShellManager:
    """Inventory with a short cache, plus the settings that toggle entries.

    Args:
        ctx: System access.
        observe: Reads a setting for display (the doctor's ``observe``).
        clock: Monotonic seconds, injectable for tests.
    """

    def __init__(
        self,
        ctx: Context,
        observe: Callable[[Setting], tuple[Observation | None, str]],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ctx = ctx
        self._observe = observe
        self._clock = clock
        self._factory = ShellSettingFactory()
        self._cache: dict[tuple[bool, bool], tuple[float, list[ShellEntry]]] = {}

    def entries(
        self, *, deep: bool = False, packages: bool = True, refresh: bool = False
    ) -> list[ShellEntry]:
        """The inventory, re-read at most every 30 seconds unless ``refresh``."""
        key = (deep, packages)
        cached = self._cache.get(key)
        now = self._clock()
        if cached is not None and not refresh and now - cached[0] < CACHE_SECONDS:
            return cached[1]
        entries = ShellInventory(self._ctx).scan(deep=deep, packages=packages)
        self._cache[key] = (now, entries)
        return entries

    def settings_for(self, setting_ids: Sequence[str]) -> list[Setting]:
        """Settings for configured ``shell.*`` ids, installed or not."""
        wanted = [i for i in setting_ids if i.startswith("shell.")]
        if not wanted:
            return []
        needs_inventory = any(i.startswith("shell.verb.") for i in wanted)
        entries = self.entries(packages=False) if needs_inventory else []
        settings = [self._factory.for_id(i, entries) for i in wanted]
        return [s for s in settings if s is not None]

    def setting(self, entry: ShellEntry) -> Setting:
        """The setting that toggles a toggleable entry."""
        return self._factory.for_entry(entry)

    def status(self, entry: ShellEntry) -> tuple[str, Observation | None, str]:
        """``enabled``, ``disabled``, ``read-only``, or ``unavailable``."""
        if not entry.toggleable:
            return READ_ONLY, None, entry.toggle_reason
        observation, problem = self._observe(self.setting(entry))
        if observation is None or not isinstance(observation.value, str):
            return "unavailable", observation, problem
        return observation.value, observation, problem

    def find(self, key: str, *, deep: bool = False) -> ShellEntry:
        """One entry by key.

        Raises:
            UnknownSettingError: If no entry has that key.
        """
        entries = self.entries(deep=deep)
        for entry in entries:
            if entry.key == key:
                return entry
        if not deep and key.startswith("shell.verb."):
            return self.find(key, deep=True)
        raise UnknownSettingError(key, [])

    def match(self, patterns: Sequence[str], *, deep: bool = False) -> list[str]:
        """Toggleable keys matching ids or globs; configured-only ids pass through.

        Raises:
            InvalidValueError: If a pattern matches nothing.
        """
        toggleable = [e.key for e in self.entries(deep=deep) if e.toggleable]
        chosen: dict[str, None] = {}
        for pattern in patterns:
            hits = [k for k in toggleable if fnmatch.fnmatchcase(k, pattern)]
            is_glob = any(char in pattern for char in "*?[")
            if not hits and not is_glob and self._factory.for_id(pattern, []):
                hits = [pattern]
            if not hits:
                raise InvalidValueError(
                    f"No toggleable shell entry matches {pattern!r}"
                )
            chosen.update(dict.fromkeys(hits))
        return list(chosen)

    @staticmethod
    def check_state(value: str) -> str:
        """Return ``value`` when it is ``enabled`` or ``disabled``.

        Raises:
            InvalidValueError: Otherwise.
        """
        if value not in STATES:
            raise InvalidValueError(
                f"Shell entries are 'enabled' or 'disabled', not {value!r}"
            )
        return value

    def signatures(self, entries: Sequence[ShellEntry]) -> dict[str, JsonObject]:
        """Signature facts per entry key; empty where they cannot be checked."""
        servers = [e.server for e in entries if e.server]
        try:
            found = self._ctx.signatures.signatures(servers)
        except AppError as err:
            logger.info("Signatures unavailable: %s", err)
            return {}
        return {e.key: found[e.server].to_dict() for e in entries if e.server in found}

    def restart_explorer(self) -> ActionOutcome:
        """Restart File Explorer now (closes Explorer windows)."""
        return ActionRunner(self._ctx).run(RESTART_EXPLORER)
