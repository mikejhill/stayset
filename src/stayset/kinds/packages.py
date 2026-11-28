"""Settings backed by a per-user AppX (Microsoft Store) package."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, override

from stayset.contract import Context, Setting
from stayset.exceptions import JournalError, UnsupportedError
from stayset.models import Observation, SettingInfo
from stayset.values import ChoiceSpec, Scalar, ValueSpec

INSTALLED: Final = "installed"
REMOVED: Final = "removed"


@dataclass(frozen=True, slots=True)
class AppxPackageSetting(Setting):
    """Whether an AppX package is installed for the signed-in user.

    ``"removed"`` (or ``null``) removes the package. Stayset cannot install
    packages, so ``"installed"`` only verifies, and undo of a removal fails
    with the recovery text from :attr:`SettingInfo.recovery`.

    Attributes:
        meta: Descriptive metadata; must declare ``reversible=False``.
        package: The package name, as ``Get-AppxPackage -Name`` takes it.
    """

    meta: SettingInfo
    package: str

    def __post_init__(self) -> None:
        """Package removal is never reversible by the tool; say so."""
        if self.meta.reversible:
            raise ValueError(f"{self.meta.id}: AppX removal must be reversible=False")

    @override
    @property
    def info(self) -> SettingInfo:
        """Descriptive metadata."""
        return self.meta

    @override
    @property
    def spec(self) -> ValueSpec:
        """``"installed"`` or ``"removed"``."""
        return ChoiceSpec((INSTALLED, REMOVED))

    @override
    @property
    def target(self) -> str:
        """The package, as a person would look it up."""
        return f"AppX package {self.package} (current user)"

    @override
    def package_names(self) -> tuple[str, ...]:
        """The package this setting can remove."""
        return (self.package,)

    @override
    def read(self, ctx: Context) -> Observation:
        """Query the package; absent means removed."""
        found = ctx.packages.installed(self.package)
        if found is None:
            return Observation(REMOVED, present=False)
        return Observation(INSTALLED, present=True, raw=found.full_name or found.name)

    @override
    def apply(self, ctx: Context, value: Scalar | None) -> None:
        """Remove the package, or confirm it is still installed.

        Raises:
            UnsupportedError: When asked to install a package that is absent.
        """
        installed = ctx.packages.installed(self.package) is not None
        if value == INSTALLED:
            if not installed:
                raise UnsupportedError(
                    f"Stayset cannot install {self.package}. {self.info.recovery}"
                )
            return
        if installed:
            ctx.packages.remove(self.package)

    @override
    def snapshot(self, ctx: Context) -> object:
        """Record whether the package was installed."""
        return {"installed": ctx.packages.installed(self.package) is not None}

    @override
    def restore(self, ctx: Context, snapshot: object) -> None:
        """Undo is only possible when nothing was removed.

        Raises:
            JournalError: If the package was removed and must be reinstalled.
        """
        if not isinstance(snapshot, dict):
            raise JournalError(f"{self.id}: unexpected snapshot {snapshot!r}")
        if not snapshot.get("installed"):
            return
        if ctx.packages.installed(self.package) is None:
            raise JournalError(
                f"{self.id}: cannot be undone by Stayset. {self.info.recovery}"
            )
