"""What Explorer loads: shell entries, their kinds, scopes, and where they show."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Final

from stayset.values import JsonObject

CLSID_PATTERN: Final = re.compile(
    r"\{?([0-9a-fA-F]{8})-?([0-9a-fA-F]{4})-?([0-9a-fA-F]{4})-?"
    r"([0-9a-fA-F]{4})-?([0-9a-fA-F]{12})\}?"
)


class ShellKind(Enum):
    """The kind of extension point an entry uses."""

    VERB = "verb"
    CONTEXT_MENU = "context-menu-handler"
    PROPERTY_SHEET = "property-sheet"
    COPY_HOOK = "copy-hook"
    DRAG_DROP = "drag-drop-handler"
    ICON_HANDLER = "icon-handler"
    THUMBNAIL = "thumbnail-handler"
    PREVIEW = "preview-handler"
    OVERLAY = "icon-overlay"
    PACKAGED = "packaged-command"
    NAMESPACE = "namespace"
    SEND_TO = "send-to"
    SHELL_NEW = "new-item"

    @property
    def is_com(self) -> bool:
        """Whether entries of this kind are COM classes Explorer can block."""
        return self not in {
            ShellKind.VERB,
            ShellKind.NAMESPACE,
            ShellKind.SEND_TO,
            ShellKind.SHELL_NEW,
        }


class ShellScope(Enum):
    """Where an entry is registered."""

    HKCU = "hkcu"
    HKLM = "hklm"
    PACKAGE = "package"
    USER_FILES = "user-files"


class ShellMenu(Enum):
    """The Explorer surface an entry changes."""

    CLASSIC = "classic menu (Show more options)"
    MODERN = "Windows 11 menu"
    PROPERTIES = "Properties dialog"
    FILE_OPERATIONS = "copy, move, and delete"
    DRAG = "right-drag menu"
    ICONS = "file icons"
    THUMBNAILS = "thumbnails"
    PREVIEW_PANE = "preview pane"
    OVERLAYS = "icon overlays"
    NAVIGATION = "navigation pane and This PC"
    SEND_TO = "Send to submenu"
    NEW = "New submenu"


class Clsid:
    """Normalizes COM class ids."""

    @staticmethod
    def parse(text: str) -> str | None:
        """Return ``{XXXXXXXX-...}`` in upper case, or None if ``text`` is not one."""
        match = CLSID_PATTERN.fullmatch(text.strip())
        if match is None:
            return None
        return "{" + "-".join(match.groups()).upper() + "}"

    @staticmethod
    def compact(clsid: str) -> str:
        """The 32 lowercase hex digits used in setting ids."""
        return re.sub(r"[^0-9a-f]", "", clsid.lower())

    @staticmethod
    def expand(compact: str) -> str | None:
        """Turn 32 hex digits back into ``{XXXXXXXX-...}``, or None."""
        return Clsid.parse(compact) if len(compact) == 32 else None  # noqa: PLR2004


@dataclass(frozen=True, slots=True)
class ShellEntry:
    """One item Explorer loads, with what is known about it.

    Attributes:
        key: Stable identity within an inventory (the setting id, or a
            ``readonly:`` key for entries Stayset cannot toggle).
        kind: The extension point.
        scope: Where it is registered.
        name: The registry key, value, or file name as registered.
        title: A readable name.
        locations: Every registry path or file that registers it.
        targets: What it applies to, such as ``Folders`` or ``.txt files``.
        menus: The Explorer surfaces it changes.
        clsid: The COM class, for COM-based kinds.
        server: The DLL or program that implements it.
        app: The owning app, derived from the server path or package.
        toggle_reason: Empty when Stayset can toggle it; otherwise why not.
        system: Whether Windows itself provides it.
        note: Extra facts, such as an icon overlay beyond Explorer's limit.
    """

    key: str
    kind: ShellKind
    scope: ShellScope
    name: str
    title: str
    locations: tuple[str, ...]
    targets: tuple[str, ...]
    menus: tuple[ShellMenu, ...]
    clsid: str | None = None
    server: str = ""
    app: str = ""
    toggle_reason: str = ""
    system: bool = False
    note: str = ""

    @property
    def toggleable(self) -> bool:
        """Whether Stayset can enable and disable this entry."""
        return not self.toggle_reason

    def matches(self, text: str) -> bool:
        """Case-insensitive search over name, title, app, server, and targets."""
        haystack = " ".join(
            [self.key, self.name, self.title, self.app, self.server, *self.targets]
        ).lower()
        return all(word in haystack for word in text.lower().split())

    def to_dict(self) -> JsonObject:
        """Serialize for JSON output and the app."""
        return {
            "key": self.key,
            "kind": self.kind.value,
            "scope": self.scope.value,
            "name": self.name,
            "title": self.title,
            "locations": list(self.locations),
            "targets": list(self.targets),
            "menus": [menu.value for menu in self.menus],
            "clsid": self.clsid,
            "server": self.server,
            "app": self.app,
            "toggleable": self.toggleable,
            "toggle_reason": self.toggle_reason,
            "system": self.system,
            "note": self.note,
        }
