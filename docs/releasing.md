# Releasing

Releases are automatic. Every merge to `main` with a releasable Conventional
Commit (`feat`, `fix`, `perf`, or a breaking change) updates one open
release pull request maintained by Release Please. Merging that pull request
tags `vX.Y.Z` as the release App and creates a draft GitHub Release; the App's
tag push starts the release jobs on the tag. Nobody tags, builds, or uploads by
hand. The decision record is
[ADR-0004](decisions/0004-release-with-release-please.md).

## Flow

| Step | Workflow job | Result |
| --- | --- | --- |
| 1 | `release.yml` / `release-please` (the shared [`mikejhill/workflows` Release Please workflow](https://github.com/mikejhill/workflows#release-pleaseyml), pinned by SHA) | Release Please opens or updates `chore: release X.Y.Z`, bumping `pyproject.toml`, `uv.lock`, `src/stayset/__init__.py`, `CHANGELOG.md`, and `.release-please-manifest.json`, as the release App, so its pull request events start the required checks; `always-update` has Release Please refresh it on every push, so that with `RELEASE_AUTO_MERGE` the workflow can re-arm auto-merge at the head it validated |
| 2 | Merge the release pull request | Tag `vX.Y.Z`, created by the release App, and a draft GitHub Release with generated notes |
| 3 | `release.yml` / `target` | The tag push starts a run on the tag; it checks that the tag is a `vX.Y.Z` tag on `main` with a GitHub release |
| 4 | `release.yml` / `require-ci` | Waits for `main`'s CI run on exactly the tagged commit; nothing is built unless it passed |
| 5 | `release.yml` / `build` | One wheel and one sdist built from exactly the tagged commit; `twine check`; version, packaged icons, and entry point checked against the tag; the wheel installed in a clean environment and run |
| 6 | `release.yml` / `github-release` | Build provenance attestation; files attached (never replacing an attached file); the draft release published |
| 7 | `release.yml` / `pypi` | Upload to PyPI with trusted publishing, only when `PYPI_ENABLED` is `true` |

If a step fails for a transient reason after the tag exists, rerun steps 3 to
7 from the tag. This never creates a tag or a release; a defect in the tagged
source needs a new patch release. If step 4 stopped on a flaky CI failure,
rerun CI's failed jobs first; if the commit has no CI run, start one with
`gh workflow run ci.yml --ref vX.Y.Z`.

```powershell
gh workflow run release.yml --ref vX.Y.Z
```

A dispatch on a tag runs the `release.yml` stored at that tag. Tags whose
`release.yml` has the `tags: ['v*']` trigger get the checks above, except that
tags without a `require-ci` job don't check CI. The older
tags `v0.1.0` and `v0.1.1`, both fully published, carry the previous workflow,
which also rebuilds on a tag dispatch but skips the `main` and release checks;
to change anything about them, ship a new patch release instead.

Version rules while the version is below 1.0.0: a breaking change bumps the
minor version, and `feat` and `fix` bump the patch version.

## Repository Settings

These settings live on GitHub, not in this repository. Releases stay off until
`RELEASES_ENABLED` is set.

| Setting | Value | Why |
| --- | --- | --- |
| Variable `RELEASES_ENABLED` | `true` | Turns on the `release-please` job |
| Release App | Variable `RELEASE_APP_CLIENT_ID`; secret `RELEASE_APP_PRIVATE_KEY` in the `main` environment, limited to the `main` branch | Required: release pull requests then trigger CI themselves; without it, the `release-please` job fails with `release App not configured` |
| Ruleset on `main` | Pull request required, required checks `CI passed` and `security / pass`, squash merge only, linear history | Every change is reviewed and verified |
| Ruleset on tags `v*` | Update and deletion restricted | A released tag never moves or disappears |
| Ruleset on tag creation `v*` | Creation restricted; only the release App may bypass | A tag run builds and publishes the tagged commit with the workflow stored there, so only the App may create release tags |
| Actions setting | Allow GitHub Actions to create and approve pull requests | Release Please must open its pull request |
| Variable `PYPI_ENABLED` and environment `pypi` | `true`, with a PyPI trusted publisher for `release.yml`; the environment's deployment policy allows tags `v*` | Optional PyPI publishing; every publish runs from a tag |
| Variable `RELEASE_AUTO_MERGE` | `true` only with a **Release branch writer** ruleset that lets only the release App create or update `release-please--branches--*` | Optional: the release pull request merges itself once its checks pass. Auto-merge checks the head only when it is armed, so without the ruleset a later push by any writer could merge with it |

## Mutation Testing

`mutation.yml` runs mutmut weekly and on demand, never on a pull request. A
complete run below the floor opens or updates a `mutation-score` issue; an
incomplete run opens a `mutation-run-failure` issue; a passing run closes
both. Raise the floor as survivors are fixed; never lower it.
