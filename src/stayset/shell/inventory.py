"""Discovers shell entries from the registry, package manifests, and the profile."""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import PureWindowsPath
from typing import Final

from stayset.backends.registry import Hive, RegistryBackend, RegistryData
from stayset.backends.system import Environment
from stayset.contract import Context
from stayset.exceptions import AppError
from stayset.shell.model import Clsid, ShellEntry, ShellKind, ShellMenu, ShellScope

logger = logging.getLogger(__name__)

CLASSES: Final = "Software\\Classes"
EXPLORER: Final = "Software\\Microsoft\\Windows\\CurrentVersion\\Explorer"
OVERLAYS: Final = f"{EXPLORER}\\ShellIconOverlayIdentifiers"
OVERLAY_LIMIT: Final = 15
SCOPES: Final = {Hive.HKCU: ShellScope.HKCU, Hive.HKLM: ShellScope.HKLM}
# Folders that hold apps rather than name one.
GENERIC_FOLDERS: Final = frozenset({"common files", "programs", "microsoft", "bin"})
VERSION_FOLDER: Final = re.compile(r"[\d.]+")

# Class keys whose verbs and handlers appear in Explorer's context menus.
ROOTS: Final = {
    "*": ("files", "All files"),
    "AllFilesystemObjects": ("items", "Files and folders"),
    "Directory": ("folders", "Folders"),
    "Directory\\Background": ("background", "Folder background"),
    "Drive": ("drives", "Drives"),
    "Folder": ("all_folders", "Folders and special folders"),
    "DesktopBackground": ("desktop", "Desktop background"),
    "LibraryFolder": ("libraries", "Libraries"),
}
HANDLER_GROUPS: Final = {
    "ContextMenuHandlers": (ShellKind.CONTEXT_MENU, ShellMenu.CLASSIC),
    "PropertySheetHandlers": (ShellKind.PROPERTY_SHEET, ShellMenu.PROPERTIES),
    "DragDropHandlers": (ShellKind.DRAG_DROP, ShellMenu.DRAG),
    "CopyHookHandlers": (ShellKind.COPY_HOOK, ShellMenu.FILE_OPERATIONS),
}
# Per-type handlers registered as shellex\{interface id} (deep scan only).
TYPE_HANDLERS: Final = {
    "{E357FCCD-A995-4576-B01F-234630154E96}": (
        ShellKind.THUMBNAIL,
        ShellMenu.THUMBNAILS,
    ),
    "{8895B1C6-B41F-4C1C-A562-0D564250836F}": (
        ShellKind.PREVIEW,
        ShellMenu.PREVIEW_PANE,
    ),
    "IconHandler": (ShellKind.ICON_HANDLER, ShellMenu.ICONS),
}
NAMESPACES: Final = (
    (f"{EXPLORER}\\Desktop\\NameSpace", "Desktop and navigation pane"),
    (f"{EXPLORER}\\MyComputer\\NameSpace", "This PC"),
)
READ_ONLY_REASONS: Final = {
    ShellKind.NAMESPACE: (
        "Namespace extensions back folders such as OneDrive; Stayset lists them "
        "but does not hide them yet."
    ),
    ShellKind.SEND_TO: "Send To items are shortcuts in your SendTo folder.",
    ShellKind.SHELL_NEW: (
        "New items come from ShellNew keys, which have no documented switch."
    ),
}


class Slugs:
    """Turns registry names into setting-id fragments."""

    @staticmethod
    def of(text: str) -> str:
        """Lowercase letters, digits, and underscores; never empty."""
        slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
        return slug or "unnamed"


