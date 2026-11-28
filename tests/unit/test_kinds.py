"""Tests for reusable setting kinds."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stayset.backends.registry import (
    Hive,
    MemoryRegistry,
    RegistryData,
    RegistryRef,
    RegKind,
)
from stayset.backends.system import CommandResult
from stayset.codecs import BoolCodec, ChoiceCodec
from stayset.contract import Context
from stayset.exceptions import BackendError, JournalError
from stayset.kinds.files import GitConfigSetting, JsonFileSetting
from stayset.kinds.registry import (
    RegistryBundleSetting,
    RegistryGroup,
    RegistrySetting,
)
from stayset.models import Capability, Category, Mechanism, Restart, Risk
from stayset.values import BoolSpec, ChoiceSpec, IntSpec
from support.fakes import FakeRunner

pytestmark = pytest.mark.unit

GROUP = RegistryGroup(Category.EXPLORER, Hive.HKCU, "Software\\Test", app="Test")
POLICY = RegistryGroup(Category.BROWSERS, Hive.HKCU, "Software\\Policies\\Vendor")


class TestRegistryGroup:
    """Tests for RegistryGroup."""

    def test_policy_detection(self) -> None:
        """Keys under Policies are Group Policy."""
        assert POLICY.is_policy
        assert not GROUP.is_policy
        assert RegistryGroup(Category.APPS, Hive.HKLM, "SOFTWARE\\Policies").is_policy

    def test_info_defaults(self) -> None:
        """Settings inherit the group's mechanism, rights, and app."""
        user = GROUP.boolean("t.user", "V", "T", "S")
        assert user.info.mechanism is Mechanism.REGISTRY
        assert not user.info.requires_admin
        assert user.info.requires == frozenset({Capability.REGISTRY})
        assert user.info.app == "Test"

    def test_policy_under_hkcu_needs_admin(self) -> None:
        """Policy under HKCU needs admin."""
        setting = POLICY.boolean("t.policy", "V", "T", "S")
        assert setting.info.mechanism is Mechanism.POLICY
        assert setting.info.requires_admin

    def test_extras_override_defaults(self) -> None:
        """Per-setting extras override group defaults."""
        setting = GROUP.choice(
            "t.choice",
            "V",
            "T",
            "S",
            {"a": 1},
            risk=Risk.HIGH,
            restart=Restart.REBOOT,
            requires_admin=True,
            tags=("x",),
            app="Other",
            details="d",
            references=("https://e",),
            recommended="a",
        )
        info = setting.info
        assert (info.risk, info.restart, info.requires_admin) == (
            Risk.HIGH,
            Restart.REBOOT,
            True,
        )
        assert (info.app, info.details, info.recommended) == ("Other", "d", "a")
        assert info.tags == ("x",)
        assert info.references == ("https://e",)

    def test_subkey(self) -> None:
        """Settings can target a subkey of the group's key."""
        setting = GROUP.integer(
            "t.int", "V", "T", "S", minimum=0, maximum=5, subkey="Sub"
        )
        assert setting.ref == RegistryRef(Hive.HKCU, "Software\\Test\\Sub", "V")
        assert setting.spec == IntSpec(0, 5)

    def test_text_and_presence(self) -> None:
        """Text and presence builders produce the right specs."""
        text = GROUP.text("t.text", "V", "T", "S", pattern="a+", example="aa")
        assert text.spec.validate("b")
        presence = GROUP.presence("t.p", "", "T", "S")
        assert presence.absent is False


