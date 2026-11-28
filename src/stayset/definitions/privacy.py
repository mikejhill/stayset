"""Privacy, telemetry, and AI feature settings."""

from __future__ import annotations

from stayset.backends.registry import Hive
from stayset.kinds.registry import RegistryGroup
from stayset.models import Category, Restart, Risk

DATA_COLLECTION = RegistryGroup(
    Category.PRIVACY,
    Hive.HKLM,
    "SOFTWARE\\Policies\\Microsoft\\Windows\\DataCollection",
    tags=("telemetry",),
)
CURRENT_VERSION = RegistryGroup(
    Category.PRIVACY,
    Hive.HKCU,
    "Software\\Microsoft\\Windows\\CurrentVersion",
)
SYSTEM_POLICY = RegistryGroup(
    Category.PRIVACY,
    Hive.HKLM,
    "SOFTWARE\\Policies\\Microsoft\\Windows",
)
SERVICES = RegistryGroup(
    Category.PRIVACY,
    Hive.HKLM,
    "SYSTEM\\CurrentControlSet\\Services",
    restart=Restart.REBOOT,
)
SERVICE_START = {"automatic": 2, "manual": 3, "disabled": 4}

SETTINGS = (
    DATA_COLLECTION.choice(
        "privacy.telemetry_level",
        "AllowTelemetry",
        "Diagnostic data level",
        "How much diagnostic data Windows sends to Microsoft.",
        {"security": 0, "required": 1, "enhanced": 2, "optional": 3},
        recommended="required",
        details="'security' only takes effect on Enterprise and Education.",
    ),
    CURRENT_VERSION.boolean(
        "privacy.advertising_id",
        "Enabled",
        "Advertising ID",
        "Let apps use a per-user advertising ID.",
        subkey="AdvertisingInfo",
        absent=True,
        recommended=False,
        tags=("ads",),
    ),
    CURRENT_VERSION.boolean(
        "privacy.tailored_experiences",
        "TailoredExperiencesWithDiagnosticDataEnabled",
        "Tailored experiences",
        "Let Microsoft use diagnostic data for personalised tips and ads.",
        subkey="Privacy",
        absent=True,
        recommended=False,
        tags=("ads",),
    ),
    SYSTEM_POLICY.boolean(
        "privacy.activity_history",
        "PublishUserActivities",
        "Activity history",
        "Record apps and files used for Timeline-style activity history.",
        subkey="System",
        recommended=False,
    ),
    SYSTEM_POLICY.boolean(
        "privacy.consumer_features_disabled",
        "DisableWindowsConsumerFeatures",
        "Block suggested app installs",
        "Stop Windows installing promoted apps and games automatically.",
        subkey="CloudContent",
        recommended=True,
        tags=("ads", "bloat"),
    ),
    SYSTEM_POLICY.boolean(
        "privacy.recall_disabled",
        "DisableAIDataAnalysis",
        "Disable Recall snapshots",
        "Stop Windows Recall saving snapshots of the screen.",
        subkey="WindowsAI",
        recommended=True,
        tags=("ai",),
    ),
    RegistryGroup(
        Category.PRIVACY,
        Hive.HKCU,
        "Software\\Policies\\Microsoft\\Windows\\WindowsCopilot",
        restart=Restart.SIGN_OUT,
    ).boolean(
        "privacy.copilot_disabled",
        "TurnOffWindowsCopilot",
        "Turn off Windows Copilot",
        "Hide the legacy Windows Copilot sidebar.",
        tags=("ai",),
        details="Newer Windows builds ship Copilot as an app; uninstall it there.",
    ),
    SERVICES.choice(
        "privacy.telemetry_service",
        "Start",
        "Connected User Experiences service",
        "Startup type of DiagTrack, the service that uploads telemetry.",
        SERVICE_START,
        subkey="DiagTrack",
        risk=Risk.MEDIUM,
        tags=("telemetry", "service"),
    ),
)
