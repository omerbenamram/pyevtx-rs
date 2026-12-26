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
4. Merge it when its CI run has passed on its last commit. Only the run of a release builds the
   wheels of every platform. When GitHub had no Mac for the `macos` job,
   `scripts/build_macos_wheels.sh` on Omer's Mac stands in for it. A macOS failure after the merge
   keeps the version off PyPI, but its tag is spent.

The merge runs `.github/workflows/auto-tag.yml`. It sees a `Cargo.toml` version with no tag,
pushes the `X.Y.Z` tag on the merge commit, and runs `.github/workflows/ci.yml` on the tag. Once
every Linux and Windows wheel job, the tests of the abi3 wheel on the other Python versions and
the source distribution's job pass, its `release` job creates the GitHub release, with the wheels
and the sdist attached and the version's notes. The macOS wheels then join the GitHub release, and
`publish.yml` publishes the files to PyPI with `uv publish`. It publishes the files that the run
built, and not their copies on the GitHub release, which anyone who can write to the repository
can replace. If the version has no notes in `CHANGELOG.md`, auto-tag fails without tagging it;
merging a PR that adds them runs it again.

PyPI gets a version all at once. A version that is there without its macOS wheels breaks
projects with a lock file: `uv lock` and Poetry take the newest version whatever files it has,
and an install from that lock file then fails on a Mac.

Pushing an `X.Y.Z` tag by hand still runs `ci.yml` directly; auto-tag then skips that version
because the tag exists. If auto-tag pushed the tag but no release started, run `ci.yml` on the
tag from the Actions tab. To retry a failed release, re-run the failed jobs of its `ci.yml` run.
If it failed because of the code, leave the tag where it is and ship the fix as the next patch
release; the PyPI publish runs last, so that version never reached PyPI.

## When GitHub has no Mac

GitHub sometimes has no Mac for a job. The job stays in the queue, and in the end GitHub cancels
it, with no steps and no logs. The GitHub release then has every file but the macOS wheels, PyPI
has nothing of the version, and the run ends as failed.

1. Re-run the failed jobs of the run. If the `macos` job is still in the queue after an hour,
   cancel the run first.
2. If that run got no Mac either, build the wheels on Omer's Mac and add them to the GitHub
   release. Ask Omer before this step and the next: they use his Mac, and they publish wheels
   that GitHub did not build.

   ```sh
   (
     set -e
     TAG=X.Y.Z
     git clone --depth 1 --branch "$TAG" https://github.com/omerbenamram/pyevtx-rs "/tmp/pyevtx-rs-$TAG"
     cd "/tmp/pyevtx-rs-$TAG"
     scripts/build_macos_wheels.sh
     gh release upload "$TAG" dist/*.whl
   )
   ```

   `scripts/build_macos_wheels.sh` is what CI runs. A wheel reaches `dist/` only when its tests
   have passed. Run the block in the foreground: a shell job in the background ignores Ctrl-C,
   and the two tests that send it then fail.
3. Publish the release to PyPI: `gh workflow run publish.yml --ref X.Y.Z`. Started by hand,
   `publish.yml` has built nothing itself, so it publishes the files of the GitHub release, which
   anyone who can write to the repository can replace. So look first:
   `gh release view X.Y.Z --json assets --jq '.assets[] | "\(.createdAt) \(.name)"'` gives the
   time of each upload, and only the macOS wheels may be newer than the `release` job of the
   run. `publish.yml` refuses a release that lacks a file, and skips a file that PyPI already
   has. Afterwards leave the failed run as it is: a re-run would build other macOS wheels than
   the ones on PyPI, and its `publish` job would fail on them.

If `publish.yml` itself fails on the tag, fix it on `master` and publish from there:
`gh workflow run publish.yml -f tag=X.Y.Z`. It publishes like a run on the tag, so it needs the
same go-ahead.
