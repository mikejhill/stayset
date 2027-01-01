<!-- markdownlint-disable-next-line MD041 -->
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/wordmark-dark.svg">
  <img alt="Stayset" src="docs/brand/wordmark-light.svg" height="72">
</picture>

[![CI](https://github.com/mikejhill/stayset/actions/workflows/ci.yml/badge.svg)](https://github.com/mikejhill/stayset/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/mikejhill/stayset?color=0F766E)](https://github.com/mikejhill/stayset/releases)
[![CodeQL](https://github.com/mikejhill/stayset/actions/workflows/codeql.yml/badge.svg)](https://github.com/mikejhill/stayset/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-0F766E)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-0F766E)
![Windows](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0F766E)

**Windows settings that stay set.**

Stayset is a declarative, self-healing settings manager for Windows. You
write down how a machine should be in one JSON file. `stayset doctor` checks
every setting, repairs anything that drifted, journals what it changed, and
can undo it. The CLI and a native Windows app have identical capabilities.
Stayset sends nothing over the network.

> Formerly `machine-settings`. The `machine-settings` and `mset` commands
> still work and print a notice; an existing `~/.config/machine-settings`
> folder keeps being used until you rename it to `~/.config/stayset`. See
> [the rename decision](docs/decisions/0001-rename-to-stayset.md).

Tools like WinAeroTweaker are *imperative*: you click a tweak, it is applied
once, and the next Windows update can silently revert it. Stayset treats
settings like infrastructure as code instead. Its principles are in
[docs/design/philosophy.md](docs/design/philosophy.md).

| Idea | What it means here |
| --- | --- |
| **Desired state, not tweaks** | The config says what *should* be true. `doctor` converges the machine to it, as often as you like. |
| **Drift detection** | `doctor --check` shows exactly which settings Windows (or an app) changed back, with no writes. |
| **Every change is undoable** | Each run is journaled with the exact raw before-state; `undo` restores it losslessly (even values it did not understand). |
| **One file, many machines** | `includes` a shared baseline (e.g. in OneDrive) and add `machines.<HOSTNAME>` overrides. Edits never touch the shared file. |
| **Editor-native config** | A JSON Schema is generated beside the config, so VS Code autocompletes ids, documents each setting on hover, and flags typos and bad values. |
| **Safe sandbox** | `--backend sandbox:FILE` swaps the registry for a JSON file, so you can try everything (or test it) on any OS. |
| **One contract** | Every setting - registry, Group Policy, app JSON file, or command - implements the same five-part contract, so new settings are added in isolation. |
| **Keeps itself applied** | `schedule install` registers a Task Scheduler job that runs `doctor --quiet` at sign-in or daily. |

No `.exe` is built: it is a pure-Python package with no runtime dependencies.

## Install (Windows)

```powershell
# with uv (https://docs.astral.sh/uv/)
uv tool install path\to\stayset
stayset --help
```

Python 3.12+ is required. Run from an **elevated** terminal for machine-wide
settings (HKLM, Group Policy); per-user settings work without elevation, and
`doctor --elevate` relaunches itself through the UAC prompt.

## Quick start

```powershell
stayset init --recommended     # create ~/.config/stayset/config.json
stayset doctor --check         # preview: what would change (exit 3 if anything drifted)
stayset doctor                 # apply
stayset undo                   # changed your mind? revert that run
stayset ui                     # same thing, in the app window
stayset schedule install       # re-apply at every sign-in
```

Other everyday commands:

```powershell
stayset list edge                      # browse (search words, --category, --managed, --json)
stayset show explorer.classic_context_menu
stayset set taskbar.alignment left --apply
stayset set edge.sidebar null          # require the policy to be *absent*
stayset set appearance.theme dark --machine   # only on this PC
stayset unset taskbar.alignment        # stop managing (machine left as-is)
stayset capture "explorer.*"           # adopt this PC's current values into the config
stayset history                        # every run and what it changed
stayset config validate                # typos, unknown ids, bad values
```

Exit codes: `0` healthy, `1` error, `2` usage error, `3` problems remain
(drift, needs admin, failures). Data goes to stdout, diagnostics to stderr.

## The config file

`~/.config/stayset/config.json` (override with `--config`,
`STAYSET_HOME`, or `XDG_CONFIG_HOME`):

```json
{
  "$schema": "./config.schema.json",
  "version": 1,
  "includes": ["~/OneDrive/settings/baseline.json"],
  "settings": {
    "explorer.show_file_extensions": true,
    "taskbar.alignment": "left",
    "edge.startup_boost": false,
    "windows_update.active_hours": "8-23",
    "privacy.copilot_disabled": null
  },
  "machines": {
    "GAMING-PC": { "settings": { "input.mouse_acceleration": false } }
  },
  "custom_settings": []
}
```

* A value means "make it so"; `null` means "make sure there is **no**
  explicit value" (e.g. remove a policy); leaving an id out means "don't manage".
* Layers, lowest priority first: each `includes` file (in order), then `settings`, then
  `machines.<this hostname>`. `stayset config show` prints the result
  and where each value came from.

## The setting contract

Every setting is a `Setting` (`src/stayset/contract.py`):

| Part | Purpose | Default provided? |
| --- | --- | --- |
| `info` | id, title, summary, category, mechanism, admin, restart needed, risk, recommended value, docs links, reversibility and recovery, undocumented flag, side-effect actions | no |
| `spec` | the value shape (`BoolSpec`, `ChoiceSpec`, `IntSpec`, `StringSpec`) - drives validation, CLI parsing, UI controls and the JSON Schema | no |
| `read(ctx)` | current state as an `Observation(value, present, raw)` | no |
| `apply(ctx, value)` | make it so (`None` removes) | no |
| `validate(value)` | reject bad desired values | yes (from `spec`) |
| `verify(ctx, value)` | read back and compare | yes |
| `snapshot` / `restore` | lossless undo | yes |
| `unsupported_reason(ctx)` | e.g. "needs git" | yes (from `info.requires`) |

Settings never touch `winreg` or `subprocess` directly: they use the
backends in `ctx` (registry, AppX packages, command runner, environment),
which is what makes the sandbox and the tests possible.

Three safety fields make every risk visible in `show`, `list`, the web UI, and
doctor output:

| Field | Meaning |
| --- | --- |
| `reversible=False` + `recovery` | Stayset cannot undo the change (for example, removing a Store app); the recovery text says how to get it back. Requires `Risk.HIGH`. |
| `undocumented=True` | Microsoft does not document the value; Windows may ignore or reset it, which `doctor --check` reports as drift. |
| `actions` | Side effects run once per doctor run after a repair: stop a process or restart a service. `doctor --check` lists them as "Will ...". The sandbox never runs them. |

### Adding a setting (pick the lightest option)

1. **One line in a built-in module.** Any module in
   `src/stayset/definitions/` exporting `SETTINGS` is discovered
   automatically:

   ```python
   ADVANCED.boolean(
       "explorer.compact_mode",
       "UseCompactMode",
       "Compact view",
       "Tighter spacing between items in File Explorer.",
       absent=False,
   )
   ```

   `RegistryGroup` also has `choice`, `integer`, `text`, and `presence`.
   Keys under `...\Policies\...` are automatically treated as Group Policy
   (needs admin).

2. **No Python: declare it in the config** under `custom_settings`
   (registry or JSON-file values):

   ```json
   {"id": "custom.menu_delay", "title": "Menu show delay", "type": "registry",
    "hive": "HKCU", "key": "Control Panel\\Desktop", "name": "MenuShowDelay",
    "value": {"type": "int", "min": 0, "max": 4000}}
   ```

3. **A plugin file**: drop `~/.config/stayset/plugins/anything.py`
   that defines `SETTINGS`.

4. **A custom class** for anything unusual: subclass `Setting` and implement
   `info`, `spec`, `read`, `apply` (see `definitions/windows_update.py` and
   `definitions/system.py` for multi-value and command-driven examples).

The contract test (`tests/unit/test_definitions.py`) automatically holds every
built-in setting to the rules: valid metadata, every representative value
applies and verifies, undo restores the exact original state, removal works.

## Presets

A preset is a named, curated set of desired values. Adding one only writes
the values into your config; `doctor --check` previews and `doctor` applies.

```powershell
stayset preset list
stayset preset show copilot-plus-ai-off        # every value, with admin/undo/support flags
stayset preset add copilot-plus-ai-off         # add to the shared config (or --machine)
stayset doctor --check                         # preview, including actions
stayset doctor --elevate                       # apply (machine-wide values need admin)
```

`copilot-plus-ai-off` turns off the Copilot+ PC AI features: the Settings
agent, Click to Do, Recall (enablement and snapshots), semantic indexing
(undocumented), Copilot, Bing in Start search, cloud search, and search
history, and removes the per-user `Microsoft.BingSearch` app (no undo: reinstall
from the Microsoft Store). It never touches Windows AI component packages or
the `WSAIFabricSvc` service. The applying procedure for a real machine is in
[docs/guides/copilot-plus-ai-off.md](docs/guides/copilot-plus-ai-off.md).

## What's in the catalog (92 settings)

| Area | Examples |
| --- | --- |
| Browsers (23) | Edge: startup boost, sidebar, shopping, recommendations, tracking prevention, Copilot icon, SmartScreen; Chrome: background mode, metrics, sign-in; Firefox: telemetry, Pocket |
| Explorer / taskbar / Start (13) | file extensions, hidden files, classic context menu, open to This PC, taskbar alignment, end task, web results in search, widgets |
| Security (12) | UAC level / secure desktop, AutoRun, RDP + NLA, SMBv1, LLMNR, WDigest, LSA protection, Windows Script Host, Defender PUA |
| Privacy (12) | diagnostic data level, advertising ID, activity history, suggested app installs, Recall, Copilot, DiagTrack service, Bing in Start search, cloud search, search history |
| AI features (6) | Settings agent, Click to Do, Recall enablement, semantic indexing, Copilot shell integration, Bing Search app (AppX) |
| Windows Update (7) | no auto-restart, update mode, exclude drivers, feature/quality deferral, active hours, Delivery Optimization |
| Apps (7) | Windows Terminal (theme, font, copy on select), VS Code (telemetry, format on save, auto save), OneDrive |
| Developer / system (8) | git (autocrlf, default branch, pull.rebase, long paths), Developer Mode, long paths, hibernation, Fast Startup |
| Appearance / input (4) | dark mode, transparency, mouse acceleration, Sticky Keys shortcut |

## The App

`stayset ui` (or `stayset gui`, or the Start-menu shortcut from
`stayset ui --install-shortcut`) opens a native window built with Qt
(PySide6). It follows the Windows light or dark theme and can do everything
the CLI can: search (`/`), filter by area or "needs attention", set and apply
values, check and repair, capture, history and undo, presets, the context
menu manager, clean-up and uninstall, backup and verify, config tools, and
scheduling. `Ctrl+1` to `Ctrl+7` switch sections; `F5` reloads.

The app runs as a standard user. Buttons that may need administrator rights
carry the Windows shield. The first such action asks for UAC once and starts
a small elevated helper that accepts only a fixed list of operations, over a
private named pipe with a per-session key, and exits with the app (see
[ADR-0008](docs/decisions/0008-native-qt-app.md)). **Restart as
administrator** in Setup runs the whole app elevated instead.

Screenshots: `docs/screenshots/`.

## Group Policy note

"GPO" settings are written the way local Group Policy stores them: as
registry values under `...\Policies\...`, which Windows and the apps read
directly. They are **not** written into `registry.pol`, so `gpedit.msc` will
not display them, and a domain GPO will override them (doctor then reports
`failed: ... another policy may be overriding it`).

## Development

Built to the `python-development` standards: uv, ruff with a broad rule set,
ty with every rule as an error, poe tasks, `src/` layout, class-based design,
typed CLI settings (one frozen dataclass per subcommand), and pytest with a
90% branch-coverage gate. The app uses PySide6 (LGPL, used unmodified as a
dependency).

```bash
uv sync                  # Create .venv and install all dependencies
uv run stayset          # Run the CLI
uv run poe               # List available tasks
uv run poe fix           # Format and auto-fix lint
uv run poe check         # Format check, lint, strict type check, tests with coverage
uv run poe test-windows  # Only the real-Windows suite
uv run poe screenshots   # Regenerate docs/screenshots from the app (Windows)
uv run poe lint-workflows  # actionlint + zizmor over .github/workflows
uv build && uv run poe verify-dist  # Build and check the wheel and sdist
uv sync --group mutation && uv run poe mutation  # mutmut (Linux, macOS, or WSL)
uv run poe mutation-score --floor 60             # Score the last mutation run
```

Tests run in random order (`pytest-randomly`); `poe test` also writes
`coverage.xml` and `reports/junit.xml`.

The app tests drive the Qt window offscreen (`QT_QPA_PLATFORM=offscreen`)
with pytest-qt, so they need no display.

| Suite | What it covers |
| --- | --- |
| `tests/unit` | every class; the contract test over all 92 settings and every preset; property-based tests (Hypothesis) for JSONC parsing and value parsing |
| `tests/integration` | sandbox registry file persisting across processes, layered configs, plugins + custom settings, real files with comments, **real git** |
| `tests/e2e` | the CLI as a subprocess: first run, drift by an outside change, repair, undo, errors, the hidden helper command, the `copilot-plus-ai-off` journey including a Windows Update reset |
| `tests/ux` | CLI help, exit codes, ASCII fallback, stdout versus stderr, and every operation reachable from both the CLI and the app |
| `tests/gui` | the Qt app offscreen: the GUI-completeness gate (every CLI path maps to named controls), flows on every page, elevation through the helper, accessible names, keyboard shortcuts, and both themes |
| `tests/perf` | budgets: 5,000-setting check/fix/undo, catalog load, 1 MB JSONC, CLI cold start, linear scaling |
| `tests/windows` | real `winreg` round trips, a doctor + undo on the real registry, Task Scheduler query, read-only `Get-AppxPackage` queries (Windows only) |
| mutation | `mutmut` over `src/stayset` (Qt shell and OS adapters excluded) against the unit suite; see [docs/releasing.md](docs/releasing.md#mutation-testing) |

| Workflow | Runs | What it does |
| --- | --- | --- |
| `ci.yml` | Pull requests, `main`, merge queue | Conventional PR title; `poe check` on Windows and Linux with Python 3.12 and 3.14 and a JUnit report; build, `twine check`, `verify-dist`, and a smoke test of the wheel; markdownlint and actionlint; 100% coverage of changed lines; one `CI passed` check |
| `security.yml` | Pull requests, `main`, merge queue | Dependency review and a zizmor scan of the workflows; one `security / pass` check |
| `codeql.yml` | Pull requests, `main`, weekly | CodeQL for Python, JavaScript, and workflows |
| `mutation.yml` | `main`, weekly, on demand | mutmut with a score floor; never gates a pull request |
| `release.yml` | `main`, release tags `v*` | On `main`: Release Please; on a release tag: build, verify, attest, attach, publish, optional PyPI ([docs/releasing.md](docs/releasing.md)) |
