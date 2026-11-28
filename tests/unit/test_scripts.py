"""Tests for the release and mutation helper scripts in ``scripts/``."""

from __future__ import annotations

import importlib.util
import io
import sys
import tarfile
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.unit

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


class Loader:
    """Imports a PEP 723 script as a module."""

    @staticmethod
    def load(name: str) -> ModuleType:
        """Import ``scripts/<name>.py``."""
        spec = importlib.util.spec_from_file_location(
            f"stayset_scripts_{name}", SCRIPTS / f"{name}.py"
        )
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        # Dataclasses resolve their module through sys.modules while executing.
        sys.modules[f"stayset_scripts_{name}"] = module
        spec.loader.exec_module(module)
        return module


SCORE = Loader.load("mutation_score")
DIST = Loader.load("verify_dist")


class Results:
    """Builders for ``mutmut results --all true`` output."""

    @staticmethod
    def text(**counts: int) -> str:
        """Lines of ``name: status`` with the given status counts."""
        lines = []
        for status, n in counts.items():
            word = status.replace("_", " ")
            lines.extend(f"stayset.engine.x_{status}_{i}: {word}" for i in range(n))
        return "\n".join(lines)


class TestMutationScore:
    """Tests for scripts/mutation_score.py."""

    @pytest.mark.parametrize(
        ("counts", "floor", "expected"),
        [
            ({"killed": 7, "survived": 3}, 70.0, 0),  # equal to the floor passes
            ({"killed": 7, "survived": 3}, 70.1, 1),  # just below fails
            ({"killed": 7, "no_tests": 3}, 71.0, 1),  # untested mutants count
            ({"killed": 9, "not_checked": 1}, 0.0, 2),  # incomplete run
            ({}, 0.0, 2),  # nothing judged
        ],
    )
    def test_verdict(self, counts: dict[str, int], floor: float, expected: int) -> None:
        """Equality passes; below fails; unfinished runs are execution failures."""
        gate = SCORE.Gate(SCORE.Tally.parse(Results.text(**counts)), floor)
        assert gate.verdict() == expected, gate.table()

    def test_pattern_limits_the_tally(self) -> None:
        """Only mutants matching a pattern are counted."""
        text = "stayset.engine.a: killed\nstayset.config.b: survived"
        tally = SCORE.Tally.parse(text, ("stayset.engine.*",))
        assert (tally.killed, tally.judged) == (1, 1)

    def test_main_writes_job_summary(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The table goes to stdout and the GitHub job summary."""
        results = tmp_path / "results.txt"
        results.write_text(Results.text(killed=4, survived=1), "utf-8")
        summary = tmp_path / "summary.md"
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
        monkeypatch.setattr("sys.stdout", io.StringIO())
        code = SCORE.Application.main(["--results", str(results), "--floor", "80"])
        assert code == 0
        assert "| 4 | 1 | 0 | 0 | 0 | 80.0% | 80.0% |" in summary.read_text("utf-8")


class Dist:
    """Builds a fake ``dist/`` tree."""

    @staticmethod
    def build(root: Path, version: str, *, assets: bool = True) -> None:
        """Write pyproject.toml, one wheel, and one sdist."""
        (root / "pyproject.toml").write_text(
            f'[project]\nname = "stayset"\nversion = "{version}"\n', "utf-8"
        )
        dist = root / "dist"
        dist.mkdir()
        info = f"stayset-{version}.dist-info"
        with zipfile.ZipFile(dist / f"stayset-{version}-py3-none-any.whl", "w") as w:
            w.writestr(f"{info}/METADATA", f"Name: stayset\nVersion: {version}\n")
            w.writestr(
                f"{info}/entry_points.txt",
                "[console_scripts]\nstayset = stayset.__main__:Application.main\n",
            )
            if assets:
                for name in DIST.REQUIRED_WHEEL_FILES:
                    w.writestr(name, "x")
        payload = f"Name: stayset\nVersion: {version}\n".encode()
        with tarfile.open(dist / f"stayset-{version}.tar.gz", "w:gz") as archive:
            member = tarfile.TarInfo(f"stayset-{version}/PKG-INFO")
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))


class TestVerifyDist:
    """Tests for scripts/verify_dist.py."""

    def test_matching_release_passes(self, tmp_path: Path) -> None:
        """Matching tag, wheel, sdist, assets, and entry point verify."""
        Dist.build(tmp_path, "1.2.3")
        assert DIST.DistVerifier(tmp_path).verify("v1.2.3") == "1.2.3"

    def test_wrong_tag_fails(self, tmp_path: Path) -> None:
        """A tag for another version is refused."""
        Dist.build(tmp_path, "1.2.3")
        with pytest.raises(DIST.DistributionError, match="does not match"):
            DIST.DistVerifier(tmp_path).verify("v1.2.4")

    def test_missing_ui_assets_fail(self, tmp_path: Path) -> None:
        """A wheel without the web UI is refused."""
        Dist.build(tmp_path, "1.2.3", assets=False)
        with pytest.raises(DIST.DistributionError, match="missing"):
            DIST.DistVerifier(tmp_path).verify(None)
