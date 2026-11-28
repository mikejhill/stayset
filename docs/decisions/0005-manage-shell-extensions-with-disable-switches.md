---
type: decision
status: proposed
authority: informative
criticality: normal
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0005: Manage Shell Extensions as Settings That Flip Documented Disable Switches

## Context and Problem Statement

The maintainer asked for a manager for Explorer context-menu items, shell extensions,
and similar components. Apps re-add these entries on every update, so a
one-time cleanup does not last. Explorer offers several ways to remove an
entry: delete its registry key, rename it, mark a verb with
`ProgrammaticAccessOnly` or `LegacyDisable`, or list a COM class under
`Shell Extensions\Blocked`. The decision covers how entries are discovered,
how they are turned off and back on, and how they fit the setting contract.
No formal research subagent was used.

## Decision Drivers

- Turning an entry off and on again restores the exact earlier registry state
  (P2).
- The owning app keeps working, updating, and uninstalling cleanly (P9).
- A config can say "this entry stays off", and `doctor` re-applies it after an
  app update re-adds the entry (P1).
- Tests and the sandbox exercise every kind without the real registry (P8).

## Considered Options

1. **Dynamic settings that flip documented switches**: `ProgrammaticAccessOnly`
   for static verbs; `Shell Extensions\Blocked` for COM handlers, overlays, and
   packaged commands; read-only listing for everything else
2. **Delete or rename the registration keys**, restoring them from a snapshot
3. **A separate shell-extension subsystem** with its own config section and
   apply step, outside the setting contract

## Decision Outcome

Chosen option: "Dynamic settings that flip documented switches", because a
single value per entry is lossless to snapshot and restore, leaves every
registration intact for its owner, and lets each entry be an ordinary
setting: `doctor`, drift detection, the journal, undo, presets, and both
interfaces work unchanged. Option 2 was rejected because an app's updater or
uninstaller can fail or re-create a different key when its registration is
missing, which breaks the ownership driver. Option 3 was rejected because it
would duplicate the engine, journal, and UI for one kind of setting.

### How Entries Map to Settings

| Entry | Setting id | Switch |
| --- | --- | --- |
| Static verb under `*`, `AllFilesystemObjects`, `Directory`, `Directory\Background`, `Drive`, `Folder`, or `SystemFileAssociations` | `shell.verb.<scope>.<root>.<verb>` | `ProgrammaticAccessOnly` value on the verb key, in the same hive |
| COM context-menu, property-sheet, copy-hook, drag-drop, icon, thumbnail, or preview handler; icon overlay; packaged Windows 11 command | `shell.clsid.<32 hex digits>` | `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Shell Extensions\Blocked\{CLSID}` |
| Send To item, New (ShellNew) item, namespace extension | none (read-only) | Listed with the reason it is not toggled |

The value of every shell setting is `enabled` or `disabled`. An entry that is
no longer installed counts as disabled, so a config that disables it stays
compliant until the app comes back.

### Consequences

- **Good**: One CLSID id covers every place the class is registered, and it
  works even before the app is installed.
- **Good**: Explorer restarts are an explicit command and button, never a
  side effect of `doctor` (the "Safe actions" rule in the
  [UX contract](../design/ux-contract.md#experience-rules)).
- **Bad**: Blocking a CLSID needs administrator rights, because the documented
  list is under HKLM.
- **Bad**: Verb ids include a slug of the verb's key name; if an app renames
  its verb key, the config entry points at nothing until it is updated.
- **Bad**: Send To, New, and namespace entries are read-only in this version.
