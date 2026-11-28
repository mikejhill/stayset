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

# ADR-0004: Release With Release Please Instead of a Tag-Driven Workflow

## Context and Problem Statement

Stayset needs automated, versioned releases from Conventional Commits. Two
house conventions disagree: the `github-actions` skill prescribes a
tag-driven release workflow that promotes a hand-maintained `[Unreleased]`
section of `CHANGELOG.md`, while the maintainer asked for Release Please and the most
recent sibling repositories (adflux, codapact, unlatch, verdiclip, all updated
in November 2026) use it. The decision covers `release.yml`, the changelog
format, and the version bump rules.

## Decision Drivers

- No person tags, writes release notes, or uploads artifacts by hand.
- The release pipeline matches the sibling repositories, so one set of
  repository settings and one mental model covers all of them.
- Each release re-runs CI on the exact commit that is tagged before anything
  is built or published.

## Considered Options

1. **Release Please** (release pull request, generated changelog), mirroring
   adflux
2. **Tag-driven `workflow_run` release** from the `github-actions` skill, with
   a hand-maintained `[Unreleased]` changelog section

## Decision Outcome

Chosen option: "Release Please", because the maintainer requested it and it matches the
sibling repositories, which satisfies the consistency driver; both options
meet the no-manual-steps driver. Option 2 was rejected for this repository
because it would make Stayset the only recent repository with a different
release flow. The skill and this repository now disagree; updating the skill
is a separate decision for the maintainer.

### Consequences

- **Good**: The release pull request shows the next version and changelog
  before anything is tagged; `release.yml` re-runs CI on the tagged commit and
  refuses to build if the tag is not the tested commit.
- **Bad**: The changelog is generated from commit subjects, so pull request
  titles must be release-note quality; CI enforces the Conventional Commit
  format but not the wording.
- **Bad**: Without `RELEASE_PLEASE_TOKEN`, the release pull request needs CI
  dispatched by the workflow, because pushes made with `GITHUB_TOKEN` start no
  workflows.
