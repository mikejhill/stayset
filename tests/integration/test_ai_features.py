"""AppX sandbox wiring and the preset over real HTTP."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from stayset.backends.packages import JsonFilePackages
from stayset.backends.system import Environment
from stayset.context import ContextFactory
from stayset.models import ActionStatus, Capability, Status
from support.harness import Harness

pytestmark = pytest.mark.integration

AI_OFF = "copilot-plus-ai-off"


class TestSandboxPackages:
    """The sandbox backend stores AppX packages beside the registry file."""

    def test_sandbox_offers_appx_but_never_services(
        self, tmp_path: Path, environment: Environment
    ) -> None:
        """AppX is emulated; process and service control are not."""
        ctx = ContextFactory(environment).create(f"sandbox:{tmp_path / 'r.json'}")
        assert Capability.APPX in ctx.capabilities
        assert Capability.SERVICES not in ctx.capabilities
        assert isinstance(ctx.packages, JsonFilePackages)
        assert ctx.packages.path == tmp_path / "r.json.packages.json"

    def test_native_without_windows_has_no_appx(self, environment: Environment) -> None:
        """Off Windows, AppX settings are unsupported rather than failing."""
        ctx = ContextFactory(replace(environment, is_windows=False)).create("native")
        assert Capability.APPX not in ctx.capabilities

    def test_preset_round_trip_in_sandbox(
        self, tmp_path: Path, environment: Environment
    ) -> None:
        """Add, repair, and undo the preset through the real sandbox backends."""
        packages = tmp_path / "registry.json.packages.json"
        packages.write_text(
            json.dumps({"installed": ["Microsoft.BingSearch"]}), "utf-8"
        )
        service = Harness.sandbox_service(tmp_path, environment)
        service.add_preset(AI_OFF)

        report = service.doctor(fix=True)
        assert report.count(Status.FIXED) == 13, report.to_dict()
        assert {o.status for o in report.actions} == {ActionStatus.SKIPPED}
        assert json.loads(packages.read_text("utf-8")) == {"installed": []}

        undo = service.undo()
        failed = [f.setting_id for f in undo.findings if f.status is Status.FAILED]
        assert failed == ["ai.bing_search_app"], undo.to_dict()

    def test_standard_user_needs_admin_for_policies(
        self, tmp_path: Path, environment: Environment
    ) -> None:
        """Without elevation, machine-wide values report needs-admin."""
        service = Harness.sandbox_service(tmp_path, environment, admin=False)
        service.add_preset(AI_OFF)
        report = service.doctor(fix=True)
        assert report.count(Status.NEEDS_ADMIN) == 7, (
            report.to_dict()
        )  # 5 HKLM + 2 HKCU policy
        assert report.count(Status.FIXED) == 5, report.to_dict()
        assert report.count(Status.COMPLIANT) == 1, "no Bing package in this sandbox"
