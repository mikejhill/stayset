"""Data models shared by the engine, CLI, and UI."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

from stayset.values import JsonObject, Scalar

SETTING_ID_PATTERN = re.compile(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)+")
ACTION_TARGET_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")


class Category(Enum):
    """Where a setting shows up in listings and the UI."""

    BROWSERS = "browsers"
    APPS = "apps"
    EXPLORER = "explorer"
    SHELL = "shell"
    APPEARANCE = "appearance"
    INPUT = "input"
    PRIVACY = "privacy"
    AI_FEATURES = "ai-features"
    SECURITY = "security"
    WINDOWS_UPDATE = "windows-update"
    SYSTEM = "system"
    DEVELOPER = "developer"
    CUSTOM = "custom"


class Mechanism(Enum):
    """How a setting reaches the system."""

    REGISTRY = "registry"
    POLICY = "policy"
    JSON_FILE = "json-file"
    COMMAND = "command"
    APPX = "appx"
    SHELL = "shell"


class Capability(Enum):
    """A system facility a setting needs in order to be read or applied."""

    REGISTRY = "registry"
    FILESYSTEM = "filesystem"
    GIT = "git"
    POWERCFG = "powercfg"
    SCHTASKS = "schtasks"
    APPX = "appx"
    SERVICES = "services"
    SHORTCUTS = "shortcuts"


class Restart(Enum):
    """What must restart before a change takes effect."""

    NONE = "none"
    APP = "app"
    EXPLORER = "explorer"
    SIGN_OUT = "sign-out"
    REBOOT = "reboot"


class Risk(Enum):
    """How much harm a careless change could do."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Status(Enum):
    """Outcome of examining one setting."""

    COMPLIANT = "compliant"
    DRIFTED = "drifted"
    FIXED = "fixed"
    FAILED = "failed"
    INVALID = "invalid"
    UNSUPPORTED = "unsupported"
    NEEDS_ADMIN = "needs-admin"
    UNKNOWN = "unknown"

    @property
    def is_problem(self) -> bool:
        """Whether this status leaves the machine out of line with the config."""
        return self not in {Status.COMPLIANT, Status.FIXED, Status.UNSUPPORTED}


class ActionKind(Enum):
    """A side effect a setting needs after it changes."""

    STOP_PROCESS = "stop-process"
    RESTART_SERVICE = "restart-service"
    RESTART_EXPLORER = "restart-explorer"


@dataclass(frozen=True, slots=True)
class Action:
    """A declared side effect, run once per doctor run after the repairs.

    Attributes:
        kind: What to do.
        target: A process image name without ``.exe``, or a service name.
    """

    kind: ActionKind
    target: str

    def __post_init__(self) -> None:
        """Reject targets that are not plain Windows names."""
        if ACTION_TARGET_PATTERN.fullmatch(self.target) is None:
            raise ValueError(f"Action target {self.target!r} is not a plain name")

    @property
    def requires_admin(self) -> bool:
        """Whether running the action needs administrator rights."""
        return self.kind is ActionKind.RESTART_SERVICE

    def describe(self) -> str:
        """A short imperative description."""
        if self.kind is ActionKind.STOP_PROCESS:
            return f"stop the {self.target} process"
        if self.kind is ActionKind.RESTART_EXPLORER:
            return "restart File Explorer"
        return f"restart the {self.target} service"

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            "kind": self.kind.value,
            "target": self.target,
            "description": self.describe(),
        }


