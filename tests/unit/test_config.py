"""Tests for config paths, layering, editing, and schema."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stayset.catalog import CatalogLoader
from stayset.config import AppPaths, ConfigSchema, ConfigStore
from stayset.exceptions import ConfigurationError
from support.jsonview import JsonView

pytestmark = pytest.mark.unit


class Files:
    """File helpers for config tests."""

    @staticmethod
    def write(path: Path, data: object) -> Path:
        """Write JSON to a file, creating parent folders."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        return path


class TestAppPaths:
    """Tests for AppPaths."""

    def test_override(self, tmp_path: Path) -> None:
        """STAYSET_HOME moves every path."""
        paths = AppPaths.default({"STAYSET_HOME": str(tmp_path)})
        assert paths.root == tmp_path
        assert paths.config == tmp_path / "config.json"
        assert paths.schema == tmp_path / "config.schema.json"
        assert paths.plugins == tmp_path / "plugins"
        assert paths.journal == tmp_path / "state" / "journal.jsonl"
        assert paths.log == tmp_path / "state" / "doctor.log"

    def test_xdg(self, tmp_path: Path) -> None:
        """XDG_CONFIG_HOME is honoured when there is no override."""
        paths = AppPaths.default({"XDG_CONFIG_HOME": str(tmp_path)})
        assert paths.root == tmp_path / "stayset"

    def test_default_is_dot_config_stayset(self) -> None:
        """Without variables the folder is ~/.config/stayset (or its legacy twin)."""
        root = AppPaths.default({}).root
        assert root.parent == Path.home() / ".config", f"unexpected root {root}"
        assert root.name in {"stayset", "machine-settings"}, f"unexpected root {root}"

    def test_legacy_home_variable_is_honoured(self, tmp_path: Path) -> None:
        """MACHINE_SETTINGS_HOME still works after the rename."""
        paths = AppPaths.default({"MACHINE_SETTINGS_HOME": str(tmp_path)})
        assert paths.root == tmp_path, f"expected {tmp_path}, got {paths.root}"

    def test_new_home_variable_wins_over_legacy(self, tmp_path: Path) -> None:
        """STAYSET_HOME takes precedence over MACHINE_SETTINGS_HOME."""
        env = {"STAYSET_HOME": str(tmp_path / "new"), "MACHINE_SETTINGS_HOME": "x"}
        assert AppPaths.default(env).root == tmp_path / "new"

    def test_legacy_folder_only_is_kept(self, tmp_path: Path) -> None:
        """An existing machine-settings folder is used when no stayset folder exists."""
        (tmp_path / "machine-settings").mkdir()
        paths = AppPaths.default({"XDG_CONFIG_HOME": str(tmp_path)})
        assert paths.root == tmp_path / "machine-settings", f"got {paths.root}"

    def test_both_folders_prefer_stayset(self, tmp_path: Path) -> None:
        """Once a stayset folder exists, the legacy folder is ignored."""
        (tmp_path / "machine-settings").mkdir()
        (tmp_path / "stayset").mkdir()
        paths = AppPaths.default({"XDG_CONFIG_HOME": str(tmp_path)})
        assert paths.root == tmp_path / "stayset", f"got {paths.root}"


