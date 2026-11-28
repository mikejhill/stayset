"""Registry-backed settings, including Group Policy values."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TypedDict, Unpack, override

from stayset.backends.registry import (
    Hive,
    RegistryData,
    RegistryRef,
    RegKind,
)
from stayset.codecs import (
    BoolCodec,
    ChoiceCodec,
    Codec,
    IntCodec,
    PresenceCodec,
    Raw,
    TextCodec,
)
from stayset.contract import Context, Setting
from stayset.exceptions import JournalError
from stayset.models import (
    Action,
    Capability,
    Category,
    Mechanism,
    Observation,
    Restart,
    Risk,
    SettingInfo,
)
from stayset.values import Scalar, ValueSpec


@dataclass(frozen=True, slots=True)
class RegistrySetting(Setting):
    """One registry value mapped to a user value through a codec.

    Attributes:
        meta: Descriptive metadata.
        ref: The registry value.
        codec: Maps user values to raw values.
        absent: The effective value Windows uses when the value is missing.
        kind: Registry type to write; inferred from the codec when omitted.
    """

    meta: SettingInfo
    ref: RegistryRef
    codec: Codec
    absent: Scalar | None = None
    kind: RegKind | None = None

    @override
    @property
    def info(self) -> SettingInfo:
        """Descriptive metadata."""
        return self.meta

    @override
    @property
    def spec(self) -> ValueSpec:
        """The codec's value spec."""
        return self.codec.spec

    @override
    @property
    def target(self) -> str:
        """The registry path."""
        return str(self.ref)

    @override
    def registry_refs(self) -> tuple[RegistryRef, ...]:
        """The one value this setting writes."""
        return (self.ref,)

    @override
    def read(self, ctx: Context) -> Observation:
        """Read and decode the registry value."""
        data = ctx.registry.read(self.ref)
        if data is None:
            return Observation(self.absent, present=False)
        if isinstance(data.value, tuple):
            return Observation(None, present=True, raw=list(data.value))
        return Observation(self.codec.decode(data.value), present=True, raw=data.value)

    @override
    def apply(self, ctx: Context, value: Scalar | None) -> None:
        """Encode and write the value, or delete it."""
        raw = None if value is None else self.codec.encode(value)
        if raw is None:
            ctx.registry.delete(self.ref)
            return
        ctx.registry.write(self.ref, RegistryData(self._kind_for(raw), raw))

    @override
    def snapshot(self, ctx: Context) -> object:
        """Store the exact raw registry data so undo is lossless."""
        data = ctx.registry.read(self.ref)
        return None if data is None else data.to_json()

    @override
    def restore(self, ctx: Context, snapshot: object) -> None:
        """Write back raw data captured by :meth:`snapshot`."""
        if snapshot is None:
            ctx.registry.delete(self.ref)
            return
        try:
            ctx.registry.write(self.ref, RegistryData.from_json(snapshot))
        except (TypeError, ValueError) as err:
            raise JournalError(f"{self.id}: {err}") from err

    def _kind_for(self, raw: Raw) -> RegKind:
        """Return the registry type to write for a raw value."""
        if self.kind is not None:
            return self.kind
        return RegKind.SZ if isinstance(raw, str) else RegKind.DWORD


class MultiValueRegistrySetting(Setting):
    """Base for settings spread over several registry values.

    Subclasses list the values in :attr:`refs`; undo snapshots and the
    displayed target come for free.
    """

    @property
    @abstractmethod
    def refs(self) -> list[RegistryRef]:
        """Every registry value this setting reads or writes."""

    @override
    @property
    def target(self) -> str:
        """All registry paths involved."""
        return "; ".join(str(ref) for ref in self.refs)

    @override
    def registry_refs(self) -> tuple[RegistryRef, ...]:
        """Every value this setting writes."""
        return tuple(self.refs)

    def read_all(self, ctx: Context) -> dict[str, RegistryData | None]:
        """Read every involved value, keyed by its path."""
        return {str(ref): ctx.registry.read(ref) for ref in self.refs}

    def delete_all(self, ctx: Context) -> None:
        """Remove every involved value."""
        for ref in self.refs:
            ctx.registry.delete(ref)

    @override
    def snapshot(self, ctx: Context) -> object:
        """Raw data of every involved value."""
        return {
            key: None if data is None else data.to_json()
            for key, data in self.read_all(ctx).items()
        }

    @override
    def restore(self, ctx: Context, snapshot: object) -> None:
        """Write back every involved value."""
        if not isinstance(snapshot, dict):
            raise JournalError(f"{self.id}: unexpected snapshot {snapshot!r}")
        for ref in self.refs:
            saved = snapshot.get(str(ref))
            if saved is None:
                ctx.registry.delete(ref)
                continue
            try:
                ctx.registry.write(ref, RegistryData.from_json(saved))
            except (TypeError, ValueError) as err:
                raise JournalError(f"{self.id}: {err}") from err


