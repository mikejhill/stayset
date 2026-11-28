# Philosophy

This document is the foundation of the project. Every feature, setting,
command, and screen traces back to one or more principles below. A change
that cannot name the principle it serves, or that weakens one, needs an
[architecture decision record](../decisions/README.md) before it lands. The
[UX contract](ux-contract.md) turns these principles into testable promises.

## Purpose

**For** people who set up and look after their own Windows machines, often
several of them, and who are tired of redoing the same settings after every
Windows update, new install, or app update.

**The problem:** Windows settings are scattered across the Settings app,
Group Policy, the registry, app files, and packages. Tweak tools apply a
change once and forget it, so updates quietly put things back, and nobody can
say what was changed or undo it.

**The promise:** *Write down how your machines should be once; Stayset keeps
them that way, shows every change it makes, and can undo any of them.*

## Principles

Each principle has an identifier (`P1` to `P8`). Decision records, pull
requests, and tests cite these identifiers.

### P1: Converge to Desired State

The configuration file says what *should* be true; every run converges the
machine to it. A repair counts only when a read-back confirms the value, and
drift (an update or app putting a value back) is reported and repaired on the
next run. This rules out one-shot tweaks and fire-and-forget scripts: running
`doctor` twice changes nothing the second time.

### P2: Reverse Everything, Delete Nothing Owned by Others

Every change can be undone, or is clearly marked as one that cannot. Each
repair is journaled with the exact raw state from before, so `undo` restores
it losslessly; clean-ups go to quarantine first; uninstalls start with a
restore point. Stayset turns things off with the switch Windows documents for
that purpose and leaves other software's registrations in place (a shell verb
gets `ProgrammaticAccessOnly`, a handler goes under `Shell Extensions\Blocked`),
so the owning app, its updater, and its uninstaller keep working. Deletion is
allowed only when no switch exists, and such a setting is `reversible=False`,
`Risk.HIGH`, and says how to recover ([ADR-0005](../decisions/0005-manage-shell-extensions-with-disable-switches.md),
[ADR-0007](../decisions/0007-clean-up-jobs.md)).

### P3: Ask Before Acting, Then Do Only That

Nothing is written without an explicit apply action, and every write path has
a preview that shows the same result. Side effects (restarting a service,
closing Explorer) are declared, previewed, and run only after a repair that
needs them; elevation happens only when the person asks for an admin action.
Irreversible or large operations need the plan id typed back. This rules out
silent background changes, implicit restarts, and paths outside a job's
declared roots.

### P4: Show Everything, Hide Nothing

A person can see what each setting touches (target, mechanism, risk, restart,
elevation, references), why it exists, and what happened to it. `history`
lists every run and value, from a plain JSON Lines journal the person owns.
Output states facts and next steps, never hides a failure behind a success
summary, and labels undocumented values as such because Windows may ignore or
reset them.

### P5: Send Nothing Anywhere

No telemetry, analytics, crash reporting, update checks, or network calls of
any kind. The app is a native window with no web server or listener, and its
elevated helper talks to it over a private named pipe. Recommended values and
presets favour sending less data to Microsoft. This rules out "anonymous
usage statistics" in any form.

### P6: One Contract for Every Setting

Every setting, whatever its mechanism, implements `info`, `read`, `validate`,
`apply`, `verify`, `snapshot`, and `restore`. Registry values, Group Policy,
JSON files, commands, AppX packages, and shell extensions are mechanisms
behind that contract, not special cases in the engine. A new setting is one
object in a `SETTINGS` tuple, and contract tests run against every one.

### P7: Same Power in the App and the CLI

Everything Stayset can do, a person can do in the app, and every app action
has a CLI form. Both are thin views of one service, use the same words, and
show the same data. Parity is a release gate: a test enumerates every CLI
command and option and fails unless the app has a named control for it. The
app runs as a standard user and elevates only the action that needs it
([ADR-0008](../decisions/0008-native-qt-app.md)).

### P8: Testable Without the Machine

All system access goes through backends that tests replace with fakes:
settings never import `winreg` or call `subprocess`. `--backend sandbox:FILE`
runs the whole tool against a JSON file on any operating system. Real-Windows
tests are marked `windows` and never change real settings outside a
dedicated scratch key.

## Architecture

Dependencies point inward: interfaces depend on the service, the service on
the domain, and the domain on ports that adapters implement.

