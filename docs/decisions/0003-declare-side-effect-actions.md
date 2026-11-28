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

# ADR-0003: Declare Side-Effect Actions on Settings and Run Them After Repairs

## Context and Problem Statement

Some changes take effect only after a process stops or a service restarts:
`DisableClickToDo` needs the `ClickToDo` process stopped, and
`EnableSemanticIndexing` needs the `WSearch` service restarted. Before this,
the tool only reported a required restart level (app, Explorer, sign-out,
reboot) and never ran anything itself. The decision covers where side effects
are declared, when they run, and how they are reported.

## Decision Drivers

- `doctor --check` lists every side effect a repair would cause, and runs none
  (P3).
- A side effect runs at most once per doctor run, however many settings need it.
- The sandbox and tests never stop real processes or restart real services
  (P8).
- A failed side effect makes the run exit with code 3.

## Considered Options

1. **Declarative `actions` on `SettingInfo`, run by the engine after all
   repairs, gated by a `services` capability**
2. **Each setting's `apply` stops the process or restarts the service itself**
3. **Report the need only, like `restart`, and let the person act**

## Decision Outcome

Chosen option: "Declarative actions run by the engine", because the engine
can preview them in check mode, de-duplicate them across settings, run them
once after every repair, and skip them where the `services` capability is
missing. Option 2 was rejected because `apply` cannot be previewed and would
restart `WSearch` once per setting. Option 3 was rejected because the procedure
requires the side effects, and leaving them to the person makes the result
depend on a step the tool can do safely.

### Consequences

- **Good**: `DoctorReport.actions` carries each outcome (`pending`, `done`,
  `skipped`, `failed`) in the CLI, `--json`, and the web UI.
- **Good**: Undo re-runs the actions of the settings it restored.
- **Bad**: Action targets are interpolated into `taskkill` arguments and a
  PowerShell `Restart-Service` call; safety depends on the target pattern that
  `Action` enforces.
- **Bad**: Restarting a service needs elevation. A standard-user run marks the
  action `skipped` and the person must restart the service.
