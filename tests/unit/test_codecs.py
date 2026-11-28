"""Tests for codecs."""

from __future__ import annotations

import pytest

from stayset.codecs import (
    BoolCodec,
    ChoiceCodec,
    Codec,
    IntCodec,
    PresenceCodec,
    TextCodec,
)
from stayset.values import BoolSpec, ChoiceSpec, IntSpec, StringSpec

pytestmark = pytest.mark.unit


class TestCodecSame:
    """Tests for CodecSame."""

    @pytest.mark.parametrize(
        ("raw", "expected", "same"),
        [
            (1, 1, True),
            (1, 0, False),
            ("True", "true", True),
            ("1", 1, True),
            (1, "1", True),
            ("2", 1, False),
        ],
    )
    def test_compares_raw_values(
        self, raw: int | str, expected: int | str, *, same: bool
    ) -> None:
        """Raw values compare equal ignoring case for text only."""
        assert Codec.same(raw, expected) is same


class TestBoolCodec:
    """Tests for BoolCodec."""

    def test_default_mapping(self) -> None:
        """By default True is 1, False is 0, and other values are unrecognised."""
        codec = BoolCodec()
        assert (codec.encode(value=True), codec.encode(value=False)) == (1, 0)
        assert (codec.decode(1), codec.decode(0), codec.decode(7)) == (
            True,
            False,
            None,
        )

    def test_inverted_mapping(self) -> None:
        """An inverted mapping swaps on and off."""
        codec = BoolCodec(on=0, off=1)
        assert codec.encode(value=True) == 0
        assert codec.decode(1) is False

    def test_text_mapping_is_case_insensitive(self) -> None:
        """Text mapping is case insensitive."""
        codec = BoolCodec(on="true", off="false")
        assert codec.raw_is_text
        assert codec.decode("TRUE") is True

    def test_off_none_means_delete(self) -> None:
        """Off none means delete."""
        codec = BoolCodec(on=1, off=None)
        assert codec.encode(value=False) is None
        assert codec.decode(0) is None

    def test_spec(self) -> None:
        """Boolean codecs expose a boolean spec and numeric raw values."""
        assert BoolCodec().spec == BoolSpec()
        assert not BoolCodec().raw_is_text


class TestPresenceCodec:
    """Tests for PresenceCodec."""

    def test_true_writes_marker_false_deletes(self) -> None:
        """True writes marker false deletes."""
        codec = PresenceCodec("")
        assert codec.encode(value=True) == ""
        assert codec.encode(value=False) is None
        assert codec.decode("anything") is True
        assert codec.raw_is_text
        assert not PresenceCodec(1).raw_is_text
        assert codec.spec == BoolSpec()


class TestChoiceCodec:
    """Tests for ChoiceCodec."""

    def test_round_trip(self) -> None:
        """Choices map names to raw values and back."""
        codec = ChoiceCodec({"left": 0, "center": 1})
        assert codec.encode("center") == 1
        assert codec.decode(0) == "left"
        assert codec.decode(9) is None
        assert codec.spec == ChoiceSpec(("left", "center"))
        assert not codec.raw_is_text

    def test_text_raw(self) -> None:
        """Choices with string raw values are text."""
        assert ChoiceCodec({"a": "x", "b": "y"}).raw_is_text

    def test_rejects_empty(self) -> None:
        """A choice codec needs at least one option."""
        with pytest.raises(ValueError, match="at least one"):
            ChoiceCodec({})

    def test_rejects_duplicate_raw_values(self) -> None:
        """Rejects duplicate raw values."""
        with pytest.raises(ValueError, match="unique"):
            ChoiceCodec({"a": 1, "b": 1})


class TestIntCodec:
    """Tests for IntCodec."""

    def test_round_trip(self) -> None:
        """Integers round-trip, accepting numeric text."""
        codec = IntCodec(0, 10, "days")
        assert codec.encode(4) == 4
        assert codec.decode(4) == 4
        assert codec.decode("5") == 5
        assert codec.spec == IntSpec(0, 10, "days")

    @pytest.mark.parametrize("raw", [11, -1, "x"])
    def test_decode_rejects_out_of_range_or_text(self, raw: int | str) -> None:
        """Decode rejects out of range or text."""
        assert IntCodec(0, 10).decode(raw) is None


class TestTextCodec:
    """Tests for TextCodec."""

    def test_round_trip(self) -> None:
        """Text round-trips and numbers are unrecognised."""
        codec = TextCodec(r"\w+", "main")
        assert codec.encode("main") == "main"
        assert codec.decode("dev") == "dev"
        assert codec.decode(5) is None
        assert codec.raw_is_text
        assert codec.spec == StringSpec(pattern=r"\w+", example="main")
