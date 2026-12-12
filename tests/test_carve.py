from __future__ import annotations

import io
import os
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from evtx import PyEvtxParser


HEADER_SIZE = 4096
CHUNK_SIZE = 65536


@pytest.fixture
def log(small_sample: str) -> bytes:
    data = Path(small_sample).read_bytes()
    # One file header and one chunk.
    assert len(data) == HEADER_SIZE + CHUNK_SIZE
    return data


def chunk_of(log: bytes) -> bytes:
    return log[HEADER_SIZE:]


def noise(size: int) -> bytes:
    # Random bytes are kept free of the chunk magic by chance, which they hold once in 2**64.
    return os.urandom(size)


def ids(records) -> list[int]:
    return [record["event_record_id"] for record in records]


@pytest.mark.parametrize("with_file_header", [False, True])
def test_carved_records_are_the_logs_records(tmp_path, log, with_file_header):
    data = log if with_file_header else chunk_of(log)
    before = noise(12345)
    image = before + data + b"\0" * 7777
    path = tmp_path / "image.bin"
    path.write_bytes(image)

    parser = PyEvtxParser(str(path), carve=True)
    offset = len(before) + (HEADER_SIZE if with_file_header else 0)
    assert parser.carved_chunk_offsets == (offset,)
    assert parser.carved_unreadable_bytes == 0
    assert list(parser.records_json()) == list(PyEvtxParser(io.BytesIO(log)).records_json())


def test_carving_reads_a_file_like_object(log):
    image = b"\0" * 999 + chunk_of(log) + noise(100)
    parser = PyEvtxParser(io.BytesIO(image), carve=True)
    assert parser.carved_chunk_offsets == (999,)
    assert list(parser.records()) == list(PyEvtxParser(io.BytesIO(log)).records())


def test_carving_takes_a_path_like(tmp_path, log):
    path = tmp_path / "image.bin"
    path.write_bytes(noise(3) + chunk_of(log))
    assert PyEvtxParser(path, carve=True).carved_chunk_offsets == (3,)


def test_chunks_map_to_carved_offsets(log):
    chunk = chunk_of(log)
    # The same records, with a byte of the slack after them changed: another chunk, so kept.
    other = bytearray(chunk)
    other[-1] ^= 0xFF
    image = noise(17) + chunk + noise(4001) + bytes(other)
    parser = PyEvtxParser(io.BytesIO(image), carve=True)
    second = 17 + CHUNK_SIZE + 4001
    assert parser.carved_chunk_offsets == (17, second)
    headers = parser.chunks()
    assert sorted(parser.carved_chunk_offsets[header.number] for header in headers) == [17, second]
    # A header's offset is where its chunk was found, not where a log would hold it.
    assert all(header.offset == parser.carved_chunk_offsets[header.number] for header in headers)
    assert sorted(ids(parser.records())) == sorted(list(range(1, 8)) * 2)


def test_only_physical_chunks_have_source_offsets(log):
    chunk = chunk_of(log)
    # Append another event outside the physical chunk. Cores that recover
    # isolated records place it in a second, generated chunk.
    size = int.from_bytes(chunk[516:520], "little")
    lone = bytearray(chunk[512 : 512 + size])
    lone[8:16] = (42).to_bytes(8, "little")
    parser = PyEvtxParser(io.BytesIO(chunk + lone), carve=True)
    assert parser.carved_chunk_offsets == (0,)
    headers = parser.chunks()
    assert len(headers) == parser.header.chunk_count
    assert (headers[0].number, headers[0].offset) == (0, 0)
    recovered = 42 in ids(parser.records_json())
    assert [(h.number, h.offset) for h in headers[1:]] == ([(1, None)] if recovered else [])


def test_exact_copies_are_dropped(log):
    chunk = chunk_of(log)
    image = chunk + b"\0" * 513 + chunk + noise(65) + chunk
    parser = PyEvtxParser(io.BytesIO(image), carve=True)
    assert parser.carved_chunk_offsets == (0,)
    assert ids(parser.records_json()) == list(range(1, 8))


def test_no_chunks_is_no_records(tmp_path):
    path = tmp_path / "empty.bin"
    path.write_bytes(noise(200_000))
    parser = PyEvtxParser(str(path), carve=True)
    assert parser.carved_chunk_offsets == ()
    assert parser.carved_unreadable_bytes == 0
    assert parser.chunks() == []
    assert list(parser.records()) == []
    assert list(PyEvtxParser(io.BytesIO(b""), carve=True).records_json()) == []


def test_without_carve_the_properties_are_none(small_sample):
    parser = PyEvtxParser(small_sample)
    assert parser.carved_chunk_offsets is None
    assert parser.carved_unreadable_bytes is None


def test_settings_apply_to_carved_chunks(log):
    image = noise(11) + chunk_of(log)
    parser = PyEvtxParser(
        io.BytesIO(image),
        carve=True,
        number_of_threads=1,
        validate_checksums=True,
        separate_json_attributes=True,
        recover_records=True,
    )
    expected = PyEvtxParser(
        io.BytesIO(log),
        number_of_threads=1,
        validate_checksums=True,
        separate_json_attributes=True,
        recover_records=True,
    )
    assert list(parser.records_json()) == list(expected.records_json())


def test_a_damaged_carved_chunk_is_skipped_with_skip_errors(log):
    chunk = bytearray(chunk_of(log))
    # The first record's BinXML token, in a chunk whose header is still intact.
    chunk[512 + 24] = 0xFF
    parser = PyEvtxParser(io.BytesIO(noise(5) + bytes(chunk)), carve=True, skip_errors=True)
    with pytest.warns(RuntimeWarning, match="record number 1"):
        assert ids(parser.records()) == list(range(2, 8))


def test_a_missing_path_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        PyEvtxParser(str(tmp_path / "missing.bin"), carve=True)


class RaisesFrom(io.BytesIO):
    """Reads its first `at` bytes, then raises `error`."""

    def __init__(self, data: bytes, at: int, error: Exception):
        super().__init__(data)
        self.at, self.error = at, error

    def read(self, size=-1):
        if self.tell() >= self.at:
            raise self.error
        return super().read(size)


@pytest.mark.parametrize("at", [0, CHUNK_SIZE], ids=["at once", "part way through the scan"])
def test_a_file_like_object_that_raises_surfaces_its_exception(log, at):
    image = chunk_of(log) + noise(20 << 20)
    with pytest.raises(KeyError, match="from read"):
        PyEvtxParser(RaisesFrom(image, at, KeyError("from read")), carve=True)


@pytest.mark.skipif(sys.platform == "win32", reason="needs a signal sent from a thread, and a sparse file")
def test_ctrl_c_stops_the_scan_of_a_path(tmp_path):
    def scan(size: int) -> float:
        path = tmp_path / f"{size}.bin"
        with open(path, "wb") as image:
            image.truncate(size)
        start = time.monotonic()
        try:
            PyEvtxParser(path, carve=True)
        finally:
            path.unlink()
        return time.monotonic() - start

    whole = scan(512 << 20)
    # Eight times the data, interrupted soon after its scan starts.
    timer = threading.Timer(0.1, signal.raise_signal, [signal.SIGINT])
    timer.start()
    start = time.monotonic()
    try:
        with pytest.raises(KeyboardInterrupt):
            scan(4 << 30)
            # Not reached once the scan stops for the signal; if it doesn't, the signal is
            # handled here, after the whole scan.
            time.sleep(1)
    finally:
        timer.join()
    assert time.monotonic() - start < 0.1 + 4 * whole
