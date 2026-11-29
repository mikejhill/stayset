"""Output never crashes on a console that cannot show a character."""

from __future__ import annotations

import io

import pytest

from stayset.commands import EXIT_PROBLEMS, CommandDispatcher
from stayset.invocation import ConfigAction, ConfigCommand
from stayset.render import Palette, Renderer
from stayset.service import SettingsService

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


def test_config_validate_marks_problems(service: SettingsService) -> None:
    """Each problem gets the drifted mark, and the exit code says so."""
    service.store.path.parent.mkdir(parents=True, exist_ok=True)
    service.store.path.write_text('{"settings": {"no.such": 1}}', encoding="utf-8")
    out = io.StringIO()
    renderer = Renderer(out, Palette(color=False, unicode=False))
    code = CommandDispatcher(service, renderer).dispatch(
        ConfigCommand(ConfigAction.VALIDATE)
    )
    assert code == EXIT_PROBLEMS
    assert out.getvalue().startswith("xx ")
