"""Contract tests run against every built-in setting.

Any new setting added to ``stayset.definitions`` is automatically
held to these rules: valid metadata, a working read/apply/verify round trip
for every representative value, and lossless undo.
"""

from __future__ import annotations

import json

import pytest

from stayset.backends.registry import Hive, RegistryData, RegistryRef, RegKind
from stayset.backends.system import CommandResult
from stayset.catalog import CatalogLoader
from stayset.contract import Context, Setting
from stayset.definitions.system import HibernationSetting
from stayset.definitions.windows_update import ActiveHoursSetting
from stayset.exceptions import BackendError, JournalError
from stayset.kinds.packages import AppxPackageSetting
from stayset.models import Capability, Mechanism, Risk
from stayset.values import (
    BoolSpec,
    ChoiceSpec,
    IntSpec,
    Scalar,
    StringSpec,
)
from support.fakes import FakeRunner

pytestmark = pytest.mark.unit

CATALOG = CatalogLoader().load()
SETTINGS = list(CATALOG)
IDS = [s.id for s in SETTINGS]


class Samples:
    """Value and context helpers for definition tests."""

    @staticmethod
    def sample_values(setting: Setting) -> list[Scalar]:
        """Return valid values that exercise every option of a setting."""
        spec = setting.spec
        if isinstance(spec, BoolSpec):
            return [True, False]
        if isinstance(spec, ChoiceSpec):
            return list(spec.choices)
        if isinstance(spec, IntSpec):
            return [spec.minimum, spec.maximum, (spec.minimum + spec.maximum) // 2]
        if isinstance(spec, StringSpec):
            assert spec.example, f"{setting.id}: string settings need an example"
            return [spec.example]
        raise AssertionError(f"{setting.id}: unknown spec {spec!r}")

    @staticmethod
    def hibernation_aware(ctx: Context, setting: Setting) -> None:
        """Mirror powercfg's effect into the registry, like Windows does."""
        if isinstance(setting, HibernationSetting):
            runner = ctx.runner
            assert isinstance(runner, FakeRunner)
            if runner.hibernate is not None:
                ctx.registry.write(
                    setting.ref, RegistryData(RegKind.DWORD, int(runner.hibernate))
                )


class TestCatalogIntegrity:
    """Tests for CatalogIntegrity."""

    def test_has_a_broad_catalog(self) -> None:
        """Has a broad catalog."""
        assert len(SETTINGS) >= 70
        areas = {s.id.split(".")[0] for s in SETTINGS}
        assert {
            "edge",
            "chrome",
            "firefox",
            "explorer",
            "privacy",
            "security",
            "windows_update",
            "git",
            "terminal",
            "vscode",
        } <= areas

    def test_covers_every_mechanism(self) -> None:
        """The built-in catalog uses every mechanism."""
        # Shell settings are built from the machine's inventory, not shipped.
        assert {s.info.mechanism for s in SETTINGS} == set(Mechanism) - {
            Mechanism.SHELL
        }

    @pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
    def test_metadata(self, setting: Setting) -> None:
        """Every built-in setting has well-formed metadata."""
        info = setting.info
        assert info.title[0].isupper(), "titles start with a capital"
        assert info.summary.endswith("."), "summaries are sentences"
        assert len(info.summary) <= 90, "summaries fit on one line"
        assert setting.target, "every setting says where it lives"
        assert info.requires, "every setting declares the capabilities it needs"
        for url in info.references:
            assert url.startswith("https://")

    @pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
    def test_recommended_value_is_valid(self, setting: Setting) -> None:
        """Recommended value is valid."""
        if setting.info.recommended is not None:
            assert setting.validate(setting.info.recommended) == []

    @pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
    def test_schema_fragment_is_json(self, setting: Setting) -> None:
        """Schema fragment is JSON."""
        json.dumps(setting.spec.to_dict())

    @pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
    def test_hklm_and_policies_need_admin(self, setting: Setting) -> None:
        """HKLM and policies need admin."""
        target = setting.target
        if target.startswith("HKLM") or "\\Policies\\" in target:
            assert setting.info.requires_admin


class TestRoundTrip:
    """Tests for RoundTrip."""

    @pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
    def test_every_value_applies_and_verifies(
        self, ctx: Context, setting: Setting
    ) -> None:
        """Every value applies and verifies."""
        assert setting.unsupported_reason(ctx) is None
        for value in Samples.sample_values(setting):
            assert setting.validate(value) == [], value
            setting.apply(ctx, value)
            Samples.hibernation_aware(ctx, setting)
            check = setting.verify(ctx, value)
            assert check.ok, f"{setting.id}={value!r} read back {check.observation}"

    @pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
    def test_undo_restores_original_state(self, ctx: Context, setting: Setting) -> None:
        """Undo restores original state, or explains why it cannot."""
        before = setting.read(ctx)
        snapshot = json.loads(json.dumps(setting.snapshot(ctx)))
        setting.apply(ctx, Samples.sample_values(setting)[-1])
        Samples.hibernation_aware(ctx, setting)
        if not setting.info.reversible:
            with pytest.raises(JournalError, match="cannot be undone") as excinfo:
                setting.restore(ctx, snapshot)
            assert setting.info.recovery in str(excinfo.value), (
                f"undo error should carry the recovery text, got {excinfo.value}"
            )
            return
        setting.restore(ctx, snapshot)
        if isinstance(setting, HibernationSetting):
            return  # restore goes through powercfg; covered separately
        assert setting.read(ctx) == before

    @pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
    def test_remove_returns_to_not_present(
        self, ctx: Context, setting: Setting
    ) -> None:
        """Remove returns to not present."""
        if isinstance(setting, HibernationSetting):
            return  # cannot be "removed"; None means default (on)
        setting.apply(ctx, Samples.sample_values(setting)[0])
        setting.apply(ctx, None)
        assert not setting.read(ctx).present
        assert setting.verify(ctx, None).ok

    @pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
    def test_unsupported_without_capabilities(
        self, ctx: Context, setting: Setting
    ) -> None:
        """Settings report unsupported when their capabilities are missing."""
        bare = Context(ctx.registry, ctx.runner, ctx.environment, frozenset())
        assert setting.unsupported_reason(bare) is not None


class TestSafetyMetadata:
    """Contract rules from philosophy P2-P4 for every built-in setting."""

    @pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
    def test_irreversible_settings_explain_recovery(self, setting: Setting) -> None:
        """Irreversible settings carry high risk and a recovery sentence."""
        info = setting.info
        if info.reversible:
            assert info.recovery == "", f"{info.id}: recovery only for irreversible"
            return
        assert info.risk is Risk.HIGH, f"{info.id}: irreversible must be HIGH risk"
        assert info.recovery.endswith("."), f"{info.id}: recovery is a sentence"

    @pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
    def test_undocumented_settings_say_so_in_details(self, setting: Setting) -> None:
        """Undocumented settings warn about it in their details text."""
        if setting.info.undocumented:
            assert "Undocumented" in setting.info.details, (
                f"{setting.id}: details must start a sentence with 'Undocumented'"
            )

    @pytest.mark.parametrize("setting", SETTINGS, ids=IDS)
    def test_never_touches_ai_platform_components(self, setting: Setting) -> None:
        """No setting targets the Windows AI fabric service or AI component packages."""
        target = setting.target.lower()
        actions = " ".join(a.target.lower() for a in setting.info.actions)
        for forbidden in ("wsaifabricsvc", "microsoftwindows.client.ai", "aix"):
            assert forbidden not in target, f"{setting.id} targets {setting.target}"
            assert forbidden not in actions, f"{setting.id} acts on {actions}"

    def test_only_bing_search_is_removable(self) -> None:
        """The only AppX package any setting removes is Microsoft.BingSearch."""
        removable = {s.package for s in SETTINGS if isinstance(s, AppxPackageSetting)}
        assert removable == {"Microsoft.BingSearch"}, f"got {removable}"


class TestWindowsUpdateComposites:
    """Tests for WindowsUpdateComposites."""

    def defer(self) -> Setting:
        """The feature-update deferral setting."""
        return CATALOG.get("windows_update.defer_feature_days")

    def test_deferral_writes_flag_and_days(self, ctx: Context) -> None:
        """Deferral writes flag and days."""
        self.defer().apply(ctx, 30)
        base = "SOFTWARE\\Policies\\Microsoft\\Windows\\WindowsUpdate"
        flag = ctx.registry.read(RegistryRef(Hive.HKLM, base, "DeferFeatureUpdates"))
        assert flag == RegistryData(RegKind.DWORD, 1)

    @pytest.mark.parametrize(
        ("flag", "days"),
        [(0, 30), (1, None), (None, 30), (1, 999)],
    )
    def test_deferral_half_configured_is_unrecognised(
        self, ctx: Context, flag: int | None, days: int | None
    ) -> None:
        """Deferral half configured is unrecognised."""
        base = "SOFTWARE\\Policies\\Microsoft\\Windows\\WindowsUpdate"
        if flag is not None:
            ctx.registry.write(
                RegistryRef(Hive.HKLM, base, "DeferFeatureUpdates"),
                RegistryData(RegKind.DWORD, flag),
            )
        if days is not None:
            ctx.registry.write(
                RegistryRef(Hive.HKLM, base, "DeferFeatureUpdatesPeriodInDays"),
                RegistryData(RegKind.DWORD, days),
            )
        observation = self.defer().read(ctx)
        assert observation.present
        assert not observation.recognised

    @pytest.mark.parametrize(
        ("value", "problem"),
        [
            ("8-23", None),
            ("22-6", None),
            ("0-18", None),
            ("8-8", "differ"),
            ("8-24", "between 0 and 23"),
            ("0-19", "18"),
            ("8to23", "format"),
            (8, "text"),
        ],
    )
    def test_active_hours_validation(self, value: object, problem: str | None) -> None:
        """Active hours accept valid ranges and explain invalid ones."""
        setting = CATALOG.get("windows_update.active_hours")
        problems = setting.validate(value)
        if problem is None:
            assert problems == []
        else:
            assert problem in " ".join(problems)

    def test_active_hours_apply_rejects_bad_value(self, ctx: Context) -> None:
        """Active hours apply rejects bad value."""
        setting = CATALOG.get("windows_update.active_hours")
        assert isinstance(setting, ActiveHoursSetting)
        with pytest.raises(ValueError, match="Invalid"):
            setting.apply(ctx, "nope")

    def test_active_hours_partial_is_unrecognised(self, ctx: Context) -> None:
        """Active hours partial is unrecognised."""
        setting = CATALOG.get("windows_update.active_hours")
        assert isinstance(setting, ActiveHoursSetting)
        ctx.registry.write(setting.start, RegistryData(RegKind.DWORD, 8))
        assert not setting.read(ctx).recognised


class TestHibernation:
    """Tests for Hibernation."""

    def setting(self) -> HibernationSetting:
        """The hibernation setting."""
        setting = CATALOG.get("system.hibernation")
        assert isinstance(setting, HibernationSetting)
        return setting

    def test_runs_powercfg(self, ctx: Context, runner: FakeRunner) -> None:
        """Hibernation is applied with powercfg; None restores it."""
        self.setting().apply(ctx, value=False)
        self.setting().apply(ctx, None)
        assert runner.calls == [
            ["powercfg", "/hibernate", "off"],
            ["powercfg", "/hibernate", "on"],
        ]

    def test_failure_is_reported(self, ctx: Context, runner: FakeRunner) -> None:
        """A failing powercfg raises BackendError with its message."""
        runner.fail_next = CommandResult(1, "", "Access denied")
        with pytest.raises(BackendError, match="Access denied"):
            self.setting().apply(ctx, value=False)

    def test_reads_registry(self, ctx: Context) -> None:
        """Hibernation state is read from the registry."""
        setting = self.setting()
        assert setting.read(ctx).value is True
        ctx.registry.write(setting.ref, RegistryData(RegKind.DWORD, 0))
        assert setting.read(ctx).value is False
        ctx.registry.write(setting.ref, RegistryData(RegKind.DWORD, 3))
        assert not setting.read(ctx).recognised

    def test_requires_powercfg(self) -> None:
        """Hibernation declares that it needs powercfg."""
        assert Capability.POWERCFG in self.setting().info.requires