class TestRegistrySetting:
    """Tests for RegistrySetting."""

    def setting(self) -> RegistrySetting:
        """A boolean setting that reads False when absent."""
        return GROUP.boolean("t.flag", "Flag", "Flag", "A flag", absent=False)

    def test_read_absent_uses_windows_default(self, ctx: Context) -> None:
        """Read absent uses windows default."""
        observation = self.setting().read(ctx)
        assert (observation.value, observation.present) == (False, False)

    def test_apply_and_read(self, ctx: Context, registry: MemoryRegistry) -> None:
        """Applying writes the encoded value, which reads back."""
        setting = self.setting()
        setting.apply(ctx, value=True)
        assert registry.read(setting.ref) == RegistryData(RegKind.DWORD, 1)
        assert setting.read(ctx).value is True
        assert setting.target == "HKCU\\Software\\Test\\Flag"

    def test_apply_none_deletes(self, ctx: Context, registry: MemoryRegistry) -> None:
        """Applying None deletes the value."""
        setting = self.setting()
        setting.apply(ctx, value=True)
        setting.apply(ctx, None)
        assert registry.read(setting.ref) is None

    def test_text_raw_writes_reg_sz(
        self, ctx: Context, registry: MemoryRegistry
    ) -> None:
        """Text raw writes reg sz."""
        setting = GROUP.boolean("t.sz", "V", "T", "S", on="510", off="506")
        setting.apply(ctx, value=False)
        assert registry.read(setting.ref) == RegistryData(RegKind.SZ, "506")

    def test_explicit_kind(self, ctx: Context, registry: MemoryRegistry) -> None:
        """An explicit registry kind is used for writes."""
        ref = RegistryRef(Hive.HKCU, "K", "V")
        setting = RegistrySetting(
            GROUP.info("t.q", "T", "S", {}), ref, BoolCodec(), None, RegKind.QWORD
        )
        setting.apply(ctx, value=True)
        assert registry.read(ref) == RegistryData(RegKind.QWORD, 1)

    def test_unrecognised_raw_values(
        self, ctx: Context, registry: MemoryRegistry
    ) -> None:
        """Unexpected raw values are present but unrecognised."""
        setting = self.setting()
        registry.write(setting.ref, RegistryData(RegKind.DWORD, 7))
        assert not setting.read(ctx).recognised
        registry.write(setting.ref, RegistryData(RegKind.MULTI_SZ, ("a",)))
        observation = setting.read(ctx)
        assert observation.raw == ["a"]
        assert not observation.recognised

    def test_presence_codec_deletes_on_false(
        self, ctx: Context, registry: MemoryRegistry
    ) -> None:
        """Presence codec deletes on false."""
        setting = GROUP.presence("t.p", "", "T", "S", subkey="Inproc")
        setting.apply(ctx, value=True)
        assert registry.read(setting.ref) == RegistryData(RegKind.SZ, "")
        assert setting.read(ctx).value is True
        setting.apply(ctx, value=False)
        assert registry.read(setting.ref) is None
        assert setting.read(ctx).value is False

    def test_snapshot_restore_is_lossless(
        self, ctx: Context, registry: MemoryRegistry
    ) -> None:
        """Snapshot restore is lossless."""
        setting = self.setting()
        registry.write(setting.ref, RegistryData(RegKind.DWORD, 42))
        snapshot = json.loads(json.dumps(setting.snapshot(ctx)))
        setting.apply(ctx, value=True)
        setting.restore(ctx, snapshot)
        assert registry.read(setting.ref) == RegistryData(RegKind.DWORD, 42)

    def test_restore_absent_deletes(
        self, ctx: Context, registry: MemoryRegistry
    ) -> None:
        """Restoring an absent snapshot deletes the value."""
        setting = self.setting()
        snapshot = setting.snapshot(ctx)
        setting.apply(ctx, value=True)
        setting.restore(ctx, snapshot)
        assert registry.read(setting.ref) is None

    def test_restore_rejects_garbage(self, ctx: Context) -> None:
        """Restoring a malformed snapshot raises JournalError."""
        with pytest.raises(JournalError):
            self.setting().restore(ctx, {"kind": "nope"})