@dataclass(frozen=True, slots=True)
class RegistryBundleSetting(MultiValueRegistrySetting):
    """A value made of several registry values that change together.

    ``variants`` maps each user value to the registry data it requires; a
    ``None`` entry means "this value must be absent".
    """

    meta: SettingInfo
    value_spec: ValueSpec
    variants: Mapping[Scalar, Mapping[RegistryRef, RegistryData | None]]
    absent: Scalar | None = None

    def __post_init__(self) -> None:
        """Check every variant key is a valid value."""
        for value in self.variants:
            problems = self.value_spec.validate(value)
            if problems:
                raise ValueError(f"{self.meta.id}: variant {value!r}: {problems}")

    @override
    @property
    def info(self) -> SettingInfo:
        """Descriptive metadata."""
        return self.meta

    @override
    @property
    def spec(self) -> ValueSpec:
        """The declared value spec."""
        return self.value_spec

    @override
    @property
    def refs(self) -> list[RegistryRef]:
        """Every registry value any variant touches, in a stable order."""
        seen: dict[str, RegistryRef] = {}
        for mapping in self.variants.values():
            for ref in mapping:
                seen.setdefault(str(ref), ref)
        return list(seen.values())

    @override
    def read(self, ctx: Context) -> Observation:
        """Find the variant whose values all match."""
        current = self.read_all(ctx)
        raw = {key: None if d is None else d.value for key, d in current.items()}
        if all(data is None for data in current.values()):
            return Observation(self.absent, present=False, raw=raw)
        for value, mapping in self.variants.items():
            if all(self._same(current[str(r)], d) for r, d in mapping.items()):
                return Observation(value, present=True, raw=raw)
        return Observation(None, present=True, raw=raw)

    @override
    def apply(self, ctx: Context, value: Scalar | None) -> None:
        """Write the variant's values, or remove all of them."""
        if value is None:
            self.delete_all(ctx)
            return
        for ref, data in self.variants[value].items():
            if data is None:
                ctx.registry.delete(ref)
            else:
                ctx.registry.write(ref, data)

    @staticmethod
    def _same(actual: RegistryData | None, expected: RegistryData | None) -> bool:
        """Compare registry data, ignoring case for strings."""
        if actual is None or expected is None:
            return actual is expected
        if isinstance(actual.value, str) and isinstance(expected.value, str):
            return actual.value.lower() == expected.value.lower()
        return actual.value == expected.value


class InfoExtras(TypedDict, total=False):
    """Optional :class:`SettingInfo` fields accepted by :class:`RegistryGroup`."""

    recommended: Scalar | None
    details: str
    risk: Risk
    restart: Restart
    requires_admin: bool
    tags: tuple[str, ...]
    references: tuple[str, ...]
    app: str | None
    undocumented: bool
    actions: tuple[Action, ...]