class Servers:
    """Facts about the program or DLL behind an entry."""

    def __init__(self, environment: Environment) -> None:
        self._environment = environment

    def path_of(self, command: str) -> str:
        """The program path in a command line or registry path, variables expanded."""
        text = command.strip()
        if text.startswith('"'):
            text = text[1:].split('"', 1)[0]
        else:
            first = text.split(" ", 1)[0]
            match = re.match(r"(.+?\.(?:exe|dll|cmd|bat|com))\b", text, re.IGNORECASE)
            # A bare program name (rundll32 shell32.dll) is the program itself.
            bare = "\\" not in first and "." not in first
            text = first if bare or match is None else match.group(1)
        return re.sub(
            r"%([^%]+)%", lambda m: self._variable(m.group(1)) or m.group(0), text
        )

    def app_of(self, path: str) -> str:
        """The owning app's folder name, ``Windows``, or a package name."""
        if not path:
            return ""
        parts = PureWindowsPath(path).parts
        lowered = [part.lower() for part in parts]
        if "windowsapps" in lowered:
            package = parts[lowered.index("windowsapps") + 1]
            name = package.split("_", 1)[0]
            return name[:-4] if name.lower().endswith(".exe") else name
        if self.is_system(path):
            return "Windows"
        for marker in ("program files", "program files (x86)", "local", "roaming"):
            if marker in lowered:
                folders = parts[lowered.index(marker) + 1 : -1]
                named = [f for f in folders if f.lower() not in GENERIC_FOLDERS]
                if named:
                    return named[0]
        folders = [f for f in parts[1:-1] if not VERSION_FOLDER.fullmatch(f)]
        return folders[-1] if folders else ""

    def is_system(self, path: str) -> bool:
        """Whether the path is inside the Windows folder."""
        root = (self._variable("SystemRoot") or "C:\\Windows").lower().rstrip("\\")
        return path.lower().startswith(root + "\\")

    def _variable(self, name: str) -> str | None:
        """An environment variable, matched case-insensitively."""
        for key, value in self._environment.variables.items():
            if key.upper() == name.upper():
                return value
        return None


@dataclass(frozen=True, slots=True)
class Registration:
    """Where and how one entry is registered."""

    kind: ShellKind
    scope: ShellScope
    name: str
    location: str
    target: str
    menu: ShellMenu


@dataclass(frozen=True, slots=True)
class ClassInfo:
    """What the registry says about one COM class."""

    name: str
    server: str