class TestRegistryBundleSetting:
    """Tests for RegistryBundleSetting."""

    A = RegistryRef(Hive.HKCU, "K", "A")
    B = RegistryRef(Hive.HKCU, "K", "B")

    def bundle(self) -> RegistryBundleSetting:
        """A two-value bundle with three variants."""
        return RegistryBundleSetting(
            GROUP.info("t.mode", "Mode", "Two values", {}),
            ChoiceSpec(("dark", "light", "mixed")),
            {
                "dark": {
                    self.A: RegistryData(RegKind.DWORD, 0),
                    self.B: RegistryData(RegKind.DWORD, 0),
                },
                "light": {
                    self.A: RegistryData(RegKind.DWORD, 1),
                    self.B: RegistryData(RegKind.DWORD, 1),
                },
                "mixed": {self.A: RegistryData(RegKind.SZ, "X"), self.B: None},
            },
            absent="light",
        )

    def test_variants_must_fit_spec(self) -> None:
        """Variants must fit spec."""
        with pytest.raises(ValueError, match="variant"):
            RegistryBundleSetting(
                GROUP.info("t.bad", "T", "S", {}), BoolSpec(), {"yes": {}}
            )

    def test_read_absent(self, ctx: Context) -> None:
        """An absent bundle reads as its default variant."""
        observation = self.bundle().read(ctx)
        assert (observation.value, observation.present) == ("light", False)

    @pytest.mark.parametrize("value", ["dark", "light", "mixed"])
    def test_apply_each_variant(self, ctx: Context, value: str) -> None:
        """Every variant applies and verifies."""
        bundle = self.bundle()
        bundle.apply(ctx, value)
        assert bundle.read(ctx).value == value
        assert bundle.verify(ctx, value).ok

    def test_text_comparison_ignores_case(
        self, ctx: Context, registry: MemoryRegistry
    ) -> None:
        """Text comparison ignores case."""
        registry.write(self.A, RegistryData(RegKind.SZ, "x"))
        assert self.bundle().read(ctx).value == "mixed"

    def test_partial_state_is_unrecognised(
        self, ctx: Context, registry: MemoryRegistry
    ) -> None:
        """Partial state is unrecognised."""
        registry.write(self.A, RegistryData(RegKind.DWORD, 0))
        registry.write(self.B, RegistryData(RegKind.DWORD, 1))
        assert not self.bundle().read(ctx).recognised

    def test_apply_none_removes_everything(
        self, ctx: Context, registry: MemoryRegistry
    ) -> None:
        """Apply none removes everything."""
        bundle = self.bundle()
        bundle.apply(ctx, "dark")
        bundle.apply(ctx, None)
        assert registry.snapshot() == {}

    def test_snapshot_restore(self, ctx: Context, registry: MemoryRegistry) -> None:
        """Restoring a snapshot puts back every value of the bundle."""
        bundle = self.bundle()
        registry.write(self.A, RegistryData(RegKind.DWORD, 5))
        snapshot = bundle.snapshot(ctx)
        bundle.apply(ctx, "dark")
        bundle.restore(ctx, snapshot)
        assert registry.read(self.A) == RegistryData(RegKind.DWORD, 5)
        assert registry.read(self.B) is None
        assert bundle.target == "HKCU\\K\\A; HKCU\\K\\B"

    @pytest.mark.parametrize("snapshot", ["x", {"HKCU\\K\\A": {"kind": "bad"}}])
    def test_restore_rejects_garbage(self, ctx: Context, snapshot: object) -> None:
        """Restoring a malformed bundle snapshot raises JournalError."""
        with pytest.raises(JournalError):
            self.bundle().restore(ctx, snapshot)