@dataclass(frozen=True, slots=True)
class RegistryGroup:
    """Builds registry settings that share a key, category, and app.

    Settings under ``Policies`` keys are treated as Group Policy and need
    administrator rights (even under HKCU, whose Policies key is protected).
    """

    category: Category
    hive: Hive
    key: str
    app: str | None = None
    restart: Restart = Restart.NONE
    tags: tuple[str, ...] = ()
    references: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_policy(self) -> bool:
        """Whether this key is a Group Policy key."""
        return "\\policies\\" in f"\\{self.key.lower()}\\"

    def ref(self, name: str, subkey: str | None = None) -> RegistryRef:
        """Address a value in this group's key (or a subkey of it)."""
        key = self.key if subkey is None else f"{self.key}\\{subkey}"
        return RegistryRef(self.hive, key, name)

    def boolean(  # noqa: PLR0913 - declarative builder
        self,
        setting_id: str,
        name: str,
        title: str,
        summary: str,
        *,
        on: Raw = 1,
        off: Raw | None = 0,
        absent: bool | None = None,
        subkey: str | None = None,
        **extra: Unpack[InfoExtras],
    ) -> RegistrySetting:
        """An on/off value."""
        codec = BoolCodec(on, off)
        return self._make(
            self.info(setting_id, title, summary, extra),
            self.ref(name, subkey),
            codec,
            absent=absent,
        )

    def presence(  # noqa: PLR0913 - declarative builder
        self,
        setting_id: str,
        name: str,
        title: str,
        summary: str,
        *,
        marker: Raw = "",
        subkey: str | None = None,
        **extra: Unpack[InfoExtras],
    ) -> RegistrySetting:
        """True when a value exists at all (e.g. a COM override)."""
        codec = PresenceCodec(marker)
        return self._make(
            self.info(setting_id, title, summary, extra),
            self.ref(name, subkey),
            codec,
            absent=False,
        )

    def choice(  # noqa: PLR0913 - declarative builder
        self,
        setting_id: str,
        name: str,
        title: str,
        summary: str,
        options: Mapping[str, Raw],
        *,
        absent: str | None = None,
        subkey: str | None = None,
        **extra: Unpack[InfoExtras],
    ) -> RegistrySetting:
        """One of several named raw values."""
        codec = ChoiceCodec(dict(options))
        return self._make(
            self.info(setting_id, title, summary, extra),
            self.ref(name, subkey),
            codec,
            absent=absent,
        )

    def integer(  # noqa: PLR0913 - declarative builder
        self,
        setting_id: str,
        name: str,
        title: str,
        summary: str,
        *,
        minimum: int,
        maximum: int,
        unit: str = "",
        absent: int | None = None,
        subkey: str | None = None,
        **extra: Unpack[InfoExtras],
    ) -> RegistrySetting:
        """A bounded number."""
        codec = IntCodec(minimum, maximum, unit)
        return self._make(
            self.info(setting_id, title, summary, extra),
            self.ref(name, subkey),
            codec,
            absent=absent,
        )

    def text(  # noqa: PLR0913 - declarative builder
        self,
        setting_id: str,
        name: str,
        title: str,
        summary: str,
        *,
        pattern: str | None = None,
        example: str = "",
        subkey: str | None = None,
        **extra: Unpack[InfoExtras],
    ) -> RegistrySetting:
        """A string value."""
        codec = TextCodec(pattern, example)
        return self._make(
            self.info(setting_id, title, summary, extra),
            self.ref(name, subkey),
            codec,
            absent=None,
        )

    def info(
        self,
        setting_id: str,
        title: str,
        summary: str,
        extra: InfoExtras,
        *,
        policy: bool | None = None,
    ) -> SettingInfo:
        """Build :class:`SettingInfo` with this group's defaults."""
        is_policy = self.is_policy if policy is None else policy
        return SettingInfo(
            id=setting_id,
            title=title,
            summary=summary,
            category=self.category,
            mechanism=Mechanism.POLICY if is_policy else Mechanism.REGISTRY,
            requires=frozenset({Capability.REGISTRY}),
            app=extra.get("app", self.app),
            requires_admin=extra.get(
                "requires_admin", self.hive.needs_admin or is_policy
            ),
            restart=extra.get("restart", self.restart),
            risk=extra.get("risk", Risk.LOW),
            recommended=extra.get("recommended"),
            details=extra.get("details", ""),
            tags=(*self.tags, *extra.get("tags", ())),
            references=(*self.references, *extra.get("references", ())),
            undocumented=extra.get("undocumented", False),
            actions=extra.get("actions", ()),
        )

    def _make(
        self,
        info: SettingInfo,
        ref: RegistryRef,
        codec: Codec,
        *,
        absent: Scalar | None,
    ) -> RegistrySetting:
        """Assemble a registry setting from its parts."""
        return RegistrySetting(info, ref, codec, absent)
