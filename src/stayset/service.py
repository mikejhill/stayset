"""One facade used by both the CLI and the web UI, so they stay at parity."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from stayset import __version__
from stayset.backends.desktop import StartMenuShortcut
from stayset.backup import BackupLocations, BackupResult, BackupWriter
from stayset.catalog import Catalog, CatalogLoader
from stayset.cleanup.apps import InstalledApp
from stayset.cleanup.jobs import PlanOptions
from stayset.cleanup.model import JobInfo, JobReport, Plan
from stayset.cleanup.service import CleanupService, Consent
from stayset.config import AppPaths, ConfigSchema, ConfigStore, ResolvedConfig
from stayset.contract import Context, Setting
from stayset.custom import CustomSettingFactory
from stayset.engine import Doctor
from stayset.exceptions import (
    AppError,
    ConfigurationError,
    InvalidValueError,
    UnsupportedError,
)
from stayset.journal import Journal, JournalRun
from stayset.models import (
    ActionOutcome,
    Capability,
    Category,
    DoctorReport,
    Finding,
    Observation,
)
from stayset.presets import Preset, PresetCatalog
from stayset.scheduler import ScheduleStatus, TaskScheduler, Trigger
from stayset.shell.manager import ShellFilter, ShellManager
from stayset.shell.model import ShellEntry
from stayset.values import JsonObject, Scalar
from stayset.verify import Probe, Prober, VerifyReport

logger = logging.getLogger(__name__)

NULL_WORDS = frozenset({"null", "none", "remove", "absent"})


@dataclass(frozen=True, slots=True)
class SettingView:
    """A setting together with its desired and current state."""

    setting: Setting
    managed: bool
    desired: object
    source: str
    observation: Observation | None
    problem: str

    @property
    def state(self) -> str:
        """``unmanaged``, ``compliant``, ``drifted``, ``invalid`` or ``unavailable``."""
        if self.managed and self.setting.validate(self.desired):
            return "invalid"
        if self.observation is None:
            return "unavailable"
        if not self.managed:
            return "unmanaged"
        desired = self.desired
        if desired is not None and not isinstance(desired, bool | int | str):
            return "invalid"
        return (
            "compliant"
            if self.setting.satisfies(self.observation, desired)
            else "drifted"
        )

    def to_dict(self) -> JsonObject:
        """Serialize for the UI and ``--json`` output."""
        return {
            **self.setting.info.to_dict(),
            "spec": self.setting.spec.to_dict(),
            "target": self.setting.target,
            "managed": self.managed,
            "desired": self.desired,
            "source": self.source,
            "current": None if self.observation is None else self.observation.to_dict(),
            "problem": self.problem,
            "state": self.state,
        }


class SettingsService:
    """Everything the tool can do, independent of how it is presented."""

    def __init__(self, paths: AppPaths, config_path: Path, ctx: Context) -> None:
        self._paths = paths
        self._store = ConfigStore(config_path)
        self._ctx = ctx
        self._journal = Journal(paths.journal)
        self._loader = CatalogLoader(paths.plugins)
        self._base_catalog: Catalog | None = None
        self._presets = PresetCatalog()
        self._shell = ShellManager(ctx, self._observe)
        self._cleanup = CleanupService(
            ctx,
            paths.root / "state",
            lambda: self._backup_locations().root() / "stayset-quarantine",
        )

    @property
    def context(self) -> Context:
        """The system context."""
        return self._ctx

    @property
    def store(self) -> ConfigStore:
        """The configuration store."""
        return self._store

    @property
    def paths(self) -> AppPaths:
        """Application paths."""
        return self._paths

    def resolve(self) -> ResolvedConfig:
        """The layered config for this machine."""
        return self._store.resolve(self._ctx.environment.hostname)

    def catalog(self, resolved: ResolvedConfig | None = None) -> Catalog:
        """Built-in, plugin, and config-declared settings."""
        if self._base_catalog is None:
            self._base_catalog = self._loader.load()
        resolved = resolved or self.resolve()
        extra = CustomSettingFactory().build_all(resolved.custom_settings)
        known = {s.id for s in extra}
        shell = [
            s
            for s in self._shell.settings_for(sorted(resolved.desired))
            if s.id not in known and s.id not in self._base_catalog
        ]
        extra.extend(shell)
        return self._base_catalog.merged(extra) if extra else self._base_catalog

    def views(
        self,
        text: str | None = None,
        category: Category | None = None,
        *,
        managed_only: bool = False,
    ) -> list[SettingView]:
        """Settings with their state, filtered."""
        resolved = self.resolve()
        catalog = self.catalog(resolved)
        doctor = self._doctor(catalog)
        result: list[SettingView] = []
        for setting in catalog.search(text, category):
            managed = setting.id in resolved.desired
            if managed_only and not managed:
                continue
            observation, problem = doctor.observe(setting)
            result.append(
                SettingView(
                    setting,
                    managed,
                    resolved.desired.get(setting.id),
                    resolved.sources.get(setting.id, ""),
                    observation,
                    problem,
                )
            )
        return result

    def view(self, setting_id: str) -> SettingView:
        """One setting with its state."""
        resolved = self.resolve()
        setting = self.catalog(resolved).get(setting_id)
        observation, problem = self._doctor(self.catalog(resolved)).observe(setting)
        return SettingView(
            setting,
            setting_id in resolved.desired,
            resolved.desired.get(setting_id),
            resolved.sources.get(setting_id, ""),
            observation,
            problem,
        )

    def parse_value(self, setting_id: str, text: str) -> Scalar | None:
        """Parse CLI text for a setting (``null`` means remove).

        Raises:
            InvalidValueError: If the text is not acceptable.
        """
        setting = self.catalog().get(setting_id)
        if text.strip().lower() in NULL_WORDS:
            return None
        value = setting.spec.parse(text)
        self._check(setting, value)
        return value

    def set_desired(
        self, setting_id: str, value: object, *, machine: bool = False
    ) -> None:
        """Record a desired value in the config.

        Raises:
            InvalidValueError: If the value does not fit the setting.
        """
        setting = self.catalog().get(setting_id)
        self._check(setting, value)
        self._ensure_config()
        self._store.set_values({setting_id: value}, self._machine(machine=machine))
        self.write_schema()

    def unset(self, setting_ids: Sequence[str], *, machine: bool = False) -> list[str]:
        """Stop managing settings (the machine is left as it is)."""
        return self._store.unset(setting_ids, self._machine(machine=machine))

    def doctor(self, *, fix: bool, only: Sequence[str] = ()) -> DoctorReport:
        """Check (and with ``fix``, repair) every managed setting."""
        resolved = self.resolve()
        catalog = self.catalog(resolved)
        return self._doctor(catalog).run(resolved.desired, fix=fix, only=only)

    def apply_now(self, setting_id: str) -> Finding:
        """Run the doctor with fixes for a single managed setting."""
        report = self.doctor(fix=True, only=[setting_id])
        for finding in report.findings:
            if finding.setting_id == setting_id:
                return finding
        raise ConfigurationError(f"'{setting_id}' has no desired value in the config")

    def capture(
        self,
        only: Sequence[str] = (),
        *,
        include_defaults: bool = False,
        machine: bool = False,
    ) -> dict[str, Scalar]:
        """Write the machine's current values into the config."""
        catalog = self.catalog()
        captured = self._doctor(catalog).capture(
            catalog.select(only), include_defaults=include_defaults
        )
        if captured:
            self._ensure_config()
            self._store.set_values(captured, self._machine(machine=machine))
            self.write_schema()
        return captured

    def init(self, *, recommended: bool = False) -> Path:
        """Create the config file (optionally seeded with recommendations).

        Raises:
            ConfigurationError: If it already exists.
        """
        seed: dict[str, object] = {}
        if recommended:
            seed = {
                s.id: s.info.recommended
                for s in self.catalog()
                if s.info.recommended is not None
            }
        self._store.create(seed)
        self.write_schema()
        return self._store.path

    def recommendations(self) -> dict[str, Scalar]:
        """Recommended values for every setting that has one."""
        return {
            s.id: s.info.recommended
            for s in self.catalog()
            if s.info.recommended is not None
        }

    def presets(self) -> list[JsonObject]:
        """Every built-in preset with its settings explained."""
        return [self._preset_dict(preset) for preset in self._presets]

    def preset(self, name: str) -> JsonObject:
        """One preset with its settings explained.

        Raises:
            ConfigurationError: If the preset is unknown.
        """
        return self._preset_dict(self._presets.get(name))

    def add_preset(
        self, name: str, *, machine: bool = False
    ) -> dict[str, Scalar | None]:
        """Write a preset's values into the config (nothing is applied yet).

        Raises:
            ConfigurationError: If the preset is unknown or does not fit the catalog.
        """
        preset = self._presets.get(name)
        problems = PresetCatalog.problems(preset, self.catalog())
        if problems:
            raise ConfigurationError("; ".join(problems))
        values = dict(preset.values)
        self._ensure_config()
        self._store.set_values(dict(values), self._machine(machine=machine))
        self.write_schema()
        return values

    def _preset_dict(self, preset: Preset) -> JsonObject:
        """Serialize a preset with each setting's safety facts."""
        catalog = self.catalog()
        items: list[object] = []
        for setting_id, value in preset.values.items():
            item: JsonObject = {"id": setting_id, "value": value}
            if setting_id in catalog:
                info = catalog.get(setting_id).info
                item |= {
                    "title": info.title,
                    "requires_admin": info.requires_admin,
                    "reversible": info.reversible,
                    "undocumented": info.undocumented,
                    "risk": info.risk.value,
                    "restart": info.restart.value,
                }
            items.append(item)
        return {**preset.to_dict(), "settings": items}

    def shell_entries(
        self,
        filters: ShellFilter | None = None,
        *,
        deep: bool = False,
        signatures: bool = False,
        refresh: bool = False,
    ) -> list[JsonObject]:
        """Shell entries with their status, filtered by the shared facets."""
        filters = filters or ShellFilter()
        resolved = self.resolve()
        rows: list[tuple[ShellEntry, JsonObject]] = []
        for entry in self._shell.entries(deep=deep, refresh=refresh):
            status, observation, problem = self._shell.status(entry)
            if not filters.keeps(entry, status):
                continue
            rows.append(
                (entry, self._shell_row(entry, status, observation, problem, resolved))
            )
        if signatures:
            found = self._shell.signatures([entry for entry, _ in rows])
            for entry, row in rows:
                row["signature"] = found.get(entry.key)
        return [row for _, row in rows]

    def shell_entry(self, key: str, *, deep: bool = False) -> JsonObject:
        """One shell entry with its status and signature.

        Raises:
            UnknownSettingError: If no entry has that key.
        """
        entry = self._shell.find(key, deep=deep)
        status, observation, problem = self._shell.status(entry)
        row = self._shell_row(entry, status, observation, problem, self.resolve())
        row["signature"] = self._shell.signatures([entry]).get(entry.key)
        return row

    def shell_set(
        self,
        patterns: Sequence[str],
        value: str,
        *,
        machine: bool = False,
        deep: bool = False,
    ) -> list[str]:
        """Record ``enabled`` or ``disabled`` for every matching entry.

        Raises:
            InvalidValueError: For a bad value or a pattern that matches nothing.
        """
        state = self._shell.check_state(value)
        ids = self._shell.match(patterns, deep=deep)
        self._ensure_config()
        self._store.set_values(
            dict.fromkeys(ids, state), self._machine(machine=machine)
        )
        self.write_schema()
        return ids

    def restart_explorer(self) -> ActionOutcome:
        """Restart File Explorer so shell changes take effect."""
        return self._shell.restart_explorer()

    def _shell_row(
        self,
        entry: ShellEntry,
        status: str,
        observation: Observation | None,
        problem: str,
        resolved: ResolvedConfig,
    ) -> JsonObject:
        """An entry plus its configured and current state."""
        managed = entry.key in resolved.desired
        desired = resolved.desired.get(entry.key)
        state = "unmanaged"
        if not entry.toggleable:
            state = "read-only"
        elif observation is None:
            state = "unavailable"
        elif managed:
            state = "compliant" if desired == status else "drifted"
        requires_admin = (
            entry.toggleable and self._shell.setting(entry).info.requires_admin
        )
        return {
            **entry.to_dict(),
            "status": status,
            "problem": problem,
            "managed": managed,
            "desired": desired,
            "source": resolved.sources.get(entry.key, ""),
            "state": state,
            "requires_admin": requires_admin,
        }

    def _observe(self, setting: Setting) -> tuple[Observation | None, str]:
        """Read one setting for display."""
        if self._base_catalog is None:
            self._base_catalog = self._loader.load()
        return Doctor(self._base_catalog, self._ctx, self._journal).observe(setting)

    def backup(
        self,
        only: Sequence[str] = (),
        *,
        to: str | None = None,
        name: str = "stayset",
        include_all: bool = False,
    ) -> BackupResult:
        """Back up what the next ``doctor`` would change (or every managed setting).

        Raises:
            ConfigurationError: If nothing would change and ``include_all`` is off,
                or the folder exists.
        """
        resolved = self.resolve()
        catalog = self.catalog(resolved)
        if include_all:
            ids = [i for i in sorted(resolved.desired) if i in catalog]
            if only:
                chosen = {s.id for s in catalog.select(only)}
                ids = [i for i in ids if i in chosen]
        else:
            report = self._doctor(catalog).run(resolved.desired, fix=False, only=only)
            ids = [f.setting_id for f in report.findings if f.status.value == "drifted"]
        if not ids:
            raise ConfigurationError(
                "Nothing would change: every selected setting is compliant. "
                "Use --all to back up them all."
            )
        now = datetime.now(UTC).astimezone()
        locations = self._backup_locations()
        folder = (
            Path(to)
            if to is not None
            else locations.folder(name, now.strftime("%Y-%m-%d"))
        )
        writer = BackupWriter(self._ctx, now)
        return writer.write([catalog.get(i) for i in ids], folder)

    def _backup_locations(self) -> BackupLocations:
        """Backup folders from the environment, the config, or the default."""
        try:
            configured = self.resolve().backup_dir
        except AppError:
            configured = None
        return BackupLocations(
            self._ctx.environment.variables, configured, self._paths.root / "backups"
        )

    def backup_root(self) -> str:
        """Where backups go by default."""
        locations = self._backup_locations()
        return str(locations.root())

    def verify(
        self, only: Sequence[str] = (), *, preset: str | None = None
    ) -> VerifyReport:
        """Compliance plus process and service checks after a change."""
        resolved = self.resolve()
        catalog = self.catalog(resolved)
        check = self._doctor(catalog).run(resolved.desired, fix=False, only=only)
        actions = [
            catalog.get(f.setting_id).info.actions
            for f in check.findings
            if f.setting_id in catalog
        ]
        from_actions = [
            [p for a in group if (p := Probe.for_action(a))] for group in actions
        ]
        extra = list(self._presets.get(preset).probes) if preset is not None else []
        probes = Prober.plan([*from_actions, extra])
        return VerifyReport(check, Prober(self._ctx).run_all(probes))

    def shortcut_status(self) -> JsonObject:
        """Whether the Start-menu shortcut exists, and where it goes."""
        shortcut = self._shortcut()
        try:
            location = str(shortcut.path)
        except AppError:
            location = ""
        return {"installed": shortcut.installed(), "path": location}

    def shortcut_install(self) -> str:
        """Create the Start-menu shortcut that opens the app.

        Raises:
            UnsupportedError: Where shortcuts cannot be created (the sandbox).
        """
        if Capability.SHORTCUTS not in self._ctx.capabilities:
            raise UnsupportedError(
                "Start-menu shortcuts need Windows (not the sandbox)"
            )
        icon = Path(
            str(resources.files("stayset.gui").joinpath("assets", "stayset.ico"))
        )
        return str(self._shortcut().install(icon))

    def shortcut_remove(self) -> bool:
        """Delete the Start-menu shortcut; return whether one existed."""
        if Capability.SHORTCUTS not in self._ctx.capabilities:
            raise UnsupportedError(
                "Start-menu shortcuts need Windows (not the sandbox)"
            )
        return self._shortcut().remove()

    def open_config(self) -> str:
        """Open the config file in its default editor, creating it if needed."""
        self._ensure_config()
        self.write_schema()
        self._ctx.desktop.open_path(self._store.path)
        return str(self._store.path)

    def _shortcut(self) -> StartMenuShortcut:
        """The Start-menu shortcut adapter for this user."""
        return StartMenuShortcut(self._ctx.runner, self._ctx.environment.variables)

    def cleanup_jobs(self) -> list[JobInfo]:
        """Every clean-up job."""
        return self._cleanup.jobs()

    def cleanup_profile(self, name: str) -> tuple[list[str], PlanOptions]:
        """Jobs and options of a configured clean-up profile."""
        return self._cleanup.profile(self.resolve().cleanup_profiles, name)

    def cleanup_plan(self, job_ids: Sequence[str], options: PlanOptions) -> list[Plan]:
        """Preview clean-up jobs without changing anything."""
        return self._cleanup.plans(job_ids, options)

    def cleanup_run(
        self,
        job_ids: Sequence[str],
        options: PlanOptions,
        consent: Consent,
        progress: Callable[[int, int], None] | None = None,
    ) -> list[JobReport]:
        """Run clean-up jobs the person confirmed."""
        return self._cleanup.run(job_ids, options, consent, progress)

    def cleanup_cancel(self) -> None:
        """Stop a running clean-up after the current item."""
        self._cleanup.cancel()

    def cleanup_runs(self) -> list[dict[str, object]]:
        """Past clean-up runs."""
        return self._cleanup.runs()

    def cleanup_restore(self, run_id: str) -> list[str]:
        """Restore a run's quarantined files."""
        return self._cleanup.restore(run_id)

    def cleanup_purge(self, older_than_days: int = 7) -> list[str]:
        """Delete old quarantined runs."""
        return self._cleanup.purge(older_than_days)

    def apps(self) -> list[InstalledApp]:
        """Installed apps for bulk uninstall."""
        return self._cleanup.apps()

    def uninstall_plan(self, app_ids: Sequence[str]) -> Plan:
        """Preview uninstalling apps."""
        return self._cleanup.uninstall_plan(app_ids)

    def uninstall(
        self, app_ids: Sequence[str], consent: Consent, *, restore_point: bool = True
    ) -> JobReport:
        """Uninstall apps after a restore point and a typed confirmation."""
        return self._cleanup.uninstall(app_ids, consent, restore_point=restore_point)

    def history(self) -> list[JournalRun]:
        """Recorded runs, newest first."""
        return self._journal.runs()

    def undo(self, run_id: str | None = None) -> DoctorReport:
        """Revert a run (default: the latest one not yet undone)."""
        return self._doctor(self.catalog()).undo(run_id)

    def validate_config(self) -> list[str]:
        """Every problem in the config: structure, unknown ids, bad values."""
        try:
            resolved = self.resolve()
            catalog = self.catalog(resolved)
        except ConfigurationError as err:
            return [str(err)]
        problems: list[str] = []
        for setting_id, value in sorted(resolved.desired.items()):
            if setting_id not in catalog:
                hint = catalog.suggest(setting_id)
                extra = f" (did you mean {', '.join(hint)}?)" if hint else ""
                problems.append(f"{setting_id}: unknown setting{extra}")
                continue
            problems.extend(
                f"{setting_id}: {problem}"
                for problem in catalog.get(setting_id).validate(value)
            )
        return problems

    def schema(self) -> JsonObject:
        """JSON Schema for the config file."""
        return ConfigSchema.build(self.catalog())

    def write_schema(self) -> Path:
        """Refresh the schema file next to the config."""
        return self._store.write_schema(self.schema())

    def scheduler(self) -> TaskScheduler:
        """The scheduled task manager."""
        return TaskScheduler(self._ctx, self._paths, self._store.path)

    def schedule(self, trigger: Trigger, at: str = "09:00") -> str:
        """Install the auto-repair task."""
        return self.scheduler().install(trigger, at)

    def unschedule(self) -> None:
        """Remove the auto-repair task."""
        self.scheduler().remove()

    def schedule_status(self) -> ScheduleStatus:
        """Whether the auto-repair task is installed."""
        return self.scheduler().status()

    def summary(self) -> JsonObject:
        """Facts shown in the CLI header and the UI."""
        env = self._ctx.environment
        return {
            "hostname": env.hostname,
            "admin": env.is_admin,
            "backend": self._ctx.backend_name,
            "config": str(self._store.path),
            "config_exists": self._store.exists,
            "version": __version__,
            "journal": str(self._journal.path),
        }

    def _doctor(self, catalog: Catalog) -> Doctor:
        """Create a doctor for the given catalog."""
        return Doctor(catalog, self._ctx, self._journal)

    def _machine(self, *, machine: bool) -> str | None:
        """Return the hostname when targeting this machine's section."""
        return self._ctx.environment.hostname if machine else None

    def _ensure_config(self) -> None:
        """Create the config file if it does not exist."""
        if not self._store.exists:
            self._store.create()

    @staticmethod
    def _check(setting: Setting, value: object) -> None:
        """Raise InvalidValueError when a value fails the setting's spec."""
        problems = setting.validate(value)
        if problems:
            raise InvalidValueError(f"{setting.id}: {'; '.join(problems)}")
