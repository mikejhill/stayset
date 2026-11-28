# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Gate a mutmut run on its mutation score.

Usage::

    mutmut results --all true > mutation-report/results.txt
    uv run python scripts/mutation_score.py --results mutation-report/results.txt \
        --floor 70 [--pattern 'stayset.engine.*']

The score is killed / (killed + survived + no tests + timeout + suspicious).
Mutants that were never judged (not checked, interrupted, segfault, unknown
status) make the run incomplete, which fails on its own: an unfinished run is
not evidence of a good suite. Equal to the floor passes. Writes a Markdown
table to ``$GITHUB_STEP_SUMMARY`` when that variable is set.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Final

JUDGED: Final = frozenset({"killed", "survived", "no_tests", "timeout", "suspicious"})
EXIT_OK: Final = 0
EXIT_BELOW_FLOOR: Final = 1
EXIT_INCOMPLETE: Final = 2


@dataclass(frozen=True, slots=True)
class Tally:
    """Mutant counts by status."""

    counts: Counter[str]

    @classmethod
    def parse(cls, results: str, patterns: tuple[str, ...] = ()) -> Tally:
        """Count ``name: status`` lines, keeping names that match a pattern."""
        counts: Counter[str] = Counter()
        for line in results.splitlines():
            name, sep, status = line.strip().rpartition(": ")
            if not sep:
                continue
            if patterns and not any(fnmatch.fnmatch(name, p) for p in patterns):
                continue
            counts[status.strip().replace(" ", "_")] += 1
        return cls(counts)

    @property
    def killed(self) -> int:
        """Mutants a test caught."""
        return self.counts["killed"]

    @property
    def judged(self) -> int:
        """Mutants with a verdict."""
        return sum(n for status, n in self.counts.items() if status in JUDGED)

    @property
    def unfinished(self) -> int:
        """Mutants the run never judged."""
        return sum(n for status, n in self.counts.items() if status not in JUDGED)

    @property
    def score(self) -> float:
        """Percentage of judged mutants that were killed."""
        return 100.0 * self.killed / self.judged if self.judged else 0.0


class Gate:
    """Compares a tally with the configured floor."""

    def __init__(self, tally: Tally, floor: float) -> None:
        self._tally = tally
        self._floor = floor

    def verdict(self) -> int:
        """Exit code: 0 at or above the floor, 1 below, 2 when incomplete."""
        if self._tally.judged == 0 or self._tally.unfinished:
            return EXIT_INCOMPLETE
        return EXIT_OK if self._tally.score >= self._floor else EXIT_BELOW_FLOOR

    def table(self) -> str:
        """A Markdown summary of the run."""
        t = self._tally
        survived = t.counts["survived"] + t.counts["no_tests"]
        row = (
            f"| {t.killed} | {survived} | {t.counts['timeout']} | "
            f"{t.counts['suspicious']} | {t.unfinished} | {t.score:.1f}% | "
            f"{self._floor:.1f}% |"
        )
        lines = [
            "| killed | survived | timeout | suspicious | unfinished | score | floor |",
            "| --- | --- | --- | --- | --- | --- | --- |",
            row,
        ]
        verdict = self.verdict()
        if verdict == EXIT_INCOMPLETE:
            lines.append("\nIncomplete: the run did not judge every mutant.")
        elif verdict == EXIT_BELOW_FLOOR:
            lines.append("\nBelow the floor.")
        return "\n".join(lines) + "\n"


class Application:
    """Command-line entry point."""

    @classmethod
    def main(cls, argv: list[str] | None = None) -> int:
        """Print the table, append it to the job summary, and return the verdict."""
        parser = argparse.ArgumentParser(description="Gate mutmut results.")
        parser.add_argument("--results", type=Path, required=True)
        parser.add_argument("--floor", type=float, required=True)
        parser.add_argument("--pattern", action="append", default=[])
        args = parser.parse_args(argv)
        text = Path(args.results).read_text(encoding="utf-8")
        gate = Gate(Tally.parse(text, tuple(args.pattern)), float(args.floor))
        table = gate.table()
        sys.stdout.write(table)
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with Path(summary).open("a", encoding="utf-8") as handle:
                handle.write(table)
        return gate.verdict()


if __name__ == "__main__":
    sys.exit(Application.main())
