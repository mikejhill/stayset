"""Windows AI features: Copilot+ PC agents, Recall, semantic search, and Bing.

None of these settings touch the Windows AI component packages or the
``WSAIFabricSvc`` service: other features depend on them (philosophy P3).
"""

from __future__ import annotations

from stayset.backends.registry import Hive
from stayset.kinds.packages import AppxPackageSetting
from stayset.kinds.registry import RegistryGroup
from stayset.models import (
    Action,
    ActionKind,
    Capability,
    Category,
    Mechanism,
    Restart,
    Risk,
    SettingInfo,
)

WINDOWS_AI_CSP = (
    "https://learn.microsoft.com/windows/client-management/mdm/policy-csp-windowsai"
)
STOP_CLICK_TO_DO = Action(ActionKind.STOP_PROCESS, "ClickToDo")
RESTART_SEARCH = Action(ActionKind.RESTART_SERVICE, "WSearch")
BING_SEARCH_PACKAGE = "Microsoft.BingSearch"

WINDOWS_AI_POLICY = RegistryGroup(
    Category.AI_FEATURES,
    Hive.HKLM,
    "SOFTWARE\\Policies\\Microsoft\\Windows\\WindowsAI",
    restart=Restart.SIGN_OUT,
    tags=("ai", "copilot-plus"),
    references=(WINDOWS_AI_CSP,),
)
SEMANTIC_INDEXER = RegistryGroup(
    Category.AI_FEATURES,
    Hive.HKLM,
    "SOFTWARE\\Microsoft\\Windows Search\\SemanticIndexer",
    app="Windows Search",
    tags=("ai", "copilot-plus", "search"),
)
SHELL_COPILOT = RegistryGroup(
    Category.AI_FEATURES,
    Hive.HKCU,
    "Software\\Microsoft\\Windows\\Shell\\Copilot",
    restart=Restart.SIGN_OUT,
    tags=("ai", "copilot"),
)
SEARCH = RegistryGroup(
    Category.PRIVACY,
    Hive.HKCU,
    "Software\\Microsoft\\Windows\\CurrentVersion",
    app="Windows Search",
    restart=Restart.SIGN_OUT,
    tags=("search", "bing"),
)

SETTINGS = (
    WINDOWS_AI_POLICY.boolean(
        "ai.settings_agent_disabled",
        "DisableSettingsAgent",
        "Disable the Settings agent",
        "Turn off the AI agent that changes settings from search in Settings.",
        recommended=True,
    ),
    WINDOWS_AI_POLICY.boolean(
        "ai.click_to_do_disabled",
        "DisableClickToDo",
        "Disable Click to Do",
        "Turn off Click to Do, which analyses what is on screen to suggest actions.",
        recommended=True,
        actions=(STOP_CLICK_TO_DO,),
        details="Stayset stops a running ClickToDo process after the change.",
    ),
    WINDOWS_AI_POLICY.boolean(
        "ai.recall_allowed",
        "AllowRecallEnablement",
        "Allow Recall to be turned on",
        "Whether Recall can be enabled at all on this PC.",
        recommended=False,
        risk=Risk.MEDIUM,
        restart=Restart.REBOOT,
        details=(
            "Off makes Windows disable the Recall optional feature and may remove "
            "its files; turning it back on later needs a restart and re-download."
        ),
    ),
    SEMANTIC_INDEXER.boolean(
        "ai.semantic_indexing",
        "EnableSemanticIndexing",
        "Semantic indexing",
        "Build the on-device AI index that powers natural-language search.",
        undocumented=True,
        actions=(RESTART_SEARCH,),
        details=(
            "Undocumented value: Windows Update may reset it, which `doctor --check` "
            "reports as drift. Stayset restarts the WSearch service after a change."
        ),
    ),
    SHELL_COPILOT.boolean(
        "ai.copilot_available",
        "IsCopilotAvailable",
        "Copilot shell integration",
        "Whether Windows shows Copilot entry points in the shell.",
        undocumented=True,
        details="Undocumented value; pair it with privacy.copilot_disabled.",
    ),
    SEARCH.boolean(
        "search.bing_in_start",
        "BingSearchEnabled",
        "Bing results in Start search",
        "Send Start menu searches to Bing.",
        subkey="Search",
        absent=True,
        recommended=False,
    ),
    SEARCH.boolean(
        "search.cloud_content_microsoft_account",
        "IsMSACloudSearchEnabled",
        "Cloud search: Microsoft account",
        "Include OneDrive and Outlook content from your Microsoft account.",
        subkey="SearchSettings",
        absent=True,
        recommended=False,
    ),
    SEARCH.boolean(
        "search.cloud_content_work_account",
        "IsAADCloudSearchEnabled",
        "Cloud search: work or school account",
        "Include SharePoint and Outlook content from a work or school account.",
        subkey="SearchSettings",
        absent=True,
        recommended=False,
    ),
    SEARCH.boolean(
        "search.device_history",
        "IsDeviceSearchHistoryEnabled",
        "Search history on this device",
        "Keep your Windows search history to improve suggestions.",
        subkey="SearchSettings",
        absent=True,
        recommended=False,
    ),
    AppxPackageSetting(
        SettingInfo(
            id="ai.bing_search_app",
            title="Bing Search app",
            summary="The Microsoft Bing Search app that powers web results in search.",
            category=Category.AI_FEATURES,
            mechanism=Mechanism.APPX,
            requires=frozenset({Capability.APPX}),
            app="Windows Search",
            risk=Risk.HIGH,
            reversible=False,
            recovery=(
                f"Reinstall the {BING_SEARCH_PACKAGE} app from the Microsoft Store."
            ),
            tags=("ai", "bing", "search", "appx"),
            details=(
                "Removed for the signed-in user only; no elevation is used. "
                "Feature updates may reinstall it, which doctor reports as drift."
            ),
        ),
        BING_SEARCH_PACKAGE,
    ),
)
