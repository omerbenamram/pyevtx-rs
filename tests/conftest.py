from __future__ import annotations

from pathlib import Path
from typing import Callable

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


@pytest.fixture
def cut_chunk_image(small_sample: str) -> Callable[[int], bytes]:
    """Builds an image with a chunk cut in its fourth record, then `copies` pieces that go on
    with it up to the middle of its sixth record, then `copies` that go on to its end.

    Each piece has another time in its first whole record, the fifth, so none gives the chunk's
    CRC32. The search for the rest of the chunk tries a piece from each of the three sectors
    where the break can be, and at most 16 pieces at one break. With 8 copies those are all of
    the pieces, in 48 tries, and the search comes to its end. With 24 they are short ones, which
    lead to a second break with 16 long ones: 96 tries, more than the 64 of a search."""
    chunk = Path(small_sample).read_bytes()[4096:]
    fifth, sixth, end = 6048, 6496, 8784
    assert all(chunk[at : at + 4] == b"**\0\0" for at in (fifth, sixth))
    at_break = 4608
    rest = bytearray(chunk[at_break:end])
    rest[fifth - at_break + 16] ^= 0x20

    def build(copies: int) -> bytes:
        short = rest[: sixth + 512 - at_break]
        image = bytearray()
        for piece in [chunk[:at_break], *[short] * copies, *[rest] * copies]:
            # Each piece starts on a 4 KiB boundary, at least 4 KiB after the one before.
            image += bytes(4096 + -len(image) % 4096)
            image += piece
        return bytes(image + bytes(4096))

    return build
