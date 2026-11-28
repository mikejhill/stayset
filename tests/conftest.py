"""Shared fixtures."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from stayset.backends.desktop import RecordingDesktop
from stayset.backends.packages import MemoryPackages
from stayset.backends.registry import MemoryRegistry
from stayset.backends.system import Environment
from stayset.config import AppPaths
from stayset.contract import Context
from stayset.journal import Journal
from stayset.models import Capability
from stayset.service import SettingsService
from support.fakes import FakeRunner

ALL_CAPABILITIES = frozenset(Capability)


@pytest.fixture
def environment(tmp_path: Path) -> Environment:
    """A Windows-like, elevated environment rooted in ``tmp_path``."""
    home = tmp_path / "home"
    home.mkdir()
    return Environment(
        hostname="TESTBOX",
        is_windows=True,
        is_admin=True,
        home=home,
        variables={
            "LOCALAPPDATA": str(home / "AppData" / "Local"),
            "APPDATA": str(home / "AppData" / "Roaming"),
        },
    )


@pytest.fixture
def registry() -> MemoryRegistry:
    """An empty in-memory registry."""
    return MemoryRegistry()


@pytest.fixture
def runner() -> FakeRunner:
    """A fake git/powercfg/schtasks."""
    return FakeRunner()


@pytest.fixture
def packages() -> MemoryPackages:
    """In-memory AppX packages with the Bing Search app installed."""
    return MemoryPackages({"Microsoft.BingSearch"})


@pytest.fixture
def ctx(
    registry: MemoryRegistry,
    runner: FakeRunner,
    environment: Environment,
    packages: MemoryPackages,
) -> Context:
    """A context where every capability is available."""
    return Context(
        registry,
        runner,
        environment,
        ALL_CAPABILITIES,
        "test",
        packages=packages,
        desktop=RecordingDesktop(),
    )


@pytest.fixture
def paths(tmp_path: Path) -> AppPaths:
    """App paths inside ``tmp_path``."""
    return AppPaths(tmp_path / "config")


@pytest.fixture
def journal(paths: AppPaths) -> Journal:
    """An empty journal."""
    return Journal(paths.journal)


@pytest.fixture
def service(paths: AppPaths, ctx: Context) -> SettingsService:
    """The full service wired to fakes."""
    return SettingsService(paths, paths.config, ctx)


@pytest.fixture
def cli_env(tmp_path: Path) -> dict[str, str]:
    """Environment for running the CLI as a subprocess against a sandbox."""
    home = tmp_path / "cli-home"
    return {
        "STAYSET_HOME": str(home),
        "PATH": "/usr/bin:/bin",
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        "NO_COLOR": "1",
        "PYTHONIOENCODING": "utf-8",
        "LOCALAPPDATA": str(tmp_path / "AppData" / "Local"),
        "APPDATA": str(tmp_path / "AppData" / "Roaming"),
        "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"),
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "SYSTEMROOT": "C:\\Windows" if sys.platform == "win32" else "",
    }
