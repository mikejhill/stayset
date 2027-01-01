"""Real components wired together: sandbox registry, files, git, HTTP."""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from stayset.backends.system import Environment, SubprocessRunner
from stayset.config import AppPaths
from stayset.context import ContextFactory
from stayset.contract import Context
from stayset.exceptions import ConfigurationError
from stayset.models import Capability, Status
from stayset.service import SettingsService
from support.harness import Harness

pytestmark = pytest.mark.integration


class TestContextFactory:
    """Tests for ContextFactory."""

    def test_native_on_this_os(self, environment: Environment) -> None:
        """Native on this OS."""
        ctx = ContextFactory(replace(environment, is_windows=False)).create("native")
        assert Capability.REGISTRY not in ctx.capabilities
        assert Capability.FILESYSTEM in ctx.capabilities
        assert "registry unavailable" in ctx.backend_name

    def test_sandbox(self, tmp_path: Path, environment: Environment) -> None:
        """A sandbox backend has a registry, no powercfg, and admin rights."""
        ctx = ContextFactory(environment).create(f"sandbox:{tmp_path / 'r.json'}")
        assert Capability.REGISTRY in ctx.capabilities
        assert Capability.POWERCFG not in ctx.capabilities
        assert ctx.environment.is_admin
        assert ctx.backend_name.startswith("sandbox")

    def test_sandbox_non_admin(self, tmp_path: Path, environment: Environment) -> None:
        """The sandbox can simulate a non-admin user."""
        env = replace(environment, variables={"STAYSET_SANDBOX_ADMIN": "0"})
        assert (
            not ContextFactory(env)
            .create(f"sandbox:{tmp_path}/r.json")
            .environment.is_admin
        )

    @pytest.mark.parametrize("backend", ["sandbox:", "cloud", ""])
    def test_bad_backend(self, environment: Environment, backend: str) -> None:
        """Unknown backends raise ConfigurationError."""
        with pytest.raises(ConfigurationError):
            ContextFactory(environment).create(backend)


