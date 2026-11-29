"""Output never crashes on a console that cannot show a character."""

from __future__ import annotations

import io

import pytest

from stayset.render import Palette, Renderer

pytestmark = pytest.mark.unit


def test_unencodable_characters_are_replaced() -> None:
    """A cp1252 console (piped output on Windows) gets ? instead of a crash."""
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict", newline="\n")
    renderer = Renderer(stream, Palette(color=False, unicode=True))
    renderer.line("\u2713 valid")
    stream.flush()
    assert raw.getvalue() == b"? valid\n"


def test_symbol_follows_the_palette() -> None:
    """Plain terminals get ASCII status marks."""
    plain = Renderer(io.StringIO(), Palette(color=False, unicode=False))
    fancy = Renderer(io.StringIO(), Palette(color=False, unicode=True))
    assert plain.symbol("compliant") == "ok"
    assert fancy.symbol("compliant") == "\u2713"