class TestJsonFileSetting:
    """Tests for JsonFileSetting."""

    def setting(self) -> JsonFileSetting:
        """A JSON-file setting at a nested pointer."""
        return JsonFileSetting(
            GROUP.info("t.json", "T", "S", {}),
            "{APPDATA}\\App\\settings.json",
            ("editor", "fontSize"),
            IntSpec(6, 40),
            absent=14,
        )

    def file(self, ctx: Context) -> Path:
        """Return the setting's expanded file path."""
        return ctx.environment.expand("{APPDATA}\\App\\settings.json")

    def test_rejects_empty_pointer(self) -> None:
        """An empty JSON pointer is rejected."""
        with pytest.raises(ValueError, match="pointer"):
            JsonFileSetting(GROUP.info("t.x", "T", "S", {}), "x", (), IntSpec(0, 1))

    def test_absent_file(self, ctx: Context) -> None:
        """A missing file reads as the default."""
        observation = self.setting().read(ctx)
        assert (observation.value, observation.present) == (14, False)

    def test_apply_creates_file(self, ctx: Context) -> None:
        """Applying creates the file and nested objects."""
        setting = self.setting()
        setting.apply(ctx, 16)
        assert json.loads(self.file(ctx).read_text()) == {"editor": {"fontSize": 16}}
        assert setting.verify(ctx, 16).ok

    def test_invalid_stored_value_is_unrecognised(self, ctx: Context) -> None:
        """Invalid stored value is unrecognised."""
        path = self.file(ctx)
        path.parent.mkdir(parents=True)
        path.write_text('{"editor": {"fontSize": "big"}}')
        observation = self.setting().read(ctx)
        assert not observation.recognised
        assert observation.raw == "big"

    def test_remove(self, ctx: Context) -> None:
        """Applying None removes the key."""
        setting = self.setting()
        setting.apply(ctx, 16)
        setting.apply(ctx, None)
        assert json.loads(self.file(ctx).read_text()) == {"editor": {}}

    def test_snapshot_restore(self, ctx: Context) -> None:
        """Restoring snapshots brings back missing and set values."""
        setting = self.setting()
        missing = setting.snapshot(ctx)
        setting.apply(ctx, 20)
        twenty = setting.snapshot(ctx)
        setting.restore(ctx, missing)
        assert setting.read(ctx).present is False
        setting.restore(ctx, twenty)
        assert setting.read(ctx).value == 20
        with pytest.raises(JournalError):
            setting.restore(ctx, "bad")

    def test_unsupported_without_variable(self, ctx: Context) -> None:
        """An undefined path variable makes the setting unsupported."""
        bare = Context(
            ctx.registry,
            ctx.runner,
            ctx.environment.__class__(
                "h", is_windows=True, is_admin=True, home=ctx.environment.home
            ),
            ctx.capabilities,
        )
        assert "APPDATA" in str(self.setting().unsupported_reason(bare))
        assert self.setting().unsupported_reason(ctx) is None
        assert "settings.json :: editor > fontSize" in self.setting().target

    def test_unsupported_without_capability(self, ctx: Context) -> None:
        """A missing capability makes the setting unsupported."""
        setting = JsonFileSetting(
            GROUP.info("t.j2", "T", "S", {}).__class__(
                id="t.j2",
                title="T",
                summary="S",
                category=Category.APPS,
                mechanism=Mechanism.JSON_FILE,
                requires=frozenset({Capability.FILESYSTEM}),
            ),
            "~/x.json",
            ("a",),
            BoolSpec(),
        )
        limited = Context(ctx.registry, ctx.runner, ctx.environment, frozenset())
        assert "filesystem" in str(setting.unsupported_reason(limited))


class TestGitConfigSetting:
    """Tests for GitConfigSetting."""

    def setting(self) -> GitConfigSetting:
        """A git config setting with three choices."""
        return GitConfigSetting(
            GROUP.info("t.git", "T", "S", {}),
            "core.autocrlf",
            ChoiceCodec({"true": "true", "false": "false", "input": "input"}),
        )

    def test_read_unset(self, ctx: Context) -> None:
        """An unset git key reads as not present."""
        assert self.setting().read(ctx).present is False

    def test_apply_and_read(self, ctx: Context, runner: FakeRunner) -> None:
        """Applying sets the global git config, which reads back."""
        setting = self.setting()
        setting.apply(ctx, "input")
        assert runner.git == {"core.autocrlf": "input"}
        assert setting.read(ctx).value == "input"
        assert setting.target == "git config --global core.autocrlf"

    def test_unset(self, ctx: Context, runner: FakeRunner) -> None:
        """Applying None unsets the key, even when it is already unset."""
        setting = self.setting()
        setting.apply(ctx, None)  # unsetting a missing key is fine (exit 5)
        setting.apply(ctx, "true")
        setting.apply(ctx, None)
        assert runner.git == {}

    @pytest.mark.parametrize("operation", ["read", "set", "unset"])
    def test_git_errors(self, ctx: Context, runner: FakeRunner, operation: str) -> None:
        """Git failures raise BackendError with git's message."""
        runner.fail_next = CommandResult(128, "", "fatal: bad config")
        setting = self.setting()
        action = {
            "read": lambda: setting.read(ctx),
            "set": lambda: setting.apply(ctx, "true"),
            "unset": lambda: setting.apply(ctx, None),
        }[operation]
        with pytest.raises(BackendError, match="bad config"):
            action()

    def test_snapshot_restore(self, ctx: Context, runner: FakeRunner) -> None:
        """Restoring snapshots brings back unrecognised and unset values."""
        setting = self.setting()
        runner.git["core.autocrlf"] = "weird"
        snapshot = setting.snapshot(ctx)
        assert not setting.read(ctx).recognised
        setting.apply(ctx, "false")
        setting.restore(ctx, snapshot)
        assert runner.git["core.autocrlf"] == "weird"
        setting.restore(ctx, None)
        assert runner.git == {}
        with pytest.raises(JournalError):
            setting.restore(ctx, 5)
