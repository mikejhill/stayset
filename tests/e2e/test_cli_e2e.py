"""The real CLI, run as a separate process against a sandbox registry."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from stayset.values import JsonShape

pytestmark = pytest.mark.e2e


class Cli:
    """Runs ``python -m stayset`` with an isolated home and sandbox."""

    def __init__(self, env: dict[str, str], sandbox: Path) -> None:
        self.env = env
        self.sandbox = sandbox

    def __call__(
        self, *args: str, check: int | None = 0
    ) -> subprocess.CompletedProcess[str]:
        """Run the CLI and assert its exit code and a traceback-free stderr."""
        result = subprocess.run(  # noqa: S603 - fixed argv
            [
                sys.executable,
                "-m",
                "stayset",
                "--backend",
                f"sandbox:{self.sandbox}",
                *args,
            ],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=60,
            check=False,
            encoding="utf-8",
        )
        if check is not None:
            assert result.returncode == check, (
                f"{args}: {result.stdout}\n{result.stderr}"
            )
        assert "Traceback" not in result.stderr, result.stderr
        return result

    def registry(self) -> dict[str, dict[str, object]]:
        """Return the sandbox registry contents."""
        if not self.sandbox.exists():
            return {}
        text = self.sandbox.read_text(encoding="utf-8")
        document = JsonShape.as_object(json.loads(text)) or {}
        return {key: JsonShape.as_object(item) or {} for key, item in document.items()}


@pytest.fixture
def cli(cli_env: dict[str, str], tmp_path: Path) -> Cli:
    """CLI runner with an isolated home and an empty sandbox registry."""
    return Cli(cli_env, tmp_path / "registry.json")


class TestFirstRun:
    """Tests for FirstRun."""

    def test_status_before_anything(self, cli: Cli) -> None:
        """Status works before a config exists."""
        out = cli().stdout
        assert "(not created yet)" in out
        assert "none managed" in out

    def test_full_journey(self, cli: Cli, cli_env: dict[str, str]) -> None:
        """Init, check, repair, history, and undo work end to end."""
        cli("init", "--recommended")
        config = Path(cli_env["STAYSET_HOME"]) / "config.json"
        assert config.exists()
        assert (config.parent / "config.schema.json").exists()

        preview = cli("doctor", "--check", check=3)
        assert "drifted" in preview.stdout
        assert cli.registry() == {}, "--check must not change anything"

        repair = cli("doctor")
        assert "fixed" in repair.stdout
        assert "To finish:" in repair.stdout

        cli("doctor", "--check")  # exit 0: healthy now

        report = json.loads(cli("doctor", "--check", "--json").stdout)
        assert report["healthy"] is True
        assert report["counts"]["compliant"] > 40

        history = json.loads(cli("history", "--json").stdout)
        assert len(history) == 1

        undo = cli("undo")
        assert "fixed" in undo.stdout
        assert all("hidefileext" not in key for key in cli.registry()), (
            "undo removes values that did not exist before"
        )
        cli("doctor", "--check", check=3)

    def test_set_apply_get_unset(self, cli: Cli) -> None:
        """Set apply get unset."""
        out = cli("set", "taskbar.alignment", "Left", "--apply").stdout
        assert 'taskbar.alignment = "left"' in out
        assert "fixed" in out
        assert cli("get", "taskbar.alignment").stdout.strip() == '"left"'
        assert "no longer managed" in cli("unset", "taskbar.alignment").stdout
        assert cli("get", "taskbar.alignment").stdout.strip() == '"left"', (
            "unset leaves the machine alone"
        )

    def test_machine_override(self, cli: Cli) -> None:
        """Machine overrides win in show and config show."""
        cli("set", "edge.sidebar", "off")
        cli("set", "edge.sidebar", "on", "--machine")
        shown = json.loads(cli("show", "edge.sidebar", "--json").stdout)
        assert shown["desired"] is True
        assert shown["source"].startswith("machine ")
        effective = json.loads(cli("config", "show").stdout)
        assert effective["settings"]["edge.sidebar"] is True

    def test_capture(self, cli: Cli) -> None:
        """Capture copies the machine's current values into the config."""
        cli("set", "explorer.show_hidden_files", "true", "--apply")
        cli("unset", "explorer.show_hidden_files")
        out = cli("capture", "explorer.*").stdout
        assert "explorer.show_hidden_files = true" in out
        assert "Captured 1 setting(s)." in out

    def test_drift_detection_after_external_change(self, cli: Cli) -> None:
        """Drift detection after external change."""
        cli("set", "security.remote_desktop", "on", "--apply")
        cli("set", "security.remote_desktop", "off", "--apply")
        data = cli.registry()
        key = next(k for k in data if k.lower().endswith("fdenytsconnections"))
        data[key]["value"] = 0  # someone turned RDP on
        cli.sandbox.write_text(json.dumps(data))
        check = cli("doctor", "--check", check=3)
        assert "security.remote_desktop" in check.stdout
        assert "(now true)" in check.stdout
        cli("doctor", "--quiet")
        assert cli.registry()[key]["value"] == 1


