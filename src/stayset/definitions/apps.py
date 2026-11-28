"""Application settings: Windows Terminal, VS Code, OneDrive, Git."""

from __future__ import annotations

from stayset.backends.registry import Hive
from stayset.codecs import BoolCodec, ChoiceCodec, TextCodec
from stayset.kinds.files import GitConfigSetting, JsonFileSetting
from stayset.kinds.registry import RegistryGroup
from stayset.models import (
    Capability,
    Category,
    Mechanism,
    Restart,
    SettingInfo,
)
from stayset.values import BoolSpec, ChoiceSpec, StringSpec

TERMINAL_SETTINGS = (
    "{LOCALAPPDATA}\\Packages\\Microsoft.WindowsTerminal_8wekyb3d8bbwe"
    "\\LocalState\\settings.json"
)
VSCODE_SETTINGS = "{APPDATA}\\Code\\User\\settings.json"

ONEDRIVE = RegistryGroup(
    Category.APPS,
    Hive.HKLM,
    "SOFTWARE\\Policies\\Microsoft\\Windows\\OneDrive",
    app="OneDrive",
    restart=Restart.SIGN_OUT,
    tags=("onedrive",),
)


class AppInfo:
    """Builds :class:`SettingInfo` for file- and command-based app settings."""

    @staticmethod
    def json(  # noqa: PLR0913 - declarative builder
        setting_id: str,
        title: str,
        summary: str,
        app: str,
        *,
        recommended: bool | int | str | None = None,
        tags: tuple[str, ...] = (),
    ) -> SettingInfo:
        """Info for a setting stored in an app's JSON file."""
        return SettingInfo(
            id=setting_id,
            title=title,
            summary=summary,
            category=Category.APPS,
            mechanism=Mechanism.JSON_FILE,
            requires=frozenset({Capability.FILESYSTEM}),
            app=app,
            restart=Restart.NONE,
            recommended=recommended,
            tags=tags,
        )

    @staticmethod
    def git(
        setting_id: str,
        title: str,
        summary: str,
        *,
        recommended: bool | int | str | None = None,
    ) -> SettingInfo:
        """Info for a global git config value."""
        return SettingInfo(
            id=setting_id,
            title=title,
            summary=summary,
            category=Category.DEVELOPER,
            mechanism=Mechanism.COMMAND,
            requires=frozenset({Capability.GIT}),
            app="Git",
            recommended=recommended,
            tags=("git",),
            references=("https://git-scm.com/docs/git-config",),
        )


SETTINGS = (
    JsonFileSetting(
        AppInfo.json(
            "terminal.copy_on_select",
            "Copy on select",
            "Copy text to the clipboard as soon as it is selected.",
            "Windows Terminal",
            recommended=True,
        ),
        TERMINAL_SETTINGS,
        ("copyOnSelect",),
        BoolSpec(),
        absent=False,
    ),
    JsonFileSetting(
        AppInfo.json(
            "terminal.theme",
            "Theme",
            "Windows Terminal application theme.",
            "Windows Terminal",
        ),
        TERMINAL_SETTINGS,
        ("theme",),
        ChoiceSpec(("system", "dark", "light")),
        absent="system",
    ),
    JsonFileSetting(
        AppInfo.json(
            "terminal.font_face",
            "Default font",
            "Font face for every Windows Terminal profile.",
            "Windows Terminal",
            recommended="Cascadia Mono",
        ),
        TERMINAL_SETTINGS,
        ("profiles", "defaults", "font", "face"),
        StringSpec(max_length=128, example="Cascadia Mono"),
    ),
    JsonFileSetting(
        AppInfo.json(
            "vscode.telemetry_level",
            "Telemetry level",
            "How much telemetry VS Code sends.",
            "Visual Studio Code",
            recommended="off",
            tags=("privacy", "telemetry"),
        ),
        VSCODE_SETTINGS,
        ("telemetry.telemetryLevel",),
        ChoiceSpec(("all", "error", "crash", "off")),
        absent="all",
    ),
    JsonFileSetting(
        AppInfo.json(
            "vscode.format_on_save",
            "Format on save",
            "Run the formatter every time a file is saved.",
            "Visual Studio Code",
        ),
        VSCODE_SETTINGS,
        ("editor.formatOnSave",),
        BoolSpec(),
        absent=False,
    ),
    JsonFileSetting(
        AppInfo.json(
            "vscode.auto_save",
            "Auto save",
            "When VS Code saves files automatically.",
            "Visual Studio Code",
        ),
        VSCODE_SETTINGS,
        ("files.autoSave",),
        ChoiceSpec(("off", "afterDelay", "onFocusChange", "onWindowChange")),
        absent="off",
    ),
    ONEDRIVE.boolean(
        "onedrive.sync_disabled",
        "DisableFileSyncNGSC",
        "Disable OneDrive",
        "Prevent OneDrive from syncing files on this machine.",
        details="Files already in OneDrive stay online; they stop syncing here.",
    ),
    GitConfigSetting(
        AppInfo.git(
            "git.autocrlf",
            "Line ending conversion",
            "core.autocrlf: how git converts line endings on checkout and commit.",
            recommended="input",
        ),
        "core.autocrlf",
        ChoiceCodec({"true": "true", "false": "false", "input": "input"}),
    ),
    GitConfigSetting(
        AppInfo.git(
            "git.default_branch",
            "Default branch name",
            "init.defaultBranch: the branch name for new repositories.",
            recommended="main",
        ),
        "init.defaultBranch",
        TextCodec(pattern=r"[A-Za-z0-9._/-]+", example="main"),
    ),
    GitConfigSetting(
        AppInfo.git(
            "git.pull_rebase",
            "Rebase on pull",
            "pull.rebase: rebase local commits instead of merging on git pull.",
        ),
        "pull.rebase",
        BoolCodec(on="true", off="false"),
    ),
    GitConfigSetting(
        AppInfo.git(
            "git.long_paths",
            "Long paths",
            "core.longpaths: allow paths longer than 260 characters on Windows.",
            recommended=True,
        ),
        "core.longpaths",
        BoolCodec(on="true", off="false"),
    ),
)
