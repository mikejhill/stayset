"""Performance budgets.

Budgets are deliberately generous (several times the measured time on a
laptop) so they catch regressions such as accidental O(n^2) loops or
re-reading files per setting, not normal machine-to-machine variance.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from stayset.backends.files import Jsonc
from stayset.backends.registry import Hive, MemoryRegistry
from stayset.catalog import Catalog, CatalogLoader
from stayset.config import ConfigStore
from stayset.contract import Context
from stayset.engine import Doctor
from stayset.journal import Journal
from stayset.kinds.registry import RegistryGroup
from stayset.models import Category, Status
from stayset.service import SettingsService

pytestmark = pytest.mark.perf

SYNTHETIC = 5_000


class Timing:
    """Timing and data helpers for the performance budgets."""

    @staticmethod
    def best_of(runs: int, work: Callable[[], object]) -> float:
        """Fastest of several runs, to ignore scheduler noise."""
        timings = []
        for _ in range(runs):
            started = time.perf_counter()
            work()
            timings.append(time.perf_counter() - started)
        return min(timings)


@pytest.fixture(scope="module")
def big_catalog() -> Catalog:
    """Build a catalog of synthetic integer settings."""
    group = RegistryGroup(Category.CUSTOM, Hive.HKCU, "Software\\Perf")
    return Catalog(
        group.integer(
            f"perf.s{i:05d}", f"V{i}", "Synthetic", "Synthetic.", minimum=0, maximum=10
        )
        for i in range(SYNTHETIC)
    )


class TestEngineThroughput:
    """Tests for EngineThroughput."""

    def test_check_5000_settings(
        self, big_catalog: Catalog, ctx: Context, journal: Journal
    ) -> None:
        """Checking 5000 settings takes under a second."""
        desired = {s.id: 5 for s in big_catalog}
        doctor = Doctor(big_catalog, ctx, journal)
        elapsed = Timing.best_of(3, lambda: doctor.run(desired, fix=False))
        assert elapsed < 1.0, f"check took {elapsed:.3f}s"

    def test_fix_5000_settings(
        self, big_catalog: Catalog, ctx: Context, journal: Journal
    ) -> None:
        """Fixing 5000 settings takes under four seconds."""
        desired = {s.id: 7 for s in big_catalog}
        doctor = Doctor(big_catalog, ctx, journal)
        started = time.perf_counter()
        report = doctor.run(desired, fix=True)
        elapsed = time.perf_counter() - started
        assert report.count(Status.FIXED) == SYNTHETIC
        assert elapsed < 4.0, f"fix took {elapsed:.3f}s"

    def test_check_scales_linearly(
        self, big_catalog: Catalog, ctx: Context, journal: Journal
    ) -> None:
        """Check time grows roughly linearly with setting count."""
        settings = list(big_catalog)
        small = Doctor(Catalog(settings[:500]), ctx, journal)
        large = Doctor(big_catalog, ctx, journal)
        t_small = Timing.best_of(
            3, lambda: small.run({s.id: 1 for s in settings[:500]}, fix=False)
        )
        t_large = Timing.best_of(
            3, lambda: large.run({s.id: 1 for s in settings}, fix=False)
        )
        assert t_large < t_small * 10 * 3, "10x settings must cost well under 30x time"

    def test_undo_5000_changes(
        self, big_catalog: Catalog, ctx: Context, journal: Journal
    ) -> None:
        """Undoing 5000 changes takes under four seconds."""
        doctor = Doctor(big_catalog, ctx, journal)
        doctor.run({s.id: 3 for s in big_catalog}, fix=True)
        started = time.perf_counter()
        report = doctor.undo()
        assert len(report.findings) == SYNTHETIC
        assert time.perf_counter() - started < 4.0


class TestLoading:
    """Tests for Loading."""

    def test_catalog_discovery(self) -> None:
        """Loading the built-in catalog takes under half a second."""
        elapsed = Timing.best_of(3, lambda: CatalogLoader().load())
        assert elapsed < 0.5, f"catalog load took {elapsed:.3f}s"

    def test_config_with_5000_values(self, tmp_path: Path) -> None:
        """Config with 5000 values."""
        path = tmp_path / "config.json"
        path.write_text(
            json.dumps({"settings": {f"perf.s{i:05d}": i for i in range(SYNTHETIC)}})
        )
        store = ConfigStore(path)
        elapsed = Timing.best_of(3, lambda: store.resolve("HOST"))
        assert elapsed < 0.3, f"resolve took {elapsed:.3f}s"

    def test_jsonc_megabyte(self) -> None:
        """A megabyte of JSONC parses in under three seconds."""
        document = {
            f"key{i}": {"value": "x" * 40, "list": [1, 2, 3]} for i in range(10_000)
        }
        text = "// comment\n" + json.dumps(document, indent=2)
        assert len(text) > 1_000_000
        elapsed = Timing.best_of(2, lambda: Jsonc.loads(text))
        assert elapsed < 3.0, f"JSONC parse took {elapsed:.3f}s"

    def test_cli_cold_start(self, cli_env: dict[str, str]) -> None:
        """The CLI starts within its budget."""

        def start() -> None:
            """Start the CLI once."""
            subprocess.run(
                [sys.executable, "-m", "stayset", "--version"],
                env=cli_env,
                check=True,
                capture_output=True,
            )

        elapsed = Timing.best_of(3, start)
        assert elapsed < 1.5, f"CLI start took {elapsed:.3f}s"


class TestRegistryBackend:
    """Tests for RegistryBackend."""

    def test_memory_registry_ops(self) -> None:
        """Memory registry reads stay fast."""
        registry = MemoryRegistry()
        group = RegistryGroup(Category.CUSTOM, Hive.HKCU, "Software\\Perf")
        refs = [group.ref(f"V{i}") for i in range(SYNTHETIC)]

        def work() -> None:
            """Read every reference once."""
            for ref in refs:
                registry.read(ref)

        assert Timing.best_of(3, work) < 0.2


class TestPresetLatency:
    """Preset operations stay interactive."""

    def test_add_and_check_preset(self, service: SettingsService) -> None:
        """Adding the AI-off preset and checking it takes under a quarter second."""

        def work() -> object:
            service.add_preset("copilot-plus-ai-off")
            return service.doctor(fix=False)

        elapsed = Timing.best_of(5, work)
        assert elapsed < 0.25, f"preset add + check took {elapsed:.3f}s"