| Layer | Packages | Responsibility |
| --- | --- | --- |
| Interfaces | `cli`, `invocation`, `commands`, `render`, `gui` | Parse input, call the service, present results |
| Elevation | `elevation` | Allow-listed service calls in an elevated helper over an authenticated pipe |
| Application | `service`, `backup`, `verify`, `cleanup.service`, `shell.manager` | One facade for every user operation |
| Domain | `engine`, `contract`, `models`, `catalog`, `presets`, `actions`, `journal`, `config`, `values`, `codecs`, `cleanup.{model,jobs,guard,runner}`, `shell.{model,inventory,settings}` | Settings, desired state, drift, plans, and the journal |
| Setting kinds and catalog | `kinds`, `definitions`, `custom` | Mechanisms (registry, files, packages) and the built-in settings |
| Ports and adapters | `backends`, `context`, `scheduler` | Registry, packages, files, commands, signatures, desktop; real, sandbox, and fakes |

`__main__` is the composition root: it builds the context's adapters and
hands the interfaces their launchers (UAC, the app window). `lint-imports`
enforces these boundaries in `poe check`.

Main flow, the same from the CLI and the app:

1. Load the layered config (shared, then this machine) into desired values.
2. For each managed setting, `read` the machine through the context's
   backends and compare with the desired value.
3. On repair, `snapshot` the raw state, `apply`, run declared actions, and
   `verify` by reading back.
4. Journal every change with its snapshot, so `undo` can `restore` it.
5. Report one finding per setting, leading with the outcome.

## Prior Art

| Tool | What Stayset takes | Why Stayset is still needed |
| --- | --- | --- |
| WinAero Tweaker, O&O ShutUp10++ | A curated catalog of useful switches with explanations | They apply once and forget; no drift repair, journal, or undo of the exact earlier value |
| Group Policy and Intune | Policy keys as the supported way to switch features off | Not available or practical on personal machines; no per-user app files or packages |
| Desired State Configuration (DSC), WinGet configuration | Declarative desired state and idempotent convergence | Built for fleets and installs, not for a person's day-to-day Windows and app settings with a GUI |
| Dotfile managers (chezmoi, stow) | One versioned file per person, applied to many machines | They manage files, not the registry, policies, packages, or shell extensions |
| ShellExView, ShellMenuView | A full inventory of what Explorer loads | They delete or disable without journaling, undo, or drift repair |
| BleachBit, Disk Cleanup | Known-safe clean-up targets | Stayset previews every item, quarantines first, and refuses protected roots |

## Out of Scope

- Fleet management, remote push, or domain policy (use Intune or Group Policy).
- Installing or updating apps (use WinGet); Stayset only removes, with a
  restore point.
- Registry "optimizers", debloat scripts that remove Windows components other
  features depend on, or anything unexplained.
- Any network feature, including sync, accounts, update checks, or telemetry
  (P5). Sync the config file with tools you already trust.
- Running without a person's consent for elevation or irreversible steps.
- Platforms other than Windows, except the sandbox used for testing.

## Vocabulary

| Term | Meaning |
| --- | --- |
| Setting | One managed aspect of the machine, identified by a dotted id such as `explorer.show_file_extensions` |
| Desired value | What the configuration says a setting should be; `null` means "must be absent" |
| Drift | A difference between the desired value and the machine |
| Doctor | The command that checks for drift and, unless `--check`, repairs it |
| Run | One doctor or undo execution, with a journaled id |
| Preset | A named, curated set of desired values, such as `copilot-plus-ai-off` |
| Action | A declared side effect run after a repair, such as restarting a service |
| Shell entry | One item Explorer loads: a context-menu verb or handler, property sheet, copy or drag-drop hook, icon overlay, packaged command, Send To or New item, or namespace extension |
| Job | A one-shot clean-up with a plan, a preview, an execution, and a report |
| Plan | The exact items a job would remove, with sizes and reasons for any it skips |
| Quarantine | The folder removed files wait in until `cleanup purge`, so they can be restored |
| Scope | Where something is registered: `hkcu` (this user), `hklm` (every user), `package` (an AppX package), or `user-files` (files in the profile) |
| Helper | The elevated process the app starts for admin-only actions |

## Feature Checklist

Before a feature merges, its author confirms:

1. It names the principles it serves.
2. It implements the setting contract (P6) or extends the service facade.
3. It is in the CLI and the app with the same words, and the parity test
   covers it (P7).
4. It is previewable and reversible, or labelled irreversible (P2, P3).
5. It sends nothing over the network (P5).
6. It has unit tests on fakes, an integration or end-to-end test, and a
   [UX contract](ux-contract.md) row with its test for any user-facing
   promise (P8).
