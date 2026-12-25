# Releasing

This project is published to PyPI as `evtx`. Its version is independent of the `evtx` crate's
(PyPI 0.14.0 wraps crate 0.13.0), and tags are bare `X.Y.Z`, without a `v`.

## One-time setup

- A PyPI token in the `PYPI_API_TOKEN` Actions secret.

## Cut a release

1. If the release needs unreleased `evtx` or `pyo3-file` changes, release those crates first and
   point `Cargo.toml` at the new crates.io versions.
2. Pick the version. While on 0.x, a breaking change or a new feature bumps the minor version
   and fixes alone bump the patch version.
3. Open a `chore(release): X.Y.Z` PR that bumps `version` in `Cargo.toml`, commits the refreshed
   `Cargo.lock` (CI builds with `--locked`), and adds a `## [X.Y.Z - YYYY-MM-DD]` section to
   `CHANGELOG.md`. That section becomes the GitHub release's notes, followed by GitHub's list of
   merged PRs, and CI fails the PR without it.
4. Merge it when the `macos` jobs have passed on its last commit, or
   `scripts/build_macos_wheels.sh` has on Omer's Mac when GitHub had no Mac for them. The other
   wheels are published without waiting for a Mac, and a version cannot be replaced.

The merge runs `.github/workflows/auto-tag.yml`. It sees a `Cargo.toml` version with no tag,
pushes the `X.Y.Z` tag on the merge commit, and runs `.github/workflows/ci.yml` on the tag. Once
every Linux and Windows wheel job, the tests of the abi3 wheel on the other Python versions and
the source distribution's job pass, its `release` job creates the GitHub release, with the wheels
and the sdist attached and the version's notes, then publishes the wheels to PyPI with
`uv publish`. The macOS wheels then join the GitHub release and go to PyPI, together with the
sdist. If the version has no notes in `CHANGELOG.md`, auto-tag fails without tagging it; merging a
PR that adds them runs it again.

Pushing an `X.Y.Z` tag by hand still runs `ci.yml` directly; auto-tag then skips that version
because the tag exists. If auto-tag pushed the tag but no release started, run `ci.yml` on the
tag from the Actions tab. To retry a failed release, re-run the failed jobs of its `ci.yml` run.
If it failed because of the code, leave the tag where it is and ship the fix as the next patch
release; the PyPI publish runs last, so that version never reached PyPI.

## When GitHub has no Mac

GitHub sometimes has no Mac for a job. It cancels the job after 15 minutes, with no steps and no
logs. The release goes out without the macOS wheels and without the sdist on PyPI, and its run
ends as failed. Until they follow, `pip install` on a Mac installs the version before.
PyPI refuses new files for a release that is older than 14 days, so do not leave it.

1. Re-run the failed jobs of the run. If there is still no Mac, try again after one hour and
   after four.
2. If those runs got no Mac either, build the wheels on Omer's Mac. This builds, tests and
   publishes them:

   ```sh
   (
     set -e
     export VERSION=X.Y.Z
     git clone --depth 1 --branch "$VERSION" https://github.com/omerbenamram/pyevtx-rs "/tmp/pyevtx-rs-$VERSION"
     cd "/tmp/pyevtx-rs-$VERSION"
     scripts/build_macos_wheels.sh 3.10 3.14
     scripts/build_macos_wheels.sh 3.14t
     gh release upload "$VERSION" dist/*.whl
     gh workflow run publish-macos.yml --ref "$VERSION"
   )
   ```

   `scripts/build_macos_wheels.sh` is what CI runs. A wheel reaches `dist/` only when its tests
   have passed. `publish-macos.yml` publishes the macOS wheels and the sdist of the GitHub
   release to PyPI.
