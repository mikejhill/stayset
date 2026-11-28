"""The copilot-plus-ai-off journey through the real CLI against a sandbox."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from stayset.values import JsonObject, JsonShape

pytestmark = pytest.mark.e2e

AI_OFF = "copilot-plus-ai-off"
POLICY = r"HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsAI"
SEMANTIC = r"HKLM\SOFTWARE\Microsoft\Windows Search\SemanticIndexer"


class Sandbox:
    """A sandbox registry plus its AppX package file."""

    def __init__(self, env: dict[str, str], root: Path) -> None:
        self.env = env
        self.registry = root / "registry.json"
        self.packages = root / "registry.json.packages.json"
        self.packages.write_text(
            json.dumps({"installed": ["Microsoft.BingSearch", "Other.App"]}), "utf-8"
        )

    def run(self, *args: str, code: int = 0) -> str:
        """Run the CLI and return stdout, asserting the exit code."""
        backend = f"sandbox:{self.registry}"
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

    def installed(self) -> list[object]:
        """Packages the sandbox still has."""
        document = JsonShape.as_object(json.loads(self.packages.read_text("utf-8")))
        return JsonShape.as_list((document or {}).get("installed")) or []

    def document(self) -> JsonObject:
        """The sandbox registry: value path to ``{kind, value}``, keys lowercased."""
        raw = JsonShape.as_object(json.loads(self.registry.read_text("utf-8"))) or {}
        return {key.lower(): value for key, value in raw.items()}

    def value(self, key: str, name: str) -> object:
        """A raw value from the sandbox registry, or None when absent."""
        entry = JsonShape.as_object(self.document().get(f"{key}\\{name}".lower()))
        return None if entry is None else entry["value"]

    def set_value(self, key: str, name: str, value: int) -> None:
        """Change a value behind Stayset's back, like Windows Update would."""
        document = self.document()
        path = f"{key}\\{name}".lower()
        entry = JsonShape.as_object(document.get(path)) or {}
        document[path] = {**entry, "value": value}
        self.registry.write_text(json.dumps(document), "utf-8")


@pytest.fixture
def sandbox(cli_env: dict[str, str], tmp_path: Path) -> Sandbox:
    """An isolated sandbox with Bing Search installed."""
    return Sandbox(cli_env, tmp_path)


class TestCopilotPlusAiOff:
    """Add, preview, apply, detect drift, re-apply, and undo the preset."""

    def test_add_check_apply(self, sandbox: Sandbox) -> None:
        """The preset applies the procedure's values and removes only Bing Search."""
        sandbox.run("preset", "add", AI_OFF)
        check = sandbox.run("doctor", "--check", code=3)
        assert "13 drifted" in check, check
        assert "cannot be undone by Stayset" in check, check
        assert sandbox.installed() == ["Microsoft.BingSearch", "Other.App"]

        sandbox.run("doctor")
        assert sandbox.installed() == ["Other.App"]
        assert sandbox.value(POLICY, "DisableSettingsAgent") == 1
        assert sandbox.value(POLICY, "AllowRecallEnablement") == 0
        assert sandbox.value(SEMANTIC, "EnableSemanticIndexing") == 0
        assert "13 compliant" in sandbox.run("doctor", "--check")

    def test_drift_after_windows_update_is_reported_and_repaired(
        self, sandbox: Sandbox
    ) -> None:
        """A reset of the undocumented value shows as drift and doctor fixes it."""
        sandbox.run("preset", "add", AI_OFF, "--apply")
        sandbox.set_value(SEMANTIC, "EnableSemanticIndexing", 1)

        check = sandbox.run("doctor", "--check", code=3)
        assert "ai.semantic_indexing" in check, check
        assert "Will restart the WSearch service after the repair." in check, check
        fixed = sandbox.run("doctor")
        assert "1 fixed" in fixed, fixed
        assert sandbox.value(SEMANTIC, "EnableSemanticIndexing") == 0

    def test_undo_reverts_registry_and_explains_package(self, sandbox: Sandbox) -> None:
        """Undo restores every value and names the Store for the removed app."""
        sandbox.run("preset", "add", AI_OFF, "--apply")
        undo = sandbox.run("undo", code=3)
        assert "12 fixed" in undo, undo
        assert "Reinstall the Microsoft.BingSearch app" in undo, undo
        assert sandbox.value(POLICY, "DisableSettingsAgent") is None


class TestBackupAndVerify:
    """The Copilot+ guide's backup and verification steps through the CLI."""

    def test_backup_then_apply_then_verify(self, sandbox: Sandbox) -> None:
        """Back up before applying; verify afterwards; the backup never repeats."""
        sandbox.run("preset", "add", AI_OFF)
        target = sandbox.registry.parent / "backup"
        out = sandbox.run("backup", "--to", str(target), "--name", "ai-features")
        assert "Backed up 13 setting(s)" in out, out
        manifest = json.loads((target / "manifest.json").read_text("utf-8"))
        assert manifest["packages"][0]["name"] == "Microsoft.BingSearch"
        sandbox.run("backup", "--to", str(target), code=1)
        sandbox.run("verify", "--preset", AI_OFF, code=3)
        sandbox.run("doctor")
        verified = sandbox.run("verify", "--preset", AI_OFF)
        assert "Verified." in verified, verified
        assert "not available with this backend" in verified, verified
