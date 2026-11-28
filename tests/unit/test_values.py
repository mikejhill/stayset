"""Tests for value specs."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from stayset.exceptions import InvalidValueError
from stayset.values import BoolSpec, ChoiceSpec, IntSpec, StringSpec

pytestmark = pytest.mark.unit


class TestBoolSpec:
    """Tests for BoolSpec."""

    @pytest.mark.parametrize("value", [True, False])
    def test_accepts_booleans(self, *, value: bool) -> None:
        """True and False are valid."""
        assert BoolSpec().validate(value) == []

    @pytest.mark.parametrize("value", [0, 1, "true", None, 1.0])
    def test_rejects_non_booleans(self, value: object) -> None:
        """Non-boolean values are invalid."""
        assert BoolSpec().validate(value)

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("true", True),
            ("ON", True),
            (" yes ", True),
            ("1", True),
            ("enabled", True),
            ("false", False),
            ("off", False),
            ("No", False),
            ("0", False),
            ("disable", False),
        ],
    )
    def test_parse_words(self, text: str, *, expected: bool) -> None:
        """Common on/off words parse to booleans."""
        assert BoolSpec().parse(text) is expected

    def test_parse_rejects_garbage(self) -> None:
        """Unrecognised words raise InvalidValueError."""
        with pytest.raises(InvalidValueError, match="true or false"):
            BoolSpec().parse("maybe")

    def test_schema_and_description(self) -> None:
        """Booleans describe themselves for schema and help."""
        assert BoolSpec().json_schema() == {"type": "boolean"}
        assert BoolSpec().describe() == "true | false"
        assert BoolSpec().to_dict()["kind"] == "bool"


class TestChoiceSpec:
    """Tests for ChoiceSpec."""

    def test_accepts_declared_choice(self) -> None:
        """A declared choice is valid."""
        assert ChoiceSpec(("a", "b")).validate("b") == []

    @pytest.mark.parametrize("value", ["c", "A", 1, None, True])
    def test_rejects_other_values(self, value: object) -> None:
        """Undeclared values are invalid."""
        assert ChoiceSpec(("a", "b")).validate(value)

    def test_parse_is_case_insensitive(self) -> None:
        """Parse is case insensitive."""
        assert ChoiceSpec(("Left", "center")).parse(" left ") == "Left"

    def test_parse_rejects_unknown(self) -> None:
        """Parsing an unknown choice lists the valid ones."""
        with pytest.raises(InvalidValueError, match="one of a, b"):
            ChoiceSpec(("a", "b")).parse("z")

    def test_requires_choices(self) -> None:
        """A choice spec needs at least one choice."""
        with pytest.raises(ValueError, match="at least one"):
            ChoiceSpec(())

    def test_requires_unique_choices(self) -> None:
        """Choices must be unique."""
        with pytest.raises(ValueError, match="unique"):
            ChoiceSpec(("a", "a"))

    def test_schema(self) -> None:
        """Choices describe themselves as an enum."""
        assert ChoiceSpec(("a", "b")).json_schema() == {
            "type": "string",
            "enum": ["a", "b"],
        }
        assert ChoiceSpec(("a", "b")).describe() == "a | b"


class TestIntSpec:
    """Tests for IntSpec."""

    @pytest.mark.parametrize("value", [0, 5, 10])
    def test_accepts_in_range_including_bounds(self, value: int) -> None:
        """Accepts in range including bounds."""
        assert IntSpec(0, 10).validate(value) == []

    @pytest.mark.parametrize("value", [-1, 11])
    def test_rejects_out_of_range(self, value: int) -> None:
        """Rejects out of range."""
        assert "expected 0..10" in IntSpec(0, 10).validate(value)[0]

    @pytest.mark.parametrize("value", [True, False, "5", 5.0, None])
    def test_rejects_non_integers_including_bool(self, value: object) -> None:
        """Rejects non integers including bool."""
        assert IntSpec(0, 10).validate(value)

    def test_parse(self) -> None:
        """Integers parse from text with surrounding spaces."""
        assert IntSpec(0, 30, "days").parse(" 7 ") == 7

    @pytest.mark.parametrize("text", ["seven", "3.5", "", "0x10"])
    def test_parse_rejects_non_numbers(self, text: str) -> None:
        """Parse rejects non numbers."""
        with pytest.raises(InvalidValueError, match="integer"):
            IntSpec(0, 30).parse(text)

    def test_parse_rejects_out_of_range(self) -> None:
        """Parse rejects out of range."""
        with pytest.raises(InvalidValueError, match=r"0\.\.30 days"):
            IntSpec(0, 30, "days").parse("31")

    def test_bounds_must_be_ordered(self) -> None:
        """Bounds must be ordered."""
        with pytest.raises(ValueError, match="minimum"):
            IntSpec(5, 1)

    def test_describe_with_and_without_unit(self) -> None:
        """Describe with and without unit."""
        assert IntSpec(0, 30, "days").describe() == "0..30 days"
        assert IntSpec(0, 30).describe() == "0..30"
        assert IntSpec(1, 2).json_schema() == {
            "type": "integer",
            "minimum": 1,
            "maximum": 2,
        }

    @staticmethod
    @given(st.integers(min_value=-1000, max_value=1000))
    def test_parse_round_trips_valid_integers(number: int) -> None:
        """Parse round trips valid integers."""
        spec = IntSpec(-1000, 1000)
        assert spec.parse(str(number)) == number


class TestStringSpec:
    """Tests for StringSpec."""

    def test_accepts_text(self) -> None:
        """Text is valid."""
        assert StringSpec().validate("hello") == []

    def test_rejects_non_text(self) -> None:
        """Non-text values are invalid."""
        assert StringSpec().validate(5) == ["expected text, got 5"]

    def test_enforces_pattern(self) -> None:
        """Patterns are enforced, with the example in the message."""
        spec = StringSpec(pattern=r"\d+-\d+", example="8-23")
        assert spec.validate("8-23") == []
        assert "e.g. 8-23" in spec.validate("8 to 23")[0]

    def test_pattern_must_match_whole_value(self) -> None:
        """Pattern must match whole value."""
        assert StringSpec(pattern=r"\d+").validate("12a")

    def test_enforces_length(self) -> None:
        """Maximum length is enforced."""
        assert StringSpec(max_length=3).validate("abcd")
        assert StringSpec(max_length=3).validate("abc") == []

    def test_parse_validates(self) -> None:
        """Parsing validates the text."""
        with pytest.raises(InvalidValueError):
            StringSpec(pattern="a+").parse("b")
        assert StringSpec().parse("x y") == "x y"

    def test_schema(self) -> None:
        """Text describes itself with its pattern and example."""
        assert StringSpec(pattern="a").json_schema()["pattern"] == "^(?:a)$"
        assert "pattern" not in StringSpec().json_schema()
        assert StringSpec(example="x").describe() == "text, e.g. x"
        assert StringSpec().describe() == "text"

    @staticmethod
    @given(st.text(max_size=50))
    def test_any_short_text_is_valid_without_pattern(text: str) -> None:
        """Any short text is valid without pattern."""
        assert StringSpec().validate(text) == []
