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

# ADR-0002: Manage AppX Packages per User Through PowerShell, Removal Only

## Context and Problem Statement

The Copilot+ AI-off procedure requires removing the `Microsoft.BingSearch`
app. Until now every setting was a registry value, a JSON file, or a command
with a reversible state. An AppX package is a new mechanism: it is installed
per user, removal is not reversible without the Microsoft Store, and Windows
feature updates can reinstall it. The decision covers the backend, the setting
kind, and how undo behaves. No formal research subagent was used.

## Decision Drivers

- Tests and the sandbox never call real PowerShell (P8).
- Removal affects only the signed-in user and needs no elevation.
- A person sees that the change cannot be undone before it happens, and undo
  never claims success it did not achieve (P2, P3).
- A reinstall by Windows shows up as drift on the next check (P1).

## Considered Options

1. **`PackageBackend` protocol with PowerShell, JSON-file, and memory
   implementations; removal only; irreversible metadata**
2. **Reinstall on undo with `winget install` or `Add-AppxPackage`**
3. **Run `Remove-AppxPackage` through the existing `CommandRunner` inside the
   setting**

## Decision Outcome

Chosen option: "PackageBackend protocol, removal only", because it keeps
every call behind a fakeable backend, uses only per-user cmdlets
(`Get-AppxPackage` and `Remove-AppxPackage` without `-AllUsers`), and states
the irreversibility in metadata that the engine, CLI, and web UI all show.
Option 2 was rejected because reinstalling needs network access to the Store
or winget sources, which conflicts with P5, and the package source is not
guaranteed to match what Windows shipped. Option 3 was rejected because
settings would build PowerShell commands themselves, which the sandbox cannot
replace without a fake that parses scripts (P8).

### Consequences

- **Good**: `SettingInfo` gains `reversible` and `recovery`; an irreversible
  setting must be `Risk.HIGH`, and `undo` fails with the recovery text instead
  of pretending. Contract tests enforce both.
- **Good**: The sandbox stores packages in `<sandbox>.packages.json`, so the
  whole preset can be exercised end to end on any OS.
- **Bad**: Package names are interpolated into a PowerShell script; safety
  depends on `PackageNames.check` rejecting anything but letters, digits, dots,
  and hyphens.
- **Bad**: A person who wants the app back must use the Microsoft Store by
  hand.