class ShellInventory:
    """Reads every shell entry this machine registers. Never writes."""

    def __init__(self, ctx: Context) -> None:
        self._registry: RegistryBackend = ctx.registry
        self._ctx = ctx
        self._servers = Servers(ctx.environment)

    def scan(self, *, deep: bool = False, packages: bool = True) -> list[ShellEntry]:
        """Every entry, de-duplicated by key and sorted by kind and title.

        Args:
            deep: Also scan every file type's verbs and per-type handlers.
            packages: Also read package manifests (slower: a few seconds).
        """
        entries: list[ShellEntry] = []
        for hive in (Hive.HKCU, Hive.HKLM):
            entries.extend(self._verbs(hive))
            entries.extend(self._handlers(hive))
            entries.extend(self._overlays(hive))
            entries.extend(self._namespaces(hive))
            entries.extend(self._shell_new(hive))
            if deep:
                entries.extend(self._deep(hive))
        if packages:
            entries.extend(self._packaged())
        entries.extend(self._send_to())
        merged = self._merge(entries)
        return sorted(merged, key=lambda e: (e.kind.value, e.title.lower(), e.key))

    # Registry helpers

    def _subkeys(self, hive: Hive, key: str) -> list[str]:
        """Subkeys, or none when the key cannot be read."""
        try:
            return self._registry.subkeys(hive, key)
        except AppError as err:
            logger.debug("Skipping %s\\%s: %s", hive.value, key, err)
            return []

    def _values(self, hive: Hive, key: str) -> dict[str, RegistryData]:
        """Values, or none when the key cannot be read."""
        try:
            return self._registry.values(hive, key)
        except AppError as err:
            logger.debug("Skipping %s\\%s: %s", hive.value, key, err)
            return {}

    def _text(self, hive: Hive, key: str, name: str = "") -> str:
        """A string value, or ``""``."""
        data = self._values(hive, key).get(name)
        return (
            str(data.value) if data is not None and isinstance(data.value, str) else ""
        )

    def class_info(self, clsid: str) -> ClassInfo:
        """Name and server of a COM class, per-user registration first."""
        for hive in (Hive.HKCU, Hive.HKLM):
            base = f"{CLASSES}\\CLSID\\{clsid}"
            name = self._text(hive, base)
            server = self._text(hive, f"{base}\\InprocServer32") or self._text(
                hive, f"{base}\\LocalServer32"
            )
            if name or server:
                return ClassInfo(name, self._servers.path_of(server) if server else "")
        return ClassInfo("", "")

    # Static verbs

    def _verbs(self, hive: Hive) -> Iterable[ShellEntry]:
        """Verbs under the context-menu roots and SystemFileAssociations."""
        roots = [(key, slug, label) for key, (slug, label) in ROOTS.items()]
        for sub in self._subkeys(hive, f"{CLASSES}\\SystemFileAssociations"):
            label = f"{sub} files" if sub.startswith(".") else f"{sub} files (by type)"
            roots.append(
                (f"SystemFileAssociations\\{sub}", f"sfa_{Slugs.of(sub)}", label)
            )
        for root, slug, label in roots:
            yield from self._verbs_under(hive, root, slug, label)

    def _verbs_under(
        self, hive: Hive, root: str, slug: str, label: str
    ) -> Iterable[ShellEntry]:
        r"""Each verb key under ``root\shell``."""
        base = f"{CLASSES}\\{root}\\shell"
        scope = SCOPES[hive]
        for verb in self._subkeys(hive, base):
            key = f"{base}\\{verb}"
            values = self._values(hive, key)
            title = self._verb_title(verb, values)
            command = self._text(hive, f"{key}\\command")
            server = self._servers.path_of(command) if command else ""
            explorer_command = values.get("ExplorerCommandHandler")
            clsid = (
                Clsid.parse(str(explorer_command.value))
                if explorer_command is not None
                else None
            )
            if clsid is not None and not server:
                server = self.class_info(clsid).server
            note = "Shown only with Shift" if "Extended" in values else ""
            yield ShellEntry(
                key=f"shell.verb.{scope.value}.{slug}.{Slugs.of(verb)}",
                kind=ShellKind.VERB,
                scope=scope,
                name=verb,
                title=title,
                locations=(f"{hive.value}\\{key}",),
                targets=(label,),
                menus=(ShellMenu.CLASSIC,),
                clsid=clsid,
                server=server,
                app=self._servers.app_of(server),
                system=self._servers.is_system(server),
                note=note,
            )

    @staticmethod
    def _verb_title(verb: str, values: dict[str, RegistryData]) -> str:
        """MUIVerb or default text, unless it is a resource reference."""
        for name in ("MUIVerb", ""):
            data = values.get(name)
            if data is not None and isinstance(data.value, str):
                text = data.value.replace("&", "").strip()
                if text and not text.startswith("@"):
                    return text
        return verb

    # COM handlers

    def _handlers(self, hive: Hive) -> Iterable[ShellEntry]:
        """Context-menu, property-sheet, drag-drop, and copy-hook handlers."""
        for root, (_, label) in ROOTS.items():
            for group, (kind, menu) in HANDLER_GROUPS.items():
                base = f"{CLASSES}\\{root}\\shellex\\{group}"
                for name in self._subkeys(hive, base):
                    key = f"{base}\\{name}"
                    location = f"{hive.value}\\{key}"
                    reg = Registration(kind, SCOPES[hive], name, location, label, menu)
                    yield from self._handler(hive, key, reg)

    def _handler(self, hive: Hive, key: str, reg: Registration) -> Iterable[ShellEntry]:
        """One handler registration, if it names a class."""
        # The default value names the handler; a class-named key may leave it empty.
        clsid = Clsid.parse(self._text(hive, key)) or Clsid.parse(reg.name)
        if clsid is None:
            return
        yield self._com_entry(clsid, replace(reg, name=reg.name.strip()))

    def _com_entry(self, clsid: str, reg: Registration, server: str = "") -> ShellEntry:
        """An entry for a blockable COM class."""
        info = self.class_info(clsid)
        server = server or info.server
        name = reg.name
        readable = name if Clsid.parse(name) is None else (info.name or name)
        return ShellEntry(
            key=f"shell.clsid.{Clsid.compact(clsid)}",
            kind=reg.kind,
            scope=reg.scope,
            name=name,
            title=readable,
            locations=(reg.location,),
            targets=(reg.target,),
            menus=(reg.menu,),
            clsid=clsid,
            server=server,
            app=self._servers.app_of(server),
            system=self._servers.is_system(server),
        )

    def _overlays(self, hive: Hive) -> Iterable[ShellEntry]:
        """Icon overlay handlers, ranked the way Explorer loads them."""
        names = self._subkeys(hive, OVERLAYS)
        for name in names:
            key = f"{OVERLAYS}\\{name}"
            clsid = Clsid.parse(self._text(hive, key)) or Clsid.parse(name)
            if clsid is None:
                continue
            location = f"{hive.value}\\{key}"
            reg = Registration(
                ShellKind.OVERLAY,
                SCOPES[hive],
                name,
                location,
                "All files",
                ShellMenu.OVERLAYS,
            )
            yield self._com_entry(clsid, reg)

    def _packaged(self) -> Iterable[ShellEntry]:
        """Windows 11 menu commands declared by installed packages."""
        try:
            commands = self._ctx.packages.explorer_commands()
        except AppError as err:
            logger.info("Packaged commands unavailable: %s", err)
            return
        for command in commands:
            clsid = Clsid.parse(command.clsid)
            if clsid is None:
                continue
            target = "All files" if command.item_type == "*" else command.item_type
            reg = Registration(
                ShellKind.PACKAGED,
                ShellScope.PACKAGE,
                command.verb,
                f"package {command.package}",
                target,
                ShellMenu.MODERN,
            )
            entry = self._com_entry(clsid, reg, server=command.server)
            yield replace(
                entry,
                title=f"{command.verb} ({command.package})",
                app=command.package,
            )

    # Read-only kinds

    def _namespaces(self, hive: Hive) -> Iterable[ShellEntry]:
        """Namespace extensions on the desktop, navigation pane, and This PC."""
        for base, label in NAMESPACES:
            for name in self._subkeys(hive, base):
                clsid = Clsid.parse(name)
                if clsid is None:
                    continue
                info = self.class_info(clsid)
                title = self._text(hive, f"{base}\\{name}") or info.name or clsid
                reg = Registration(
                    ShellKind.NAMESPACE,
                    SCOPES[hive],
                    name,
                    f"{hive.value}\\{base}\\{name}",
                    label,
                    ShellMenu.NAVIGATION,
                )
                yield self._read_only(reg, title, clsid=clsid, server=info.server)

    def _shell_new(self, hive: Hive) -> Iterable[ShellEntry]:
        r"""New-menu items: ``.ext\ShellNew`` or ``.ext\<ProgID>\ShellNew``."""
        for ext in self._subkeys(hive, CLASSES):
            if not ext.startswith("."):
                continue
            base = f"{CLASSES}\\{ext}"
            children = self._subkeys(hive, base)
            holders = [base] if self._has_shell_new(children) else []
            holders.extend(
                f"{base}\\{child}"
                for child in children
                if self._has_shell_new(self._subkeys(hive, f"{base}\\{child}"))
            )
            for holder in holders:
                reg = Registration(
                    ShellKind.SHELL_NEW,
                    SCOPES[hive],
                    ext,
                    f"{hive.value}\\{holder}\\ShellNew",
                    "Folder background",
                    ShellMenu.NEW,
                )
                yield self._read_only(reg, f"New {ext} file")

    @staticmethod
    def _has_shell_new(names: list[str]) -> bool:
        """Whether a ``ShellNew`` subkey is among ``names``."""
        return any(name.lower() == "shellnew" for name in names)

    def _send_to(self) -> Iterable[ShellEntry]:
        """Items in the user's SendTo folder."""
        try:
            folder = self._ctx.environment.expand(
                "{APPDATA}\\Microsoft\\Windows\\SendTo"
            )
        except AppError:
            return
        if not folder.is_dir():
            return
        for item in sorted(folder.iterdir()):
            if item.name.lower() == "desktop.ini":
                continue
            reg = Registration(
                ShellKind.SEND_TO,
                ShellScope.USER_FILES,
                item.name,
                str(item),
                "Files and folders",
                ShellMenu.SEND_TO,
            )
            yield self._read_only(reg, item.stem)

    def _read_only(
        self,
        reg: Registration,
        title: str,
        *,
        clsid: str | None = None,
        server: str = "",
    ) -> ShellEntry:
        """An entry Stayset lists but cannot toggle."""
        kind, scope, name, location = reg.kind, reg.scope, reg.name, reg.location
        return ShellEntry(
            key=ReadOnlyKeys.of(kind, scope, name, location),
            kind=kind,
            scope=scope,
            name=name,
            title=title,
            locations=(location,),
            targets=(reg.target,),
            menus=(reg.menu,),
            clsid=clsid,
            server=server,
            app=self._servers.app_of(server),
            toggle_reason=READ_ONLY_REASONS[kind],
            system=self._servers.is_system(server),
        )

    # Deep scan

    def _deep(self, hive: Hive) -> Iterable[ShellEntry]:
        """Verbs and per-type handlers of every file type and class."""
        for name in self._subkeys(hive, CLASSES):
            if name in ROOTS or name.upper() == "CLSID":
                continue
            label = f"{name} files" if name.startswith(".") else f"{name} (file type)"
            yield from self._verbs_under(hive, name, f"type_{Slugs.of(name)}", label)
            shellex = f"{CLASSES}\\{name}\\shellex"
            for sub in self._subkeys(hive, shellex):
                handler = TYPE_HANDLERS.get(Clsid.parse(sub) or sub)
                if handler is None and sub == "ContextMenuHandlers":
                    for child in self._subkeys(hive, f"{shellex}\\{sub}"):
                        key = f"{shellex}\\{sub}\\{child}"
                        reg = Registration(
                            ShellKind.CONTEXT_MENU,
                            SCOPES[hive],
                            child,
                            f"{hive.value}\\{key}",
                            label,
                            ShellMenu.CLASSIC,
                        )
                        yield from self._handler(hive, key, reg)
                    continue
                if handler is None:
                    continue
                kind, menu = handler
                key = f"{shellex}\\{sub}"
                location = f"{hive.value}\\{key}"
                reg = Registration(kind, SCOPES[hive], sub, location, label, menu)
                yield from self._handler(hive, key, reg)

    # Merging

    @staticmethod
    def _merge(entries: Iterable[ShellEntry]) -> list[ShellEntry]:
        """Combine registrations of one key, and rank icon overlays."""
        merged: dict[str, ShellEntry] = {}
        for entry in entries:
            known = merged.get(entry.key)
            if known is None:
                merged[entry.key] = entry
                continue
            merged[entry.key] = replace(
                known,
                locations=tuple(dict.fromkeys((*known.locations, *entry.locations))),
                targets=tuple(dict.fromkeys((*known.targets, *entry.targets))),
                menus=tuple(dict.fromkeys((*known.menus, *entry.menus))),
                server=known.server or entry.server,
                app=known.app or entry.app,
            )
        return OverlayRanks.apply(list(merged.values()))


