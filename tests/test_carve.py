from __future__ import annotations

import gc
import io
import os
import signal
import sys
import threading
import time
import weakref
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from evtx import PyEvtxParser, rebuild_to_memory


HEADER_SIZE = 4096
CHUNK_SIZE = 65536
SAMPLES = os.environ.get("EVTX_SAMPLES")
SERVICE_NAME = "Microsoft Tunnel Miniport Adapter Driver"
SERVICE_FIELD = f'<Data Name="ServiceName">{SERVICE_NAME}</Data>'


@pytest.fixture
def log(small_sample: str) -> bytes:
    data = Path(small_sample).read_bytes()
    # One file header and one chunk.
    assert len(data) == HEADER_SIZE + CHUNK_SIZE
    return data


def chunk_of(log: bytes) -> bytes:
    return log[HEADER_SIZE:]


def record_at(chunk: bytes, index: int) -> bytes:
    start = 512
    for _ in range(index):
        start += int.from_bytes(chunk[start + 4 : start + 8], "little")
    size = int.from_bytes(chunk[start + 4 : start + 8], "little")
    return chunk[start : start + size]


def noise(size: int) -> bytes:
    # Random bytes are kept free of the chunk magic by chance, which they hold once in 2**64.
    return os.urandom(size)


def ids(records) -> list[int]:
    return [record["event_record_id"] for record in records]


@pytest.mark.skipif(not SAMPLES, reason="needs the Rust parser's logs and provider binaries")
def test_wevt_cache_recovers_isolated_event_data(tmp_path):
    from evtx import WevtCache

    # The second chunk lost its first cluster and the templates there.
    samples = Path(SAMPLES)
    log = (samples / "2-system-Security-dirty.evtx").read_bytes()
    chunk = chunk_of(log)[CHUNK_SIZE : 2 * CHUNK_SIZE]
    image = chunk[4096:]
    cache = WevtCache()
    cache.add_dll(samples / "dlls" / "adtschema.dll")
    path = tmp_path / "security.wevtcache"
    cache.dump(path)
    uncached = PyEvtxParser(io.BytesIO(image), carve=True)
    assert all("<EventData>" not in record["data"] for record in uncached.records())
    for value in (cache, path):
        parser = PyEvtxParser(io.BytesIO(image), carve=True, wevt_cache=value)
        named = {r["event_record_id"] for r in parser.records() if "<EventData>" in r["data"]}
        assert len(named) == 68
        from_cache = {
            record["event_record_id"]: template["matched_by"]
            for record in parser.carve_report()["lone_records"]
            for template in record["nested_templates"]
            if template["source"] == "wevt_cache"
        }
        assert named == from_cache.keys()
        assert set(from_cache.values()) == {"guid", "id_and_value_types"}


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


def test_keeping_the_report_does_not_keep_the_source_open(log):
    source = io.BytesIO(log)
    ref = weakref.ref(source)
    parser = PyEvtxParser(source, carve=True)
    del source
    assert len(list(parser.records())) == 7
    gc.collect()
    assert ref() is None
    assert parser.carve_report()["chunk_origins"][0]["offset"] == HEADER_SIZE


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
    # Append another event outside the physical chunk.
    lone = bytearray(record_at(chunk, 0))
    lone[8:16] = (42).to_bytes(8, "little")
    parser = PyEvtxParser(io.BytesIO(chunk + lone), carve=True)
    assert parser.carved_chunk_offsets == (0,)
    headers = parser.chunks()
    assert len(headers) == parser.header.chunk_count
    assert (headers[0].number, headers[0].offset) == (0, 0)
    assert [(h.number, h.offset) for h in headers[1:]] == [(1, None)]
    records = list(parser.records_json())
    assert ids(records) == [1, 2, 3, 4, 5, 6, 7, 42]
    report = parser.carve_report()
    assert report["unreadable_bytes"] == 0
    physical, generated = report["chunk_origins"]
    assert physical == {
        "kind": "carved", "offset": 0, "extents": [(0, CHUNK_SIZE)], "compression": None,
        "search_stopped": False,
    }
    assert generated == {
        "kind": "lone_records", "offset": None, "extents": [], "compression": None,
        "search_stopped": False,
    }
    (found,) = report["lone_records"]
    assert (found["offset"], found["size"], found["chunk"]) == (CHUNK_SIZE, len(lone), 1)
    assert found["event_record_id"] == 42
    assert found["timestamp"] == records[-1]["timestamp"]
    assert found["template"]["source"] == "in_record"
    assert not found["has_synthetic_template"]


def test_scan_requires_carving_and_a_known_mode(small_sample):
    with pytest.raises(ValueError, match="carve=True"):
        PyEvtxParser(small_sample, scan="chunks")
    with pytest.raises(ValueError, match="scan"):
        PyEvtxParser(small_sample, carve=True, scan="events")


@pytest.fixture
def service_record(repo_root):
    # Record 52 is a service installation. The record's values survive, but
    # reading their names needs the manifest of services.exe.
    log = (repo_root / "samples" / "mta" / "system-sample.evtx").read_bytes()
    return record_at(chunk_of(log), 51)


