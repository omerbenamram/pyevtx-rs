from __future__ import annotations

from pathlib import Path

import pytest


SAMPLES = Path(__file__).parent.parent / "samples"


@pytest.fixture
def repo_root() -> Path:
    # .../pyevtx-rs/tests -> pyevtx-rs repo root
    return Path(__file__).resolve().parents[1]


@pytest.fixture
def small_sample() -> str:
    return str(SAMPLES / "Security_short_selected.evtx")


@pytest.fixture
def services_cache(tmp_path: Path, repo_root: Path):
    """A cache of `services.exe`'s templates, written as a `.wevtcache` file with one entry:
    version 1 of the format, which evtx's `wevt_templates::wevtcache` documents."""
    from evtx import WevtCache

    crim = (repo_root / "tests" / "fixtures" / "services_wevt_template.bin").read_bytes()
    path = tmp_path / "services.wevtcache"
    entry = bytes([1]) + len(crim).to_bytes(8, "little") + crim
    path.write_bytes(b"WEVTCACH" + (1).to_bytes(4, "little") + (1).to_bytes(4, "little") + entry)
    return WevtCache.load(path)