class OverlayRanks:
    """Marks icon overlays Explorer never loads (it loads the first 15 by name)."""

    @staticmethod
    def apply(entries: list[ShellEntry]) -> list[ShellEntry]:
        """Add a note to every overlay past Explorer's limit."""
        overlays = sorted(
            (e for e in entries if e.kind is ShellKind.OVERLAY),
            key=lambda e: e.name.lower(),
        )
        late = {
            e.key: rank for rank, e in enumerate(overlays, 1) if rank > OVERLAY_LIMIT
        }
        return [
            replace(
                e,
                note=(
                    f"Not loaded: overlay #{late[e.key]} of {len(overlays)}; "
                    f"Explorer loads only the first {OVERLAY_LIMIT} by name."
                ),
            )
            if e.key in late
            else e
            for e in entries
        ]


class ReadOnlyKeys:
    """Short, stable keys for entries that have no setting id."""

    @staticmethod
    def of(kind: ShellKind, scope: ShellScope, name: str, location: str) -> str:
        """``readonly.<kind>.<scope>.<name>_<hash of location>``."""
        digest = hashlib.sha1(location.lower().encode(), usedforsecurity=False)
        kind_part = kind.value.replace("-", "_")
        scope_part = scope.value.replace("-", "_")
        slug = Slugs.of(name)[:40]
        return f"readonly.{kind_part}.{scope_part}.{slug}_{digest.hexdigest()[:6]}"
