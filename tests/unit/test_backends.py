"""Tests for registry, file, and system backends."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from stayset.backends.files import MISSING, AtomicWriter, Jsonc, JsonDocument
from stayset.backends.registry import (
    Hive,
    JsonFileRegistry,
    MemoryRegistry,
    RegistryData,
    RegistryRef,
    RegKind,
    UnavailableRegistry,
    WindowsRegistry,
)
from stayset.backends.system import (
    AdminProbe,
    CommandResult,
    Environment,
    SubprocessRunner,
)
from stayset.exceptions import BackendError, UnsupportedError

pytestmark = pytest.mark.unit

REF = RegistryRef(Hive.HKCU, "Software\\Test", "Value")
JSON_VALUES = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=20),
    lambda children: (
        st.lists(children, max_size=4)
        | st.dictionaries(st.text(max_size=8), children, max_size=4)
    ),
    max_leaves=12,
)


class TestRegistryRef:
    """Tests for RegistryRef."""

    def test_str(self) -> None:
        """A ref renders as hive, key, and name, with (Default) for an empty name."""
        assert str(REF) == "HKCU\\Software\\Test\\Value"
        assert str(RegistryRef(Hive.HKLM, "K", "")) == "HKLM\\K\\(Default)"

    @pytest.mark.parametrize("key", ["", "\\Software", "Software\\"])
    def test_rejects_bad_keys(self, key: str) -> None:
        """Absolute or slash-padded keys are rejected."""
        with pytest.raises(ValueError, match="relative"):
            RegistryRef(Hive.HKCU, key, "x")

    def test_hive_admin(self) -> None:
        """Only HKLM needs administrator rights."""
        assert Hive.HKLM.needs_admin
        assert not Hive.HKCU.needs_admin


class TestRegistryData:
    """Tests for RegistryData."""

    @pytest.mark.parametrize(
        "data",
        [
            RegistryData(RegKind.DWORD, 5),
            RegistryData(RegKind.SZ, "x"),
            RegistryData(RegKind.MULTI_SZ, ("a", "b")),
        ],
    )
    def test_json_round_trip(self, data: RegistryData) -> None:
        """Registry data survives a JSON round trip."""
        assert RegistryData.from_json(json.loads(json.dumps(data.to_json()))) == data

    @pytest.mark.parametrize(
        "raw",
        [
            None,
            [],
            {"kind": "REG_SZ"},
            {"kind": "REG_SZ", "value": 1.5},
            {"kind": "REG_SZ", "value": True},
        ],
    )
    def test_from_json_rejects_garbage(self, raw: object) -> None:
        """From JSON rejects garbage."""
        with pytest.raises(ValueError):  # noqa: PT011 - several messages
            RegistryData.from_json(raw)


class TestMemoryRegistry:
    """Tests for MemoryRegistry."""

    def test_read_write_delete_case_insensitive(self) -> None:
        """Read write delete case insensitive."""
        registry = MemoryRegistry()
        assert registry.read(REF) is None
        registry.write(REF, RegistryData(RegKind.DWORD, 1))
        upper = RegistryRef(Hive.HKCU, "SOFTWARE\\TEST", "VALUE")
        assert registry.read(upper) == RegistryData(RegKind.DWORD, 1)
        registry.delete(upper)
        assert registry.read(REF) is None
        registry.delete(REF)  # deleting twice is fine
        assert registry.writes == 3
        assert registry.snapshot() == {}


class TestJsonFileRegistry:
    """Tests for JsonFileRegistry."""

    def test_persists_across_instances(self, tmp_path: Path) -> None:
        """Values persist across registry instances backed by the same file."""
        path = tmp_path / "reg.json"
        JsonFileRegistry(path).write(REF, RegistryData(RegKind.SZ, "hi"))
        assert JsonFileRegistry(path).read(REF) == RegistryData(RegKind.SZ, "hi")
        JsonFileRegistry(path).delete(REF)
        assert JsonFileRegistry(path).read(REF) is None

    def test_missing_file_is_empty(self, tmp_path: Path) -> None:
        """Missing file is empty."""
        assert JsonFileRegistry(tmp_path / "none.json").read(REF) is None

    @pytest.mark.parametrize("content", ["{not json", "[1, 2]"])
    def test_corrupt_file_raises(self, tmp_path: Path, content: str) -> None:
        """A corrupt sandbox file raises BackendError."""
        path = tmp_path / "reg.json"
        path.write_text(content)
        with pytest.raises(BackendError):
            JsonFileRegistry(path)


class TestUnavailableRegistry:
    """Tests for UnavailableRegistry."""

    def test_every_operation_raises(self) -> None:
        """Every operation on an unavailable registry raises UnsupportedError."""
        registry = UnavailableRegistry("nope")
        with pytest.raises(UnsupportedError, match="nope"):
            registry.read(REF)
        with pytest.raises(UnsupportedError):
            registry.write(REF, RegistryData(RegKind.DWORD, 1))
        with pytest.raises(UnsupportedError):
            registry.delete(REF)


@pytest.mark.skipif(sys.platform == "win32", reason="checks the non-Windows guard")
class TestWindowsRegistryGuard:
    """Tests for WindowsRegistryGuard."""

    def test_refuses_outside_windows(self) -> None:
        """The real registry refuses to start outside Windows."""
        assert not WindowsRegistry.supported()
        with pytest.raises(UnsupportedError):
            WindowsRegistry()


class TestJsonc:
    """Tests for Jsonc."""

    def test_strips_comments_but_not_inside_strings(self) -> None:
        """Strips comments but not inside strings."""
        text = '{\n // line\n "url": "http://x//y", /* block */ "a": "/*no*/"\n}'
        assert Jsonc.loads(text) == {"url": "http://x//y", "a": "/*no*/"}

    def test_strips_trailing_commas(self) -> None:
        """Trailing commas in arrays and objects are dropped."""
        assert Jsonc.loads('{"a": [1, 2, ], "b": {"c": 1,},}') == {
            "a": [1, 2],
            "b": {"c": 1},
        }

    def test_keeps_commas_and_escapes_inside_strings(self) -> None:
        """Keeps commas and escapes inside strings."""
        assert Jsonc.loads('{"a": "x,}", "b": "q\\"/,]"}') == {"a": "x,}", "b": 'q"/,]'}

    def test_unterminated_comments(self) -> None:
        """Comments running to end of input are tolerated."""
        assert Jsonc.loads("1 // end") == 1
        assert Jsonc.loads("1 /* end") == 1

    def test_has_comments(self) -> None:
        """Comments are detected outside strings only."""
        assert Jsonc.has_comments('{"a": 1} // x')
        assert not Jsonc.has_comments('{"a": "//"}')

    @staticmethod
    @given(JSON_VALUES)
    def test_plain_json_round_trips(value: object) -> None:
        """Plain JSON round trips."""
        assert Jsonc.loads(json.dumps(value)) == value

    @staticmethod
    @given(JSON_VALUES)
    def test_pretty_json_with_comments_round_trips(value: object) -> None:
        """Pretty JSON with comments round trips."""
        text = "// header\n" + json.dumps(value, indent=2) + "\n/* footer */"
        assert Jsonc.loads(text) == value


class TestJsonDocument:
    """Tests for JsonDocument."""

    def test_get_missing_file_and_key(self, tmp_path: Path) -> None:
        """Get missing file and key."""
        document = JsonDocument(tmp_path / "s.json")
        assert document.get(["a"]) is MISSING
        assert document.path == tmp_path / "s.json"

    def test_set_creates_nested_objects(self, tmp_path: Path) -> None:
        """Set creates nested objects."""
        document = JsonDocument(tmp_path / "dir" / "s.json")
        document.set(["profiles", "defaults", "font"], "Cascadia")
        assert json.loads((tmp_path / "dir" / "s.json").read_text()) == {
            "profiles": {"defaults": {"font": "Cascadia"}}
        }
        assert document.get(["profiles", "defaults", "font"]) == "Cascadia"
        assert document.get(["profiles", "defaults", "font", "deeper"]) is MISSING

    def test_remove_key_and_missing_path(self, tmp_path: Path) -> None:
        """Remove key and missing path."""
        path = tmp_path / "s.json"
        path.write_text('{"a": {"b": 1}, "c": 2}')
        document = JsonDocument(path)
        document.set(["a", "b"], MISSING)
        document.set(["x", "y"], MISSING)
        assert json.loads(path.read_text()) == {"a": {}, "c": 2}

    def test_backs_up_files_with_comments(self, tmp_path: Path) -> None:
        """Backs up files with comments."""
        path = tmp_path / "s.json"
        path.write_text('{\n  // keep me\n  "a": 1,\n}')
        JsonDocument(path).set(["a"], 2)
        backup = tmp_path / "s.json.stayset.bak"
        assert "keep me" in backup.read_text()
        assert json.loads(path.read_text()) == {"a": 2}

    def test_empty_file_is_empty_object(self, tmp_path: Path) -> None:
        """Empty file is empty object."""
        path = tmp_path / "s.json"
        path.write_text("   ")
        assert JsonDocument(path).get(["a"]) is MISSING

    def test_rejects_invalid_json(self, tmp_path: Path) -> None:
        """Invalid JSON raises BackendError."""
        path = tmp_path / "s.json"
        path.write_text("{oops")
        with pytest.raises(BackendError, match="Cannot read"):
            JsonDocument(path).get(["a"])

    def test_rejects_non_object_root(self, tmp_path: Path) -> None:
        """Rejects non object root."""
        path = tmp_path / "s.json"
        path.write_text("[1]")
        with pytest.raises(BackendError, match="JSON object"):
            JsonDocument(path).set(["a"], 1)

    def test_rejects_empty_pointer(self, tmp_path: Path) -> None:
        """An empty pointer is rejected."""
        with pytest.raises(ValueError, match="empty"):
            JsonDocument(tmp_path / "s.json").set([], 1)


class TestAtomicWriter:
    """Tests for AtomicWriter."""

    def test_writes_and_replaces(self, tmp_path: Path) -> None:
        """Writes replace the file without leaving temporary files."""
        target = tmp_path / "a" / "b.txt"
        AtomicWriter.write_text(target, "one")
        AtomicWriter.write_text(target, "two")
        assert target.read_text() == "two"
        assert [p.name for p in target.parent.iterdir()] == ["b.txt"]

    def test_wraps_os_errors(self, tmp_path: Path) -> None:
        """OS errors become BackendError."""
        blocker = tmp_path / "file"
        blocker.write_text("x")
        with pytest.raises(BackendError):
            AtomicWriter.write_text(blocker / "child.txt", "x")


class TestEnvironment:
    """Tests for Environment."""

    def test_expand_variables_case_insensitively_and_home(self, tmp_path: Path) -> None:
        """Expand variables case insensitively and home."""
        env = Environment(
            "h",
            is_windows=True,
            is_admin=False,
            home=tmp_path,
            variables={"AppData": "C:/Roaming"},
        )
        assert env.expand("{APPDATA}/Code") == Path("C:/Roaming/Code")
        assert env.expand("~/x") == tmp_path / "x"

    def test_expand_missing_variable(self, tmp_path: Path) -> None:
        """Expanding an undefined variable raises UnsupportedError."""
        env = Environment("h", is_windows=True, is_admin=False, home=tmp_path)
        with pytest.raises(UnsupportedError, match="LOCALAPPDATA"):
            env.expand("{LOCALAPPDATA}/x")

    def test_detect(self) -> None:
        """Detection reports this machine's platform and rights."""
        env = Environment.detect()
        assert env.hostname
        assert env.is_windows == (sys.platform == "win32")
        assert env.is_admin == AdminProbe.is_admin()


class TestSubprocessRunner:
    """Tests for SubprocessRunner."""

    def test_runs_commands(self) -> None:
        """Commands run and their output is captured."""
        result = SubprocessRunner().run([sys.executable, "-c", "print('hi')"])
        assert result == CommandResult(0, "hi\n", "")
        assert result.ok

    def test_missing_program(self) -> None:
        """A missing program raises UnsupportedError."""
        with pytest.raises(UnsupportedError, match="not installed"):
            SubprocessRunner().run(["definitely-not-a-program-xyz"])

    def test_timeout(self) -> None:
        """A command that runs too long raises BackendError."""
        runner = SubprocessRunner(timeout_s=0.2)
        with pytest.raises(BackendError, match="timed out"):
            runner.run([sys.executable, "-c", "import time; time.sleep(5)"])

    def test_empty_command(self) -> None:
        """An empty command is rejected."""
        with pytest.raises(ValueError, match="empty"):
            SubprocessRunner().run([])

    def test_available(self) -> None:
        """Availability follows the PATH."""
        exe = Path(sys.executable)
        assert SubprocessRunner(env={"PATH": str(exe.parent)}).available(exe.name)
        assert not SubprocessRunner(env={"PATH": ""}).available("git")
