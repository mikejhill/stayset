"""Windows Update policies.

Deferrals and active hours span several registry values, so they implement
the setting contract directly instead of using a one-value builder.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, override

from stayset.backends.registry import Hive, RegistryData, RegistryRef, RegKind
from stayset.contract import Context
from stayset.kinds.registry import MultiValueRegistrySetting, RegistryGroup
from stayset.models import Category, Observation, Restart, SettingInfo
from stayset.values import IntSpec, Scalar, StringSpec, ValueSpec

MAX_HOUR: Final = 23
HOURS_PER_DAY: Final = 24
MAX_ACTIVE_HOURS: Final = 18  # Windows limit for the active-hours window

WU = RegistryGroup(
    Category.WINDOWS_UPDATE,
    Hive.HKLM,
    "SOFTWARE\\Policies\\Microsoft\\Windows\\WindowsUpdate",
    app="Windows Update",
    tags=("updates",),
    references=(
        "https://learn.microsoft.com/windows/deployment/update/waas-wu-settings",
    ),
)
DELIVERY = RegistryGroup(
    Category.WINDOWS_UPDATE,
    Hive.HKLM,
    "SOFTWARE\\Policies\\Microsoft\\Windows\\DeliveryOptimization",
    app="Windows Update",
    tags=("updates", "network"),
)


@dataclass(frozen=True, slots=True)
class DeferralSetting(MultiValueRegistrySetting):
    """Defers an update class by N days: an enable flag plus a day count."""

    meta: SettingInfo
    flag: RegistryRef
    days: RegistryRef
    maximum: int

    @override
    @property
    def info(self) -> SettingInfo:
        """Descriptive metadata."""
        return self.meta

    @override
    @property
    def spec(self) -> ValueSpec:
        """Days, from 0 to ``maximum``."""
        return IntSpec(0, self.maximum, "days")

    @override
    @property
    def refs(self) -> list[RegistryRef]:
        """The flag and the day count."""
        return [self.flag, self.days]

    @override
    def read(self, ctx: Context) -> Observation:
        """Days when the flag is on; unrecognised for half-configured states."""
        flag = ctx.registry.read(self.flag)
        days = ctx.registry.read(self.days)
        raw = {"flag": None if flag is None else flag.value}
        raw["days"] = None if days is None else days.value
        if flag is None and days is None:
            return Observation(None, present=False, raw=raw)
        if flag is not None and flag.value == 1 and days is not None:
            value = days.value
            if isinstance(value, int) and 0 <= value <= self.maximum:
                return Observation(value, present=True, raw=raw)
        return Observation(None, present=True, raw=raw)

    @override
    def apply(self, ctx: Context, value: Scalar | None) -> None:
        """Write both values, or remove both."""
        if value is None:
            self.delete_all(ctx)
            return
        ctx.registry.write(self.flag, RegistryData(RegKind.DWORD, 1))
        ctx.registry.write(self.days, RegistryData(RegKind.DWORD, int(value)))


@dataclass(frozen=True, slots=True)
class ActiveHoursSetting(MultiValueRegistrySetting):
    """Hours (``"8-23"``) during which Windows will not restart for updates."""

    meta: SettingInfo
    switch: RegistryRef
    start: RegistryRef
    end: RegistryRef

    pattern = re.compile(r"(\d{1,2})-(\d{1,2})")

    @override
    @property
    def info(self) -> SettingInfo:
        """Descriptive metadata."""
        return self.meta

    @override
    @property
    def spec(self) -> ValueSpec:
        """``start-end`` in 24-hour clock hours."""
        return StringSpec(pattern=r"\d{1,2}-\d{1,2}", max_length=5, example="8-23")

    @override
    @property
    def refs(self) -> list[RegistryRef]:
        """The policy switch and both hours."""
        return [self.switch, self.start, self.end]

    @override
    def validate(self, value: object) -> list[str]:
        """Check the format, then that both hours are 0-23 and differ."""
        # Explicit super(): slots=True rebuilds the class, breaking zero-arg super()
        problems = super(ActiveHoursSetting, self).validate(value)
        if problems or value is None:
            return problems
        match = self.pattern.fullmatch(str(value))
        if match is None:
            return [f"expected start-end hours like 8-23, got {value!r}"]
        start, end = int(match.group(1)), int(match.group(2))
        if start > MAX_HOUR or end > MAX_HOUR:
            return ["hours must be between 0 and 23"]
        if start == end:
            return ["start and end hours must differ"]
        if (end - start) % HOURS_PER_DAY > MAX_ACTIVE_HOURS:
            return ["Windows allows at most 18 active hours"]
        return []

    @override
    def read(self, ctx: Context) -> Observation:
        """``start-end`` when the policy is on."""
        values = self.read_all(ctx)
        raw = {key: None if d is None else d.value for key, d in values.items()}
        switch, start, end = (values[str(ref)] for ref in self.refs)
        if switch is None and start is None and end is None:
            return Observation(None, present=False, raw=raw)
        if switch is None or switch.value != 1 or start is None or end is None:
            return Observation(None, present=True, raw=raw)
        return Observation(f"{start.value}-{end.value}", present=True, raw=raw)

    @override
    def apply(self, ctx: Context, value: Scalar | None) -> None:
        """Write the switch and both hours, or remove them."""
        if value is None:
            self.delete_all(ctx)
            return
        match = self.pattern.fullmatch(str(value))
        if match is None:
            raise ValueError(f"Invalid active hours {value!r}")
        ctx.registry.write(self.switch, RegistryData(RegKind.DWORD, 1))
        ctx.registry.write(self.start, RegistryData(RegKind.DWORD, int(match[1])))
        ctx.registry.write(self.end, RegistryData(RegKind.DWORD, int(match[2])))


SETTINGS = (
    WU.boolean(
        "windows_update.no_auto_reboot",
        "NoAutoRebootWithLoggedOnUsers",
        "No automatic restart while signed in",
        "Never restart automatically for updates while someone is signed in.",
        subkey="AU",
        recommended=True,
    ),
    WU.choice(
        "windows_update.mode",
        "AUOptions",
        "Automatic update behaviour",
        "How Windows downloads and installs updates.",
        {
            "notify_download": 2,
            "auto_download_notify_install": 3,
            "auto_download_scheduled_install": 4,
            "user_choice": 5,
        },
        subkey="AU",
        details="Takes effect alongside NoAutoUpdate=0 (the default).",
    ),
    WU.boolean(
        "windows_update.exclude_drivers",
        "ExcludeWUDriversInQualityUpdate",
        "Exclude driver updates",
        "Do not install drivers through Windows Update.",
        details="Useful when vendor drivers (GPU, audio) keep being replaced.",
    ),
    DeferralSetting(
        WU.info(
            "windows_update.defer_feature_days",
            "Defer feature updates",
            "Days to wait before installing new Windows versions.",
            {"recommended": 90},
        ),
        WU.ref("DeferFeatureUpdates"),
        WU.ref("DeferFeatureUpdatesPeriodInDays"),
        maximum=365,
    ),
    DeferralSetting(
        WU.info(
            "windows_update.defer_quality_days",
            "Defer quality updates",
            "Days to wait before installing monthly cumulative updates.",
            {"recommended": 7},
        ),
        WU.ref("DeferQualityUpdates"),
        WU.ref("DeferQualityUpdatesPeriodInDays"),
        maximum=30,
    ),
    ActiveHoursSetting(
        WU.info(
            "windows_update.active_hours",
            "Active hours",
            "Hours (start-end, 24h) when Windows will not restart for updates.",
            {"recommended": "8-23"},
        ),
        WU.ref("SetActiveHours"),
        WU.ref("ActiveHoursStart"),
        WU.ref("ActiveHoursEnd"),
    ),
    DELIVERY.choice(
        "windows_update.delivery_optimization",
        "DODownloadMode",
        "Delivery Optimization",
        "Where update downloads may come from (and be shared to).",
        {
            "http_only": 0,
            "lan": 1,
            "group": 2,
            "internet": 3,
            "simple": 99,
            "bypass": 100,
        },
        recommended="lan",
        restart=Restart.NONE,
    ),
)
