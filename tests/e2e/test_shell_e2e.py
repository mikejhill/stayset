"""The shell-extension manager through the real CLI against a sandbox registry."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from stayset.backends.registry import Hive, JsonFileRegistry, RegistryRef
from stayset.shell.model import Clsid
from support.shell import SEVEN_ZIP, ShellFixture

pytestmark = pytest.mark.e2e

VSCODE = "shell.verb.hkcu.files.vscode"
VSCODE_SWITCH = RegistryRef(
    Hive.HKCU, "Software\\Classes\\*\\shell\\VSCode", "ProgrammaticAccessOnly"
)


class ShellSandbox:
    """A sandbox registry seeded with shell registrations."""

    def __init__(self, env: dict[str, str], root: Path) -> None:
        self.env = env
        self.path = root / "registry.json"
        ShellFixture(JsonFileRegistry(self.path)).build()

    def run(self, *args: str, code: int = 0) -> str:
        """Run the CLI and return stdout, asserting the exit code."""
        backend = f"sandbox:{self.path}"
        result = subprocess.run(  # noqa: S603 - fixed argv
            [sys.executable, "-m", "stayset", "--backend", backend, *args],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=60,
            check=False,
            encoding="utf-8",
        )
        assert result.returncode == code, f"{args}: {result.stdout}\n{result.stderr}"
        assert "Traceback" not in result.stderr, result.stderr
        return result.stdout

    def switch(self) -> object:
        """The VS Code verb's switch value as the next process sees it."""
        return JsonFileRegistry(self.path).read(VSCODE_SWITCH)


@pytest.fixture
def sandbox(cli_env: dict[str, str], tmp_path: Path) -> ShellSandbox:
    """A seeded shell sandbox."""
    return ShellSandbox(cli_env, tmp_path)


class TestShellJourney:
    """List, disable, re-apply after an app update, and undo."""

    def test_list_and_filter(self, sandbox: ShellSandbox) -> None:
        """Listing shows entries; JSON and facets narrow them."""
        assert "Open with Code" in sandbox.run("shell", "list")
        rows = json.loads(sandbox.run("shell", "list", "--scope", "hkcu", "--json"))
        assert {r["scope"] for r in rows} == {"hkcu"}
        seven_zip = f"shell.clsid.{Clsid.compact(SEVEN_ZIP)}"
        assert "7-Zip" in sandbox.run("shell", "show", seven_zip)

    def test_disable_survives_an_app_update_and_undoes(
        self, sandbox: ShellSandbox
    ) -> None:
        """Doctor re-hides a verb its app re-added; undo restores it."""
        sandbox.run("shell", "disable", VSCODE, "--apply")
        assert sandbox.switch() is not None
        registry = JsonFileRegistry(sandbox.path)
        registry.delete(VSCODE_SWITCH)  # the app's updater rewrites its verb
        check = sandbox.run("doctor", "--check", code=3)
        assert VSCODE in check, check
        fixed = sandbox.run("doctor")
        assert "stayset shell restart-explorer" in fixed, fixed
        assert sandbox.switch() is not None
        sandbox.run("undo")
        assert sandbox.switch() is None

    def test_bulk_patterns_and_unknown_pattern(self, sandbox: ShellSandbox) -> None:
        """Globs disable many entries; a pattern that matches nothing fails."""
        out = sandbox.run("shell", "disable", "shell.verb.hklm.*")
        assert out.count('= "disabled"') >= 3, out
        sandbox.run("shell", "enable", "shell.verb.nothing.*", code=1)

    def test_restart_explorer_is_skipped_in_the_sandbox(
        self, sandbox: ShellSandbox
    ) -> None:
        """The sandbox never touches the real Explorer."""
        out = sandbox.run("shell", "restart-explorer")
        assert out.startswith("Skipped: restart File Explorer"), out
