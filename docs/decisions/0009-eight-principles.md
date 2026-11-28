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

# ADR-0009: Restate the Philosophy as Eight Principles With a UX Contract

## Context and Problem Statement

The philosophy had grown to nine principles, a methodology section, and
interaction rules that mixed promises with guidance. The product-design
standard asks for five to eight principles, each short enough to apply, plus
a purpose, architecture, prior art, and an out-of-scope list, with every
user-facing promise in a UX contract that names its tests.

## Decision Drivers

- A principle must be short enough to cite in a review.
- Every promise to the person must have a test, or it is not a promise.
- No principle may be weakened by the restructure.

## Considered Options

1. Keep nine principles and add the missing sections.
2. Fold P9 ("Disable, Don't Delete") into P2 (reversibility) and move the
   interaction rules into a UX contract with evidence.

## Decision Outcome

Chosen option 2. P2 becomes "Reverse Everything, Delete Nothing Owned by
Others": disabling with documented switches is how Stayset keeps changes to
other software's registrations reversible, so the two were one idea. The
methodology's qualities, interaction rules, and visual rules move to
[docs/design/ux-contract.md](../design/ux-contract.md), where each promise
names its tests and `tests/ux/test_ux_contract.py` checks they exist.

### Consequences

- **Good**: Eight principles, each two or three sentences, with what they
  rule out.
- **Good**: The contract fails a build when a promise loses its test.
- **Bad**: Older records cite `P9`; read it as `P2`.