class TestSandboxLifecycle:
    """Tests for SandboxLifecycle."""

    def test_state_persists_between_invocations(
        self, tmp_path: Path, environment: Environment
    ) -> None:
        """State persists between invocations."""
        first = Harness.sandbox_service(tmp_path, environment)
        first.init(recommended=True)
        report = first.doctor(fix=True)
        assert report.count(Status.FIXED) > 40
        # A brand-new process sees the same registry file and config.
        second = Harness.sandbox_service(tmp_path, environment)
        again = second.doctor(fix=False)
        assert again.count(Status.DRIFTED) == 0
        raw = json.loads((tmp_path / "registry.json").read_text())
        registry = {key.lower(): value for key, value in raw.items()}
        assert registry[
            "hkcu\\software\\microsoft\\windows\\currentversion\\explorer\\advanced\\hidefileext"
        ] == {
            "kind": "REG_DWORD",
            "value": 0,
        }

    def test_drift_from_outside_is_repaired_and_undo_restores_it(
        self, tmp_path: Path, environment: Environment
    ) -> None:
        """Drift from outside is repaired and undo restores it."""
        service = Harness.sandbox_service(tmp_path, environment)
        service.set_desired("explorer.show_file_extensions", value=True)
        service.doctor(fix=True)
        # Something (a Windows update, another tool) flips it back.
        path = tmp_path / "registry.json"
        data = json.loads(path.read_text())
        key = next(k for k in data if k.lower().endswith("hidefileext"))
        data[key]["value"] = 1
        path.write_text(json.dumps(data))
        service = Harness.sandbox_service(tmp_path, environment)
        assert service.doctor(fix=False).findings[0].status is Status.DRIFTED
        assert service.doctor(fix=True).findings[0].status is Status.FIXED
        service.undo()
        assert json.loads(path.read_text())[key]["value"] == 1

    def test_non_admin_cannot_touch_stayset(
        self, tmp_path: Path, environment: Environment
    ) -> None:
        """Non admin cannot touch machine settings."""
        service = Harness.sandbox_service(tmp_path, environment, admin=False)
        service.set_desired("edge.sidebar", value=False)
        service.set_desired("taskbar.alignment", "left")
        statuses = {f.setting_id: f.status for f in service.doctor(fix=True).findings}
        assert statuses == {
            "edge.sidebar": Status.NEEDS_ADMIN,
            "taskbar.alignment": Status.FIXED,
        }

    def test_layered_config_across_machines(
        self, tmp_path: Path, environment: Environment
    ) -> None:
        """Layered config across machines."""
        shared = tmp_path / "OneDrive" / "baseline.json"
        shared.parent.mkdir()
        shared.write_text(
            json.dumps(
                {"settings": {"taskbar.alignment": "left", "edge.sidebar": False}}
            )
        )
        service = Harness.sandbox_service(tmp_path, environment)
        service.init()
        document = service.store.document()
        document["includes"] = [str(shared)]
        document["machines"] = {
            "testbox": {"settings": {"taskbar.alignment": "center"}}
        }
        service.store.path.write_text(json.dumps(document))
        resolved = service.resolve()
        assert resolved.desired == {
            "taskbar.alignment": "center",
            "edge.sidebar": False,
        }
        service.doctor(fix=True)
        assert service.view("taskbar.alignment").state == "compliant"
        # Editing never touches the shared baseline.
        service.set_desired("edge.sidebar", value=True)
        assert json.loads(shared.read_text())["settings"]["edge.sidebar"] is False

    def test_plugins_and_custom_settings_end_to_end(
        self, tmp_path: Path, environment: Environment
    ) -> None:
        """Plugins and custom settings end to end."""
        service = Harness.sandbox_service(tmp_path, environment)
        plugins = service.paths.plugins
        plugins.mkdir(parents=True)
        (plugins / "mine.py").write_text(
            "from stayset.backends.registry import Hive\n"
            "from stayset.kinds.registry import RegistryGroup\n"
            "from stayset.models import Category\n"
            "G = RegistryGroup(Category.CUSTOM, Hive.HKCU, 'Software\\\\Mine')\n"
            "SETTINGS = (G.integer('mine.level', 'Level', 'Level', 'A level.',\n"
            "                      minimum=0, maximum=3),)\n"
        )
        service.init()
        document = service.store.document()
        document["custom_settings"] = [
            {
                "id": "custom.menu_delay",
                "title": "Menu delay",
                "type": "registry",
                "hive": "HKCU",
                "key": "Control Panel\\Desktop",
                "name": "MenuShowDelay",
                "value": {"type": "int", "min": 0, "max": 4000},
            }
        ]
        service.store.path.write_text(json.dumps(document))
        service.set_desired("mine.level", 2)
        service.set_desired("custom.menu_delay", 100)
        report = service.doctor(fix=True)
        assert {f.status for f in report.findings} == {Status.FIXED}
        schema = json.loads(service.paths.schema.read_text())
        assert {"mine.level", "custom.menu_delay"} <= set(
            schema["properties"]["settings"]["properties"]
        )

    def test_json_file_settings_on_real_files(
        self, tmp_path: Path, environment: Environment
    ) -> None:
        """JSON file settings on real files."""
        terminal = (
            Path(environment.variables["LOCALAPPDATA"])
            / "Packages"
            / "Microsoft.WindowsTerminal_8wekyb3d8bbwe"
            / "LocalState"
            / "settings.json"
        )
        terminal.parent.mkdir(parents=True)
        terminal.write_text(
            '{\n  // my comment\n  "theme": "light",\n  "profiles": {"list": []},\n}'
        )
        service = Harness.sandbox_service(tmp_path, environment)
        service.set_desired("terminal.theme", "dark")
        service.set_desired("terminal.font_face", "Cascadia Code")
        assert {f.status for f in service.doctor(fix=True).findings} == {Status.FIXED}
        saved = json.loads(terminal.read_text())
        assert saved["theme"] == "dark"
        assert saved["profiles"] == {
            "list": [],
            "defaults": {"font": {"face": "Cascadia Code"}},
        }
        assert (terminal.parent / "settings.json.stayset.bak").exists()
        service.undo()
        assert json.loads(terminal.read_text())["theme"] == "light"


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
class TestRealGit:
    """Tests for RealGit."""

    def test_git_settings_with_real_git(
        self, tmp_path: Path, ctx: Context, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Git settings with real git."""
        gitconfig = tmp_path / "gitconfig"
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
        real = replace(ctx, runner=SubprocessRunner())
        paths = AppPaths(tmp_path / "config")
        service = SettingsService(paths, paths.config, real)
        service.set_desired("git.default_branch", "main")
        service.set_desired("git.autocrlf", "input")
        service.set_desired("git.pull_rebase", value=True)
        assert {f.status for f in service.doctor(fix=True).findings} == {Status.FIXED}
        text = gitconfig.read_text()
        assert "defaultBranch = main" in text
        assert "rebase = true" in text
        assert service.doctor(fix=False).healthy
        service.undo()
        assert "defaultBranch" not in gitconfig.read_text()
