"""Application entry point."""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from stayset.backends.system import Elevator
from stayset.cli import CliParser
from stayset.commands import (
    EXIT_ERROR,
    EXIT_INTERRUPTED,
    CommandDispatcher,
    Launchers,
)
from stayset.config import AppPaths
from stayset.context import ContextFactory
from stayset.exceptions import AppError
from stayset.invocation import Invocation, UiCommand
from stayset.render import Palette, Renderer
from stayset.service import SettingsService

logger = logging.getLogger(__name__)


class AppWindow:
    """Opens the native app (Qt loads only when it is used)."""

    def __init__(self, service: SettingsService) -> None:
        self._service = service

    def open(self, command: UiCommand) -> int:  # pragma: no cover - opens a window
        """Run the window until it closes."""
        from stayset.gui.app import GuiApp  # noqa: PLC0415 - Qt only for the app

        return GuiApp(self._service, Elevator.relaunch, command.global_args).run()


class Application:
    """Command-line application: wires logging, the service, and the dispatcher."""

    @classmethod
    def main(cls, argv: Sequence[str] | None = None) -> None:
        """Run the application and exit with its status code."""
        sys.exit(cls().run(argv))

    @classmethod
    def legacy_main(cls, argv: Sequence[str] | None = None) -> None:
        """Run under a deprecated command name, pointing at ``stayset``."""
        name = Path(sys.argv[0]).stem if sys.argv else "machine-settings"
        sys.stderr.write(
            f"note: '{name}' is now 'stayset'; the old name will be removed "
            "in a future release.\n"
        )
        cls.main(argv)

    def run(self, argv: Sequence[str] | None = None) -> int:
        """Parse arguments, run one command, and return a process exit code."""
        invocation = CliParser().parse(argv)
        self._configure_logging(invocation)
        try:
            paths = AppPaths.default()
            service = SettingsService(
                paths,
                invocation.config or paths.config,
                ContextFactory().create(invocation.backend),
            )
            renderer = Renderer(sys.stdout, self._palette(invocation))
            ask = input if sys.stdin is not None and sys.stdin.isatty() else None
            launchers = Launchers(Elevator.relaunch, AppWindow(service).open)
            dispatcher = CommandDispatcher(service, renderer, ask, launchers)
            return dispatcher.dispatch(invocation.command)
        except AppError as exc:
            # Expected failures get a one-line message, not a traceback.
            logger.error("%s", exc)  # noqa: TRY400 - no traceback for expected errors
            return EXIT_ERROR
        except KeyboardInterrupt:
            return EXIT_INTERRUPTED
        except BrokenPipeError:
            # Output piped into a command that exited early (e.g. `| head`).
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
            return EXIT_ERROR

    @staticmethod
    def _configure_logging(invocation: Invocation) -> None:
        """Log to stderr at the requested level, and to a file at INFO or above."""
        console = logging.StreamHandler(sys.stderr)
        console.setLevel(invocation.log_level)
        console.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
        handlers: list[logging.Handler] = [console]
        root_level = invocation.log_level
        if invocation.log_file is not None:
            invocation.log_file.parent.mkdir(parents=True, exist_ok=True)
            handlers.append(logging.FileHandler(invocation.log_file, encoding="utf-8"))
            root_level = min(root_level, logging.INFO)
        logging.basicConfig(
            level=root_level,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
            handlers=handlers,
            force=True,
        )

    @staticmethod
    def _palette(invocation: Invocation) -> Palette:
        """Choose colour and Unicode output from the terminal and options."""
        encoding = (sys.stdout.encoding or "").lower()
        color = (
            sys.stdout.isatty()
            and not invocation.no_color
            and "NO_COLOR" not in os.environ
        )
        return Palette(color=color, unicode=encoding.startswith("utf"))


if __name__ == "__main__":
    Application.main()
