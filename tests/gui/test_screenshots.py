"""Screenshots of every section in light and dark (``poe screenshots``).

Skipped unless ``STAYSET_SCREENSHOTS`` names an output folder.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from stayset.gui.theme import DARK, LIGHT, StyleSheet
from support.gui import Gui

pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(
        os.environ.get("STAYSET_SCREENSHOTS", "") == "",
        reason="set STAYSET_SCREENSHOTS",
    ),
]


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_capture_sections(gui: Gui, theme: str) -> None:
    """Save one PNG per section and theme."""
    out = Path(os.environ["STAYSET_SCREENSHOTS"])
    out.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    app.setStyleSheet(StyleSheet.build(DARK if theme == "dark" else LIGHT))
    gui.window.app.service.add_preset("copilot-plus-ai-off")
    gui.window.app.refresh()
    # Show a generic path, not the test's temporary folder.
    gui.window.setup_page.path.setText(r"%USERPROFILE%\.config\stayset\config.json")
    gui.window.resize(1280, 820)
    gui.window.show()
    for index, page in enumerate(gui.window.pages):
        gui.window.nav.setCurrentRow(index)
        app.processEvents()
        name = page.objectName().removeprefix("page-")
        assert gui.window.grab().save(str(out / f"{name}-{theme}.png"))
    app.setStyleSheet("")
