"""Human-readable terminal output."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from typing import TextIO

from stayset.backup import BackupResult
from stayset.cleanup.apps import InstalledApp
from stayset.cleanup.model import Confirmation, ItemStatus, JobReport, Plan
from stayset.journal import JournalRun
from stayset.models import (
    ActionOutcome,
    ActionStatus,
    Category,
    DoctorReport,
    Finding,
    Observation,
    Status,
)
from stayset.service import SettingView
from stayset.values import JsonObject, JsonShape
from stayset.verify import VerifyReport

KIB = 1024
PREVIEW_ITEMS = 10
RESTART_TEXT = {
    "app": "restart the affected apps",
    "explorer": "restart File Explorer",
    "sign-out": "sign out and back in",
    "reboot": "restart Windows",
}


class Sizes:
    """Human-readable byte counts."""

    @staticmethod
    def human(size: int) -> str:
        """``1.2 GB``-style text."""
        value = float(size)
        for unit in ("B", "KB", "MB", "GB"):
            if value < KIB or unit == "GB":
                return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
            value /= KIB
        return f"{value:.1f} GB"


class Palette:
    """ANSI colours and symbols, degraded for plain terminals."""

    def __init__(self, *, color: bool, unicode: bool) -> None:
        self._color = color
        self._unicode = unicode

    def paint(self, text: str, code: str) -> str:
        """Wrap ``text`` in an ANSI colour code."""
        return f"\033[{code}m{text}\033[0m" if self._color else text

    def symbol(self, state: str) -> str:
        """Status symbol for a finding or view state."""
        fancy = {
            "compliant": "✓",
            "fixed": "↻",
            "drifted": "✗",
            "failed": "!",
            "invalid": "?",
            "unknown": "?",
            "needs-admin": "⚿",
            "unsupported": "-",
            "unavailable": "-",
            "unmanaged": "·",
        }
        plain = {
            "compliant": "ok",
            "fixed": "fx",
            "drifted": "xx",
            "failed": "!!",
            "invalid": "??",
            "unknown": "??",
            "needs-admin": "ad",
            "unsupported": "--",
            "unavailable": "--",
            "unmanaged": "  ",
        }
        return (fancy if self._unicode else plain).get(state, "?")

    def state(self, state: str) -> str:
        """Coloured symbol + state word."""
        codes = {
            "compliant": "32",
            "fixed": "36",
            "drifted": "33",
            "failed": "31",
            "invalid": "31",
            "unknown": "31",
            "needs-admin": "35",
        }
        return self.paint(f"{self.symbol(state)} {state}", codes.get(state, "2"))


class Renderer:
    """Writes command results to a stream."""

    def __init__(self, out: TextIO, palette: Palette) -> None:
        self._out = out
        self._p = palette

    def line(self, text: str = "") -> None:
        """Write one line; characters the stream cannot encode become ``?``."""
        try:
            self._out.write(text + "\n")
        except UnicodeEncodeError:
            encoding = getattr(self._out, "encoding", None) or "ascii"
            safe = text.encode(encoding, "replace").decode(encoding)
            self._out.write(safe + "\n")

    def symbol(self, state: str) -> str:
        """The status symbol, degraded for plain terminals."""
        return self._p.symbol(state)

    def announce(self, text: str) -> None:
        """Write one line and flush immediately (for long-running commands)."""
        self.line(text)
        self._out.flush()

    def json(self, data: object) -> None:
        """Write pretty JSON."""
        self.line(json.dumps(data, indent=2, ensure_ascii=False))

    def views(self, views: Sequence[SettingView]) -> None:
        """A table of settings grouped by category."""
        if not views:
            self.line("No settings match.")
            return
        order = list(Category)
        views = sorted(
            views, key=lambda v: (order.index(v.setting.info.category), v.setting.id)
        )
        width = max(len(v.setting.id) for v in views)
        category = None
        for view in views:
            info = view.setting.info
            if info.category is not category:
                category = info.category
                self.line()
                self.line(self._p.paint(category.value.upper(), "1"))
            desired = self.value(view.desired) if view.managed else ""
            current = (
                self.observation(view.observation)
                if view.observation is not None
                else view.problem
            )
            admin = " (admin)" if info.requires_admin else ""
            self.line(
                f"  {self._p.symbol(view.state)} {info.id:<{width}}  "
                f"{info.title}{self._p.paint(admin, '2')}"
            )
            detail = f"now: {current}"
            if view.managed:
                detail = f"want: {desired}   {detail}"
            self.line(f"    {' ' * width}  {self._p.paint(detail, '2')}")
        self.line()
        managed = sum(1 for v in views if v.managed)
        drifted = sum(1 for v in views if v.state == "drifted")
        self.line(f"{len(views)} settings · {managed} managed · {drifted} drifted")

    def detail(self, view: SettingView) -> None:
        """Everything about one setting."""
        info = view.setting.info
        rows = [
            ("id", info.id),
            ("title", info.title),
            ("summary", info.summary),
            ("details", info.details),
            ("app", info.app or ""),
            ("category", info.category.value),
            ("mechanism", info.mechanism.value),
            ("location", view.setting.target),
            ("values", view.setting.spec.describe()),
            ("recommended", self.value(info.recommended)),
            ("admin", "required" if info.requires_admin else "not required"),
            ("takes effect", RESTART_TEXT.get(info.restart.value, "immediately")),
            ("risk", info.risk.value),
            (
                "undo",
                "possible" if info.reversible else f"not possible: {info.recovery}",
            ),
            (
                "support",
                "undocumented: Windows may ignore or reset it"
                if info.undocumented
                else "",
            ),
            ("after change", "; ".join(a.describe() for a in info.actions)),
            ("desired", self.value(view.desired) if view.managed else "(unmanaged)"),
            ("from", view.source),
            (
                "current",
                self.observation(view.observation)
                if view.observation is not None
                else view.problem,
            ),
            ("state", self._p.state(view.state)),
            ("docs", "\n".join(info.references)),
        ]
        for label, value in rows:
            if value:
                self.line(f"{label:>13}  {value}")

    def report(self, report: DoctorReport, *, quiet: bool = False) -> None:
        """Doctor output."""
        findings = [
            f for f in report.findings if not quiet or f.status is not Status.COMPLIANT
        ]
        if not report.findings:
            self.line("Nothing to check: no settings are managed yet.")
            self.line("Try `stayset init --recommended` or `set`.")
            return
        width = max((len(f.setting_id) for f in findings), default=0)
        for finding in findings:
            self.line(self.finding(finding, width))
        if quiet and not findings:
            return
        self.line()
        counts = [
            f"{report.count(status)} {status.value}"
            for status in Status
            if report.count(status)
        ]
        self.line(" · ".join(counts) + f"  ({report.duration_s:.2f}s)")
        if not report.fix and report.count(Status.DRIFTED):
            self.line("Run `stayset doctor` to repair drift.")
        if report.count(Status.NEEDS_ADMIN):
            self.line(
                "Some settings need administrator rights: run from an elevated "
                "terminal or add --elevate."
            )
        for outcome in report.actions:
            self.line(self.action(outcome))
        if report.restarts:
            # The most disruptive restart covers all the lighter ones.
            restart = report.restarts[0]
            hint = (
                " (`stayset shell restart-explorer`)"
                if restart.value == "explorer"
                else ""
            )
            self.line(f"To finish: {RESTART_TEXT[restart.value]}{hint}.")

    def action(self, outcome: ActionOutcome) -> str:
        """One side-effect line: what ran, or what would run."""
        prefix = {
            ActionStatus.PENDING: "Will",
            ActionStatus.DONE: "Done:",
            ActionStatus.SKIPPED: "Skipped:",
            ActionStatus.FAILED: "Failed:",
        }[outcome.status]
        text = outcome.action.describe()
        if outcome.status is ActionStatus.PENDING:
            return f"{prefix} {text} after the repair."
        message = f" ({outcome.message})" if outcome.message else ""
        return f"{prefix} {text}{message}"

    def shell_entries(self, rows: Sequence[JsonObject]) -> None:
        """The ``shell list`` command: one line per entry, grouped by kind."""
        if not rows:
            self.line("No shell entries match.")
            return
        width = max(len(str(r["title"])) for r in rows)
        width = min(width, 40)
        kind = None
        for row in rows:
            if row["kind"] != kind:
                kind = row["kind"]
                self.line()
                self.line(self._p.paint(str(kind).upper(), "1"))
            status = str(row["status"])
            mark = {"enabled": "on ", "disabled": "off", "read-only": "ro "}.get(
                status, "?  "
            )
            app = f"  {row['app']}" if row.get("app") else ""
            self.line(
                f"  {mark} {str(row['title'])[:width]:<{width}}  "
                f"{row['scope']:<10}{self._p.paint(str(row['key']), '2')}{app}"
            )
        self.line()
        counts = {
            s: sum(1 for r in rows if r["status"] == s)
            for s in ("enabled", "disabled", "read-only")
        }
        self.line(
            f"{len(rows)} entries · {counts['enabled']} enabled · "
            f"{counts['disabled']} disabled · {counts['read-only']} read-only"
        )

    def shell_entry(self, row: JsonObject) -> None:
        """The ``shell show`` command."""
        signature = row.get("signature")
        signer = ""
        if isinstance(signature, dict):
            signer = (
                f"{signature.get('signer') or 'unsigned'} ({signature.get('status')})"
            )
        fields = [
            ("id", row["key"]),
            ("title", row["title"]),
            ("kind", row["kind"]),
            ("scope", row["scope"]),
            ("status", row["status"]),
            (
                "desired",
                self.value(row["desired"]) if row["managed"] else "(unmanaged)",
            ),
            ("shows in", ", ".join(map(str, self._list(row.get("menus"))))),
            ("applies to", ", ".join(map(str, self._list(row.get("targets"))))),
            ("class", row.get("clsid") or ""),
            ("server", row.get("server") or ""),
            ("app", row.get("app") or ""),
            ("signature", signer),
            ("admin", "required" if row.get("requires_admin") else ""),
            ("note", row.get("note") or ""),
            ("read-only", row.get("toggle_reason") or ""),
            ("registered", "\n".join(map(str, self._list(row.get("locations"))))),
        ]
        for label, value in fields:
            if value:
                self.line(f"{label:>11}  {value}")

    @staticmethod
    def _list(raw: object) -> list[object]:
        """A JSON list, or an empty one."""
        return JsonShape.as_list(raw) or []

    def cleanup_jobs(self, jobs: Sequence[JsonObject]) -> None:
        """The ``cleanup jobs`` command."""
        width = max((len(str(j["id"])) for j in jobs), default=0)
        for job in jobs:
            flags = [
                label
                for key, label in (
                    ("requires_admin", "admin"),
                    ("irreversible", "irreversible"),
                )
                if job.get(key)
            ]
            tag = self._p.paint(f"  [{', '.join(flags)}]", "33") if flags else ""
            self.line(f"{job['id']!s:<{width}}  {job['title']}{tag}")
            self.line(f"{'':<{width}}  {self._p.paint(str(job['summary']), '2')}")

    def cleanup_plans(self, plans: Sequence[Plan]) -> None:
        """Previews: totals, the largest items, skips by reason, and the plan id."""
        for plan in plans:
            job = plan.job
            mode = "irreversible" if plan.irreversible else "reversible (quarantine)"
            self.line(self._p.paint(f"{job.title} ({job.id})", "1"))
            self.line(
                f"  {len(plan.items)} item(s), {Sizes.human(plan.total)}, {mode}; "
                f"plan {plan.plan_id}"
            )
            largest = sorted(plan.items, key=lambda i: i.size or 0, reverse=True)
            for item in largest[:PREVIEW_ITEMS]:
                size = "" if item.size is None else f"{Sizes.human(item.size):>9}  "
                self.line(f"    {size}{item.description}")
            if len(plan.items) > PREVIEW_ITEMS:
                hidden = len(plan.items) - PREVIEW_ITEMS
                self.line(f"    ... and {hidden} more (--json lists all)")
            reasons = Counter(s.reason for s in plan.skipped)
            for reason, count in reasons.most_common():
                self.line(self._p.paint(f"  skipped {count}: {reason}", "2"))
            for warning in plan.warnings:
                self.line(self._p.paint(f"  ! {warning}", "33"))
            if job.recovery:
                self.line(f"  Recovery: {job.recovery}")
            needs = {
                Confirmation.TYPED: f"Run needs --confirm {plan.plan_id}.",
                Confirmation.SIMPLE: "Run needs --yes.",
                Confirmation.NONE: "Nothing to do.",
            }[plan.confirmation]
            self.line(f"  {needs}")
            self.line()

    def cleanup_reports(self, reports: Sequence[JobReport]) -> None:
        """Per-job results."""
        for report in reports:
            counts = ", ".join(
                f"{report.count(status)} {status.value}"
                for status in ItemStatus
                if report.count(status)
            )
            cancelled = " (cancelled)" if report.cancelled else ""
            self.line(
                f"{report.plan.job.id}: {counts or 'nothing to do'}, "
                f"{Sizes.human(report.freed)} freed{cancelled}  [run {report.run_id}]"
            )
            for result in report.results:
                if result.status is not ItemStatus.DONE:
                    status = result.status.value
                    self.line(
                        f"  {status}: {result.item.description} - {result.message}"
                    )
        if any(r.results and any(x.moved_to for x in r.results) for r in reports):
            self.line(
                "Quarantined files can be put back with `stayset cleanup restore RUN`."
            )

    def cleanup_runs(self, runs: Sequence[JsonObject]) -> None:
        """The ``cleanup runs`` command."""
        if not runs:
            self.line("No clean-up runs yet.")
            return
        for run in runs:
            jobs = run.get("jobs")
            names = ", ".join(map(str, jobs)) if isinstance(jobs, list) else ""
            self.line(
                f"{run['run']}  {names}: {run['done']} done, {run['failed']} failed, "
                f"{run['quarantined']} in quarantine"
            )

    def cleanup_apps(self, apps: Sequence[InstalledApp]) -> None:
        """The ``cleanup apps`` command."""
        if not apps:
            self.line("No apps match.")
            return
        width = min(max(len(a.name) for a in apps), 44)
        for app in apps:
            size = "" if app.size is None else Sizes.human(app.size)
            mark = (
                self._p.paint(f"  protected: {app.protected}", "2")
                if app.protected
                else ""
            )
            self.line(f"{app.name[:width]:<{width}}  {size:>9}  {app.id}{mark}")

    def backup(self, result: BackupResult) -> None:
        """The ``backup`` command."""
        self.line(f"Backed up {len(result.settings)} setting(s) to {result.folder}")
        self.line(
            f"  {result.keys} registry key(s) exported, "
            f"{result.absent_keys} not present yet (nothing to export)"
        )
        if result.packages:
            self.line(f"  packages: {', '.join(result.packages)}")
        if result.files:
            self.line(f"  {len(result.files)} file(s) copied")
        self.line("Restore with `stayset undo`, or elevated: reg import registry.reg")

    def verify(self, report: VerifyReport) -> None:
        """The ``verify`` command: compliance, then each check."""
        self.report(report.check, quiet=True)
        for result in report.probes:
            mark = {True: "compliant", False: "failed", None: "unmanaged"}[result.ok]
            symbol = self._p.symbol(mark)
            self.line(f"  {symbol} {result.probe.describe()}: {result.detail}")
        verdict = "Verified." if report.healthy else "Problems remain."
        self.line(verdict)

    def presets(self, presets: Sequence[JsonObject]) -> None:
        """The ``preset list`` command."""
        width = max((len(str(p["name"])) for p in presets), default=0)
        for preset in presets:
            self.line(f"{preset['name']!s:<{width}}  {preset['title']}")
            self.line(f"{'':<{width}}  {self._p.paint(str(preset['summary']), '2')}")
        self.line("Show one with `stayset preset show NAME`.")

    def preset(self, preset: JsonObject) -> None:
        """The ``preset show`` command: every value with its safety flags."""
        self.line(self._p.paint(f"{preset['title']} ({preset['name']})", "1"))
        self.line(str(preset["summary"]))
        self.line()
        items = self._items(preset.get("settings"))
        width = max((len(str(i["id"])) for i in items), default=0)
        for item in items:
            flags = [
                label
                for key, label, expected in (
                    ("requires_admin", "admin", True),
                    ("undocumented", "undocumented", True),
                    ("reversible", "irreversible", False),
                )
                if item.get(key) is expected
            ]
            tag = self._p.paint(f"  [{', '.join(flags)}]", "33") if flags else ""
            self.line(f"  {item['id']!s:<{width}}  {self.value(item['value']):<9}{tag}")
        self.line()
        self.preset_notes(preset)
        self.line(f"Add it with `stayset preset add {preset['name']}`.")

    def preset_notes(self, preset: JsonObject) -> None:
        """A preset's notes, one per line."""
        notes = preset.get("notes")
        if isinstance(notes, list):
            for note in notes:
                self.line(f"Note: {note}")

    @staticmethod
    def _items(raw: object) -> list[JsonObject]:
        """The ``settings`` list of a serialized preset."""
        if not isinstance(raw, list):
            return []
        return [item for item in raw if isinstance(item, dict)]

    def finding(self, finding: Finding, width: int) -> str:
        """One doctor line."""
        state = self._p.state(finding.status.value)
        desired = self.value(finding.desired)
        extra = ""
        if finding.observed is not None and finding.status is Status.DRIFTED:
            extra = f" (now {self.observation(finding.observed)})"
        message = f" — {finding.message}" if finding.message else ""
        wanted = f"{desired}{extra}"
        return f"  {finding.setting_id:<{width}}  {wanted:<24} {state}{message}"

    def history(self, runs: Sequence[JournalRun]) -> None:
        """Past runs."""
        if not runs:
            self.line("No changes recorded yet.")
            return
        for run in runs:
            flags = " (undone)" if run.undone else ""
            if run.undo_of is not None:
                flags += f" (undo of {run.undo_of})"
            self.line(
                f"{run.run_id}  {run.timestamp}  {run.source:<7} "
                f"{len(run.entries)} change(s){flags}"
            )
            for entry in run.entries:
                after = (
                    "restored" if run.undo_of is not None else self.value(entry.after)
                )
                self.line(f"    {entry.setting_id} -> {after}")

    def summary(self, data: JsonObject, counts: dict[str, int]) -> None:
        """The ``status`` command."""
        self.line(f"machine   {data['hostname']}")
        self.line(f"admin     {'yes' if data['admin'] else 'no'}")
        self.line(f"backend   {data['backend']}")
        exists = "" if data["config_exists"] else "  (not created yet)"
        self.line(f"config    {data['config']}{exists}")
        parts = [f"{n} {state}" for state, n in sorted(counts.items())]
        self.line(f"settings  {', '.join(parts) if parts else 'none managed'}")

    @staticmethod
    def value(value: object) -> str:
        """Format a value as JSON (so strings are quoted, null is visible)."""
        return json.dumps(value)

    def observation(self, observation: Observation) -> str:
        """Format the current state."""
        if not observation.recognised:
            return f"unrecognised raw value {json.dumps(observation.raw)}"
        if not observation.present:
            if observation.value is None:
                return "not configured"
            return f"{self.value(observation.value)} (Windows default)"
        return self.value(observation.value)