class TestErrors:
    """Tests for Errors."""

    def test_unknown_setting_suggests(self, cli: Cli) -> None:
        """Unknown settings get a did-you-mean hint."""
        result = cli("set", "edge.sidebr", "off", check=1)
        assert "Did you mean: edge.sidebar?" in result.stderr

    def test_invalid_value(self, cli: Cli) -> None:
        """Invalid values list the valid ones."""
        result = cli("set", "taskbar.alignment", "diagonal", check=1)
        assert "expected one of left, center" in result.stderr

    def test_broken_config(self, cli: Cli, cli_env: dict[str, str]) -> None:
        """A broken config reports the JSON error location."""
        config = Path(cli_env["STAYSET_HOME"]) / "config.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"settings": {"edge.sidebar": tru}}')
        result = cli("doctor", check=1)
        assert "not valid JSON (line 1" in result.stderr

    def test_config_validate(self, cli: Cli, cli_env: dict[str, str]) -> None:
        """Config validate lists every problem and exits 3."""
        config = Path(cli_env["STAYSET_HOME"]) / "config.json"
        config.parent.mkdir(parents=True)
        config.write_text(
            '{"settings": {"edge.sidebar": "nope", "edge.sidebarr": true}}'
        )
        out = cli("config", "validate", check=3).stdout
        assert "edge.sidebar: expected true or false" in out
        assert "edge.sidebarr: unknown setting (did you mean edge.sidebar" in out

    def test_undo_nothing(self, cli: Cli) -> None:
        """Undo with nothing to undo exits 1 with a message."""
        assert "Nothing to undo" in cli("undo", check=1).stderr

    def test_schedule_unsupported_in_sandbox(self, cli: Cli) -> None:
        """Schedule unsupported in sandbox."""
        assert "Task Scheduler" in cli("schedule", "install", check=1).stderr
        assert cli("schedule", "status").stdout.strip() == "not installed"

    def test_usage_error(self, cli: Cli) -> None:
        """Unknown commands exit 2 with a usage error."""
        result = cli("frobnicate", check=2)
        assert "invalid choice" in result.stderr


class TestConfigTools:
    """Tests for ConfigTools."""

    def test_path_and_schema(self, cli: Cli, cli_env: dict[str, str]) -> None:
        """Config path and config schema print and write the schema."""
        assert cli("config", "path").stdout.strip().endswith("config.json")
        schema = json.loads(cli("config", "schema").stdout)
        assert "edge.startup_boost" in schema["properties"]["settings"]["properties"]
        assert (Path(cli_env["STAYSET_HOME"]) / "config.schema.json").exists()

    def test_custom_config_path(self, cli: Cli, tmp_path: Path) -> None:
        """--config points every command at another file."""
        other = tmp_path / "elsewhere.json"
        cli("--config", str(other), "set", "edge.sidebar", "off")
        assert json.loads(other.read_text())["settings"] == {"edge.sidebar": False}

    def test_log_file(self, cli: Cli, tmp_path: Path) -> None:
        """--log-file records doctor activity."""
        log = tmp_path / "logs" / "doctor.log"
        cli("--log-file", str(log), "doctor", "--quiet")
        assert "Doctor examined" in log.read_text()


class TestHelperProcess:
    """The hidden helper command."""

    def test_helper_without_an_app_exits_with_an_error(self, cli: Cli) -> None:
        """A helper started by hand finds no app pipe and stops."""
        if sys.platform != "win32":
            pytest.skip("named pipes")
        result = cli(
            "helper", "--pipe", r"\\.\pipe\stayset-none", "--key", "00", check=1
        )
        assert result.returncode == 1
        assert "Cannot reach the app" in result.stderr
