"""Settings stored inside application JSON(C) files and git config."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import override

from stayset.backends.files import MISSING, JsonDocument
from stayset.codecs import Codec
from stayset.contract import Context, Setting
from stayset.exceptions import BackendError, JournalError, UnsupportedError
from stayset.models import Observation, SettingInfo
from stayset.values import Scalar, ValueSpec


@dataclass(frozen=True, slots=True)
class JsonFileSetting(Setting):
    """A value inside an application's JSON settings file.

    Attributes:
        meta: Descriptive metadata.
        path: Path template; ``~`` and ``{ENV_VAR}`` are expanded.
        pointer: Keys from the document root to the value.
        value_spec: The shape of acceptable values.
        absent: The application's default when the key is missing.
    """

    meta: SettingInfo
    path: str
    pointer: tuple[str, ...]
    value_spec: ValueSpec
    absent: Scalar | None = None

    def __post_init__(self) -> None:
        """Reject an empty JSON pointer."""
        if not self.pointer:
            raise ValueError(f"{self.meta.id}: pointer must not be empty")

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
    def target(self) -> str:
        """File and key path."""
        return f"{self.path} :: {' > '.join(self.pointer)}"

    @override
    def files(self, ctx: Context) -> tuple[Path, ...]:
        """The settings file, when its path resolves here."""
        try:
            return (ctx.environment.expand(self.path),)
        except UnsupportedError:
            return ()

    @override
    def unsupported_reason(self, ctx: Context) -> str | None:
        """Also unsupported when the path cannot be resolved."""
        # Explicit super(): slots=True rebuilds the class, breaking zero-arg super()
        reason = super(JsonFileSetting, self).unsupported_reason(ctx)
        if reason is not None:
            return reason
        try:
            ctx.environment.expand(self.path)
        except UnsupportedError as err:
            return str(err)
        return None

    @override
    def read(self, ctx: Context) -> Observation:
        """Read the value at the pointer."""
        raw = self._document(ctx).get(self.pointer)
        if raw is MISSING:
            return Observation(self.absent, present=False)
        if isinstance(raw, bool | int | str) and not self.spec.validate(raw):
            return Observation(raw, present=True, raw=raw)
        return Observation(None, present=True, raw=raw)

    @override
    def apply(self, ctx: Context, value: Scalar | None) -> None:
        """Write the value, or remove the key."""
        self._document(ctx).set(self.pointer, MISSING if value is None else value)

    @override
    def snapshot(self, ctx: Context) -> object:
        """The raw JSON value, wrapped to tell 'missing' from ``null``."""
        raw = self._document(ctx).get(self.pointer)
        return {"present": False} if raw is MISSING else {"present": True, "raw": raw}

    @override
    def restore(self, ctx: Context, snapshot: object) -> None:
        """Put the raw JSON value back."""
        if not isinstance(snapshot, dict):
            raise JournalError(f"{self.id}: unexpected snapshot {snapshot!r}")
        raw = snapshot.get("raw") if snapshot.get("present") else MISSING
        self._document(ctx).set(self.pointer, raw)

    def _document(self, ctx: Context) -> JsonDocument:
        """Open the setting's JSON file, expanding environment variables."""
        return JsonDocument(ctx.environment.expand(self.path))


@dataclass(frozen=True, slots=True)
class GitConfigSetting(Setting):
    """A ``git config --global`` value."""

    meta: SettingInfo
    key: str
    codec: Codec
    absent: Scalar | None = None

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
        """The git config key."""
        return f"git config --global {self.key}"

    @override
    def read(self, ctx: Context) -> Observation:
        """Run ``git config --global --get``."""
        raw = self._get(ctx)
        if raw is None:
            return Observation(self.absent, present=False)
        return Observation(self.codec.decode(raw), present=True, raw=raw)

    @override
    def apply(self, ctx: Context, value: Scalar | None) -> None:
        """Set or unset the key."""
        raw = None if value is None else self.codec.encode(value)
        self._set(ctx, None if raw is None else str(raw))

    @override
    def snapshot(self, ctx: Context) -> object:
        """The raw string, or ``None``."""
        return self._get(ctx)

    @override
    def restore(self, ctx: Context, snapshot: object) -> None:
        """Put the raw string back."""
        if snapshot is not None and not isinstance(snapshot, str):
            raise JournalError(f"{self.id}: unexpected snapshot {snapshot!r}")
        self._set(ctx, snapshot)

    def _get(self, ctx: Context) -> str | None:
        """Read the global git config value, or None when unset."""
        result = ctx.runner.run(["git", "config", "--global", "--get", self.key])
        if result.returncode == 1:
            return None
        if not result.ok:
            raise BackendError(f"git config {self.key}: {result.stderr.strip()}")
        return result.stdout.strip()

    def _set(self, ctx: Context, raw: str | None) -> None:
        """Set or unset the global git config value."""
        if raw is None:
            result = ctx.runner.run(["git", "config", "--global", "--unset", self.key])
            if result.returncode not in {0, 5}:
                raise BackendError(f"git config {self.key}: {result.stderr.strip()}")
            return
        result = ctx.runner.run(["git", "config", "--global", self.key, raw])
        if not result.ok:
            raise BackendError(f"git config {self.key}: {result.stderr.strip()}")
