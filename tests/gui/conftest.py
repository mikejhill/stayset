"""Fixtures for the Qt app: an offscreen window over the fake service."""

from __future__ import annotations

from dataclasses import replace

import pytest
from pytestqt.qtbot import QtBot

from stayset.config import AppPaths
from stayset.contract import Context
from stayset.service import SettingsService
from support.gui import Gui, GuiFactory


@pytest.fixture
def gui(qtbot: QtBot, service: SettingsService) -> Gui:
    """The app window as an administrator."""
    return GuiFactory.build(qtbot, service)


@pytest.fixture
def standard_gui(qtbot: QtBot, paths: AppPaths, ctx: Context) -> Gui:
    """The app window as a standard user: admin work goes through the helper."""
    standard = replace(ctx, environment=replace(ctx.environment, is_admin=False))
    return GuiFactory.build(qtbot, SettingsService(paths, paths.config, standard))
