"""Checks the names of built wheels, or of every file of a release.

Usage:
  check_wheel_abi.py <3.10 or 3.14t> [folder of the wheels, dist by default]
      Each wheel job runs this before it uploads. It rejects a wheel that is built for another
      interpreter, or for a platform that PLATFORMS lacks.
  check_wheel_abi.py --release <folder>
      publish.yml runs this before PyPI. It rejects a folder that is not a whole release: the
      sdist and, with its version, one wheel for each Python and platform, and nothing else.
"""

import sys
from pathlib import Path

# The two builds: abi3 for CPython 3.10 and later, and free-threaded 3.14.
PYTHONS = {"3.10": "cp310-abi3", "3.14t": "cp314-cp314t"}
# The platform tag of each wheel of a release. A wheel job for a new platform, or a maturin
# that names one differently, fails here until the tag is in this list.
PLATFORMS = [
    "macosx_10_12_x86_64.macosx_11_0_arm64.macosx_10_12_universal2",
    "macosx_11_0_arm64",
    "manylinux_2_17_aarch64.manylinux2014_aarch64",
    "manylinux_2_17_x86_64.manylinux2014_x86_64",
    "musllinux_1_2_aarch64",
    "musllinux_1_2_x86_64",
    "win_amd64",
]


def check_wheels(python: str, folder: str) -> None:
    wheels = list(Path(folder).glob("*.whl"))
    if not wheels:
        raise SystemExit(f"No wheels found in {folder}")
    for wheel in wheels:
        # <package>-<version>-<python tag>-<abi tag>-<platform tag>.whl
        python_tag, abi_tag, platform = wheel.stem.rsplit("-", 3)[-3:]
        if f"{python_tag}-{abi_tag}" != PYTHONS[python]:
            raise SystemExit(f"Wrong ABI: {wheel.name}; expected {PYTHONS[python]}")
        if platform not in PLATFORMS:
            raise SystemExit(f"Platform not in PLATFORMS of {__file__}: {wheel.name}")
        print(f"Verified {wheel.name}")


def check_release(folder: str) -> None:
    names = {path.name for path in Path(folder).iterdir()}
    sdists = [name for name in names if name.endswith(".tar.gz")]
    if len(sdists) != 1:
        raise SystemExit(f"{folder} has {len(sdists)} sdists, not one")
    release = sdists[0].removesuffix(".tar.gz")  # <package>-<version>
    expected = {sdists[0]} | {
        f"{release}-{python}-{platform}.whl"
        for python in PYTHONS.values()
        for platform in PLATFORMS
    }
    for name in sorted(expected - names):
        print(f"Missing: {name}")
    for name in sorted(names - expected):
        print(f"Not a file of {release}: {name}")
    if names != expected:
        raise SystemExit(f"{folder} is not the whole release {release}")
    print(f"{folder} has the {len(expected)} files of {release}")


if sys.argv[1] == "--release":
    check_release(sys.argv[2])
else:
    check_wheels(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "dist")
