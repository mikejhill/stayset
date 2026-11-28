"""Builds the :class:`Context` for the native system or a sandbox."""

from __future__ import annotations

import logging
import sys
from dataclasses import replace
from pathlib import Path

from stayset.backends.desktop import DesktopBackend, PlainDesktop, WindowsDesktop
from stayset.backends.filesystem import ChrootFileSystem, LocalFileSystem
from stayset.backends.packages import JsonFilePackages, PowerShellPackages
from stayset.backends.registry import (
    JsonFileRegistry,
    UnavailableRegistry,
    WindowsRegistry,
)
from stayset.backends.signatures import PowerShellSignatures
from stayset.backends.system import Environment, SubprocessRunner
from stayset.contract import Context
from stayset.exceptions import ConfigurationError
from stayset.models import Capability

logger = logging.getLogger(__name__)

SANDBOX_PREFIX = "sandbox:"


class ContextFactory:
    """Creates a context from a backend spec.

    * ``native`` - the real registry on Windows; elsewhere only file and git
      settings are supported.
    * ``sandbox:PATH`` - a JSON file stands in for the registry, so every
      feature can be tried (or tested) safely on any OS.
      ``STAYSET_SANDBOX_ADMIN=0`` simulates a non-elevated user. AppX
      packages live in ``PATH.packages.json``; actions (process and service
      control) are always skipped.
    """

    def __init__(self, environment: Environment | None = None) -> None:
        self._environment = environment or Environment.detect()

    def create(self, backend: str = "native") -> Context:
        """Build the context.

        Raises:
            ConfigurationError: If the backend spec is not recognised.
        """
        runner = SubprocessRunner()
        env = self._environment
        if backend == "native":
            return self._native(runner, env)
        if backend.startswith(SANDBOX_PREFIX):
            raw_path = backend.removeprefix(SANDBOX_PREFIX).strip()
            if not raw_path:
                raise ConfigurationError("sandbox backend needs a path: sandbox:PATH")
            path = Path(raw_path).expanduser()
            admin = (
                env.variables.get(
                    "STAYSET_SANDBOX_ADMIN",
                    env.variables.get("MACHINE_SETTINGS_SANDBOX_ADMIN", "1"),
                )
                != "0"
            )
            capabilities = {
                Capability.REGISTRY,
                Capability.FILESYSTEM,
                Capability.APPX,
            }
            if runner.available("git"):
                capabilities.add(Capability.GIT)
            return Context(
                registry=JsonFileRegistry(path),
                runner=runner,
                environment=replace(env, is_admin=admin),
                capabilities=frozenset(capabilities),
                backend_name=f"sandbox ({path})",
                packages=JsonFilePackages(path.with_name(path.name + ".packages.json")),
                desktop=self._desktop(env),
                files=ChrootFileSystem(path.with_name(path.name + ".files")),
            )
        raise ConfigurationError(
            f"Unknown backend {backend!r}; use 'native' or 'sandbox:PATH'"
        )

    @staticmethod
    def _native(runner: SubprocessRunner, env: Environment) -> Context:
        """Build a context backed by the real machine."""
        capabilities = {Capability.FILESYSTEM}
        if runner.available("git"):
            capabilities.add(Capability.GIT)
        if not env.is_windows:
            return Context(
                registry=UnavailableRegistry("No Windows registry on this OS"),
                runner=runner,
                environment=env,
                capabilities=frozenset(capabilities),
                backend_name="native (registry unavailable)",
            )
        capabilities |= {
            Capability.REGISTRY,
            Capability.POWERCFG,
            Capability.SCHTASKS,
            Capability.SERVICES,
            Capability.SHORTCUTS,
        }
        if runner.available("powershell.exe"):
            capabilities.add(Capability.APPX)
        return Context(  # pragma: no cover - Windows only
            registry=WindowsRegistry(),
            runner=runner,
            environment=env,
            capabilities=frozenset(capabilities),
            backend_name="native",
            packages=PowerShellPackages(runner),
            signatures=PowerShellSignatures(runner),
            desktop=WindowsDesktop(),
            files=LocalFileSystem(),
        )

    @staticmethod
    def _desktop(env: Environment) -> DesktopBackend:
        """Real windows on Windows (the sandbox still opens its app window)."""
        if (
            env.is_windows and sys.platform == "win32"
        ):  # pragma: no cover - Windows only
            return WindowsDesktop()
        return PlainDesktop()
