"""Brand tokens as a Qt style sheet that follows Windows light and dark mode."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class Palette:
    """The brand colours for one theme (see docs/brand/README.md)."""

    bg: str
    surface: str
    text: str
    muted: str
    border: str
    accent: str
    accent_text: str
    accent_soft: str
    ok: str
    warn: str
    bad: str


LIGHT: Final = Palette(
    "#f5f7f8",
    "#ffffff",
    "#14191f",
    "#57606f",
    "#dbe1e6",
    "#0f766e",
    "#ffffff",
    "#e3f4f1",
    "#15703f",
    "#9a5800",
    "#b42318",
)
DARK: Final = Palette(
    "#0f1317",
    "#161b21",
    "#e8ecf1",
    "#9ba5b4",
    "#283039",
    "#2dd4bf",
    "#04201c",
    "#0e2f2b",
    "#4ade80",
    "#fbbf24",
    "#ff8a7a",
)
STATE_COLOURS: Final = {
    "compliant": "ok",
    "fixed": "accent",
    "drifted": "warn",
    "failed": "bad",
    "invalid": "bad",
    "needs-admin": "warn",
}


class StyleSheet:
    """Builds the application style sheet from a palette."""

    @staticmethod
    def build(p: Palette) -> str:
        """QSS using Segoe UI Variable, the brand accent, and 8px corners."""
        return f"""
* {{ font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: 10pt; }}
QMainWindow, QDialog, QWidget#page {{ background: {p.bg}; color: {p.text}; }}
QLabel {{ color: {p.text}; }}
QLabel[role="muted"] {{ color: {p.muted}; }}
QLabel[role="title"] {{ font-family: "Segoe UI Variable Display"; font-size: 14pt;
    font-weight: 600; color: {p.accent}; }}
QLabel[role="heading"] {{ font-size: 12pt; font-weight: 600; }}
QLabel[role="chip"] {{ background: {p.accent_soft}; border-radius: 9px;
    padding: 2px 8px; }}
QListWidget#nav {{ background: {p.surface}; border: none;
    border-right: 1px solid {p.border}; padding: 8px 4px; }}
QListWidget#nav::item {{ padding: 8px 12px; border-radius: 6px; color: {p.text}; }}
QListWidget#nav::item:selected {{ background: {p.accent_soft}; color: {p.accent};
    font-weight: 600; }}
QPushButton {{ background: {p.surface}; color: {p.text}; border: 1px solid {p.border};
    border-radius: 8px; padding: 6px 14px; }}
QPushButton:hover {{ border-color: {p.accent}; }}
QPushButton:focus {{ border: 2px solid {p.accent}; }}
QPushButton[primary="true"] {{ background: {p.accent}; color: {p.accent_text};
    border-color: {p.accent}; font-weight: 600; }}
QPushButton:disabled {{ color: {p.muted}; }}
QLineEdit, QComboBox, QSpinBox, QTimeEdit {{ background: {p.surface}; color: {p.text};
    border: 1px solid {p.border}; border-radius: 8px; padding: 5px 8px; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border: 2px solid {p.accent}; }}
QTableWidget, QTreeWidget, QListWidget, QPlainTextEdit {{ background: {p.surface};
    color: {p.text}; border: 1px solid {p.border}; border-radius: 8px;
    gridline-color: {p.border}; alternate-background-color: {p.bg}; }}
QHeaderView::section {{ background: {p.surface}; color: {p.muted}; border: none;
    border-bottom: 1px solid {p.border}; padding: 6px; }}
QGroupBox {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 10px;
    margin-top: 14px; padding: 12px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px;
    color: {p.text}; font-weight: 600; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {p.muted}; padding: 8px 14px;
    border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {p.accent}; border-bottom-color: {p.accent}; }}
QCheckBox, QRadioButton {{ color: {p.text}; }}
QCheckBox::indicator, QListWidget::indicator, QTreeWidget::indicator {{ width: 14px;
    height: 14px; border: 1px solid {p.muted}; border-radius: 4px;
    background: {p.surface}; }}
QCheckBox::indicator:checked, QListWidget::indicator:checked {{
    background: {p.accent}; border-color: {p.accent}; }}
QProgressBar {{ border: 1px solid {p.border}; border-radius: 6px; text-align: center; }}
QProgressBar::chunk {{ background: {p.accent}; border-radius: 6px; }}
"""

    @staticmethod
    def colour(p: Palette, state: str) -> str:
        """The colour that marks a state."""
        return str(getattr(p, STATE_COLOURS.get(state, "muted")))
