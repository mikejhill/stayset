"""Value specifications: the typed shape a setting's desired value must have."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar, override

from stayset.exceptions import InvalidValueError

type Scalar = bool | int | str
type JsonObject = dict[str, object]

_TRUE_WORDS = frozenset({"true", "on", "yes", "1", "enable", "enabled"})
_FALSE_WORDS = frozenset({"false", "off", "no", "0", "disable", "disabled"})


class JsonShape:
    """Narrows parsed (untyped) JSON values to typed containers."""

    @staticmethod
    def as_object(value: object) -> JsonObject | None:
        """Return a JSON object with string keys, or None for any other value."""
        if not isinstance(value, dict):
            return None
        result: JsonObject = {str(key): item for key, item in value.items()}
        return result

    @staticmethod
    def as_list(value: object) -> list[object] | None:
        """Return a JSON array as a list, or None for any other value."""
        if not isinstance(value, list):
            return None
        result: list[object] = list(value)
        return result


class ValueSpec(ABC):
    """Describes, validates, and parses the user-facing value of a setting."""

    kind: ClassVar[str]

    @abstractmethod
    def validate(self, value: object) -> list[str]:
        """Return human-readable problems with ``value``; empty when valid."""

    @abstractmethod
    def json_schema(self) -> JsonObject:
        """Return a JSON Schema fragment describing accepted values."""

    @abstractmethod
    def parse(self, text: str) -> Scalar:
        """Parse command-line text into a value.

        Raises:
            InvalidValueError: If the text cannot be parsed or fails validation.
        """

    @abstractmethod
    def describe(self) -> str:
        """Return a short human description, e.g. ``one of: left, center``."""

    def to_dict(self) -> JsonObject:
        """Serialize the spec for the UI and ``--json`` output."""
        return {"kind": self.kind, "describe": self.describe(), **self.json_schema()}

    def _checked(self, value: Scalar) -> Scalar:
        """Return the value, raising InvalidValueError if it is invalid."""
        problems = self.validate(value)
        if problems:
            raise InvalidValueError("; ".join(problems))
        return value


@dataclass(frozen=True, slots=True)
class BoolSpec(ValueSpec):
    """A true/false value."""

    kind: ClassVar[str] = "bool"

    @override
    def validate(self, value: object) -> list[str]:
        """Accept only JSON booleans."""
        if isinstance(value, bool):
            return []
        return [f"expected true or false, got {value!r}"]

    @override
    def json_schema(self) -> JsonObject:
        """Return ``{"type": "boolean"}``."""
        return {"type": "boolean"}

    @override
    def parse(self, text: str) -> Scalar:
        """Parse words like ``on``/``off``/``true``/``false``."""
        word = text.strip().lower()
        if word in _TRUE_WORDS:
            return True
        if word in _FALSE_WORDS:
            return False
        raise InvalidValueError(f"expected true or false, got {text!r}")

    @override
    def describe(self) -> str:
        """Return ``true | false``."""
        return "true | false"


@dataclass(frozen=True, slots=True)
class ChoiceSpec(ValueSpec):
    """One of a fixed set of named options."""

    choices: tuple[str, ...]
    kind: ClassVar[str] = "choice"

    def __post_init__(self) -> None:
        """Reject empty or duplicate choices."""
        if not self.choices:
            raise ValueError("ChoiceSpec needs at least one choice")
        if len(set(self.choices)) != len(self.choices):
            raise ValueError(f"ChoiceSpec choices must be unique: {self.choices}")

    @override
    def validate(self, value: object) -> list[str]:
        """Accept only one of the declared choices."""
        if isinstance(value, str) and value in self.choices:
            return []
        return [f"expected one of {', '.join(self.choices)}; got {value!r}"]

    @override
    def json_schema(self) -> JsonObject:
        """Return an ``enum`` schema."""
        return {"type": "string", "enum": list(self.choices)}

    @override
    def parse(self, text: str) -> Scalar:
        """Match a choice case-insensitively."""
        lowered = text.strip().lower()
        for choice in self.choices:
            if choice.lower() == lowered:
                return choice
        raise InvalidValueError(
            f"expected one of {', '.join(self.choices)}; got {text!r}"
        )

    @override
    def describe(self) -> str:
        """Return the choices separated by bars."""
        return " | ".join(self.choices)


@dataclass(frozen=True, slots=True)
class IntSpec(ValueSpec):
    """An integer within an inclusive range."""

    minimum: int
    maximum: int
    unit: str = ""
    kind: ClassVar[str] = "int"

    def __post_init__(self) -> None:
        """Reject a minimum above the maximum."""
        if self.minimum > self.maximum:
            raise ValueError(f"IntSpec minimum {self.minimum} > {self.maximum}")

    @override
    def validate(self, value: object) -> list[str]:
        """Accept integers (not booleans) within range."""
        if isinstance(value, bool) or not isinstance(value, int):
            return [f"expected an integer, got {value!r}"]
        if value < self.minimum or value > self.maximum:
            return [f"expected {self.minimum}..{self.maximum}{self._unit}, got {value}"]
        return []

    @override
    def json_schema(self) -> JsonObject:
        """Return an integer schema with bounds."""
        return {"type": "integer", "minimum": self.minimum, "maximum": self.maximum}

    @override
    def parse(self, text: str) -> Scalar:
        """Parse a base-10 integer."""
        try:
            number = int(text.strip(), 10)
        except ValueError as err:
            raise InvalidValueError(f"expected an integer, got {text!r}") from err
        return self._checked(number)

    @override
    def describe(self) -> str:
        """Return the range, e.g. ``0..30 days``."""
        return f"{self.minimum}..{self.maximum}{self._unit}"

    @property
    def _unit(self) -> str:
        """Return the unit with a leading space, or nothing."""
        return f" {self.unit}" if self.unit else ""


@dataclass(frozen=True, slots=True)
class StringSpec(ValueSpec):
    """Free text, optionally constrained by a regular expression."""

    pattern: str | None = None
    max_length: int = 1024
    example: str = ""
    kind: ClassVar[str] = "string"

    @override
    def validate(self, value: object) -> list[str]:
        """Accept strings matching the pattern and length limit."""
        if not isinstance(value, str):
            return [f"expected text, got {value!r}"]
        if len(value) > self.max_length:
            return [f"text longer than {self.max_length} characters"]
        if self.pattern is not None and re.fullmatch(self.pattern, value) is None:
            hint = f" (e.g. {self.example})" if self.example else ""
            return [f"{value!r} does not match the expected format{hint}"]
        return []

    @override
    def json_schema(self) -> JsonObject:
        """Return a string schema with optional pattern."""
        schema: JsonObject = {"type": "string", "maxLength": self.max_length}
        if self.pattern is not None:
            schema["pattern"] = f"^(?:{self.pattern})$"
        return schema

    @override
    def parse(self, text: str) -> Scalar:
        """Return the text unchanged after validation."""
        return self._checked(text)

    @override
    def describe(self) -> str:
        """Return ``text`` with an example when available."""
        return f"text, e.g. {self.example}" if self.example else "text"