class TestConfigStore:
    """Tests for ConfigStore."""

    def test_missing_file_resolves_empty(self, tmp_path: Path) -> None:
        """Missing file resolves empty."""
        store = ConfigStore(tmp_path / "c.json")
        assert not store.exists
        assert store.resolve("h").desired == {}
        assert store.document() == {"version": 1, "settings": {}}

    def test_create(self, tmp_path: Path) -> None:
        """Create writes a sorted, schema-linked file and refuses to overwrite."""
        store = ConfigStore(tmp_path / "c.json")
        store.create({"b.b": 1, "a.a": True})
        document = json.loads(store.path.read_text())
        assert document["$schema"] == "./config.schema.json"
        assert list(document["settings"]) == ["a.a", "b.b"]
        with pytest.raises(ConfigurationError, match="already exists"):
            store.create()

    def test_layers_includes_base_and_machine(self, tmp_path: Path) -> None:
        """Layers includes, base, and machine."""
        Files.write(
            tmp_path / "shared" / "team.json",
            {
                "settings": {"a.a": 1, "b.b": 1, "c.c": 1},
                "custom_settings": [{"id": "x"}],
            },
        )
        Files.write(
            tmp_path / "c.json",
            {
                "includes": ["shared/team.json"],
                "settings": {"b.b": 2, "c.c": 2},
                "machines": {
                    "testbox": {"settings": {"c.c": 3}},
                    "OTHER": {"settings": {"c.c": 9}},
                },
                "custom_settings": [{"id": "y"}],
            },
        )
        resolved = ConfigStore(tmp_path / "c.json").resolve("TESTBOX")
        assert resolved.desired == {"a.a": 1, "b.b": 2, "c.c": 3}
        assert resolved.sources == {
            "a.a": "includes team.json",
            "b.b": "base",
            "c.c": "machine TESTBOX",
        }
        assert resolved.custom_settings == [{"id": "x"}, {"id": "y"}]
        assert [p.name for p in resolved.files] == ["team.json", "c.json"]

    def test_includes_expand_the_home_folder(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An included path may start with ``~``."""
        home = tmp_path / "home"
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        Files.write(home / "shared.json", {"settings": {"a.a": 1}})
        Files.write(tmp_path / "c.json", {"includes": ["~/shared.json"]})
        resolved = ConfigStore(tmp_path / "c.json").resolve("h")
        assert resolved.desired == {"a.a": 1}

    def test_later_include_wins(self, tmp_path: Path) -> None:
        """A later included file overrides an earlier one."""
        Files.write(tmp_path / "one.json", {"settings": {"a.a": 1}})
        Files.write(tmp_path / "two.json", {"settings": {"a.a": 2}})
        Files.write(tmp_path / "c.json", {"includes": ["one.json", "two.json"]})
        assert ConfigStore(tmp_path / "c.json").resolve("h").desired == {"a.a": 2}

    def test_reads_includes_from_the_former_key(self, tmp_path: Path) -> None:
        """A file that still says ``extends`` keeps working."""
        Files.write(tmp_path / "shared.json", {"settings": {"a.a": 1}})
        Files.write(tmp_path / "c.json", {"extends": ["shared.json"]})
        assert ConfigStore(tmp_path / "c.json").resolve("h").desired == {"a.a": 1}

    def test_rejects_both_include_keys(self, tmp_path: Path) -> None:
        """Setting the current and the former key together is an error."""
        Files.write(tmp_path / "c.json", {"includes": [], "extends": []})
        with pytest.raises(ConfigurationError, match="keep only one"):
            ConfigStore(tmp_path / "c.json").resolve("h")

    def test_includes_cycle(self, tmp_path: Path) -> None:
        """An includes loop raises ConfigurationError."""
        Files.write(tmp_path / "a.json", {"includes": ["b.json"]})
        Files.write(tmp_path / "b.json", {"includes": ["a.json"]})
        with pytest.raises(ConfigurationError, match="loop"):
            ConfigStore(tmp_path / "a.json").resolve("h")

    def test_includes_missing(self, tmp_path: Path) -> None:
        """Including a missing file raises ConfigurationError."""
        Files.write(tmp_path / "a.json", {"includes": ["nope.json"]})
        with pytest.raises(ConfigurationError, match="missing file"):
            ConfigStore(tmp_path / "a.json").resolve("h")

    @pytest.mark.parametrize(
        ("content", "message"),
        [
            ("{bad", "not valid JSON \\(line 1"),
            ("[]", "JSON object"),
            ('{"setings": {}}', "unknown top-level keys \\['setings'\\]"),
            ('{"version": 2}', "unsupported version"),
            ('{"settings": []}', "'settings' must be a JSON object"),
            ('{"includes": "x"}', "'includes' must be a JSON array"),
            ('{"machines": {"h": 1}}', "machines.h must be an object"),
            ('{"machines": {"h": {"settings": 1}}}', "machines.h.settings"),
        ],
    )
    def test_invalid_documents(
        self, tmp_path: Path, content: str, message: str
    ) -> None:
        """Malformed documents raise ConfigurationError with a precise message."""
        path = tmp_path / "c.json"
        path.write_text(content)
        with pytest.raises(ConfigurationError, match=message):
            ConfigStore(path).resolve("h")

    def test_empty_file_is_empty_config(self, tmp_path: Path) -> None:
        """Empty file is empty config."""
        path = tmp_path / "c.json"
        path.write_text("\n")
        assert ConfigStore(path).resolve("h").desired == {}

    def test_unreadable(self, tmp_path: Path) -> None:
        """An unreadable config raises ConfigurationError."""
        (tmp_path / "c.json").mkdir()
        with pytest.raises(ConfigurationError, match="Cannot read"):
            ConfigStore(tmp_path / "c.json").resolve("h")

    def test_set_values_base_and_machine(self, tmp_path: Path) -> None:
        """Set values base and machine."""
        store = ConfigStore(tmp_path / "c.json")
        store.create()
        store.set_values({"z.z": 1, "a.a": 2})
        store.set_values({"a.a": 3}, machine="TestBox")
        store.set_values({"b.b": 4}, machine="testbox")
        document = store.document()
        assert document["settings"] == {"a.a": 2, "z.z": 1}
        assert document["machines"] == {"TestBox": {"settings": {"a.a": 3, "b.b": 4}}}
        assert store.resolve("TESTBOX").desired == {"a.a": 3, "b.b": 4, "z.z": 1}

    def test_unset(self, tmp_path: Path) -> None:
        """Unset removes shared or per-machine entries and reports what it removed."""
        store = ConfigStore(tmp_path / "c.json")
        store.create({"a.a": 1, "b.b": 2})
        assert store.unset(["a.a", "nope.x"]) == ["a.a"]
        assert store.unset(["nope.x"]) == []
        store.set_values({"b.b": 5}, machine="m")
        assert store.unset(["b.b"], machine="m") == ["b.b"]
        assert store.unset(["b.b"], machine="other") == []
        assert store.resolve("m").desired == {"b.b": 2}

    def test_preserves_unicode(self, tmp_path: Path) -> None:
        """Non-ASCII values are written as-is."""
        store = ConfigStore(tmp_path / "c.json")
        store.create({"git.user": "Zoë"})
        assert "Zoë" in store.path.read_text(encoding="utf-8")

    def test_save_failure_is_configuration_error(self, tmp_path: Path) -> None:
        """Save failure is configuration error."""
        blocker = tmp_path / "file"
        blocker.write_text("x")
        with pytest.raises(ConfigurationError):
            ConfigStore(blocker / "c.json").create()

    def test_write_schema(self, tmp_path: Path) -> None:
        """The schema is written next to the config."""
        store = ConfigStore(tmp_path / "c.json")
        target = store.write_schema({"a": 1})
        assert json.loads(target.read_text()) == {"a": 1}


class TestConfigSchema:
    """Tests for ConfigSchema."""

    def test_describes_every_setting(self) -> None:
        """The schema describes every catalog setting and rejects unknown ones."""
        catalog = CatalogLoader().load()
        schema = JsonView.as_json(ConfigSchema.build(catalog))
        settings = schema["properties"]["settings"]
        assert set(settings["properties"]) == set(catalog.ids)
        assert settings["additionalProperties"] is False
        boost = settings["properties"]["edge.startup_boost"]
        assert boost["anyOf"] == [{"type": "boolean"}, {"type": "null"}]
        assert "Recommended: false" in boost["description"]
        json.dumps(schema)