def test_scan_can_skip_manifests_or_isolated_records(repo_root, service_record):
    manifest = (repo_root / "tests" / "fixtures" / "services_wevt_template.bin").read_bytes()
    image = manifest + service_record
    parser = PyEvtxParser(io.BytesIO(image), carve=True)
    assert parser.carved_chunk_offsets == ()
    report = parser.carve_report()
    assert report["template_manifests"] == [{"offset": 0, "size": 24532, "template_count": 51}]
    (record,) = report["lone_records"]
    assert record["offset"] == len(manifest)
    assert record["event_record_id"] == 52
    assert record["template"]["source"] == "synthetic"
    assert record["has_synthetic_template"]
    (nested,) = record["nested_templates"]
    assert nested["source"] == "manifest"
    assert nested["offset"] == 0
    assert nested["matched_by"] == "guid"
    assert nested["guid"] == "B8477A50-EE65-5C9B-E393-55D7C6EFE60F"
    assert SERVICE_FIELD in next(parser.records())["data"]

    records = PyEvtxParser(io.BytesIO(image), carve=True, scan="records")
    assert records.carve_report()["template_manifests"] == []
    xml = next(records.records())["data"]
    assert SERVICE_NAME in xml and "ServiceName" not in xml

    chunks = PyEvtxParser(io.BytesIO(image), carve=True, scan="chunks")
    assert chunks.carve_report()["lone_records"] == []
    assert chunks.carve_report()["template_manifests"] == []
    assert list(chunks.records()) == []


def test_isolated_record_uses_a_supplied_cache(service_record, services_cache):
    parser = PyEvtxParser(io.BytesIO(service_record), carve=True, wevt_cache=services_cache)
    assert SERVICE_FIELD in next(parser.records())["data"]
    (event,) = parser.carve_report()["lone_records"]
    assert event["nested_templates"][0]["source"] == "wevt_cache"


def test_rebuilt_log_keeps_names_from_the_cache(service_record, services_cache):
    for cache in (None, services_cache):
        report, files = rebuild_to_memory(from_raw=io.BytesIO(service_record), wevt_cache=cache)
        assert not report["incomplete"]
        (event,) = PyEvtxParser(io.BytesIO(files["unknown-log.evtx"])).records()
        assert event["event_record_id"] == 52
        assert SERVICE_NAME in event["data"]
        assert (SERVICE_FIELD in event["data"]) == (cache is not None)


def test_reports_can_be_read_concurrently_after_iteration(log):
    parser = PyEvtxParser(io.BytesIO(record_at(chunk_of(log), 0)), carve=True)
    list(parser.records())
    expected = parser.carve_report()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for report in pool.map(lambda _: parser.carve_report(), range(64)):
            assert report == expected


def test_report_counts_changes_during_iteration(log):
    record = record_at(chunk_of(log), 0)
    source = io.BytesIO(record)
    parser = PyEvtxParser(source, carve=True)
    before = parser.carve_report()
    assert before["lone_records"][0]["offset"] == 0
    source.seek(-12, io.SEEK_END)
    source.write(bytes([record[-12] ^ 0xFF]))
    assert list(parser.records()) == []
    assert parser.carve_report()["lone_record_losses"] == {
        "too_large": 0, "unreadable": 0, "changed": 1, "unparsable": 0, "total": 1
    }
    assert before["lone_record_losses"]["total"] == 0


def test_fragmented_chunk(log):
    chunk = chunk_of(log)
    end = int.from_bytes(chunk[48:52], "little")
    image = chunk[:4096] + bytes(4096) + chunk[4096:end]
    parser = PyEvtxParser(io.BytesIO(image), carve=True)
    (origin,) = parser.carve_report()["chunk_origins"]
    assert origin["extents"] == [(0, 4096), (8192, len(image))]
    assert origin["search_stopped"] is False
    assert list(parser.records_json()) == list(PyEvtxParser(io.BytesIO(log)).records_json())


@pytest.mark.parametrize("copies, stops", [(8, False), (24, True)])
def test_report_marks_a_cut_chunk_whose_search_stopped(cut_chunk_image, copies, stops):
    report = PyEvtxParser(io.BytesIO(cut_chunk_image(copies)), carve=True).carve_report()
    cut, isolated = report["chunk_origins"]
    # Either way the chunk is not put together.
    assert (cut["kind"], len(cut["extents"])) == ("carved", 1)
    assert cut["search_stopped"] is stops
    assert (isolated["kind"], isolated["search_stopped"]) == ("lone_records", False)
    assert report["searches_stopped"] == int(stops)


@pytest.mark.skipif(not SAMPLES, reason="needs the Rust parser's NTFS fixtures")
def test_ntfs_compressed_chunks():
    samples = Path(SAMPLES)
    parser = PyEvtxParser(samples / "ntfs_compressed" / "post-Security_c4096.bin", carve=True)
    first, second = parser.carve_report()["chunk_origins"]
    assert first["compression"] == {"compressed_len": 21089, "cluster_size": 4096}
    assert first["extents"] == [(364, 21453)]
    assert second["compression"]["cluster_size"] is None
    expected = PyEvtxParser(samples / "post-Security.evtx")
    assert list(parser.records_json()) == list(expected.records_json())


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
    assert parser.carve_report() is None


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
@pytest.mark.parametrize("rebuilding", [False, True])
def test_ctrl_c_stops_the_scan_of_a_path(tmp_path, rebuilding):
    def scan(size: int) -> float:
        path = tmp_path / f"{size}.bin"
        with open(path, "wb") as image:
            image.truncate(size)
        start = time.monotonic()
        try:
            if rebuilding:
                rebuild_to_memory(from_raw=path)
            else:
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
