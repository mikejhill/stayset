"""The clean-up jobs Stayset ships."""

from __future__ import annotations

from typing import Final

from stayset.cleanup.jobs import FileJob, Job, ToolJob, ToolStep
from stayset.cleanup.model import JobInfo
from stayset.models import Risk

POWERSHELL: Final = (
    "powershell.exe",
    "-NoLogo",
    "-NoProfile",
    "-NonInteractive",
    "-Command",
)
RECYCLE_SIZE: Final = (
    "[long]((New-Object -ComObject Shell.Application).NameSpace(10).Items() "
    "| Measure-Object -Property Size -Sum).Sum"
)
EDGE: Final = r"{LOCALAPPDATA}\Microsoft\Edge\User Data\Default"
CHROME: Final = r"{LOCALAPPDATA}\Google\Chrome\User Data\Default"
CACHE_FOLDERS: Final = ("Cache", "Code Cache", "GPUCache")
DISM: Final = (
    "Dism.exe",
    "/Online",
    "/Cleanup-Image",
    "/StartComponentCleanup",
    "/Quiet",
)

BUILTIN_JOBS: Final[tuple[Job, ...]] = (
    FileJob(
        JobInfo(
            "temp-user",
            "Your temporary files",
            "Files in %TEMP% that have not changed for a week.",
        ),
        ("{TEMP}",),
        min_age_days=7,
    ),
    FileJob(
        JobInfo(
            "temp-windows",
            "Windows temporary files",
            r"Files in C:\Windows\Temp that have not changed for a week.",
            requires_admin=True,
        ),
        (r"{SystemRoot}\Temp",),
        min_age_days=7,
    ),
    FileJob(
        JobInfo(
            "crash-dumps",
            "Crash dumps and error reports",
            "Application crash dumps and Windows Error Reporting archives.",
        ),
        (
            r"{LOCALAPPDATA}\CrashDumps",
            r"{LOCALAPPDATA}\Microsoft\Windows\WER\ReportArchive",
            r"{LOCALAPPDATA}\Microsoft\Windows\WER\ReportQueue",
            r"{ProgramData}\Microsoft\Windows\WER\ReportArchive",
            r"{ProgramData}\Microsoft\Windows\WER\ReportQueue",
        ),
    ),
    FileJob(
        JobInfo(
            "browser-caches",
            "Browser caches",
            "Edge and Chrome caches; both browsers must be closed.",
            details="Only the default profile; sign-ins, history, and passwords stay.",
        ),
        tuple(
            f"{base}\\{folder}" for base in (EDGE, CHROME) for folder in CACHE_FOLDERS
        ),
        busy_processes=("msedge", "chrome"),
    ),
    ToolJob(
        JobInfo(
            "recycle-bin",
            "Empty the Recycle Bin",
            "Permanently delete everything in the Recycle Bin.",
            risk=Risk.MEDIUM,
            irreversible=True,
            recovery="Emptied items cannot be restored.",
        ),
        (
            ToolStep(
                "Empty the Recycle Bin",
                (*POWERSHELL, "Clear-RecycleBin -Force -ErrorAction Stop"),
                RECYCLE_SIZE,
            ),
        ),
    ),
    ToolJob(
        JobInfo(
            "component-store",
            "Windows Update component clean-up",
            "Remove superseded Windows components with DISM.",
            risk=Risk.MEDIUM,
            requires_admin=True,
            irreversible=True,
            recovery="Updates installed before the clean-up can no longer be removed.",
        ),
        (ToolStep("DISM /StartComponentCleanup", DISM),),
    ),
    ToolJob(
        JobInfo(
            "delivery-optimization",
            "Delivery Optimization cache",
            "Downloaded update content Windows shares with other PCs.",
            requires_admin=True,
            irreversible=True,
            recovery="Windows downloads the content again when it needs it.",
        ),
        (
            ToolStep(
                "Delete the Delivery Optimization cache",
                (*POWERSHELL, "Delete-DeliveryOptimizationCache -Force"),
            ),
        ),
    ),
    ToolJob(
        JobInfo(
            "package-caches",
            "Package manager caches",
            "uv, pip, and npm caches, cleaned by each tool's own command.",
            irreversible=True,
            recovery="Packages are downloaded again when next needed.",
        ),
        (
            ToolStep("uv cache prune", ("uv", "cache", "prune")),
            ToolStep("pip cache purge", ("pip", "cache", "purge")),
            ToolStep("npm cache clean", ("npm", "cache", "clean", "--force")),
        ),
    ),
)
