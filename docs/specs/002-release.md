# 002: Release v0.1.0

**Status:** Planned (2026-12-13)

## Motivation

Today Valjaat runs only from a clone, with `uv run --project`. The first release makes it installable with one command and runnable as `valjaat` from any directory. It also adds CI and a conventional release process: version bumps and tags are manual, and publishing is automated.

## Requirements

- **Install command.** On Linux and macOS, `curl -LsSf https://github.com/aleksihamalainen/valjaat/releases/latest/download/install.sh | sh` installs Valjaat. Only `curl` is needed: the installer installs uv if it's missing, and uv provides Python 3.14.
- **Installer.** A POSIX `sh` script, attached to every GitHub release.
  - It installs that release's version by default; `VALJAAT_VERSION` selects another.
  - Running the command again upgrades to the latest release.
  - It needs no elevated privileges, installs only into user-local directories, and says where.
- **PyPI.** `valjaat` is published there with trusted publishing, so `uv tool install valjaat` and `uvx valjaat` work without the installer.
- **CI** runs on Linux and macOS for every push to `main`. Commits go straight to `main`, so CI reports problems after a push; it doesn't block them.
- **Releases.** Bumping the version, updating `CHANGELOG.md` and pushing the tag are manual. Building, testing, publishing to PyPI and creating the GitHub release are automated.
  - The wheel that's published is the one tested on Linux and macOS.
  - A release's assets always match its tag.
- **Support.** Linux and macOS. WSL is expected to work but is unverified. No native Windows.

## Non-goals

- Standalone binaries and Homebrew. Neither is planned; ADR 008 records them as rejected alternatives.
- Windows support, exact dependency pins for users, Dependabot, GitHub's "Require lockfile" policy, and live tests in CI.
- An automated check after release. One manual install after each release replaces it.

## Design

### Distribution

Valjaat is published to PyPI, and a uv-backed installer is attached to each GitHub release. ADR 008 records why, including why standalone binaries and Homebrew were rejected.

