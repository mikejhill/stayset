"""Clean-up jobs: what they are, what they plan, and what happened."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Final

from stayset.models import Risk
from stayset.values import JsonObject

# Above this total, even reversible plans need the typed confirmation.
LARGE_PLAN_BYTES: Final = 1024**3


class Removal(Enum):
    """How a plan item is removed."""

    QUARANTINE = "quarantine"
    DELETE = "delete"
    TOOL = "tool"
    UNINSTALL = "uninstall"

    @property
    def reversible(self) -> bool:
        """Whether Stayset can put it back."""
        return self is Removal.QUARANTINE


class Confirmation(Enum):
    """What a person must do before a plan runs."""

    NONE = "none"
    SIMPLE = "simple"
    TYPED = "typed"


@dataclass(frozen=True, slots=True)
class JobInfo:
    """What a job is for and how careful to be with it."""

    id: str
    title: str
    summary: str
    risk: Risk = Risk.LOW
    requires_admin: bool = False
    irreversible: bool = False
    recovery: str = ""
    details: str = ""

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            "id": self.id,
            "title": self.title,
            "summary": self.summary,
            "risk": self.risk.value,
            "requires_admin": self.requires_admin,
            "irreversible": self.irreversible,
            "recovery": self.recovery,
            "details": self.details,
        }


@dataclass(frozen=True, slots=True)
class PlanItem:
    """One thing a job would remove or run.

    Attributes:
        key: Stable identity within the plan.
        description: What it is, in words.
        removal: How it is removed.
        size: Bytes freed, or None when only the tool knows.
        path: The file, for file items.
        command: The program and arguments, for tool and uninstall items.
    """

    key: str
    description: str
    removal: Removal
    size: int | None = None
    path: Path | None = None
    command: tuple[str, ...] = ()

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            "key": self.key,
            "description": self.description,
            "removal": self.removal.value,
            "size": self.size,
            "path": None if self.path is None else str(self.path),
            "command": list(self.command),
        }


@dataclass(frozen=True, slots=True)
class Skipped:
    """Something a job found but will not touch, and why."""

    description: str
    reason: str

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {"description": self.description, "reason": self.reason}


@dataclass(frozen=True, slots=True)
class Plan:
    """Everything one job would do, before anything is done."""

    job: JobInfo
    items: tuple[PlanItem, ...] = ()
    skipped: tuple[Skipped, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def total(self) -> int:
        """Known bytes the plan frees."""
        return sum(item.size or 0 for item in self.items)

    @property
    def irreversible(self) -> bool:
        """Whether any item cannot be put back by Stayset."""
        return any(not item.removal.reversible for item in self.items)

    @property
    def confirmation(self) -> Confirmation:
        """Typed for irreversible risky or large plans, simple otherwise."""
        if not self.items:
            return Confirmation.NONE
        risky = self.irreversible and self.job.risk is not Risk.LOW
        if risky or self.total >= LARGE_PLAN_BYTES:
            return Confirmation.TYPED
        return Confirmation.SIMPLE

    @property
    def plan_id(self) -> str:
        """A short fingerprint of the items, typed to confirm risky plans."""
        digest = hashlib.sha256(self.job.id.encode())
        for item in self.items:
            digest.update(f"{item.key}|{item.removal.value}|{item.size}".encode())
        return digest.hexdigest()[:8]

    def to_dict(self, limit: int | None = None) -> JsonObject:
        """Serialize; ``limit`` keeps the largest items only."""
        items = sorted(self.items, key=lambda i: i.size or 0, reverse=True)
        shown = items if limit is None else items[:limit]
        return {
            "job": self.job.to_dict(),
            "plan_id": self.plan_id,
            "count": len(self.items),
            "total": self.total,
            "irreversible": self.irreversible,
            "confirmation": self.confirmation.value,
            "items": [item.to_dict() for item in shown],
            "skipped": [s.to_dict() for s in self.skipped],
            "warnings": list(self.warnings),
        }


class ItemStatus(Enum):
    """Outcome of one plan item."""

    DONE = "done"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ItemResult:
    """What happened to one plan item."""

    item: PlanItem
    status: ItemStatus
    message: str = ""
    moved_to: Path | None = None

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output and the journal."""
        return {
            **self.item.to_dict(),
            "status": self.status.value,
            "message": self.message,
            "moved_to": None if self.moved_to is None else str(self.moved_to),
        }


@dataclass(frozen=True, slots=True)
class JobReport:
    """What a job did."""

    run_id: str
    plan: Plan
    results: tuple[ItemResult, ...] = field(default_factory=tuple)
    cancelled: bool = False

    def count(self, status: ItemStatus) -> int:
        """Items with ``status``."""
        return sum(1 for r in self.results if r.status is status)

    @property
    def freed(self) -> int:
        """Known bytes freed (or moved to quarantine)."""
        return sum(
            r.item.size or 0 for r in self.results if r.status is ItemStatus.DONE
        )

    @property
    def healthy(self) -> bool:
        """No item failed and the run was not cancelled."""
        return not self.cancelled and self.count(ItemStatus.FAILED) == 0

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            "run_id": self.run_id,
            "job": self.plan.job.id,
            "cancelled": self.cancelled,
            "healthy": self.healthy,
            "freed": self.freed,
            "counts": {s.value: self.count(s) for s in ItemStatus},
            "failures": [
                r.to_dict() for r in self.results if r.status is ItemStatus.FAILED
            ][:50],
        }
