"""Shell entries as settings, enabled or disabled through documented switches."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final, override

from stayset.backends.registry import Hive, RegistryData, RegistryRef, RegKind
from stayset.contract import Context, Setting
from stayset.exceptions import JournalError, UnsupportedError
from stayset.models import (
    Capability,
    Category,
    Mechanism,
    Observation,
    Restart,
    Risk,
    SettingInfo,
)
from stayset.shell.model import Clsid, ShellEntry, ShellKind
from stayset.values import ChoiceSpec, Scalar, ValueSpec

ENABLED: Final = "enabled"
DISABLED: Final = "disabled"
STATES: Final = (ENABLED, DISABLED)
BLOCKED_KEY: Final = (
    "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Shell Extensions\\Blocked"
)
VERB_SWITCH: Final = "ProgrammaticAccessOnly"
CLSID_PREFIX: Final = "shell.clsid."
VERB_PREFIX: Final = "shell.verb."


@dataclass(frozen=True, slots=True)
class ShellToggleSetting(Setting):
    """One entry, disabled by the presence of a single documented value.

    Attributes:
        meta: Descriptive metadata.
        ref: The value whose presence disables the entry.
        marker: What to write there when disabling.
    """

    meta: SettingInfo
    ref: RegistryRef
    marker: RegistryData

    @override
    @property
    def info(self) -> SettingInfo:
        """Descriptive metadata."""
        return self.meta

    @override
    @property
    def spec(self) -> ValueSpec:
        """``enabled`` or ``disabled``."""
        return ChoiceSpec(STATES)

    @override
    @property
    def target(self) -> str:
        """The switch this setting flips."""
        return str(self.ref)

    @override
    def registry_refs(self) -> tuple[RegistryRef, ...]:
        """The switch value."""
        return (self.ref,)

    @override
    def read(self, ctx: Context) -> Observation:
        """Disabled when the switch value exists."""
        data = ctx.registry.read(self.ref)
        if data is None:
            return Observation(ENABLED, present=False)
        return Observation(DISABLED, present=True, raw=data.value)

    @override
    def apply(self, ctx: Context, value: Scalar | None) -> None:
        """Write the switch to disable; remove it to enable."""
        if value == DISABLED:
            ctx.registry.write(self.ref, self.marker)
            return
        ctx.registry.delete(self.ref)

    @override
    def snapshot(self, ctx: Context) -> object:
        """The exact raw switch value, so undo is lossless."""
        data = ctx.registry.read(self.ref)
        return None if data is None else data.to_json()

    @override
    def restore(self, ctx: Context, snapshot: object) -> None:
        """Write back the captured switch value, or remove it."""
        if snapshot is None:
            ctx.registry.delete(self.ref)
            return
        try:
            ctx.registry.write(self.ref, RegistryData.from_json(snapshot))
        except (TypeError, ValueError) as err:
            raise JournalError(f"{self.id}: {err}") from err


@dataclass(frozen=True, slots=True)
class AbsentShellSetting(Setting):
    """A configured verb that is not registered on this machine.

    An absent entry cannot appear in a menu, so it counts as ``disabled``;
    asking for ``enabled`` fails until the owning app registers it again.
    """

    meta: SettingInfo

    @override
    @property
    def info(self) -> SettingInfo:
        """Descriptive metadata."""
        return self.meta

    @override
    @property
    def spec(self) -> ValueSpec:
        """``enabled`` or ``disabled``."""
        return ChoiceSpec(STATES)

    @override
    @property
    def target(self) -> str:
        """No registry location exists."""
        return "not registered on this machine"

    @override
    def read(self, ctx: Context) -> Observation:
        """Always disabled: nothing is registered."""
        return Observation(DISABLED, present=False)

    @override
    def apply(self, ctx: Context, value: Scalar | None) -> None:
        """Nothing to do for disabled; enabling needs the app.

        Raises:
            UnsupportedError: When asked to enable it.
        """
        if value == ENABLED:
            raise UnsupportedError(
                f"{self.id} is not registered here; reinstall its app to enable it"
            )

    @override
    def snapshot(self, ctx: Context) -> object:
        """Nothing to capture."""
        return None

    @override
    def restore(self, ctx: Context, snapshot: object) -> None:
        """Nothing to restore."""


class ShellSettingFactory:
    """Builds settings from inventory entries and from configured ids."""

    def from_entries(self, entries: Iterable[ShellEntry]) -> list[Setting]:
        """A setting per toggleable entry."""
        return [self.for_entry(entry) for entry in entries if entry.toggleable]

    def for_entry(self, entry: ShellEntry) -> Setting:
        """The setting that toggles one entry.

        Raises:
            ValueError: If the entry cannot be toggled.
        """
        if not entry.toggleable:
            raise ValueError(f"{entry.key} is read-only: {entry.toggle_reason}")
        if entry.kind is ShellKind.VERB:
            return self._verb(entry)
        if entry.clsid is None:
            raise ValueError(f"{entry.key} has no COM class to block")
        return self._blocked(entry.clsid, self._info(entry, Hive.HKLM))

    def for_id(self, setting_id: str, entries: Iterable[ShellEntry]) -> Setting | None:
        """A setting for a configured id, whether or not it is installed now."""
        if not setting_id.startswith(("shell.", CLSID_PREFIX)):
            return None
        for entry in entries:
            if entry.key == setting_id and entry.toggleable:
                return self.for_entry(entry)
        if setting_id.startswith(CLSID_PREFIX):
            clsid = Clsid.expand(setting_id.removeprefix(CLSID_PREFIX))
            if clsid is None:
                return None
            return self._blocked(clsid, self._placeholder(setting_id, clsid, Hive.HKLM))
        if setting_id.startswith(VERB_PREFIX):
            return AbsentShellSetting(self._placeholder(setting_id, "", None))
        return None

    # Builders

    def _verb(self, entry: ShellEntry) -> Setting:
        """A verb is hidden by ``ProgrammaticAccessOnly`` on its own key."""
        hive_name, _, key = entry.locations[0].partition("\\")
        hive = Hive(hive_name)
        return ShellToggleSetting(
            self._info(entry, hive),
            RegistryRef(hive, key, VERB_SWITCH),
            RegistryData(RegKind.SZ, ""),
        )

    @staticmethod
    def _blocked(clsid: str, info: SettingInfo) -> Setting:
        r"""A COM class is blocked by listing it under ``Shell Extensions\\Blocked``."""
        return ShellToggleSetting(
            info,
            RegistryRef(Hive.HKLM, BLOCKED_KEY, clsid),
            RegistryData(RegKind.SZ, f"{info.title} (blocked by Stayset)"),
        )

    @staticmethod
    def _info(entry: ShellEntry, hive: Hive) -> SettingInfo:
        """Metadata that says what the entry is, where it shows, and who owns it."""
        targets = ", ".join(entry.targets)
        menus = ", ".join(menu.value for menu in entry.menus)
        summary = f"{entry.kind.value.replace('-', ' ').capitalize()} for {targets}."
        if len(summary) > 90:  # noqa: PLR2004 - one-line summaries
            summary = f"{entry.kind.value.replace('-', ' ').capitalize()}."
        switch = (
            f"Hidden with {VERB_SWITCH} on its own key"
            if entry.kind is ShellKind.VERB
            else "Blocked by listing its class under Shell Extensions\\Blocked"
        )
        details = "; ".join(
            part
            for part in (
                f"Shows in: {menus}",
                f"Registered at: {'; '.join(entry.locations)}",
                f"Implemented by: {entry.server}" if entry.server else "",
                entry.note,
                switch,
            )
            if part
        )
        return SettingInfo(
            id=entry.key,
            title=entry.title or entry.name or entry.key,
            summary=summary,
            category=Category.SHELL,
            mechanism=Mechanism.SHELL,
            requires=frozenset({Capability.REGISTRY}),
            app=entry.app or None,
            requires_admin=hive.needs_admin,
            restart=Restart.EXPLORER,
            risk=Risk.MEDIUM if entry.system else Risk.LOW,
            details=details,
            tags=(entry.kind.value, entry.scope.value),
        )

    @staticmethod
    def _placeholder(setting_id: str, clsid: str, hive: Hive | None) -> SettingInfo:
        """Metadata for a configured entry that is not installed now."""
        return SettingInfo(
            id=setting_id,
            title=f"Shell extension {clsid}" if clsid else "Shell verb (not installed)",
            summary="A configured shell entry that is not registered on this machine.",
            category=Category.SHELL,
            mechanism=Mechanism.SHELL,
            requires=frozenset({Capability.REGISTRY}),
            requires_admin=hive is not None and hive.needs_admin,
            restart=Restart.EXPLORER,
            details=(
                "Stays disabled if its app registers it again: doctor repairs it."
                if clsid
                else "Counts as disabled while its app does not register it."
            ),
            tags=("shell",),
        )
