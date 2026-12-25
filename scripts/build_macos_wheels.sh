#!/bin/bash
# Builds the two macOS wheels for Python $1 (3.10 or 3.14t), checks them, tests them and puts
# them in dist/. One is for Apple silicon and is optimized with a profile, the other is universal2.
# The tests run on Python $1 and on every other version given.
#
# ci.yml runs this on GitHub's Macs. RELEASING.md says when to run it on another Mac. It needs
# Apple silicon, rustup and uv, which fetches a Python that is not installed.
set -euo pipefail

# The shell of the caller must not change what is built. An empty RUSTFLAGS also makes cargo
# pass over the flags of its config files.
unset MACOSX_DEPLOYMENT_TARGET
export RUSTFLAGS=

python=$1
versions=("$@")
rustup target add aarch64-apple-darwin x86_64-apple-darwin
rustup component add llvm-tools

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
for version in "${versions[@]}"; do
    # uv may answer "3.14" with a free-threaded Python when one is installed, and an abi3 wheel
    # does not load there. "+gil" asks for the standard build, but does not fetch a missing one.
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

# build <folder for the wheel> [more options of maturin]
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

# The profile comes from a run over the sample logs of the Rust parser.
GIT_LFS_SKIP_SMUDGE=1 git clone --depth 1 https://github.com/omerbenamram/evtx "$work/evtx"
RUSTFLAGS="-Cprofile-generate=$work/profile" build "$work/instrumented"
install "$work/instrumented" "$python"
find "$work/evtx/samples" -name "*.evtx" -print0 | while IFS= read -r -d '' log; do
    echo "Profiling $log"
    "$work/venv-$python/bin/python" scripts/evtx_dump.py "$log" > /dev/null
done
"$(rustc --print sysroot)/lib/rustlib/aarch64-apple-darwin/bin/llvm-profdata" \
    merge -o "$work/merged.profdata" "$work/profile"
RUSTFLAGS="-Cprofile-use=$work/merged.profdata" build "$work/arm64"
check_and_test "$work/arm64"

# universal2 cross-compiles the x86_64 half. PyO3 needs the version (and the trailing 't') since
# it cannot run that interpreter. The target is one of maturin's own, not of rustc.
PYO3_CROSS_PYTHON_VERSION=$python build "$work/universal2" --target universal2-apple-darwin
check_and_test "$work/universal2"
