"""Tests for data models."""

from __future__ import annotations

from dataclasses import replace

import pytest

from stayset.models import (
    Category,
    DoctorReport,
    Finding,
    Mechanism,
    Observation,
    Restart,
    SettingInfo,
    Status,
)
from support.jsonview import JsonView

pytestmark = pytest.mark.unit


BASE = SettingInfo(
    id="area.name",
    title="Title",
    summary="Summary",
    category=Category.SYSTEM,
    mechanism=Mechanism.REGISTRY,
)


class Build:
    """Builders for model tests."""

    @staticmethod
    def make_info(setting_id: str = "area.name") -> SettingInfo:
        """Return the base info with a different id."""
        return replace(BASE, id=setting_id)


class TestSettingInfo:
    """Tests for SettingInfo."""

    @pytest.mark.parametrize("setting_id", ["a.b", "edge.startup_boost", "x1.y.z_2"])
    def test_accepts_dotted_ids(self, setting_id: str) -> None:
        """Dotted lowercase ids are accepted."""
        assert Build.make_info(setting_id).id == setting_id

    @pytest.mark.parametrize(
        "setting_id", ["nodot", "Edge.x", "a..b", ".a", "a.", "a b.c", "1a.b"]
    )
    def test_rejects_bad_ids(self, setting_id: str) -> None:
        """Malformed ids are rejected."""
        with pytest.raises(ValueError, match=r"area\.name"):
            Build.make_info(setting_id)

    @pytest.mark.parametrize("field", ["title", "summary"])
    def test_requires_title_and_summary(self, field: str) -> None:
        """Requires title and summary."""
        with pytest.raises(ValueError, match="title and a summary"):
            replace(BASE, **{field: "  "})

    def test_matches_all_words_across_fields(self) -> None:
        """Matches all words across fields."""
        info = replace(
            BASE, id="edge.sidebar", title="Sidebar", app="Microsoft Edge", tags=("ai",)
        )
        assert info.matches("edge side")
        assert info.matches("AI")
        assert info.matches("")
        assert not info.matches("chrome")

    def test_to_dict(self) -> None:
        """Info serializes with enum values as strings."""
        data = replace(BASE, recommended=True, restart=Restart.REBOOT).to_dict()
        assert data["id"] == "area.name"
        assert data["restart"] == "reboot"
        assert data["recommended"] is True
        assert data["requires"] == []


class TestObservation:
    """Tests for Observation."""

    @pytest.mark.parametrize(
        ("value", "present", "recognised"),
        [
            (1, True, True),
            (None, False, True),
            (None, True, False),
            (True, False, True),
        ],
    )
    def test_recognised(
        self, *, value: bool | int | None, present: bool, recognised: bool
    ) -> None:
        """An observation is unrecognised only when present without a value."""
        assert Observation(value, present).recognised is recognised

    def test_to_dict(self) -> None:
        """Observations serialize with their recognised flag."""
        assert Observation(value=None, present=True, raw=7).to_dict() == {
            "value": None,
            "present": True,
            "raw": 7,
            "recognised": False,
        }


class TestStatus:
    """Tests for Status."""

    @pytest.mark.parametrize(
        ("status", "problem"),
        [
            (Status.COMPLIANT, False),
            (Status.FIXED, False),
            (Status.UNSUPPORTED, False),
            (Status.DRIFTED, True),
            (Status.FAILED, True),
            (Status.INVALID, True),
            (Status.NEEDS_ADMIN, True),
            (Status.UNKNOWN, True),
        ],
    )
    def test_is_problem(self, status: Status, *, problem: bool) -> None:
        """Only problem statuses report is_problem."""
        assert status.is_problem is problem


class TestDoctorReport:
    """Tests for DoctorReport."""

    def test_counts_and_health(self) -> None:
        """Compliant and unsupported findings are healthy and counted."""
        report = DoctorReport(
            "r",
            fix=False,
            findings=(
                Finding("a.a", Status.COMPLIANT),
                Finding("a.b", Status.COMPLIANT),
                Finding("a.c", Status.UNSUPPORTED),
            ),
        )
        assert report.count(Status.COMPLIANT) == 2
        assert report.healthy

    def test_unhealthy_with_drift(self) -> None:
        """Drift makes a report unhealthy."""
        report = DoctorReport(
            "r", fix=False, findings=(Finding("a.a", Status.DRIFTED),)
        )
        assert not report.healthy

    def test_empty_is_healthy(self) -> None:
        """A report with no findings is healthy."""
        assert DoctorReport("r", fix=True).healthy

    def test_restarts_only_for_fixed_and_most_disruptive_first(self) -> None:
        """Restarts only for fixed and most disruptive first."""
        report = DoctorReport(
            "r",
            fix=True,
            findings=(
                Finding("a.a", Status.FIXED, restart=Restart.EXPLORER),
                Finding("a.b", Status.FIXED, restart=Restart.REBOOT),
                Finding("a.c", Status.FIXED, restart=Restart.NONE),
                Finding("a.d", Status.DRIFTED, restart=Restart.SIGN_OUT),
                Finding("a.e", Status.FIXED, restart=Restart.EXPLORER),
            ),
        )
        assert report.restarts == [Restart.REBOOT, Restart.EXPLORER]

    def test_to_dict(self) -> None:
        """Reports serialize findings and observations."""
        report = DoctorReport(
            "r1",
            fix=True,
            findings=(
                Finding(
                    "a.a",
                    Status.FIXED,
                    desired=True,
                    observed=Observation(value=True, present=True, raw=1),
                ),
            ),
            duration_s=0.123456,
        )
        data = JsonView.as_json(report.to_dict())
        assert data["run_id"] == "r1"
        assert data["duration_s"] == 0.1235
        assert data["counts"]["fixed"] == 1
        assert data["findings"][0]["observed"]["raw"] == 1
