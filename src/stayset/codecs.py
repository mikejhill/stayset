"""Codecs translate between user-facing values and raw stored values."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import override

from stayset.values import (
    BoolSpec,
    ChoiceSpec,
    IntSpec,
    Scalar,
    StringSpec,
    ValueSpec,
)

type Raw = int | str


class Codec(ABC):
    """Two-way mapping between a user value and the raw value a backend stores.

    ``encode`` returns ``None`` when the raw value should be removed.
    ``decode`` returns ``None`` when the raw value is not recognised.
    """

    @property
    @abstractmethod
    def spec(self) -> ValueSpec:
        """The value spec user values must satisfy."""

    @abstractmethod
    def encode(self, value: Scalar) -> Raw | None:
        """Convert a valid user value to its raw form."""

    @abstractmethod
    def decode(self, raw: Raw) -> Scalar | None:
        """Convert a raw value to its user form, or ``None`` if unrecognised."""

    @property
    def raw_is_text(self) -> bool:
        """Whether raw values are strings (``REG_SZ``) rather than numbers."""
        return False

    @staticmethod
    def same(raw: Raw, expected: Raw) -> bool:
        """Compare raw values; text compares case-insensitively."""
        if isinstance(raw, str) and isinstance(expected, str):
            return raw.lower() == expected.lower()
        if isinstance(raw, str) != isinstance(expected, str):
            return str(raw) == str(expected)
        return raw == expected


@dataclass(frozen=True, slots=True)
class BoolCodec(Codec):
    """Booleans stored as two distinct raw values (``1``/``0`` by default)."""

    on: Raw = 1
    off: Raw | None = 0

    @override
    @property
    def spec(self) -> ValueSpec:
        """Return a :class:`BoolSpec`."""
        return BoolSpec()

    @override
    def encode(self, value: Scalar) -> Raw | None:
        """Map ``True`` to ``on`` and ``False`` to ``off``."""
        return self.on if value is True else self.off

    @override
    def decode(self, raw: Raw) -> Scalar | None:
        """Map raw values back; text comparison is case-insensitive."""
        if self.same(raw, self.on):
            return True
        if self.off is not None and self.same(raw, self.off):
            return False
        return None

    @override
    @property
    def raw_is_text(self) -> bool:
        """True when ``on`` is a string."""
        return isinstance(self.on, str)


@dataclass(frozen=True, slots=True)
class PresenceCodec(Codec):
    """``True`` means the raw value exists (with ``marker``); ``False`` removes it."""

    marker: Raw = ""

    @override
    @property
    def spec(self) -> ValueSpec:
        """Return a :class:`BoolSpec`."""
        return BoolSpec()

    @override
    def encode(self, value: Scalar) -> Raw | None:
        """Write the marker for ``True``; remove for ``False``."""
        return self.marker if value is True else None

    @override
    def decode(self, raw: Raw) -> Scalar | None:
        """Any stored value means ``True``."""
        return True

    @override
    @property
    def raw_is_text(self) -> bool:
        """True when the marker is a string."""
        return isinstance(self.marker, str)


@dataclass(frozen=True, slots=True)
class ChoiceCodec(Codec):
    """Named options stored as distinct raw values."""

    options: Mapping[str, Raw] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Reject empty option maps and raw values that collide case-insensitively."""
        if not self.options:
            raise ValueError("ChoiceCodec needs at least one option")
        raws = [str(raw).lower() for raw in self.options.values()]
        if len(set(raws)) != len(raws):
            raise ValueError(f"ChoiceCodec raw values must be unique: {raws}")

    @override
    @property
    def spec(self) -> ValueSpec:
        """Return a :class:`ChoiceSpec` of the option names."""
        return ChoiceSpec(tuple(self.options))

    @override
    def encode(self, value: Scalar) -> Raw | None:
        """Return the raw value for the named option."""
        return self.options[str(value)]

    @override
    def decode(self, raw: Raw) -> Scalar | None:
        """Return the option name for a raw value."""
        for name, candidate in self.options.items():
            if self.same(raw, candidate):
                return name
        return None

    @override
    @property
    def raw_is_text(self) -> bool:
        """True when option raw values are strings."""
        return all(isinstance(raw, str) for raw in self.options.values())


@dataclass(frozen=True, slots=True)
class IntCodec(Codec):
    """Integers stored as-is."""

    minimum: int = 0
    maximum: int = 0xFFFFFFFF
    unit: str = ""

    @override
    @property
    def spec(self) -> ValueSpec:
        """Return an :class:`IntSpec`."""
        return IntSpec(self.minimum, self.maximum, self.unit)

    @override
    def encode(self, value: Scalar) -> Raw | None:
        """Return the integer unchanged."""
        return int(value)

    @override
    def decode(self, raw: Raw) -> Scalar | None:
        """Accept integers (or numeric text) within range."""
        try:
            number = int(raw)
        except ValueError:
            return None
        return number if self.minimum <= number <= self.maximum else None


@dataclass(frozen=True, slots=True)
class TextCodec(Codec):
    """Strings stored as-is."""

    pattern: str | None = None
    example: str = ""

    @override
    @property
    def spec(self) -> ValueSpec:
        """Return a :class:`StringSpec`."""
        return StringSpec(pattern=self.pattern, example=self.example)

    @override
    def encode(self, value: Scalar) -> Raw | None:
        """Return the text unchanged."""
        return str(value)

    @override
    def decode(self, raw: Raw) -> Scalar | None:
        """Return text values; numbers are not recognised."""
        return raw if isinstance(raw, str) else None

    @override
    @property
    def raw_is_text(self) -> bool:
        """Always true."""
        return True
