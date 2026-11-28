"""File Explorer, taskbar, and Start settings."""

from __future__ import annotations

from stayset.backends.registry import Hive
from stayset.kinds.registry import RegistryGroup
from stayset.models import Category, Restart

ADVANCED = RegistryGroup(
    Category.EXPLORER,
    Hive.HKCU,
    "Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\Advanced",
    app="File Explorer",
    restart=Restart.EXPLORER,
)
SEARCH = RegistryGroup(
    Category.EXPLORER,
    Hive.HKCU,
    "Software\\Microsoft\\Windows\\CurrentVersion\\Search",
    app="Taskbar",
    restart=Restart.EXPLORER,
)
CONTEXT_MENU = RegistryGroup(
    Category.EXPLORER,
    Hive.HKCU,
    "Software\\Classes\\CLSID\\{86ca1aa0-34aa-4e8b-a509-50c905bae2a2}",
    app="File Explorer",
    restart=Restart.EXPLORER,
)
EXPLORER_POLICY = RegistryGroup(
    Category.EXPLORER,
    Hive.HKCU,
    "Software\\Policies\\Microsoft\\Windows\\Explorer",
    app="Start menu",
    restart=Restart.SIGN_OUT,
)
WIDGETS_POLICY = RegistryGroup(
    Category.EXPLORER,
    Hive.HKLM,
    "SOFTWARE\\Policies\\Microsoft\\Dsh",
    app="Taskbar",
    restart=Restart.SIGN_OUT,
)

SETTINGS = (
    ADVANCED.boolean(
        "explorer.show_file_extensions",
        "HideFileExt",
        "Show file extensions",
        "Show extensions such as .exe and .pdf on every file.",
        on=0,
        off=1,
        absent=False,
        recommended=True,
        tags=("security",),
        details="Hidden extensions make 'invoice.pdf.exe' look like a PDF.",
    ),
    ADVANCED.boolean(
        "explorer.show_hidden_files",
        "Hidden",
        "Show hidden files",
        "Show files and folders marked hidden.",
        on=1,
        off=2,
        absent=False,
    ),
    ADVANCED.boolean(
        "explorer.show_protected_os_files",
        "ShowSuperHidden",
        "Show protected system files",
        "Show operating system files that are normally hidden.",
        absent=False,
        recommended=False,
    ),
    ADVANCED.choice(
        "explorer.open_to",
        "LaunchTo",
        "Open File Explorer to",
        "The page a new File Explorer window starts on.",
        {"this_pc": 1, "home": 2, "downloads": 3},
        absent="home",
        recommended="this_pc",
    ),
    ADVANCED.choice(
        "taskbar.alignment",
        "TaskbarAl",
        "Taskbar alignment",
        "Where taskbar icons sit (Windows 11).",
        {"left": 0, "center": 1},
        absent="center",
        app="Taskbar",
    ),
    ADVANCED.boolean(
        "taskbar.task_view_button",
        "ShowTaskViewButton",
        "Task View button",
        "Show the Task View button on the taskbar.",
        absent=True,
        app="Taskbar",
    ),
    ADVANCED.boolean(
        "taskbar.clock_seconds",
        "ShowSecondsInSystemClock",
        "Seconds in clock",
        "Show seconds in the taskbar clock.",
        absent=False,
        app="Taskbar",
    ),
    ADVANCED.boolean(
        "taskbar.end_task",
        "TaskbarEndTask",
        "End task in taskbar menu",
        "Add 'End task' to the right-click menu of taskbar apps.",
        subkey="TaskbarDeveloperSettings",
        absent=False,
        recommended=True,
        app="Taskbar",
    ),
    ADVANCED.boolean(
        "start.recommendations",
        "Start_IrisRecommendations",
        "Start menu recommendations",
        "Show tips, app promotions, and recommended content in Start.",
        absent=True,
        recommended=False,
        app="Start menu",
        tags=("ads",),
    ),
    SEARCH.choice(
        "taskbar.search",
        "SearchboxTaskbarMode",
        "Taskbar search",
        "How search appears on the taskbar.",
        {"hidden": 0, "icon": 1, "box": 2, "icon_and_label": 3},
        absent="box",
        recommended="icon",
    ),
    CONTEXT_MENU.presence(
        "explorer.classic_context_menu",
        "",
        "Classic context menu",
        "Show the full Windows 10 style right-click menu without 'Show more'.",
        subkey="InprocServer32",
        recommended=True,
        details="Works by registering an empty COM override for the new menu.",
    ),
    EXPLORER_POLICY.boolean(
        "start.web_search_disabled",
        "DisableSearchBoxSuggestions",
        "No web results in Start search",
        "Stop Start search sending queries to Bing and showing web results.",
        recommended=True,
        tags=("privacy", "bing"),
    ),
    WIDGETS_POLICY.boolean(
        "taskbar.widgets",
        "AllowNewsAndInterests",
        "Widgets",
        "Allow the Widgets board and its taskbar button.",
        recommended=False,
        tags=("news",),
    ),
)
