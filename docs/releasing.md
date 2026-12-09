# Releasing

Releases are automatic. Every merge to `main` with a releasable Conventional
Commit (`feat`, `fix`, `perf`, `docs`, or a breaking change) updates one open
release pull request maintained by Release Please. Merging that pull request
tags `vX.Y.Z`, creates the GitHub Release, and runs the release jobs. Nobody
tags, builds, or uploads by hand. The decision record is
[ADR-0004](decisions/0004-release-with-release-please.md).

## Flow

| Step | Workflow job | Result |
| --- | --- | --- |
| 1 | `release.yml` / `release-please` | Release Please opens or updates `chore: release X.Y.Z`, bumping `pyproject.toml`, `uv.lock`, `CHANGELOG.md`, and `.release-please-manifest.json`, as the release App, so its pull request events start the required checks |
| 2 | Merge the release pull request | Tag `vX.Y.Z` and a draft GitHub Release with generated notes |
| 3 | `release.yml` / `build` | One wheel and one sdist built from the tag; `twine check`; version, packaged icons, and entry point checked against the tag; the wheel installed in a clean environment and run |
| 4 | `release.yml` / `github-release` | Build provenance attestation; files attached (never replacing an attached file); the draft release published |
| 5 | `release.yml` / `pypi` | Upload to PyPI with trusted publishing, only when `PYPI_ENABLED` is `true` |

If a step fails for a transient reason after the tag exists, rerun steps 3 to
5 from the tag. This never creates a tag or a release; a defect in the tagged
source needs a new patch release.

```powershell
gh workflow run release.yml --ref vX.Y.Z
```

Version rules while the version is below 1.0.0: a breaking change bumps the
minor version, and `feat` and `fix` bump the patch version.

## Repository Settings

These settings live on GitHub, not in this repository. Releases stay off until
`RELEASES_ENABLED` is set.

| Setting | Value | Why |
| --- | --- | --- |
| Variable `RELEASES_ENABLED` | `true` | Turns on the `release-please` job |
| Release App | Variable `RELEASE_APP_CLIENT_ID`; secret `RELEASE_APP_PRIVATE_KEY` in the `main` environment, limited to the `main` branch | Required: release pull requests then trigger CI themselves; without it, the `release-please` job fails with `release App not configured` |
| Ruleset on `main` | Pull request required, required check `CI passed`, squash merge only, linear history | Every change is reviewed and verified |
| Ruleset on tags `v*` | Update and deletion restricted | A released tag never moves or disappears |
| Actions setting | Allow GitHub Actions to create and approve pull requests | Release Please must open its pull request |
| Variable `PYPI_ENABLED` and environment `pypi` | `true`, with a PyPI trusted publisher for `release.yml` | Optional PyPI publishing |

## Mutation Testing

`mutation.yml` runs mutmut weekly and on demand, never on a pull request. A
complete run below the floor opens or updates a `mutation-score` issue; an
incomplete run opens a `mutation-run-failure` issue; a passing run closes
both. Raise the floor as survivors are fixed; never lower it.