class ActionStatus(Enum):
    """Outcome of one declared side effect."""

    PENDING = "pending"
    DONE = "done"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ActionOutcome:
    """What happened (or would happen) to one action in a run."""

    action: Action
    status: ActionStatus
    message: str = ""

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            **self.action.to_dict(),
            "status": self.status.value,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class SettingInfo:
    """Everything a person needs to know about a setting before changing it."""

    id: str
    title: str
    summary: str
    category: Category
    mechanism: Mechanism
    requires: frozenset[Capability] = frozenset()
    app: str | None = None
    requires_admin: bool = False
    restart: Restart = Restart.NONE
    risk: Risk = Risk.LOW
    recommended: Scalar | None = None
    details: str = ""
    tags: tuple[str, ...] = ()
    references: tuple[str, ...] = ()
    reversible: bool = True
    recovery: str = ""
    undocumented: bool = False
    actions: tuple[Action, ...] = ()

    def __post_init__(self) -> None:
        """Reject malformed ids, missing text, and unexplained irreversibility."""
        if SETTING_ID_PATTERN.fullmatch(self.id) is None:
            raise ValueError(
                f"Setting id {self.id!r} must look like 'area.name' "
                "(lowercase letters, digits, underscores, dot-separated)"
            )
        if not self.title.strip() or not self.summary.strip():
            raise ValueError(f"Setting {self.id!r} needs a title and a summary")
        if not self.reversible and (self.risk is not Risk.HIGH or not self.recovery):
            raise ValueError(
                f"Irreversible setting {self.id!r} needs risk HIGH and recovery text"
            )

    def matches(self, text: str) -> bool:
        """Case-insensitive search across id, title, summary, app, and tags."""
        needle = text.lower()
        haystack = " ".join(
            [self.id, self.title, self.summary, self.app or "", *self.tags]
        ).lower()
        return all(word in haystack for word in needle.split())

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            "id": self.id,
            "title": self.title,
            "summary": self.summary,
            "details": self.details,
            "category": self.category.value,
            "mechanism": self.mechanism.value,
            "app": self.app,
            "requires": sorted(cap.value for cap in self.requires),
            "requires_admin": self.requires_admin,
            "restart": self.restart.value,
            "risk": self.risk.value,
            "recommended": self.recommended,
            "tags": list(self.tags),
            "references": list(self.references),
            "reversible": self.reversible,
            "recovery": self.recovery,
            "undocumented": self.undocumented,
            "actions": [action.to_dict() for action in self.actions],
        }


@dataclass(frozen=True, slots=True)
class Observation:
    """What a setting currently looks like on the machine.

    Attributes:
        value: The effective value in user terms, or ``None`` when it is not
            configured or the stored raw value is not recognised.
        present: Whether the underlying store holds an explicit value.
        raw: The stored value as-is, for display.
    """

    value: Scalar | None
    present: bool
    raw: object = None

    @property
    def recognised(self) -> bool:
        """False when something is stored but it maps to no known value."""
        return not (self.present and self.value is None)

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            "value": self.value,
            "present": self.present,
            "raw": self.raw,
            "recognised": self.recognised,
        }


@dataclass(frozen=True, slots=True)
class Finding:
    """The doctor's verdict for one setting."""

    setting_id: str
    status: Status
    desired: Scalar | None = None
    observed: Observation | None = None
    message: str = ""
    restart: Restart = Restart.NONE

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            "id": self.setting_id,
            "status": self.status.value,
            "desired": self.desired,
            "observed": None if self.observed is None else self.observed.to_dict(),
            "message": self.message,
            "restart": self.restart.value,
        }


@dataclass(frozen=True, slots=True)
class DoctorReport:
    """Every finding from one doctor run."""

    run_id: str
    fix: bool
    findings: tuple[Finding, ...] = field(default_factory=tuple)
    duration_s: float = 0.0
    actions: tuple[ActionOutcome, ...] = field(default_factory=tuple)

    def count(self, status: Status) -> int:
        """Number of findings with ``status``."""
        return sum(1 for finding in self.findings if finding.status is status)

    @property
    def healthy(self) -> bool:
        """True when no finding is a problem and no action failed."""
        if any(o.status is ActionStatus.FAILED for o in self.actions):
            return False
        return not any(finding.status.is_problem for finding in self.findings)

    @property
    def restarts(self) -> list[Restart]:
        """Distinct restarts required by fixed settings, most disruptive first."""
        order = list(Restart)
        needed = {f.restart for f in self.findings if f.status is Status.FIXED}
        needed.discard(Restart.NONE)
        return sorted(needed, key=order.index, reverse=True)

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            "run_id": self.run_id,
            "fix": self.fix,
            "healthy": self.healthy,
            "duration_s": round(self.duration_s, 4),
            "counts": {status.value: self.count(status) for status in Status},
            "restarts": [restart.value for restart in self.restarts],
            "findings": [finding.to_dict() for finding in self.findings],
            "actions": [outcome.to_dict() for outcome in self.actions],
        }
