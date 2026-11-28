"""Tests for safety metadata and presets across the service, CLI, and API."""

from __future__ import annotations

import io
import json
from dataclasses import replace

import pytest

from stayset.backends.packages import MemoryPackages
from stayset.commands import CommandDispatcher
from stayset.exceptions import ConfigurationError
from stayset.invocation import PresetAction, PresetCommand
from stayset.models import (
    Action,
    ActionKind,
    ActionOutcome,
    ActionStatus,
    Category,
    DoctorReport,
    Mechanism,
    Risk,
    SettingInfo,
)
from stayset.render import Palette, Renderer
from stayset.service import SettingsService
from support.jsonview import JsonView

pytestmark = pytest.mark.unit

AI_OFF = "copilot-plus-ai-off"
BASE = SettingInfo(
    id="area.name",
    title="Title",
    summary="Summary.",
    category=Category.SYSTEM,
    mechanism=Mechanism.REGISTRY,
)


class Surface:
    """Builders for the CLI surface."""

    @staticmethod
    def dispatcher(service: SettingsService) -> tuple[CommandDispatcher, io.StringIO]:
        """A dispatcher writing plain text into a buffer."""
        out = io.StringIO()
        renderer = Renderer(out, Palette(color=False, unicode=True))
        return CommandDispatcher(service, renderer), out


class TestSafetyFields:
    """Reversibility, documentation status, and actions on SettingInfo."""

    def test_irreversible_without_high_risk_is_rejected(self) -> None:
        """Irreversible changes must carry HIGH risk."""
        with pytest.raises(ValueError, match="risk HIGH and recovery"):
            replace(BASE, reversible=False, recovery="Reinstall it.")

    def test_irreversible_without_recovery_is_rejected(self) -> None:
        """Irreversible changes must say how to recover."""
        with pytest.raises(ValueError, match="risk HIGH and recovery"):
            replace(BASE, reversible=False, risk=Risk.HIGH)

    def test_to_dict_exposes_safety_fields(self) -> None:
        """JSON output carries reversibility, recovery, support, and actions."""
        info = replace(
            BASE,
            reversible=False,
            risk=Risk.HIGH,
            recovery="Reinstall it.",
            undocumented=True,
            actions=(Action(ActionKind.RESTART_SERVICE, "WSearch"),),
        )
        data = JsonView.as_json(info.to_dict())
        assert (data["reversible"], data["recovery"], data["undocumented"]) == (
            False,
            "Reinstall it.",
            True,
        )
        assert data["actions"][0]["description"] == "restart the WSearch service"

    def test_report_with_failed_action_is_unhealthy(self) -> None:
        """A failed action alone makes a report unhealthy."""
        outcome = ActionOutcome(
            Action(ActionKind.STOP_PROCESS, "ClickToDo"), ActionStatus.FAILED
        )
        report = DoctorReport("r1", fix=True, actions=(outcome,))
        assert not report.healthy
        assert JsonView.as_json(report.to_dict())["actions"][0]["status"] == "failed"


class TestServicePresets:
    """Preset operations on the service facade."""

    def test_preset_explains_each_setting(self, service: SettingsService) -> None:
        """Each item carries the facts a person needs before adding it."""
        preset = JsonView.as_json(service.preset(AI_OFF))
        items = {item["id"]: item for item in preset["settings"]}
        assert items["ai.bing_search_app"]["reversible"] is False
        assert items["ai.semantic_indexing"]["undocumented"] is True
        assert items["ai.settings_agent_disabled"]["requires_admin"] is True

    def test_add_preset_writes_config_only(
        self, service: SettingsService, packages: MemoryPackages
    ) -> None:
        """Adding records desired values and changes nothing on the machine."""
        values = service.add_preset(AI_OFF)
        assert service.resolve().desired == values
        assert packages.removals == [], "adding must not remove anything"

    def test_add_preset_for_machine(self, service: SettingsService) -> None:
        """Machine scope writes the values under this host's section."""
        service.add_preset(AI_OFF, machine=True)
        assert service.view("ai.recall_allowed").source == "machine TESTBOX"

    def test_add_unknown_preset_raises(self, service: SettingsService) -> None:
        """Unknown presets are a configuration error."""
        with pytest.raises(ConfigurationError, match="Unknown preset 'nope'"):
            service.add_preset("nope")


class TestCliPresets:
    """The preset command through the dispatcher and renderer."""

    def test_list_show_add_apply(
        self, service: SettingsService, packages: MemoryPackages
    ) -> None:
        """The CLI lists, shows, adds, and applies a preset."""
        dispatcher, out = Surface.dispatcher(service)
        assert dispatcher.dispatch(PresetCommand(PresetAction.LIST)) == 0
        assert dispatcher.dispatch(PresetCommand(PresetAction.SHOW, AI_OFF)) == 0
        code = dispatcher.dispatch(PresetCommand(PresetAction.ADD, AI_OFF, apply=True))
        text = out.getvalue()
        for expected in (
            "[admin, undocumented]",
            "[irreversible]",
            "Added 13 value(s) from copilot-plus-ai-off.",
            "Done: restart the WSearch service",
        ):
            assert expected in text, f"missing {expected!r} in:\n{text}"
        assert packages.removals == ["Microsoft.BingSearch"]
        assert code == 0, text

    def test_add_without_apply_points_to_check(self, service: SettingsService) -> None:
        """Adding alone suggests a preview next."""
        dispatcher, out = Surface.dispatcher(service)
        dispatcher.dispatch(PresetCommand(PresetAction.ADD, AI_OFF, machine=True))
        assert "for this machine" in out.getvalue()
        assert "stayset doctor --check" in out.getvalue()

    @pytest.mark.parametrize("action", [PresetAction.LIST, PresetAction.SHOW])
    def test_json_output_matches_api_shape(
        self, service: SettingsService, action: PresetAction
    ) -> None:
        """--json gives the same shapes as the API."""
        dispatcher, out = Surface.dispatcher(service)
        dispatcher.dispatch(PresetCommand(action, AI_OFF, json=True))
        data = json.loads(out.getvalue())
        expected = (
            service.presets() if action is PresetAction.LIST else service.preset(AI_OFF)
        )
        assert data == JsonView.as_json(expected)

    def test_detail_shows_safety_rows(self, service: SettingsService) -> None:
        """`show` explains undo, support, and side effects."""
        out = io.StringIO()
        renderer = Renderer(out, Palette(color=False, unicode=True))
        renderer.detail(service.view("ai.semantic_indexing"))
        renderer.detail(service.view("ai.bing_search_app"))
        text = out.getvalue()
        assert "support  undocumented" in text, text
        assert "after change  restart the WSearch service" in text, text
        assert "undo  not possible: Reinstall" in text, text
