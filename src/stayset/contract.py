"""The single contract every setting implements.

A setting is anything that can answer five questions:

* ``info``      - what is it, why would I change it, what does it touch?
* ``read``      - what is it set to right now?
* ``validate``  - is this desired value acceptable?
* ``apply``     - make it so.
* ``verify``    - did it stick?

``snapshot``/``restore`` (for undo) and ``unsupported_reason`` have sensible
defaults, so a new setting only has to implement ``info``, ``spec``, ``read``
and ``apply``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from stayset.backends.desktop import DesktopBackend, PlainDesktop
from stayset.backends.filesystem import FileSystem, UnavailableFileSystem
from stayset.backends.packages import PackageBackend, UnavailablePackages
from stayset.backends.registry import RegistryBackend, RegistryRef
from stayset.backends.signatures import SignatureBackend, UnavailableSignatures
from stayset.backends.system import CommandRunner, Environment
from stayset.exceptions import JournalError
from stayset.models import Capability, Observation, SettingInfo
from stayset.values import Scalar, ValueSpec


@dataclass(frozen=True, slots=True)
class Context:
    """The system access a setting is allowed to use.

    Settings never import ``winreg`` or call ``subprocess`` themselves; they go
    through these backends so tests and the sandbox can substitute fakes.
    """

    registry: RegistryBackend
    runner: CommandRunner
    environment: Environment
    capabilities: frozenset[Capability]
    backend_name: str = "native"
    packages: PackageBackend = field(default_factory=UnavailablePackages)
    signatures: SignatureBackend = field(default_factory=UnavailableSignatures)
    desktop: DesktopBackend = field(default_factory=PlainDesktop)
    files: FileSystem = field(default_factory=UnavailableFileSystem)


@dataclass(frozen=True, slots=True)
class Verification:
    """Result of comparing the machine with a desired value."""

    ok: bool
    observation: Observation


class Setting(ABC):
    """Base class for every setting. See the module docstring for the contract."""

    @property
    @abstractmethod
    def info(self) -> SettingInfo:
        """Descriptive metadata."""

    @property
    @abstractmethod
    def spec(self) -> ValueSpec:
        """The shape of acceptable desired values."""

    @property
    def target(self) -> str:
        """Human-readable location this setting reads and writes."""
        return ""

    @property
    def id(self) -> str:
        """Shortcut for ``info.id``."""
        return self.info.id

    @abstractmethod
    def read(self, ctx: Context) -> Observation:
        """Return the current state of the setting on this machine."""

    @abstractmethod
    def apply(self, ctx: Context, value: Scalar | None) -> None:
        """Make the machine match ``value``; ``None`` removes any explicit value."""

    def validate(self, value: object) -> list[str]:
        """Return problems with a desired value. ``None`` (remove) is always valid."""
        if value is None:
            return []
        return self.spec.validate(value)

    def verify(self, ctx: Context, desired: Scalar | None) -> Verification:
        """Read the setting and compare with ``desired``."""
        observation = self.read(ctx)
        return Verification(self.satisfies(observation, desired), observation)

    @staticmethod
    def satisfies(observation: Observation, desired: Scalar | None) -> bool:
        """Whether an observation meets a desired value.

        ``None`` means "no explicit value"; anything else must match the
        effective value (an implicit Windows default counts).
        """
        if desired is None:
            return not observation.present
        if not observation.recognised:
            return False
        return type(observation.value) is type(desired) and observation.value == desired

    def registry_refs(self) -> tuple[RegistryRef, ...]:
        """Registry values this setting writes, for backups."""
        return ()

    def package_names(self) -> tuple[str, ...]:
        """AppX packages this setting can remove, for backups."""
        return ()

    def files(self, ctx: Context) -> tuple[Path, ...]:
        """Files this setting edits, for backups."""
        del ctx
        return ()

    def unsupported_reason(self, ctx: Context) -> str | None:
        """Explain why this setting cannot run here, or ``None`` if it can."""
        missing = self.info.requires - ctx.capabilities
        if not missing:
            return None
        names = ", ".join(sorted(cap.value for cap in missing))
        return f"needs {names}, which is not available here"

    def snapshot(self, ctx: Context) -> object:
        """Capture enough state to undo a change. Must be JSON-serializable."""
        observation = self.read(ctx)
        return {"present": observation.present, "value": observation.value}

    def restore(self, ctx: Context, snapshot: object) -> None:
        """Return to a state captured by :meth:`snapshot`.

        Raises:
            JournalError: If the snapshot cannot be restored.
        """
        if not isinstance(snapshot, dict):
            raise JournalError(f"{self.id}: unexpected snapshot {snapshot!r}")
        if not snapshot.get("present"):
            self.apply(ctx, None)
            return
        value = snapshot.get("value")
        if not isinstance(value, bool | int | str) or self.spec.validate(value):
            raise JournalError(
                f"{self.id}: snapshot value {value!r} cannot be restored"
            )
        self.apply(ctx, value)
