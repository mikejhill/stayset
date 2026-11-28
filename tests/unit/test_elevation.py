"""Tests for the elevated helper: the allow-list, the wire format, and the pipe."""

from __future__ import annotations

import contextlib
import sys
import threading
from multiprocessing import AuthenticationError
from multiprocessing.connection import Listener

import pytest

from stayset.elevation import (
    ALLOWED,
    Args,
    Dispatch,
    HelperError,
    HelperProcess,
    LocalHelper,
    Pipe,
    PipeHelper,
    Wire,
)
from stayset.service import SettingsService

pytestmark = pytest.mark.unit

AI_OFF = "copilot-plus-ai-off"
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="named pipes")


class TestArgs:
    """Typed access never trusts the JSON shape."""

    def test_wrong_types_fall_back(self) -> None:
        """Strings, flags, lists, and numbers ignore wrong types."""
        args = Args({"n": True, "f": "yes", "l": "x", "t": None, "i": 3})
        assert args.number("n") is None
        assert args.number("i") == 3
        assert args.flag("f") is False
        assert args.strings("l") == []
        assert args.text("t", "d") == "d"
        assert args.value("i") == 3


class TestDispatch:
    """Only allow-listed operations run."""

    def test_refuses_unknown_operations(self, service: SettingsService) -> None:
        """Anything outside the allow-list is refused by name."""
        reply = Dispatch(service).handle({"op": "set_desired", "args": {}})
        assert reply == {"ok": False, "error": "operation 'set_desired' is not allowed"}

    def test_refuses_non_objects(self, service: SettingsService) -> None:
        """A request must be a JSON object."""
        assert Dispatch(service).handle(["doctor"])["ok"] is False
        assert Dispatch(service).handle(None)["ok"] is False

    def test_failures_are_replies_not_crashes(self, service: SettingsService) -> None:
        """Service errors come back as error replies."""
        reply = Dispatch(service).handle({"op": "add_preset", "args": {"name": "x"}})
        assert reply["ok"] is False
        assert "x" in str(reply["error"])

    def test_unexpected_errors_are_contained(
        self, service: SettingsService, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A bug in an operation keeps the helper serving."""

        def boom(_service: SettingsService, _raw: object) -> object:
            raise RuntimeError("bug")

        monkeypatch.setitem(ALLOWED, "doctor", boom)
        reply = Dispatch(service).handle({"op": "doctor"})
        assert reply == {"ok": False, "error": "unexpected error: RuntimeError('bug')"}

    def test_allow_list_is_exactly_the_admin_operations(self) -> None:
        """Adding an operation is a deliberate, reviewed change."""
        assert sorted(ALLOWED) == [
            "add_preset",
            "apply_now",
            "cleanup_run",
            "doctor",
            "restart_explorer",
            "schedule",
            "shell_apply",
            "undo",
            "uninstall",
        ]


class TestLocalHelper:
    """Every operation through the in-process helper."""

    def test_preset_doctor_and_undo(self, service: SettingsService) -> None:
        """Add-and-repair, check, then undo the run."""
        helper = LocalHelper(service)
        report = helper.call("add_preset", name=AI_OFF, machine=False)
        assert isinstance(report, dict)
        assert report["counts"]["fixed"] == 13
        check = helper.call("doctor", fix=False, only=[])
        assert isinstance(check, dict)
        assert check["counts"]["compliant"] == 13
        undone = helper.call("undo", run=None)
        assert isinstance(undone, dict)
        helper.close()

    def test_apply_now_and_schedule(self, service: SettingsService) -> None:
        """One setting now; the scheduled task on and off."""
        helper = LocalHelper(service)
        service.set_desired("taskbar.alignment", "left")
        result = helper.call("apply_now", setting_id="taskbar.alignment")
        assert isinstance(result, dict)
        assert result["status"] == "fixed"
        on = helper.call("schedule", action="install", trigger="logon")
        assert isinstance(on, dict)
        off = helper.call("schedule", action="remove")
        assert off == {"message": "Scheduled task removed"}

    def test_refusal_raises(self, service: SettingsService) -> None:
        """A refused operation is a HelperError with the reason."""
        with pytest.raises(HelperError, match="not allowed"):
            LocalHelper(service).call("write_registry", path="HKLM")

    def test_cleanup_without_consent_runs_nothing(
        self, service: SettingsService
    ) -> None:
        """Plans that need a typed id do not run without it."""
        with pytest.raises(HelperError, match="Confirmation needed"):
            LocalHelper(service).call(
                "cleanup_run", jobs=["recycle-bin"], yes=True, plan_ids=[]
            )


class TestPipe:
    """The app and helper over a real named pipe (no elevation in tests)."""

    def test_new_pipes_are_random(self) -> None:
        """Each session gets its own pipe and key."""
        first, second = Pipe.new(), Pipe.new()
        assert first.address != second.address
        assert first.key != second.key
        assert first.address.startswith("\\\\.\\pipe\\stayset-")
        assert len(first.key) == 32

    @windows_only
    def test_declined_uac_is_an_error(self) -> None:
        """When Windows does not start the helper, the call says so."""
        helper = PipeHelper(lambda _args: False)
        with pytest.raises(HelperError, match="not granted"):
            helper.call("doctor")

    @windows_only
    def test_round_trip_through_the_helper(self, service: SettingsService) -> None:
        """The app starts the helper, which serves calls until the app leaves."""
        exits: list[int] = []
        threads: list[threading.Thread] = []

        def launch(args: list[str]) -> bool:
            address, key = args[args.index("--pipe") + 1], args[args.index("--key") + 1]
            thread = threading.Thread(
                target=lambda: exits.append(
                    HelperProcess(service).serve(address, bytes.fromhex(key))
                ),
                daemon=True,
            )
            thread.start()
            threads.append(thread)
            return True

        helper = PipeHelper(launch)
        report = helper.call("add_preset", name=AI_OFF, machine=False)
        assert isinstance(report, dict)
        assert report["counts"]["fixed"] == 13
        with pytest.raises(HelperError, match="not allowed"):
            helper.call("set_desired", setting_id="x")
        helper.close()
        threads[0].join(timeout=10)
        assert exits == [0]

    @windows_only
    def test_wrong_key_is_rejected(self, service: SettingsService) -> None:
        """A helper without the session key cannot connect."""
        pipe = Pipe.new()
        with Listener(pipe.address, "AF_PIPE", authkey=pipe.key) as listener:

            def accept() -> None:
                with contextlib.suppress(AuthenticationError, OSError, EOFError):
                    listener.accept()

            thread = threading.Thread(target=accept, daemon=True)
            thread.start()
            code = HelperProcess(service).serve(pipe.address, b"wrong" * 6)
            thread.join(timeout=5)
        assert code == 1

    @windows_only
    def test_pickles_are_not_accepted(self, service: SettingsService) -> None:
        """Non-JSON bytes are a bad request, never unpickled."""
        pipe = Pipe.new()
        replies: list[object] = []
        with Listener(pipe.address, "AF_PIPE", authkey=pipe.key) as listener:
            server = threading.Thread(
                target=lambda: HelperProcess(service).serve(pipe.address, pipe.key),
                daemon=True,
            )
            server.start()
            with listener.accept() as connection:
                connection.send({"op": "doctor"})  # a pickle
                replies.append(Wire.receive(connection))
            server.join(timeout=5)
        assert replies == [{"ok": False, "error": "request must be a JSON object"}]

    @pytest.mark.skipif(sys.platform == "win32", reason="named pipes exist")
    def test_no_named_pipes_is_an_error(self) -> None:
        """Where named pipes do not exist, the helper reports it cleanly."""
        with pytest.raises(HelperError, match="Cannot start"):
            PipeHelper(lambda _args: True).call("doctor")

    def test_unreachable_app(self, service: SettingsService) -> None:
        """A helper with no app to talk to exits with an error."""
        address = Pipe.new().address
        if sys.platform != "win32":
            pytest.skip("named pipes")
        assert HelperProcess(service).serve(address, b"k" * 32) == 1
