"""Tests for the setting contract and its default behaviour."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import override

import pytest

from stayset.contract import Context, Setting
from stayset.exceptions import JournalError
from stayset.models import (
    Capability,
    Category,
    Mechanism,
    Observation,
    SettingInfo,
)
from stayset.values import IntSpec, Scalar, ValueSpec

pytestmark = pytest.mark.unit


@dataclass
class VolumeSetting(Setting):
    """The smallest possible setting: only info, spec, read, and apply."""

    store: dict[str, int] = field(default_factory=dict)
    requires: frozenset[Capability] = frozenset()

    @override
    @property
    def info(self) -> SettingInfo:
        """Describe the volume setting."""
        return SettingInfo(
            id="audio.volume",
            title="Volume",
            summary="Master volume.",
            category=Category.SYSTEM,
            mechanism=Mechanism.COMMAND,
            requires=self.requires,
        )

    @override
    @property
    def spec(self) -> ValueSpec:
        """Accept volumes from 0 to 100."""
        return IntSpec(0, 100)

    @override
    def read(self, ctx: Context) -> Observation:
        """Read the stored volume, defaulting to 50."""
        if "volume" not in self.store:
            return Observation(value=50, present=False)
        return Observation(value=self.store["volume"], present=True)

    @override
    def apply(self, ctx: Context, value: Scalar | None) -> None:
        """Store or forget the volume."""
        if value is None:
            self.store.pop("volume", None)
        else:
            self.store["volume"] = int(value)


class TestSettingDefaults:
    """Tests for SettingDefaults."""

    def test_minimal_setting_works(self, ctx: Context) -> None:
        """A setting implementing only the required methods works end to end."""
        setting = VolumeSetting()
        assert setting.id == "audio.volume"
        assert setting.target == ""
        assert setting.verify(ctx, 50).ok  # implicit default counts
        setting.apply(ctx, 80)
        assert setting.verify(ctx, 80).ok
        assert not setting.verify(ctx, 50).ok

    def test_validate_allows_none_and_uses_spec(self) -> None:
        """Validate allows none and uses spec."""
        setting = VolumeSetting()
        assert setting.validate(None) == []
        assert setting.validate(101)
        assert setting.validate(10) == []

    def test_unsupported_reason_lists_missing_capabilities(self, ctx: Context) -> None:
        """Unsupported reason lists missing capabilities."""
        setting = VolumeSetting(
            requires=frozenset({Capability.GIT, Capability.POWERCFG})
        )
        assert setting.unsupported_reason(ctx) is None
        limited = Context(ctx.registry, ctx.runner, ctx.environment, frozenset())
        assert setting.unsupported_reason(limited) == (
            "needs git, powercfg, which is not available here"
        )

    def test_default_snapshot_restore_round_trip(self, ctx: Context) -> None:
        """Default snapshot restore round trip."""
        setting = VolumeSetting()
        empty = setting.snapshot(ctx)
        setting.apply(ctx, 30)
        thirty = setting.snapshot(ctx)
        setting.restore(ctx, empty)
        assert setting.store == {}
        setting.restore(ctx, thirty)
        assert setting.store == {"volume": 30}

    @pytest.mark.parametrize(
        "snapshot",
        ["x", None, {"present": True, "value": 500}, {"present": True, "value": [1]}],
    )
    def test_restore_rejects_bad_snapshots(
        self, ctx: Context, snapshot: object
    ) -> None:
        """Restore rejects bad snapshots."""
        with pytest.raises(JournalError):
            VolumeSetting().restore(ctx, snapshot)


class TestSatisfies:
    """Tests for Satisfies."""

    @pytest.mark.parametrize(
        ("observation", "desired", "ok"),
        [
            (Observation(value=None, present=False), None, True),
            (Observation(value=1, present=True), None, False),
            (Observation(value=True, present=False), True, True),
            (Observation(value=True, present=True), True, True),
            (Observation(value=True, present=True), False, False),
            (Observation(value=None, present=True, raw=9), 9, False),
            (Observation(value=1, present=True), True, False),  # 1 is not True
            (Observation(value="a", present=True), "a", True),
        ],
    )
    def test_matrix(
        self, observation: Observation, desired: Scalar | None, *, ok: bool
    ) -> None:
        """Satisfaction follows the observation/desired truth table."""
        assert Setting.satisfies(observation, desired) is ok