**Reference implementations,** read in December 2026:
- [Mistral Vibe's installer](https://github.com/mistralai/mistral-vibe/blob/main/scripts/install.sh) and [release workflow](https://github.com/mistralai/mistral-vibe/blob/main/.github/workflows/release.yml)
- [Aider's installer](https://aider.chat/install.sh) and [`aider-install`](https://github.com/Aider-AI/aider-install/blob/main/aider_install/main.py)

Findings we adopted:
- **uv bootstrap.** Mistral Vibe installs uv, when it's missing, from Astral's installer for a pinned uv version, after checking it against a pinned SHA-256. We do the same.
- **Python variant.** Mistral Vibe installs with `uv tool install --python cpython-3.14+gil`, because a free-threaded Python 3.14 has no wheels for its compiled dependencies. Step 2 checks whether Valjaat's dependencies need the same.
- **PATH.** After installing, Mistral Vibe checks whether the command is on PATH and prints instructions instead of editing shell profiles. We do the same.
- **Publishing.** Mistral Vibe publishes with `pypa/gh-action-pypi-publish`, using trusted publishing from a job that uses a `pypi` environment. We do the same.
- **Install command.** Aider installs and upgrades with a single `uv tool install` command (`--force --python python3.12 … aider-chat@latest`). Its `install.sh` is uv's generated installer (about 57 KB) with that step added. We also use one `uv tool install` command, in a short hand-written script that calls Astral's installer.

### Packaging

These stay as they are: the `uv_build` backend, the `valjaat` console script, the SPDX `license = "MIT"` and version `0.1.0`.

We add `[project.urls]`, keywords, and classifiers for status, environment, Python 3.14 and operating systems. There is no license classifier, because it is deprecated alongside SPDX expressions.

The README is the PyPI description, so its relative links become absolute.

### Installer (`install.sh`)

The script is POSIX `sh` with `set -eu`. It sets `VALJAAT_VERSION="${VALJAAT_VERSION:-0.1.0}"`, then:
1. Stops unless `uname -s` is `Linux` or `Darwin`.
2. If `uv` isn't on PATH:
   - chooses the directory `${XDG_BIN_HOME:-$HOME/.local/bin}`;
   - prints that it will install uv into that directory without sudo, and that uv's installer adds the directory to the shell profile for future shells;
   - downloads Astral's installer for the pinned uv version, checks its SHA-256, and runs it with `UV_INSTALL_DIR` set to that directory;
   - adds the directory to the script's own `PATH`, so the new `uv` works immediately without a shell restart, and stops with a clear error if `uv` still can't be found.
3. Runs `uv tool install --upgrade --python 3.14 "valjaat==$VALJAAT_VERSION"`. This one command installs, upgrades and downgrades.
4. If `command -v valjaat` on the user's original PATH isn't uv's copy, it prints where uv's copy is and how to put it first (`uv tool update-shell`). This covers both "not on PATH" and "shadowed by another install".

**Version check.** The default version is a literal, bumped by hand together with `pyproject.toml`. An offline test in `just check` fails if they differ. So the published asset is the file at the tag, unchanged, as tested by CI.

**ShellCheck** runs in `just check` through the `shellcheck-py` dev dependency, the same way `just` comes from `rust-just`. All static validation stays in `just check`, which runs locally and in CI on both platforms.

**Installer test (`scripts/test-install.sh`).** A plain sequential script that stops at the first failure.
- **Input:** a directory holding the built wheel (version V). The script also builds a wheel at V+1 from a temporary copy of the source.
- **Setup:** it makes the local wheels the only source uv considers for `valjaat`, while dependencies still come from PyPI. The likely mechanism is a local index ahead of PyPI, through uv's standard `UV_INDEX`, with uv's default `first-index` strategy. This is required because V may already be on PyPI.
- **Check:** the test asserts that the installed `valjaat` came from the local wheel. Step 2 verifies both the mechanism and the assertion, including the case where V is on PyPI.

Each run uses a temporary `HOME` with no uv on PATH:
1. Default install: uv is installed, `valjaat --version` prints V, and the PATH hint is printed.
2. `VALJAAT_VERSION=V+1`: upgrades. A newer release's installer does exactly this.
3. `VALJAAT_VERSION=V`: downgrades.
4. Another `valjaat` earlier on PATH: the shadowing hint is printed.

### CI (`.github/workflows/ci.yml`)

Runs on pushes to `main` and on manual runs. One job on a Linux and macOS matrix:
1. `uv sync --locked`
2. `uv run just check`
3. `uv build`
4. `scripts/test-install.sh dist`

It has `contents: read` permission.

### Release (`.github/workflows/release.yml`)

Runs on a `v*` tag, and manually as a TestPyPI dry run.

| Job | Does |
|---|---|
| **build** (Linux) | On a tag, checks the tag against `uv version --short`. Runs `uv build` once and uploads `dist/` as an artifact. No publishing permissions. |
| **test** (Linux and macOS) | `uv sync --locked`, `uv run just check`, then `scripts/test-install.sh` on the downloaded artifact. This tests the exact wheel that will be published, through the installer. |
| **publish** | Uses environment `pypi` on a tag, or `testpypi` on a manual run, with `id-token: write`. First, it compares the SHA-256 of every file the index already lists for this version (from its JSON API) with the artifact, and stops on any mismatch. Then it runs `pypa/gh-action-pypi-publish` with `skip-existing`, which skips by filename only, so the check above is what keeps a re-run from passing over a different file. |
| **release** (tags only) | With `contents: write`: creates a draft release, with the version's `CHANGELOG.md` section as the notes, then publishes it. Assets are the artifact's files and `install.sh`. For each asset already on the release, it compares GitHub's SHA-256 digest: skips it if it matches, fails if it doesn't, and uploads any that are missing. |

**Overlap with CI.** The test job repeats CI's four steps on the artifact, which is about five lines of duplication. It is kept because the published wheel must be tested in the run that publishes it. A workflow that calls another workflow would remove the duplication, but those calls aren't pinned by the lockfile and are harder to follow.

**Separation of duties.** Only the publish job can get a publishing token, and it uploads only what the build job produced.

**Immutable releases** are enabled in the repository settings. Once a release is published, GitHub prevents changes to its assets and tag.

**Dependency lockfile.** Both workflows reference actions by readable tags. `gh actions-lock` locks them in `.github/workflows/actions.lock`. Run it again after changing a `uses:` line, and run `gh actions-lock --relock` to move to newer versions.

### Changelog (`CHANGELOG.md`)

The changelog uses the [Keep a Changelog](https://keepachangelog.com/) format and is maintained by hand. User-visible changes go under `Unreleased`. At release time, those entries move under the new version and date. It starts with 0.1.0, which summarises the MVP.

### Release process (`docs/releasing.md`)

1. Run `uv version --bump …` and set the same version in `install.sh`. Move the `Unreleased` entries in `CHANGELOG.md` under the new version. For v0.1.0, the versions are already 0.1.0, and the changelog section is written in step 1.
2. Run `uv run just check`, then commit `chore: release vX.Y.Z` and push.
3. `git tag -a vX.Y.Z -m vX.Y.Z`, and push the tag.
4. Once the workflow is green, run the curl command and check `valjaat --version`.

**Before the first release:**
- On PyPI and TestPyPI, create pending trusted publishers: owner `aleksihamalainen`, repository `valjaat`, workflow `release.yml`, environments `pypi` and `testpypi`.
- On GitHub, create those two environments and enable immutable releases.
- Run the release workflow manually to publish to TestPyPI. Install the wheel from there by its file URL, never with TestPyPI as an index, so dependencies come only from PyPI. Anyone can register package names on TestPyPI.

**If a release fails:**
- **Before publish:** delete the tag locally and on GitHub, fix the problem, and tag the same version again.
- **During publish or release:** re-run the failed jobs. They reuse the same artifact. Files that are already on PyPI or the release are checked against the artifact by SHA-256: identical files are skipped, and any mismatch stops the job. PyPI's JSON API can lag a few minutes behind an upload, so wait that long before re-running.
- **A broken package or installer was published:** release a patch version, and yank a broken package on PyPI. A version is never re-tagged once it's on PyPI.

### Documentation

- **README:** install, upgrade, pin, uninstall (`uv tool uninstall valjaat`), support statement; building from source moves under Develop.
- **`docs/releasing.md`:** the release process above.
- **ADR 008:** the distribution decision.
- **`CHANGELOG.md`:** as above.
- **Roadmap:** drop "Installation and distribution" and "CI".
- **`AGENTS.md`:** add `CHANGELOG.md` and `docs/releasing.md` to the docs table, and the rule that user-visible changes get an `Unreleased` entry.
- `architecture.md` is unchanged.

## Steps

| # | Step | State | Tested by |
|---|---|---|---|
| 1 | **Packaging:** `pyproject.toml` metadata, absolute README links, `CHANGELOG.md` with 0.1.0 | planned | `uv build`; check the wheel's `METADATA` |
| 2 | **Installer:** `install.sh`, `scripts/test-install.sh`, the version-match test, `shellcheck-py`; verify the free-threaded behaviour and that the local wheel takes precedence over PyPI | planned | `just check`; `scripts/test-install.sh` locally on Linux |
| 3 | **Workflows:** `ci.yml`, `release.yml`, `actions.lock`; verify immutable releases on this repository, artifact reuse when failed jobs are re-run, and asset digests in `gh` | planned | A push to `main` passes CI on both platforms; the release workflow is tested in steps 5 and 6 |
| 4 | **Docs:** README, `docs/releasing.md`, ADR 008, roadmap, `AGENTS.md` | planned | Read through; links resolve |
| 5 | **One-time setup and TestPyPI dry run:** the user configures PyPI, TestPyPI and the repository | planned | The wheel installs from its TestPyPI file URL |
| 6 | **Release v0.1.0:** the user approves the tag push | planned | The workflow is green, and the curl install works on Linux and macOS |

If a verification in steps 2 or 3 fails, the issue goes back to the user before the design changes.

## Acceptance criteria

- **Fresh install:** on Linux and macOS without uv, the curl command installs Valjaat 0.1.0 without elevated privileges or system-wide changes. `valjaat --version` then works in a new shell.
- **Installer test:** passes in CI on both platforms, installing the locally built wheel even when its version exists on PyPI. It covers the default install with the uv bootstrap, a pinned upgrade, a pinned downgrade and the PATH hints.
- **Published artifacts:**
  - The v0.1.0 wheel on PyPI is the artifact tested in the same run.
  - A re-run of publish or release fails if a file already published differs from the artifact.
  - The v0.1.0 GitHub release is immutable, its notes come from `CHANGELOG.md`, and it includes `install.sh` exactly as it is at the tag.
- **PyPI:** `uv tool install valjaat` works, and the PyPI page renders the README and links.
- **Version check:** `just check` fails if the versions in `install.sh` and `pyproject.toml` differ, and runs ShellCheck.
- **Workflows:** both are locked in `actions.lock`.
- **Docs:** the README, `docs/releasing.md`, ADR 008, `CHANGELOG.md`, roadmap and `AGENTS.md` are updated.
