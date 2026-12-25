#!/bin/bash
# Builds the macOS wheels: two for Python 3.10 and later (abi3) and two for free-threaded 3.14,
# or only those for the versions given. Of each two, one is for Apple silicon and is optimized
# with a profile, and the other is universal2. Each wheel is checked and tested, and then put in
# dist/.
#
# ci.yml runs this on GitHub's Mac. RELEASING.md says when to run it on another Mac. It needs
# Apple silicon, rustup and uv. It updates the stable Rust toolchain, and uv fetches a Python
# that is not installed.
set -euo pipefail

# The shell of the caller must not change what is built. An empty RUSTFLAGS also makes cargo
# pass over the flags of its config files.
unset MACOSX_DEPLOYMENT_TARGET
export RUSTFLAGS= RUSTUP_TOOLCHAIN=stable
rustup toolchain install stable --no-self-update --component llvm-tools \
    --target aarch64-apple-darwin,x86_64-apple-darwin

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# The profile comes from a run over the sample logs of the Rust parser.
GIT_LFS_SKIP_SMUDGE=1 git clone --depth 1 https://github.com/omerbenamram/evtx "$work/evtx"

# build <folder for the wheel> <more options of maturin>
# The version of maturin is `maturin-version` in ci.yml: change the two together.
build() {
    uvx maturin@1.15.0 build --release --locked --interpreter "$work/venv-$python/bin/python" -o "$@"
}

# install <folder of the wheel> <Python version>
install() {
    uv pip install --python "$work/venv-$2" --reinstall "$1"/*.whl
}

# check_and_test <folder of the wheel>
check_and_test() {
    "$work/venv-$python/bin/python" scripts/check_wheel_abi.py "$python" "$1"
    for version in "${versions[@]}"; do
        install "$1" "$version"
        "$work/venv-$version/bin/python" -m pytest
    done
    mkdir -p dist
    mv "$1"/*.whl dist/
}

[ $# -gt 0 ] || set -- 3.10 3.14t
for python in "$@"; do
    # The abi3 wheel is also tested on the newest Python that it installs on.
    versions=("$python")
    [ "$python" != 3.10 ] || versions+=(3.14)
    for version in "${versions[@]}"; do
        # uv may answer "3.14" with a free-threaded Python when one is installed, and an abi3
        # wheel does not load there. "+gil" asks for the standard build, but does not fetch a
        # missing one.
        case "$version" in
        *t) request=$version ;;
        *)
            uv python install "$version"
            request=$version+gil
            ;;
        esac
        uv venv --python "$request" "$work/venv-$version"
        uv pip install --python "$work/venv-$version" pytest
    done

    # With a target named, cargo keeps RUSTFLAGS from build scripts and macros, so the profile
    # holds only the module, and the three builds share what runs on the Mac itself.
    RUSTFLAGS="-Cprofile-generate=$work/profile-$python" \
        build "$work/instrumented-$python" --target aarch64-apple-darwin
    install "$work/instrumented-$python" "$python"
    find "$work/evtx/samples" -name "*.evtx" -print0 | while IFS= read -r -d '' log; do
        echo "Profiling $log"
        "$work/venv-$python/bin/python" scripts/evtx_dump.py "$log" > /dev/null
    done
    "$(rustc --print sysroot)/lib/rustlib/aarch64-apple-darwin/bin/llvm-profdata" \
        merge -o "$work/profile-$python.profdata" "$work/profile-$python"
    RUSTFLAGS="-Cprofile-use=$work/profile-$python.profdata" \
        build "$work/arm64-$python" --target aarch64-apple-darwin
    check_and_test "$work/arm64-$python"

    # universal2 cross-compiles the x86_64 half. PyO3 needs the version (and the trailing 't')
    # since it cannot run that interpreter. The target is one of maturin's own, not of rustc.
    PYO3_CROSS_PYTHON_VERSION=$python build "$work/universal2-$python" --target universal2-apple-darwin
    check_and_test "$work/universal2-$python"
done
