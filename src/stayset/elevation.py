"""The elevated helper: runs an allow-list of service operations with admin rights.

The app (unelevated) listens on a random named pipe and starts the helper with
UAC. The helper connects back, both sides prove the shared key, and the helper
then executes only the operations below, for this app, until it disconnects
or stays idle for ten minutes. See ADR-0008.

Messages are JSON bytes (``send_bytes``), never pickles: an elevated process
that unpickled the app's messages would run any code the sender chose.
"""

from __future__ import annotations

import json
import logging
import secrets
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener
from typing import TYPE_CHECKING, Final, Protocol

from stayset.cleanup.jobs import PlanOptions
from stayset.cleanup.service import Consent
from stayset.exceptions import AppError
from stayset.scheduler import Trigger
from stayset.service import SettingsService
from stayset.values import JsonObject, JsonShape

if TYPE_CHECKING:  # PipeConnection exists only on Windows
    from multiprocessing.connection import Connection, PipeConnection

logger = logging.getLogger(__name__)

IDLE_SECONDS: Final = 600.0
CONNECT_SECONDS: Final = 60.0

type Operation = Callable[[SettingsService, JsonObject], object]


class Args:
    """Typed access to an operation's JSON arguments."""

    def __init__(self, raw: JsonObject) -> None:
        self._raw = raw

    def text(self, name: str, default: str = "") -> str:
        """A string argument."""
        value = self._raw.get(name, default)
        return default if value is None else str(value)

    def flag(self, name: str) -> bool:
        """A boolean argument."""
        return self._raw.get(name) is True

    def strings(self, name: str) -> list[str]:
        """A list-of-strings argument."""
        return [str(item) for item in JsonShape.as_list(self._raw.get(name)) or []]

    def number(self, name: str) -> int | None:
        """An optional integer argument."""
        value = self._raw.get(name)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def value(self, name: str) -> object:
        """A raw JSON argument."""
        return self._raw.get(name)


class Ops:
    """The only operations the helper will run."""

    @staticmethod
    def doctor(service: SettingsService, raw: JsonObject) -> object:
        """Check or repair."""
        a = Args(raw)
        return service.doctor(fix=a.flag("fix"), only=a.strings("only")).to_dict()

    @staticmethod
    def undo(service: SettingsService, raw: JsonObject) -> object:
        """Undo a run."""
        run = Args(raw).text("run") or None
        return service.undo(run).to_dict()

    @staticmethod
    def apply_now(service: SettingsService, raw: JsonObject) -> object:
        """Apply one setting."""
        return service.apply_now(Args(raw).text("setting_id")).to_dict()

    @staticmethod
    def add_preset(service: SettingsService, raw: JsonObject) -> object:
        """Add a preset and repair its values."""
        a = Args(raw)
        values = service.add_preset(a.text("name"), machine=a.flag("machine"))
        return service.doctor(fix=True, only=sorted(values)).to_dict()

    @staticmethod
    def shell_apply(service: SettingsService, raw: JsonObject) -> object:
        """Set shell entries and repair them."""
        a = Args(raw)
        ids = service.shell_set(
            a.strings("patterns"),
            a.text("value"),
            machine=a.flag("machine"),
            deep=a.flag("deep"),
        )
        return service.doctor(fix=True, only=ids).to_dict()

    @staticmethod
    def schedule(service: SettingsService, raw: JsonObject) -> object:
        """Install or remove the scheduled task."""
        a = Args(raw)
        if a.text("action") == "remove":
            service.unschedule()
            return {"message": "Scheduled task removed"}
        return {
            "message": service.schedule(
                Trigger(a.text("trigger", "logon")), a.text("at", "09:00")
            )
        }

    @staticmethod
    def cleanup_run(service: SettingsService, raw: JsonObject) -> object:
        """Run confirmed clean-up jobs."""
        a = Args(raw)
        options = PlanOptions(
            min_age_days=a.number("min_age_days"), delete=a.flag("delete")
        )
        consent = Consent(a.flag("yes"), frozenset(a.strings("plan_ids")))
        return [
            r.to_dict()
            for r in service.cleanup_run(a.strings("jobs"), options, consent)
        ]

    @staticmethod
    def uninstall(service: SettingsService, raw: JsonObject) -> object:
        """Uninstall confirmed apps."""
        a = Args(raw)
        consent = Consent(plan_ids=frozenset(a.strings("plan_ids")))
        report = service.uninstall(
            a.strings("ids"), consent, restore_point=not a.flag("no_restore_point")
        )
        return report.to_dict()

    @staticmethod
    def restart_explorer(service: SettingsService, raw: JsonObject) -> object:
        """Restart File Explorer."""
        del raw
        return service.restart_explorer().to_dict()


ALLOWED: Final[Mapping[str, Operation]] = {
    "doctor": Ops.doctor,
    "undo": Ops.undo,
    "apply_now": Ops.apply_now,
    "add_preset": Ops.add_preset,
    "shell_apply": Ops.shell_apply,
    "schedule": Ops.schedule,
    "cleanup_run": Ops.cleanup_run,
    "uninstall": Ops.uninstall,
    "restart_explorer": Ops.restart_explorer,
}


