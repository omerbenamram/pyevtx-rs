"""Reject wheels built for the wrong interpreter before uploading artifacts.

Usage: check_wheel_abi.py <3.10 or 3.14t> [folder of the wheels, dist by default]
"""

import sys
from pathlib import Path


expected = {"3.10": ("cp310", "abi3"), "3.14t": ("cp314", "cp314t")}[sys.argv[1]]
folder = sys.argv[2] if len(sys.argv) > 2 else "dist"
wheels = list(Path(folder).glob("*.whl"))
if not wheels:
    raise SystemExit(f"No wheels found in {folder}")
for wheel in wheels:
    python_tag, abi_tag, _ = wheel.name.rsplit("-", 3)[-3:]
    if (python_tag, abi_tag) != expected:
        raise SystemExit(f"Wrong ABI: {wheel.name}; expected {expected}")
    print(f"Verified {wheel.name}")
