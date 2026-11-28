"""Tests for the catalog, plugin loading, and JSON-declared settings."""

from __future__ import annotations

from pathlib import Path
from typing import Unpack

import pytest

from stayset.backends.registry import Hive, RegistryRef
from stayset.catalog import Catalog, CatalogLoader
from stayset.contract import Context
from stayset.custom import CustomSettingFactory
from stayset.exceptions import CatalogError, UnknownSettingError
from stayset.kinds.files import JsonFileSetting
from stayset.kinds.registry import InfoExtras, RegistryGroup, RegistrySetting
from stayset.models import Category, Mechanism, Restart, Risk

pytestmark = pytest.mark.unit

GROUP = RegistryGroup(Category.SYSTEM, Hive.HKCU, "Software\\T")


class Build:
    """Builders for catalog test settings."""

    @staticmethod
    def flag(setting_id: str, **extra: Unpack[InfoExtras]) -> RegistrySetting:
        """Build a boolean registry setting under the test group."""
        return GROUP.boolean(setting_id, "V", "Title", "Summary.", **extra)


PLUGIN = """
from stayset.backends.registry import Hive
from stayset.kinds.registry import RegistryGroup
from stayset.models import Category

GROUP = RegistryGroup(Category.CUSTOM, Hive.HKCU, "Software\\\\Mine")
SETTINGS = (GROUP.boolean("mine.flag", "Flag", "My flag", "Mine."),)
"""


class TestCatalog:
    """Tests for Catalog."""

    def test_rejects_duplicate_ids(self) -> None:
        """Duplicate ids are rejected."""
        with pytest.raises(CatalogError, match="twice"):
            Catalog([Build.flag("a.b"), Build.flag("a.b")])

    def test_lookup_and_suggestions(self) -> None:
        """Lookup finds ids and suggests close matches for typos."""
        catalog = Catalog(
            [Build.flag("edge.sidebar"), Build.flag("edge.startup_boost")]
        )
        assert catalog.get("edge.sidebar").id == "edge.sidebar"
        with pytest.raises(UnknownSettingError) as excinfo:
            catalog.get("edge.sidebr")
        assert excinfo.value.suggestions == ["edge.sidebar"]
        assert "Did you mean: edge.sidebar?" in str(excinfo.value)

    def test_unknown_without_suggestions(self) -> None:
        """Unknown ids without close matches get no suggestion."""
        with pytest.raises(UnknownSettingError) as excinfo:
            Catalog([]).get("zzz.qqq")
        assert "Did you mean" not in str(excinfo.value)

    def test_iteration_is_sorted(self) -> None:
        """Iteration, ids, length, and membership follow id order."""
        catalog = Catalog([Build.flag("b.x"), Build.flag("a.x")])
        assert [s.id for s in catalog] == ["a.x", "b.x"]
        assert catalog.ids == ["a.x", "b.x"]
        assert len(catalog) == 2
        assert "a.x" in catalog
        assert "c.x" not in catalog

    def test_search(self) -> None:
        """Search filters by text and category."""
        catalog = Catalog([Build.flag("a.one", tags=("speed",)), Build.flag("b.two")])
        assert [s.id for s in catalog.search("speed")] == ["a.one"]
        assert len(catalog.search(category=Category.SYSTEM)) == 2
        assert catalog.search(category=Category.BROWSERS) == []
        assert len(catalog.search()) == 2

    @pytest.mark.parametrize(
        ("patterns", "expected"),
        [
            ([], ["edge.a", "edge.b", "edgy.c", "git.d"]),
            (["edge.*"], ["edge.a", "edge.b"]),
            (["edge"], ["edge.a", "edge.b"]),
            (["edge."], ["edge.a", "edge.b"]),
            (["git.d", "edgy.c"], ["edgy.c", "git.d"]),
            (["edg?.c"], ["edgy.c"]),
            (["nothing"], []),
        ],
    )
    def test_select(self, patterns: list[str], expected: list[str]) -> None:
        """Selection accepts exact ids, prefixes, and globs."""
        catalog = Catalog(
            [Build.flag(i) for i in ["edge.a", "edge.b", "edgy.c", "git.d"]]
        )
        assert [s.id for s in catalog.select(patterns)] == expected

    def test_merged(self) -> None:
        """Merging adds settings from another source."""
        merged = Catalog([Build.flag("a.a")]).merged([Build.flag("b.b")])
        assert merged.ids == ["a.a", "b.b"]