class Dispatch:
    """Validates and runs one request; never raises to the transport."""

    def __init__(self, service: SettingsService) -> None:
        self._service = service

    def handle(self, request: object) -> JsonObject:
        """Run ``{"op": name, "args": {...}}`` if ``name`` is allowed."""
        message = JsonShape.as_object(request)
        if message is None:
            return {"ok": False, "error": "request must be a JSON object"}
        op = ALLOWED.get(str(message.get("op")))
        if op is None:
            return {
                "ok": False,
                "error": f"operation {message.get('op')!r} is not allowed",
            }
        try:
            return {
                "ok": True,
                "result": op(
                    self._service, JsonShape.as_object(message.get("args")) or {}
                ),
            }
        except AppError as err:
            return {"ok": False, "error": str(err)}
        except Exception as err:
            logger.exception("Helper operation %s failed", message.get("op"))
            return {"ok": False, "error": f"unexpected error: {err!r}"}


class Wire:
    """JSON framing over a connection."""

    @staticmethod
    def send(connection: Channel, message: JsonObject) -> None:
        """Send one JSON object."""
        connection.send_bytes(json.dumps(message).encode("utf-8"))

    @staticmethod
    def receive(connection: Channel) -> object:
        """Receive one JSON value (``None`` when it is not valid JSON)."""
        try:
            return json.loads(connection.recv_bytes().decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None


type Channel = Connection[object, object] | PipeConnection[object, object]


class HelperError(AppError):
    """The elevated helper refused, failed, or could not be reached."""


class Helper(Protocol):
    """Runs allowed operations, elevated or not."""

    def call(self, op: str, **args: object) -> object:
        """Run one operation and return its JSON result."""
        ...

    def close(self) -> None:
        """Stop the helper."""
        ...


class LocalHelper:
    """Runs operations in this process (already elevated, or in tests)."""

    def __init__(self, service: SettingsService) -> None:
        self._dispatch = Dispatch(service)

    def call(self, op: str, **args: object) -> object:
        """Run one operation.

        Raises:
            HelperError: If the operation is refused or fails.
        """
        reply = self._dispatch.handle({"op": op, "args": args})
        if reply.get("ok") is not True:
            raise HelperError(str(reply.get("error")))
        return reply.get("result")

    def close(self) -> None:
        """Nothing to stop."""


@dataclass(frozen=True, slots=True)
class Pipe:
    """A pipe name and key for one session."""

    address: str
    key: bytes

    @classmethod
    def new(cls) -> Pipe:
        """A random pipe for one app session."""
        return cls(
            rf"\\.\pipe\stayset-{secrets.token_hex(12)}", secrets.token_bytes(32)
        )


class PipeHelper:
    """The app side: listens, launches the helper, and forwards calls.

    Args:
        launch: Starts the helper with the given arguments (elevated in the app).
        pipe: The pipe to listen on.
    """

    def __init__(
        self, launch: Callable[[list[str]], bool], pipe: Pipe | None = None
    ) -> None:
        self._launch = launch
        self._pipe = pipe or Pipe.new()
        self._listener: Listener | None = None
        self._connection: Channel | None = None

    def call(self, op: str, **args: object) -> object:
        """Run one operation in the helper, starting it on first use.

        Raises:
            HelperError: If the helper cannot start or the operation fails.
        """
        connection = self._connect()
        try:
            Wire.send(connection, {"op": op, "args": dict(args)})
            reply = JsonShape.as_object(Wire.receive(connection)) or {}
        except (EOFError, OSError) as err:
            self.close()
            raise HelperError(f"The administrator helper stopped: {err}") from err
        if reply.get("ok") is not True:
            raise HelperError(str(reply.get("error")))
        return reply.get("result")

    def close(self) -> None:
        """Disconnect; the helper exits."""
        for closable in (self._connection, self._listener):
            if closable is not None:
                try:
                    closable.close()
                except OSError:
                    logger.debug("Closing the helper pipe failed", exc_info=True)
        self._connection = None
        self._listener = None

    def _connect(self) -> Channel:
        """Listen, launch, and accept the helper's connection."""
        if self._connection is not None:
            return self._connection
        try:
            self._listener = Listener(
                self._pipe.address, "AF_PIPE", authkey=self._pipe.key
            )
        except (OSError, ValueError) as err:  # ValueError: no named pipes here
            raise HelperError(f"Cannot start the administrator helper: {err}") from err
        arguments = [
            "helper",
            "--pipe",
            self._pipe.address,
            "--key",
            self._pipe.key.hex(),
        ]
        if not self._launch(arguments):
            self.close()
            raise HelperError("Administrator rights were not granted")
        try:
            # typeshed gives accept() Any type parameters; messages are plain JSON.
            connection: Channel = self._listener.accept()  # ty: ignore[unsound-assignment]
        except (OSError, EOFError, AuthenticationError) as err:
            self.close()
            raise HelperError(
                f"The administrator helper did not connect: {err}"
            ) from err
        self._connection = connection
        return connection


class HelperProcess:
    """The helper side: connect back to the app and serve until it leaves."""

    def __init__(self, service: SettingsService) -> None:
        self._dispatch = Dispatch(service)

    def serve(self, address: str, key: bytes) -> int:
        """Serve requests; return a process exit code."""
        try:
            connection = Client(address, "AF_PIPE", authkey=key)
        except (OSError, EOFError, AuthenticationError) as err:
            sys.stderr.write(f"Cannot reach the app: {err}\n")
            return 1
        with connection:
            while True:
                try:
                    if not connection.poll(IDLE_SECONDS):
                        break  # idle: the app forgot us
                    request = Wire.receive(connection)
                    Wire.send(connection, self._dispatch.handle(request))
                except (EOFError, OSError):
                    break  # the app closed the pipe
        return 0
