"""System, power, and developer settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import override

from stayset.backends.registry import Hive, RegistryRef
from stayset.contract import Context, Setting
from stayset.exceptions import BackendError
from stayset.kinds.registry import RegistryGroup
from stayset.models import (
    Capability,
    Category,
    Mechanism,
    Observation,
    Restart,
    SettingInfo,
)
from stayset.values import BoolSpec, Scalar, ValueSpec

CONTROL = RegistryGroup(
    Category.SYSTEM,
    Hive.HKLM,
    "SYSTEM\\CurrentControlSet\\Control",
    restart=Restart.REBOOT,
)


@dataclass(frozen=True, slots=True)
class HibernationSetting(Setting):
    """Hibernation: read from the registry, changed with ``powercfg``.

    ``powercfg /hibernate off`` also deletes hiberfil.sys, which writing the
    registry value alone would not.
    """

    meta: SettingInfo
    ref: RegistryRef

    @override
    @property
    def info(self) -> SettingInfo:
        """Descriptive metadata."""
        return self.meta

    @override
    @property
    def spec(self) -> ValueSpec:
        """On or off."""
        return BoolSpec()

    @override
    def registry_refs(self) -> tuple[RegistryRef, ...]:
        """The value Windows keeps hibernation state in."""
        return (self.ref,)

    @override
    @property
    def target(self) -> str:
        """Where it is read and how it is applied."""
        return f"{self.ref} (applied with powercfg /hibernate)"

    @override
    def read(self, ctx: Context) -> Observation:
        """Read HibernateEnabled."""
        data = ctx.registry.read(self.ref)
        if data is None:
            return Observation(value=True, present=False)
        if data.value in (0, 1):
            return Observation(data.value == 1, present=True, raw=data.value)
        return Observation(None, present=True, raw=data.value)

    @override
    def apply(self, ctx: Context, value: Scalar | None) -> None:
        """Run ``powercfg /hibernate on|off``; ``None`` restores the default (on)."""
        state = "off" if value is False else "on"
        result = ctx.runner.run(["powercfg", "/hibernate", state])
        if not result.ok:
            raise BackendError(
                f"powercfg /hibernate {state} failed: "
                f"{(result.stderr or result.stdout).strip()}"
            )


SETTINGS = (
    HibernationSetting(
        SettingInfo(
            id="system.hibernation",
            title="Hibernation",
            summary="Allow hibernation and keep hiberfil.sys (often several GB).",
            category=Category.SYSTEM,
            mechanism=Mechanism.COMMAND,
            requires=frozenset({Capability.REGISTRY, Capability.POWERCFG}),
            app="Power",
            requires_admin=True,
            details="Turning it off also disables Fast Startup.",
        ),
        RegistryRef(
            Hive.HKLM, "SYSTEM\\CurrentControlSet\\Control\\Power", "HibernateEnabled"
        ),
    ),
    CONTROL.boolean(
        "system.fast_startup",
        "HiberbootEnabled",
        "Fast Startup",
        "Hybrid shutdown that hibernates the kernel to boot faster.",
        subkey="Session Manager\\Power",
        absent=True,
        recommended=False,
        app="Power",
        details="Off avoids dual-boot disk locks and 'uptime never resets'.",
    ),
    CONTROL.boolean(
        "system.long_paths",
        "LongPathsEnabled",
        "Long path support",
        "Let apps that opt in use paths longer than 260 characters.",
        subkey="FileSystem",
        absent=False,
        recommended=True,
        restart=Restart.NONE,
        tags=("developer",),
    ),
    RegistryGroup(
        Category.DEVELOPER,
        Hive.HKLM,
        "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\AppModelUnlock",
    ).boolean(
        "developer.developer_mode",
        "AllowDevelopmentWithoutDevLicense",
        "Developer Mode",
        "Sideload apps and create symlinks without administrator rights.",
        absent=False,
    ),
)
