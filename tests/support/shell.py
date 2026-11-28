"""A synthetic set of shell registrations covering every kind Stayset reads."""

from __future__ import annotations

from pathlib import Path
from typing import Final

from stayset.backends.packages import MemoryPackages, PackagedCommand
from stayset.backends.registry import (
    Hive,
    MemoryRegistry,
    RegistryData,
    RegistryRef,
    RegKind,
)

CLASSES: Final = "Software\\Classes"
EXPLORER: Final = "Software\\Microsoft\\Windows\\CurrentVersion\\Explorer"
SEVEN_ZIP: Final = "{23170F69-40C1-278A-1000-000100020000}"
ACROBAT_SHEET: Final = "{11111111-2222-3333-4444-555555555555}"
COPY_HOOK: Final = "{22222222-3333-4444-5555-666666666666}"
DRAG: Final = "{33333333-4444-5555-6666-777777777777}"
THUMBS: Final = "{44444444-5555-6666-7777-888888888888}"
NAMESPACE: Final = "{018D5C66-4533-4307-9B53-224DE2ED1FE6}"
PACKAGED: Final = "{30DEEDF6-63EA-4042-A7D8-0A9E1B17BB99}"
OVERLAY_COUNT: Final = 17
SYSTEM_ROOT: Final = "C:\\Windows"


class ShellFixture:
    """Writes registrations into a registry, packages, and a profile."""

    def __init__(self, registry: MemoryRegistry) -> None:
        self.registry = registry

    def sz(self, hive: Hive, key: str, name: str, value: str) -> None:
        """Write one string value."""
        self.registry.write(
            RegistryRef(hive, key, name), RegistryData(RegKind.SZ, value)
        )

    def com_class(self, clsid: str, name: str, server: str) -> None:
        """Register a COM class with its DLL under HKLM."""
        base = f"{CLASSES}\\CLSID\\{clsid}"
        self.sz(Hive.HKLM, base, "", name)
        self.sz(Hive.HKLM, f"{base}\\InprocServer32", "", server)

    def verb(  # noqa: PLR0913 - mirrors a verb registration
        self,
        hive: Hive,
        root: str,
        verb: str,
        title: str,
        command: str,
        *,
        extended: bool = False,
    ) -> None:
        """Register a static verb with its command."""
        key = f"{CLASSES}\\{root}\\shell\\{verb}"
        self.sz(hive, key, "", title)
        self.sz(hive, f"{key}\\command", "", command)
        if extended:
            self.sz(hive, key, "Extended", "")

    def build(self) -> ShellFixture:
        """Register one of each kind; return self for chaining."""
        hkcu, hklm = Hive.HKCU, Hive.HKLM
        self.verb(
            hkcu,
            "*",
            "VSCode",
            "Open w&ith Code",
            '"C:\\Program Files\\Microsoft VS Code\\Code.exe" "%1"',
        )
        self.verb(
            hklm,
            "Directory",
            "git_gui",
            "Open Git GUI here",
            '"C:\\Program Files\\Git\\cmd\\git-gui.exe" "--working-dir" "%1"',
        )
        self.verb(
            hklm,
            "Directory\\Background",
            "cmd",
            "@shell32.dll,-8506",
            'cmd.exe /s /k pushd "%V"',
            extended=True,
        )
        self.verb(
            hklm,
            "SystemFileAssociations\\.stl",
            "3D Print",
            "3D Print",
            "%SystemRoot%\\system32\\print3d.exe %1",
        )
        self.com_class(
            SEVEN_ZIP, "7-Zip Shell Extension", "C:\\Program Files\\7-Zip\\7-zip.dll"
        )
        for root in ("*", "Directory"):
            self.sz(
                hklm,
                f"{CLASSES}\\{root}\\shellex\\ContextMenuHandlers\\7-Zip",
                "",
                SEVEN_ZIP,
            )
        self.com_class(
            ACROBAT_SHEET,
            "PDF properties",
            "C:\\Program Files\\Adobe\\Acrobat\\sheet.dll",
        )
        self.sz(
            hklm,
            f"{CLASSES}\\*\\shellex\\PropertySheetHandlers\\{ACROBAT_SHEET}",
            "",
            "",
        )
        self.com_class(COPY_HOOK, "Copy hook", f"{SYSTEM_ROOT}\\System32\\hook.dll")
        self.sz(
            hklm,
            f"{CLASSES}\\Directory\\shellex\\CopyHookHandlers\\Hook",
            "",
            COPY_HOOK,
        )
        self.com_class(DRAG, "Drag helper", "C:\\Program Files\\Drag\\drag.dll")
        self.sz(
            hkcu, f"{CLASSES}\\Directory\\shellex\\DragDropHandlers\\Drag", "", DRAG
        )
        # A handler whose name is not a class and whose default is empty is skipped.
        self.sz(
            hklm, f"{CLASSES}\\*\\shellex\\ContextMenuHandlers\\Broken", "Other", "x"
        )
        for index in range(OVERLAY_COUNT):
            clsid = f"{{AAAAAAAA-0000-0000-0000-{index:012d}}}"
            self.com_class(
                clsid, f"Overlay {index}", "C:\\Program Files\\Sync\\overlay.dll"
            )
            name = f" Sync{index:02d}"
            self.sz(hklm, f"{EXPLORER}\\ShellIconOverlayIdentifiers\\{name}", "", clsid)
        self.sz(
            hkcu,
            f"{EXPLORER}\\Desktop\\NameSpace\\{NAMESPACE}",
            "",
            "OneDrive - Personal",
        )
        self.sz(hkcu, f"{CLASSES}\\.txt\\ShellNew", "NullFile", "")
        self.sz(
            hklm, f"{CLASSES}\\.docx\\Word.Document.12\\ShellNew", "FileName", "x.docx"
        )
        self.com_class(THUMBS, "Thumbnails", "C:\\Program Files\\Viewer\\thumbs.dll")
        thumb_key = "{E357FCCD-A995-4576-B01F-234630154E96}"
        self.sz(hklm, f"{CLASSES}\\.raw\\shellex\\{thumb_key}", "", THUMBS)
        self.verb(
            hklm,
            "rawfile",
            "edit",
            "Edit RAW",
            '"C:\\Program Files\\Viewer\\v.exe" "%1"',
        )
        return self

    @staticmethod
    def packages() -> MemoryPackages:
        """Packages with one Windows 11 command on two file types."""
        packages = MemoryPackages({"AdobeAcrobat"})
        server = "C:\\Program Files\\WindowsApps\\AdobeAcrobat_1.0_x64__abc\\shim.dll"
        packages.commands = [
            PackagedCommand(
                "AdobeAcrobat", ".pdf", "Edit", PACKAGED.strip("{}"), server
            ),
            PackagedCommand("AdobeAcrobat", "*", "Edit", PACKAGED.strip("{}"), server),
            PackagedCommand("AdobeAcrobat", "*", "Bad", "not-a-clsid", server),
        ]
        return packages

    @staticmethod
    def send_to(appdata: Path) -> None:
        """Create Send To items in a profile folder."""
        folder = appdata / "Microsoft" / "Windows" / "SendTo"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "Mail recipient.MAPIMail").write_text("", encoding="utf-8")
        (folder / "desktop.ini").write_text("", encoding="utf-8")
