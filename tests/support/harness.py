"""Builders shared by the integration tests."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from stayset.backends.system import Environment
from stayset.config import AppPaths
from stayset.context import ContextFactory
from stayset.service import SettingsService


class Harness:
    """Builders shared by the integration tests."""

    @staticmethod
    def sandbox_service(
        tmp_path: Path, environment: Environment, *, admin: bool = True
    ) -> SettingsService:
        """Build a service over the native context with a sandbox registry."""
        env = replace(
            environment,
            variables={
                **environment.variables,
                "STAYSET_SANDBOX_ADMIN": "1" if admin else "0",
            },
        )
        ctx = ContextFactory(env).create(f"sandbox:{tmp_path / 'registry.json'}")
        paths = AppPaths(tmp_path / "config")
        return SettingsService(paths, paths.config, ctx)
