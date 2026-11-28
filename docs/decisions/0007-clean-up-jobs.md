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

# ADR-0007: Model Clean-ups as Planned Jobs, Separate From Settings

## Context and Problem Statement

The maintainer asked for bulk clean-ups: temporary files, caches, crash dumps, the
Recycle Bin, Windows Update leftovers, package caches, and bulk uninstalls.
Unlike settings, these are one-shot operations with no desired state to
converge to, and many cannot be undone. The decision covers the contract
clean-ups implement, how they stay safe, and how reversibility (P2) applies.
No formal research subagent was used.

## Decision Drivers

- Nothing is removed that the person did not see in a preview listing every
  item and the total size (P3).
- No planned path can be outside the job's declared roots, inside a protected
  root, or reached through a junction or symbolic link.
- Every removal is reversible where Windows allows it, and labelled
  irreversible otherwise (P2).
- The CLI and the app offer the same jobs, previews, and confirmations (P7).
- Tests prove the path rules for generated trees, not only examples (P8).

## Considered Options

1. **A Job contract** (info, plan, execute, verify, report) beside the Setting
   contract, with a shared path guard, quarantine, and journal
2. **Clean-ups as settings** whose desired value is "clean", so doctor runs
   them
3. **Delegate everything to Storage Sense and cleanmgr** profiles

## Decision Outcome

Chosen option: "A Job contract", because a plan is a concrete list of items
that can be previewed, confirmed, executed item by item, cancelled, and
journaled, which a desired-state setting cannot express. Option 2 was rejected
because doctor runs unattended and repeatedly, which conflicts with the
preview-and-confirm driver for irreversible removals. Option 3 was rejected
because Storage Sense and cleanmgr cannot preview items, cannot uninstall
apps, and their profiles live in machine-wide registry state; Stayset still
uses supported tools (DISM, Delivery Optimization cmdlets, package managers'
own cache commands) for the parts Windows owns.

### How Reversibility Applies

| Removal | Default | Undo |
| --- | --- | --- |
| Files under a job's roots | Moved to a quarantine folder | `stayset cleanup restore RUN` until purged |
| Files, with `--delete` | Deleted | None: irreversible, typed confirmation |
| Recycle Bin, DISM component clean-up, tool caches | Run the supported tool | None: irreversible, typed confirmation |
| Uninstalls | System Restore point first, then one app at a time | Restore point, or reinstall the app |

### Consequences

- **Good**: Path safety lives in one guard that property tests check against
  random trees, junctions, and protected roots.
- **Good**: Profiles in the config (`cleanup.profiles`) name jobs and
  thresholds, so a scheduled run can preview or quarantine without prompts.
- **Bad**: Quarantined files keep using disk until purged
  (`stayset cleanup purge`, default after 7 days).
- **Bad**: Unattended runs skip irreversible jobs, because they need a person
  to confirm.
- **Bad**: Windows creates at most one restore point per 24 hours by default;
  a second uninstall batch that day reports the existing point instead.