class TestCatalogLoader:
    """Tests for CatalogLoader."""

    def test_loads_builtins(self) -> None:
        """The built-in definitions load."""
        assert "edge.startup_boost" in CatalogLoader().load()

    def test_loads_plugins(self, tmp_path: Path) -> None:
        """Plugin files load, skipping underscore-prefixed ones."""
        (tmp_path / "mine.py").write_text(PLUGIN)
        (tmp_path / "_ignored.py").write_text("raise SystemExit")
        catalog = CatalogLoader(tmp_path).load()
        assert catalog.get("mine.flag").target == "HKCU\\Software\\Mine\\Flag"

    def test_missing_plugin_dir_is_fine(self, tmp_path: Path) -> None:
        """Missing plugin dir is fine."""
        assert list(CatalogLoader(tmp_path / "none").plugins()) == []

    @pytest.mark.parametrize(
        ("source", "message"),
        [
            ("SETTINGS = (1,)", "not a Setting"),
            ("X = 1", "does not define SETTINGS"),
            ("import does_not_exist_xyz", "failed to load"),
            ("def broken(:", "failed to load"),
        ],
    )
    def test_bad_plugins(self, tmp_path: Path, source: str, message: str) -> None:
        """Broken plugins raise CatalogError with a helpful message."""
        (tmp_path / "bad.py").write_text(source)
        with pytest.raises(CatalogError, match=message):
            CatalogLoader(tmp_path).load()

    def test_plugin_cannot_shadow_builtin(self, tmp_path: Path) -> None:
        """Plugin cannot shadow builtin."""
        (tmp_path / "dup.py").write_text(PLUGIN.replace("mine.flag", "edge.sidebar"))
        with pytest.raises(CatalogError, match="twice"):
            CatalogLoader(tmp_path).load()


