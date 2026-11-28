"""In-process tests of the application entry point and command dispatch."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stayset.__main__ import Application

pytestmark = pytest.mark.unit


class TestApplication:
    """Tests for Application."""

    @pytest.fixture
    def app(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AppRunner:
        """Runner with an isolated home and a sandbox registry."""
        monkeypatch.setenv("STAYSET_HOME", str(tmp_path / "home"))
        monkeypatch.setenv("NO_COLOR", "1")
        return AppRunner(tmp_path / "registry.json")

    def test_status_before_init(
        self, app: AppRunner, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Status succeeds before a config exists."""
        assert app.run() == 0

        assert "none managed" in capsys.readouterr().out

    def test_set_check_fix_and_undo(
        self, app: AppRunner, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A value can be set, checked, repaired, listed in history, and undone."""
        assert app.run("set", "edge.sidebar", "off") == 0
        assert app.run("doctor", "--check") == 3
        assert app.run("doctor", "--quiet") == 0
        assert app.registry() != {}
        assert app.run("history", "--json") == 0
        assert app.run("undo") == 0

        assert app.registry() == {}
        assert "edge.sidebar" in capsys.readouterr().out

    def test_browse_commands(
        self, app: AppRunner, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """List, show, and get print settings in text and JSON."""
        assert app.run("list", "edge", "--category", "browsers") == 0
        assert app.run("list", "--managed", "--json") == 0
        assert app.run("show", "edge.sidebar") == 0
        assert app.run("show", "edge.sidebar", "--json") == 0
        assert app.run("get", "taskbar.alignment") == 0

        assert '"center"' in capsys.readouterr().out

    def test_edit_commands(
        self, app: AppRunner, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Set with --apply, unset, and capture update the config and machine."""
        assert app.run("set", "edge.sidebar", "on", "--machine", "--apply") == 0
        assert app.run("unset", "edge.sidebar", "nope.nope", "--machine") == 0
        assert app.run("capture", "edge.*", "--include-defaults") == 0

        out = capsys.readouterr().out
        assert "nope.nope: was not managed" in out
        assert "Captured" in out

    def test_config_commands(
        self, app: AppRunner, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Init and every config action succeed on a fresh config."""
        assert app.run("init") == 0
        for action in ("path", "validate", "schema", "show"):
            assert app.run("config", action) == 0

        assert "is valid" in capsys.readouterr().out

    def test_schedule_unsupported_in_sandbox(
        self, app: AppRunner, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Schedule status works in the sandbox; installing is refused."""
        assert app.run("schedule", "status") == 0
        assert app.run("schedule", "install") == 1

        assert "not installed" in capsys.readouterr().out

    def test_app_errors_exit_1(
        self, app: AppRunner, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Expected errors are logged to stderr in one line and exit 1."""
        assert app.run("get", "edge.sidebr") == 1

        err = capsys.readouterr().err
        assert "Did you mean: edge.sidebar?" in err
        assert "Traceback" not in err

    def test_log_file(self, app: AppRunner, tmp_path: Path) -> None:
        """--log-file records doctor activity."""
        log = tmp_path / "logs" / "doctor.log"

        assert app.run("--log-file", str(log), "doctor") == 0

        assert "Doctor examined" in log.read_text(encoding="utf-8")

    def test_main_exits_with_run_status(self, app: AppRunner) -> None:
        """Main exits with the code returned by run."""
        with pytest.raises(SystemExit) as excinfo:
            Application.main(["--backend", app.backend, "status"])

        assert excinfo.value.code == 0

    def test_legacy_main_warns_and_runs(
        self,
        app: AppRunner,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """The machine-settings alias points at stayset, then runs normally."""
        monkeypatch.setattr("sys.argv", ["machine-settings"])
        with pytest.raises(SystemExit) as excinfo:
            Application.legacy_main(["--backend", app.backend, "status"])

        err = capsys.readouterr().err
        assert excinfo.value.code == 0
        assert "'machine-settings' is now 'stayset'" in err, f"stderr was {err!r}"


class AppRunner:
    """Runs Application in-process against one sandbox registry."""

    def __init__(self, sandbox: Path) -> None:
        self._sandbox = sandbox

    @property
    def backend(self) -> str:
        """The --backend value for the sandbox."""
        return f"sandbox:{self._sandbox}"

    def run(self, *args: str) -> int:
        """Run one command and return its exit code."""
        return Application().run(["--backend", self.backend, *args])

    def registry(self) -> object:
        """Return the sandbox registry contents."""
        if not self._sandbox.exists():
            return {}
        return json.loads(self._sandbox.read_text(encoding="utf-8"))
