"""Presets: named, curated sets of desired values a person adds to their config."""

from __future__ import annotations

import difflib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

from stayset.catalog import Catalog
from stayset.exceptions import CatalogError, ConfigurationError
from stayset.values import JsonObject, Scalar
from stayset.verify import Probe, ProbeKind


@dataclass(frozen=True, slots=True)
class Preset:
    """A named set of desired values.

    Attributes:
        name: Lowercase, hyphenated identifier used on the command line.
        title: Short human title.
        summary: One sentence on what the preset is for.
        values: Desired value per setting id.
        notes: Things a person should know before applying it.
    """

    name: str
    title: str
    summary: str
    values: Mapping[str, Scalar | None]
    notes: tuple[str, ...] = field(default_factory=tuple)
    probes: tuple[Probe, ...] = field(default_factory=tuple)

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output."""
        return {
            "name": self.name,
            "title": self.title,
            "summary": self.summary,
            "values": dict(self.values),
            "notes": list(self.notes),
            "probes": [
                {"kind": p.kind.value, "target": p.target, "description": p.describe()}
                for p in self.probes
            ],
        }


COPILOT_PLUS_AI_OFF = Preset(
    name="copilot-plus-ai-off",
    title="Copilot+ AI features off",
    summary=(
        "Turn off Copilot, Recall, Click to Do, the Settings agent, semantic "
        "indexing, and Bing in search, and remove the Bing Search app."
    ),
    values={
        "ai.settings_agent_disabled": True,
        "ai.click_to_do_disabled": True,
        "ai.recall_allowed": False,
        "privacy.recall_disabled": True,
        "ai.semantic_indexing": False,
        "privacy.copilot_disabled": True,
        "ai.copilot_available": False,
        "start.web_search_disabled": True,
        "search.bing_in_start": False,
        "search.cloud_content_microsoft_account": False,
        "search.cloud_content_work_account": False,
        "search.device_history": False,
        "ai.bing_search_app": "removed",
    },
    notes=(
        "Machine-wide values need an elevated doctor run (or doctor --elevate).",
        "ai.bing_search_app cannot be undone by Stayset: reinstall the app from "
        "the Microsoft Store if you want it back.",
        "ai.semantic_indexing is undocumented; Windows Update may reset it, and "
        "doctor --check reports that as drift.",
        "Sign out (or restart, for Recall) to finish. AI component packages and "
        "the WSAIFabricSvc service are deliberately left alone.",
    ),
    probes=(
        Probe(ProbeKind.PROCESS_ABSENT, "ClickToDo"),
        Probe(ProbeKind.SERVICE_RUNNING, "WSearch"),
        Probe(ProbeKind.PROCESS_MEMORY, "WorkloadsSessionHost"),
    ),
)

BUILTIN_PRESETS = (COPILOT_PLUS_AI_OFF,)


class PresetCatalog:
    """The presets the tool ships, validated against the setting catalog."""

    def __init__(self, presets: tuple[Preset, ...] = BUILTIN_PRESETS) -> None:
        self._presets = {preset.name: preset for preset in presets}
        if len(self._presets) != len(presets):
            raise CatalogError("Two presets share a name")

    def __iter__(self) -> Iterator[Preset]:
        """Presets in name order."""
        return iter(sorted(self._presets.values(), key=lambda p: p.name))

    def get(self, name: str) -> Preset:
        """Return a preset by name.

        Raises:
            ConfigurationError: With close matches when the name is unknown.
        """
        preset = self._presets.get(name)
        if preset is not None:
            return preset
        close = difflib.get_close_matches(name, list(self._presets), n=3)
        hint = f" (did you mean {', '.join(close)}?)" if close else ""
        known = ", ".join(sorted(self._presets))
        raise ConfigurationError(f"Unknown preset '{name}'{hint}. Known: {known}")

    @staticmethod
    def problems(preset: Preset, catalog: Catalog) -> list[str]:
        """Unknown ids and invalid values in a preset."""
        found: list[str] = []
        for setting_id, value in preset.values.items():
            if setting_id not in catalog:
                found.append(f"{preset.name}: unknown setting {setting_id}")
                continue
            found.extend(
                f"{preset.name}: {setting_id}: {problem}"
                for problem in catalog.get(setting_id).validate(value)
            )
        return found
