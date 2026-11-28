"""Tests for presets, including the copilot-plus-ai-off contract."""

from __future__ import annotations

import pytest

from stayset.catalog import CatalogLoader
from stayset.exceptions import CatalogError, ConfigurationError
from stayset.kinds.packages import AppxPackageSetting
from stayset.presets import BUILTIN_PRESETS, Preset, PresetCatalog

pytestmark = pytest.mark.unit

CATALOG = CatalogLoader().load()

# The Copilot+ AI-off procedure, written out independently of the preset module.
EXPECTED_AI_OFF = {
    "ai.settings_agent_disabled": True,  # WindowsAI DisableSettingsAgent=1
    "ai.click_to_do_disabled": True,  # WindowsAI DisableClickToDo=1
    "ai.recall_allowed": False,  # WindowsAI AllowRecallEnablement=0
    "privacy.recall_disabled": True,  # WindowsAI DisableAIDataAnalysis=1
    "ai.semantic_indexing": False,  # SemanticIndexer EnableSemanticIndexing=0
    "privacy.copilot_disabled": True,  # WindowsCopilot TurnOffWindowsCopilot=1
    "ai.copilot_available": False,  # Shell\\Copilot IsCopilotAvailable=0
    "start.web_search_disabled": True,  # Explorer DisableSearchBoxSuggestions=1
    "search.bing_in_start": False,  # Search BingSearchEnabled=0
    "search.cloud_content_microsoft_account": False,
    "search.cloud_content_work_account": False,
    "search.device_history": False,
    "ai.bing_search_app": "removed",  # Microsoft.BingSearch AppX
}


class Builders:
    """Factories for presets."""

    @staticmethod
    def preset(name: str = "test-preset", **values: object) -> Preset:
        """A preset with the given values (default: one valid value)."""
        chosen = values or {"privacy.recall_disabled": True}
        return Preset(
            name,
            "Test",
            "A test preset.",
            {k: v for k, v in chosen.items() if isinstance(v, bool | int | str)},
        )


class TestBuiltinPresets:
    """Contract tests over every shipped preset."""

    @pytest.mark.parametrize("preset", BUILTIN_PRESETS, ids=lambda p: p.name)
    def test_fits_the_catalog(self, preset: Preset) -> None:
        """Every id exists and every value is valid."""
        problems = PresetCatalog.problems(preset, CATALOG)
        assert problems == [], f"{preset.name}: {problems}"

    @pytest.mark.parametrize("preset", BUILTIN_PRESETS, ids=lambda p: p.name)
    def test_metadata(self, preset: Preset) -> None:
        """Names are kebab-case and summaries are sentences."""
        assert preset.name == preset.name.lower().replace("_", "-"), preset.name
        assert preset.summary.endswith("."), preset.summary
        assert preset.notes, f"{preset.name}: presets explain their risks"

    def test_copilot_plus_ai_off_matches_the_procedure(self) -> None:
        """The preset sets exactly the procedure's values."""
        preset = PresetCatalog().get("copilot-plus-ai-off")
        assert dict(preset.values) == EXPECTED_AI_OFF

    def test_copilot_plus_ai_off_targets(self) -> None:
        """Registry targets match the procedure's keys and value names."""
        preset = PresetCatalog().get("copilot-plus-ai-off")
        targets = {sid: CATALOG.get(sid).target for sid in preset.values}
        policy = "HKLM\\SOFTWARE\\Policies\\Microsoft\\Windows\\WindowsAI\\"
        assert targets["ai.settings_agent_disabled"] == policy + "DisableSettingsAgent"
        assert targets["ai.click_to_do_disabled"] == policy + "DisableClickToDo"
        assert targets["ai.recall_allowed"] == policy + "AllowRecallEnablement"
        assert targets["privacy.recall_disabled"] == policy + "DisableAIDataAnalysis"
        assert targets["ai.semantic_indexing"] == (
            "HKLM\\SOFTWARE\\Microsoft\\Windows Search\\SemanticIndexer\\"
            "EnableSemanticIndexing"
        )

    def test_copilot_plus_ai_off_removes_only_bing_search(self) -> None:
        """The only package the preset removes is Microsoft.BingSearch."""
        preset = PresetCatalog().get("copilot-plus-ai-off")
        packages = {
            setting.package
            for sid in preset.values
            if isinstance(setting := CATALOG.get(sid), AppxPackageSetting)
        }
        assert packages == {"Microsoft.BingSearch"}, f"got {packages}"


class TestPresetCatalog:
    """Tests for PresetCatalog."""

    def test_iterates_in_name_order(self) -> None:
        """Presets list alphabetically."""
        catalog = PresetCatalog((Builders.preset("b"), Builders.preset("a")))
        assert [p.name for p in catalog] == ["a", "b"]

    def test_duplicate_names_are_rejected(self) -> None:
        """Two presets may not share a name."""
        with pytest.raises(CatalogError, match="share a name"):
            PresetCatalog((Builders.preset("a"), Builders.preset("a")))

    def test_get_unknown_suggests_close_names(self) -> None:
        """A typo gets a suggestion and the list of known presets."""
        with pytest.raises(ConfigurationError, match="did you mean copilot-plus"):
            PresetCatalog().get("copilot-plus-ai-of")

    def test_problems_reports_unknown_ids_and_bad_values(self) -> None:
        """Unknown ids and invalid values are both reported."""
        preset = Builders.preset(**{"nope.x": True, "privacy.recall_disabled": "yes"})
        problems = PresetCatalog.problems(preset, CATALOG)
        assert len(problems) == 2, f"got {problems}"
        assert "unknown setting nope.x" in problems[0], problems