class TestCustomSettingFactory:
    """Tests for CustomSettingFactory."""

    def test_registry_bool(self, ctx: Context) -> None:
        """A custom registry boolean is built from config."""
        setting = CustomSettingFactory().build(
            {
                "id": "custom.delay",
                "title": "Menu delay",
                "type": "registry",
                "hive": "hkcu",
                "key": "Control Panel\\Desktop",
                "name": "MenuShowDelay",
                "value": {"type": "bool", "on": 1, "off": 0},
                "restart": "sign-out",
                "risk": "medium",
                "recommended": True,
                "absent": False,
            }
        )
        assert isinstance(setting, RegistrySetting)
        info = setting.info
        assert (info.summary, info.restart, info.risk) == (
            "Menu delay",
            Restart.SIGN_OUT,
            Risk.MEDIUM,
        )
        assert info.category is Category.CUSTOM
        assert not info.requires_admin
        setting.apply(ctx, value=True)
        assert setting.verify(ctx, desired=True).ok
        assert setting.read(ctx).present

    def test_policy_key_needs_admin(self) -> None:
        """Policy key needs admin."""
        setting = CustomSettingFactory().build(
            {
                "id": "custom.pol",
                "title": "P",
                "type": "registry",
                "hive": "HKLM",
                "key": "SOFTWARE\\Policies\\X",
                "name": "Y",
                "value": {"type": "int", "min": 0, "max": 5},
            }
        )
        assert setting.info.mechanism is Mechanism.POLICY
        assert setting.info.requires_admin

    @pytest.mark.parametrize(
        "value",
        [
            {"type": "bool", "raw": "string", "on": "yes", "off": "no"},
            {"type": "presence"},
            {"type": "choice", "options": {"a": 1, "b": 2}},
            {"type": "string", "pattern": "a+"},
            {"type": "int"},
        ],
    )
    def test_value_kinds(self, value: dict[str, object]) -> None:
        """Custom registry values support every value kind."""
        setting = CustomSettingFactory().build(
            {
                "id": "c.v",
                "title": "T",
                "type": "registry",
                "hive": "HKCU",
                "key": "K",
                "name": "N",
                "value": value,
            }
        )
        assert isinstance(setting, RegistrySetting)

    def test_json_file(self, ctx: Context) -> None:
        """A custom JSON-file setting is built from config."""
        setting = CustomSettingFactory().build(
            {
                "id": "custom.zoom",
                "title": "Zoom",
                "type": "json_file",
                "path": "{APPDATA}/App/settings.json",
                "pointer": "window.zoomLevel",
                "value": {"type": "int", "min": -5, "max": 5},
            }
        )
        assert isinstance(setting, JsonFileSetting)
        assert setting.pointer == ("window.zoomLevel",)
        setting.apply(ctx, 2)
        assert setting.verify(ctx, 2).ok

    @pytest.mark.parametrize(
        ("entry", "message"),
        [
            ("x", "JSON object"),
            ({"type": "ftp"}, "'type' must be"),
            ({"type": "registry", "hive": "HKCU", "key": "K"}, "missing"),
            (
                {
                    "id": "c.v",
                    "title": "T",
                    "type": "registry",
                    "hive": "HKCU",
                    "key": "K",
                    "name": "N",
                },
                "'value'",
            ),
            (
                {
                    "id": "c.v",
                    "title": "T",
                    "type": "registry",
                    "hive": "HKCU",
                    "key": "K",
                    "name": "N",
                    "value": {"type": "float"},
                },
                "value type",
            ),
            (
                {
                    "id": "c.v",
                    "title": "T",
                    "type": "registry",
                    "hive": "HKCU",
                    "key": "K",
                    "name": "N",
                    "value": {"type": "choice"},
                },
                "options",
            ),
            (
                {
                    "id": "c.v",
                    "title": "T",
                    "type": "registry",
                    "hive": "HKCU",
                    "key": "K",
                    "name": "N",
                    "value": {"type": "bool", "on": 1.5},
                },
                "raw values",
            ),
            (
                {
                    "id": "c.v",
                    "title": "T",
                    "type": "json_file",
                    "path": "p",
                    "pointer": [],
                    "value": {"type": "bool"},
                },
                "non-empty",
            ),
            (
                {
                    "id": "c.v",
                    "title": "T",
                    "type": "json_file",
                    "path": "p",
                    "pointer": 5,
                    "value": {"type": "bool"},
                },
                "pointer",
            ),
        ],
    )
    def test_errors(self, entry: object, message: str) -> None:
        """Malformed custom entries raise CatalogError."""
        with pytest.raises(CatalogError, match=message):
            CustomSettingFactory().build(entry)

    def test_build_all_collects_every_problem(self) -> None:
        """Build all collects every problem."""
        with pytest.raises(CatalogError) as excinfo:
            CustomSettingFactory().build_all(
                [
                    {"id": "c.a", "type": "x"},
                    "bad",
                    {
                        "id": "BAD",
                        "title": "T",
                        "type": "registry",
                        "hive": "HKCU",
                        "key": "K",
                        "name": "N",
                        "value": {"type": "bool"},
                    },
                ]
            )
        text = str(excinfo.value)
        assert "custom_settings[c.a]" in text
        assert "custom_settings[1]" in text
        assert "custom_settings[BAD]" in text

    def test_build_all_edge_cases(self) -> None:
        """Build all edge cases."""
        assert CustomSettingFactory().build_all(None) == []
        with pytest.raises(CatalogError, match="must be a list"):
            CustomSettingFactory().build_all({})

    def test_bad_hive(self) -> None:
        """An unknown hive raises CatalogError."""
        with pytest.raises(CatalogError):
            CustomSettingFactory().build_all(
                [
                    {
                        "id": "c.v",
                        "title": "T",
                        "type": "registry",
                        "hive": "HKXX",
                        "key": "K",
                        "name": "N",
                        "value": {"type": "bool"},
                    }
                ]
            )

    def test_ref(self) -> None:
        """A custom registry setting targets the configured value."""
        setting = CustomSettingFactory().build(
            {
                "id": "c.v",
                "title": "T",
                "type": "registry",
                "hive": "HKCU",
                "key": "K",
                "name": "N",
                "value": {"type": "bool"},
            }
        )
        assert isinstance(setting, RegistrySetting)
        assert setting.ref == RegistryRef(Hive.HKCU, "K", "N")
