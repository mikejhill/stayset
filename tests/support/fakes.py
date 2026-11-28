"""Test doubles for system backends."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import override

from stayset.backends.registry import MemoryRegistry, RegistryData, RegistryRef
from stayset.backends.system import CommandResult
from stayset.exceptions import AccessDeniedError, BackendError


class FakeRunner:
    """Pretends to be git, powercfg, schtasks, taskkill, and PowerShell.

    Records every command. ``processes`` lists running image names;
    ``restarted`` collects services restarted through ``Restart-Service``.
    """

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.timeouts: list[float | None] = []
        # A test hook: return a result to answer a command, or None to fall through.
        self.on_command: Callable[[list[str]], CommandResult | None] | None = None
        self.git: dict[str, str] = {}
        self.hibernate: bool | None = None
        self.tasks: dict[str, str] = {}
        self.fail_next: CommandResult | None = None
        self.programs = {"git", "powercfg", "schtasks", "taskkill", "powershell.exe"}
        self.processes: set[str] = set()
        self.restarted: list[str] = []
        self.powershell_output: CommandResult | None = None
        self.service_failure: CommandResult | None = None
        self.services: dict[str, str] = {"WSearch": "Running"}
        self.memory: dict[str, int] = {}

    def available(self, program: str) -> bool:
        """Return True for programs registered as installed."""
        return program in self.programs

    def run(self, args: Sequence[str], timeout_s: float | None = None) -> CommandResult:
        """Record the call and answer like the real program would."""
        self.calls.append(list(args))
        self.timeouts.append(timeout_s)
        if self.fail_next is not None:
            result, self.fail_next = self.fail_next, None
            return result
        if self.on_command is not None:
            custom = self.on_command(list(args))
            if custom is not None:
                return custom
        handler = {
            "git": self._git,
            "powercfg": self._powercfg,
            "schtasks": self._schtasks,
            "taskkill": self._taskkill,
            "powershell.exe": self._powershell,
        }.get(args[0])
        if handler is None:
            return CommandResult(127, "", f"{args[0]}: not found")
        return handler(list(args))

    def _git(self, args: list[str]) -> CommandResult:
        """Emulate ``git config --global`` get, unset, and set."""
        rest = args[3:]
        if rest[0] == "--get":
            value = self.git.get(rest[1])
            return CommandResult(1) if value is None else CommandResult(0, value + "\n")
        if rest[0] == "--unset":
            removed = self.git.pop(rest[1], None) is not None
            return CommandResult(0) if removed else CommandResult(5)
        self.git[rest[0]] = rest[1]
        return CommandResult(0)

    def _powercfg(self, args: list[str]) -> CommandResult:
        """Emulate ``powercfg /hibernate``."""
        self.hibernate = args[2] == "on"
        return CommandResult(0)

    def _taskkill(self, args: list[str]) -> CommandResult:
        """Emulate ``taskkill /IM name.exe /F`` (exit 128 when nothing matches)."""
        image = args[args.index("/IM") + 1]
        if image not in self.processes:
            return CommandResult(128, "", f'ERROR: The process "{image}" not found.')
        self.processes.discard(image)
        return CommandResult(0, f'SUCCESS: The process "{image}" has been terminated.')

    def _powershell(self, args: list[str]) -> CommandResult:
        """Emulate ``Restart-Service``; other scripts return ``powershell_output``."""
        script = args[-1]
        if script.startswith("Restart-Service -Name '"):
            if self.service_failure is not None:
                return self.service_failure
            self.restarted.append(script.split("'")[1])
            return CommandResult(0)
        if ".CreateShortcut('" in script:
            target = Path(script.split(".CreateShortcut('")[1].split("')")[0])
            target.write_text("shortcut", encoding="utf-8")
            return CommandResult(0)
        probe = self._probe(script)
        return probe or self.powershell_output or CommandResult(0)

    def _probe(self, script: str) -> CommandResult | None:
        """Answer process, service, and memory probes; None for other scripts."""
        name = script.split("'")[1] if "'" in script else ""
        answers = {
            "@(Get-Process -Name '": lambda: str(int(name + ".exe" in self.processes)),
            "[string](Get-Service -Name '": lambda: self.services.get(name, ""),
            "[long](Get-Process -Name '": lambda: str(self.memory.get(name, 0)),
        }
        for prefix, answer in answers.items():
            if script.startswith(prefix):
                return CommandResult(0, answer() + "\n")
        return None

    def _schtasks(self, args: list[str]) -> CommandResult:
        """Emulate ``schtasks`` create, delete, and query."""
        name = args[args.index("/TN") + 1]
        if args[1] == "/Create":
            self.tasks[name] = " ".join(args)
            return CommandResult(0, "SUCCESS")
        if args[1] == "/Delete":
            self.tasks.pop(name, None)
            return CommandResult(0)
        if name in self.tasks:
            return CommandResult(0, f"TaskName: {name}\nStatus: Ready")
        return CommandResult(1, "", "ERROR: The system cannot find the file specified.")


class StubbornRegistry(MemoryRegistry):
    """Accepts writes but never changes (like a value overridden by policy)."""

    @override
    def write(self, ref: RegistryRef, data: RegistryData) -> None:
        """Count the write and discard it."""
        self.writes += 1


class LockedRegistry(MemoryRegistry):
    """Readable, but writes need admin rights."""

    @override
    def write(self, ref: RegistryRef, data: RegistryData) -> None:
        """Refuse like a protected key."""
        raise AccessDeniedError(f"Administrator rights are needed to change {ref}")

    @override
    def delete(self, ref: RegistryRef) -> None:
        """Refuse like a protected key."""
        raise AccessDeniedError(f"Administrator rights are needed to change {ref}")


class BrokenRegistry(MemoryRegistry):
    """Every operation fails like a corrupt hive."""

    @override
    def read(self, ref: RegistryRef) -> RegistryData | None:
        """Fail like a corrupt hive."""
        raise BackendError(f"Cannot read {ref}: corrupt")
