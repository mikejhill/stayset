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

# ADR-0001: Rename the Project to Stayset With Deprecated Aliases

## Context and Problem Statement

The project shipped as `machine-settings` (package `machine_settings`,
commands `machine-settings` and `mset`). The maintainer asked for a marketable name
that states the intent. The rename touches the package, the commands, the
config folder, environment variables, the scheduled task, and the web UI.
Existing installs on the maintainer's machines must keep working. Candidate
names were checked against PyPI and GitHub on 2026-11-28. No formal research
subagent was used.

## Decision Drivers

- The name states the product promise in words a non-specialist understands.
- No PyPI project and no comparable GitHub project or Windows product uses the
  name.
- An existing config, journal, and scheduled task keep working after
  `uv tool install` of the renamed package, with no manual step.

## Considered Options

1. **Stayset**, with deprecated aliases and legacy-path fallbacks
2. **Setpoint** (control-theory term for a desired value)
3. **Keep `machine-settings`**

## Decision Outcome

Chosen option: "Stayset", because it states the promise directly ("settings
that stay set"), is free on PyPI and GitHub, and the compatibility shims meet
the upgrade driver. Setpoint was rejected because Logitech SetPoint is an
existing Windows product, which fails the collision driver. Keeping
`machine-settings` fails the first driver: it describes the domain, not the
promise.

### Compatibility Shims

| Old | New | Shim |
| --- | --- | --- |
| `machine-settings`, `mset` commands | `stayset` | Aliases run normally and print a notice on stderr |
| `~/.config/machine-settings` | `~/.config/stayset` | Used while it is the only folder present |
| `MACHINE_SETTINGS_HOME` | `STAYSET_HOME` | Read when `STAYSET_HOME` is unset |
| `MACHINE_SETTINGS_SANDBOX_ADMIN` | `STAYSET_SANDBOX_ADMIN` | Read when the new name is unset |
| Task `machine-settings\doctor` | Task `Stayset\doctor` | `schedule install` and `schedule remove` delete the old task |
| `python -m machine_settings` | `python -m stayset` | None; reinstall the scheduled task |

### Consequences

- **Good**: README, CLI help, and web UI share one name and tagline; the
  aliases let existing scripts and muscle memory keep working.
- **Bad**: Two command names stay installed until the aliases are removed in
  a later major release; plugins that `import machine_settings` break and must
  change to `import stayset`.
