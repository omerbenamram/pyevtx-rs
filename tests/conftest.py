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


@pytest.fixture(params=[(1, False), (24, True)], ids=["search ends", "search stops"])
def cut_chunk_image(request: pytest.FixtureRequest, small_sample: str) -> tuple[bytes, bool]:
    """An image with a chunk that is cut in its fourth record, and whether the search for its
    rest stops at a limit.

    After the cut chunk come pieces that go on with it up to the middle of its sixth record,
    then as many that go on to its end. Each has another time in its first whole record, so
    none gives the chunk's CRC32. With one piece of each length the search tries them all and
    comes to its end. With 24 of each it finds more ways to go on than it tries."""
    copies, stops = request.param
    chunk = Path(small_sample).read_bytes()[4096:]
    end = int.from_bytes(chunk[48:52], "little")
    records = [512]
    while records[-1] < end:
        records.append(records[-1] + int.from_bytes(chunk[records[-1] + 4 :][:4], "little"))
    fourth, fifth, sixth = records[3:6]
    # The break is at the first sector boundary in the fourth record.
    at_break = fourth + -fourth % 512
    rest = bytearray(chunk[at_break:end])
    rest[fifth - at_break + 16] ^= 0x20
    short = rest[: sixth + 512 - at_break]
    image = bytearray()
    for piece in [chunk[:at_break], *[short] * copies, *[rest] * copies]:
        # Each piece starts on a 4 KiB boundary, at least 4 KiB after the one before.
        image += bytes(4096 + -len(image) % 4096)
        image += piece
    return bytes(image + bytes(4096)), stops
