from __future__ import annotations

import errno
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from itertools import repeat
from pathlib import Path

import pytest

import evtx


def test_disk_and_memory_rebuild_the_same_log(small_sample, tmp_path):
    source = Path(small_sample)
    output = tmp_path / "logs"
    report = evtx.rebuild(from_log=source, from_raw=os.fsencode(source), output=output)
    assert report == json.loads((output / "rebuild-report.json").read_text(encoding="utf-8"))
    assert not report["incomplete"]
    assert report["records_lost"] == 0
    log, carve = report["inputs"]
    assert [log["kind"], carve["kind"]] == ["evtx", "carve"]
    assert [log["label"], carve["label"]] == [small_sample, small_sample]
    assert log["written"] == carve["duplicates"] == 7
    (rebuilt,) = report["logs"]
    (part,) = rebuilt["files"]
    assert part["records"] == part["found_in"]["both"] == 7
    name = part["file_name"]
    memory_report, files = evtx.rebuild_to_memory(
        from_log=small_sample, from_raw=source, number_of_threads=1, ansi_codec="windows-1252"
    )
    assert memory_report == report
    assert files == {name: (output / name).read_bytes()}
    assert type(files[name]) is bytes
    records = evtx.PyEvtxParser(io.BytesIO(files[name]), validate_checksums=True).records()
    assert list(records) == list(evtx.PyEvtxParser(source).records())


def test_repeated_inputs_and_partial_result(small_sample, tmp_path):
    missing = tmp_path / "not-here"
    output = tmp_path / "new" / "logs"
    report = evtx.rebuild(
        from_log=iter([missing, small_sample]),
        from_raw=(Path(small_sample), os.fsencode(missing)),
        output=os.fsencode(output),
    )
    assert report["incomplete"]
    assert "error" not in report
    first, log, carve, last = report["inputs"]
    assert first["error"] and last["error"]
    assert log["written"] == carve["duplicates"] == 7
    assert report == json.loads((output / "rebuild-report.json").read_text(encoding="utf-8"))
    report, files = evtx.rebuild_to_memory(from_raw=missing)
    assert report["incomplete"] and report["inputs"][0]["error"]
    assert files == {}


def test_output_errors_keep_the_os_error_and_report(small_sample, tmp_path):
    output = tmp_path / "file"
    output.write_bytes(b"keep me")
    with pytest.raises(FileExistsError) as failure:
        evtx.rebuild(from_log=small_sample, output=output)
    assert failure.value.errno == errno.EEXIST
    assert failure.value.filename == str(output)
    assert failure.value.report["incomplete"]
    assert output.read_bytes() == b"keep me"


def test_overwrite_is_opt_in(small_sample, tmp_path):
    path = tmp_path / "rebuild-report.json"
    path.write_bytes(b"previous report")
    with pytest.raises(FileExistsError, match="rebuild-report.json") as failure:
        evtx.rebuild(from_log=small_sample, output=tmp_path)
    assert failure.value.report["error"]
    assert failure.value.report["incomplete"]
    assert path.read_bytes() == b"previous report"
    report = evtx.rebuild(from_log=small_sample, output=tmp_path, overwrite=True)
    assert report == json.loads(path.read_text(encoding="utf-8"))
    log = tmp_path / report["logs"][0]["files"][0]["file_name"]
    original = log.read_bytes()
    log.write_bytes(b"previous log")
    path.unlink()
    with pytest.raises(FileExistsError) as failure:
        evtx.rebuild(from_log=small_sample, output=tmp_path)
    assert failure.value.report == json.loads(path.read_text(encoding="utf-8"))
    assert log.read_bytes() == b"previous log"
    evtx.rebuild(from_log=small_sample, output=tmp_path, overwrite=True)
    assert log.read_bytes() == original


@pytest.mark.parametrize("source", ["from_log", "from_raw", "wevt_cache"])
def test_overwrite_protects_aliases_of_every_path(source, small_sample, tmp_path):
    evidence = tmp_path / "source.wevtcache"
    kwargs = {source: evidence}
    if source == "wevt_cache":
        evtx.WevtCache().dump(evidence)
        kwargs["from_raw"] = small_sample
    else:
        evidence.write_bytes(Path(small_sample).read_bytes())
    before = evidence.read_bytes()
    target = tmp_path / "rebuild-report.json"
    os.link(evidence, target)
    with pytest.raises(FileExistsError, match="may not be replaced"):
        evtx.rebuild(**kwargs, output=tmp_path, overwrite=True)
    assert target.read_bytes() == before
    assert target.samefile(evidence)


def test_streams_are_sources_not_iterables_of_lines(small_sample):
    class Stream(io.BytesIO):
        def read(self, size=-1):
            assert size >= 0  # read in blocks, never buffer the whole source
            return super().read(size)

    data = Path(small_sample).read_bytes()
    log = Stream(data)
    log.seek(100)
    raw = Stream(b"prefix" + data)
    report, files = evtx.rebuild_to_memory(from_log=log, from_raw=[raw], wevt_cache=evtx.WevtCache())
    assert not log.closed and not raw.closed
    assert [item["label"] for item in report["inputs"]] == ["from_log[0]", "from_raw[0]"]
    assert report["inputs"][1]["duplicates"] == 7
    assert files == evtx.rebuild_to_memory(from_log=small_sample)[1]


def test_parallel_rebuilds_share_no_stream_state(small_sample):
    contents = Path(small_sample).read_bytes()

    def rebuild(_):
        return evtx.rebuild_to_memory(from_log=io.BytesIO(contents), number_of_threads=2)

    expected = rebuild(None)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(rebuild, range(8)):
            assert result == expected


@pytest.mark.parametrize("arg", ["from_log", "from_raw"])
def test_stream_errors_propagate(arg, small_sample):
    class Broken(io.BytesIO):
        def read(self, size=-1):
            if size:
                raise KeyboardInterrupt("stop reading")
            return super().read(size)

    with pytest.raises(KeyboardInterrupt, match="stop reading"):
        evtx.rebuild_to_memory(**{arg: Broken(Path(small_sample).read_bytes())})


def test_damaged_header_checksums_and_recovery(small_sample):
    data = bytearray(Path(small_sample).read_bytes())
    data[:8] = b"BadMagic"
    report, files = evtx.rebuild_to_memory(from_log=io.BytesIO(data))
    assert report["inputs"][0]["damaged_file_header"]
    assert report["inputs"][0]["written"] == 7

    # Move the free-space offset back to the chunk header, leaving all records in slack.
    data[4096 + 48 : 4096 + 52] = (512).to_bytes(4, "little")
    assert evtx.rebuild_to_memory(from_log=io.BytesIO(data))[1] == {}
    recovered, logs = evtx.rebuild_to_memory(from_log=io.BytesIO(data), recover_records=True)
    assert recovered["logs"][0]["files"][0]["sources"]["slack"] == 7
    assert logs == files
    checked, logs = evtx.rebuild_to_memory(
        from_log=io.BytesIO(data), recover_records=True, validate_checksums=True
    )
    assert checked["incomplete"] and checked["inputs"][0]["unreadable_chunks"] == 1
    assert logs == {}


@pytest.mark.parametrize("copies, stopped", [(8, 0), (24, 1)])
def test_report_counts_searches_that_stopped(cut_chunk_image, small_sample, tmp_path, copies, stopped):
    image = tmp_path / "image.bin"
    image.write_bytes(cut_chunk_image(copies))
    report, _ = evtx.rebuild_to_memory(from_log=small_sample, from_raw=image)
    log, carve = report["inputs"]
    assert "searches_stopped" not in log
    assert carve["searches_stopped"] == stopped
    # The record that the break cuts is lost in both images.
    assert report["records_lost"] == 1
    assert report["incomplete"] is True
    assert evtx.rebuild(from_log=small_sample, from_raw=image, output=tmp_path / "logs") == report


def test_invalid_inputs_do_not_create_output(small_sample, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "logs"
    with pytest.raises(ValueError, match="empty path"):
        evtx.rebuild(output="", from_log=small_sample)
    with pytest.raises(ValueError, match="from_log or from_raw"):
        evtx.rebuild(output=output, from_log=[], from_raw=iter(()))
    with pytest.raises(TypeError, match="from_raw"):
        evtx.rebuild(output=output, from_raw=[small_sample, 1])
    with pytest.raises(TypeError, match="from_log.*rebuild_to_memory"):
        evtx.rebuild(output=output, from_log=io.BytesIO())
    with pytest.raises(TypeError, match="output"):
        evtx.rebuild(output=42, from_log=small_sample)
    with pytest.raises(TypeError, match="text mode"):
        evtx.rebuild_to_memory(from_log=io.StringIO())
    with pytest.raises(TypeError, match="NUL"):
        evtx.rebuild_to_memory(from_raw=b"data\x00")
    with pytest.raises(ValueError, match="encoding"):
        evtx.rebuild(output=output, from_raw=small_sample, ansi_codec="unknown-codec")
    with pytest.raises(ValueError, match="requires from_raw"):
        evtx.rebuild(output=output, from_log=small_sample, wevt_cache=evtx.WevtCache())
    with pytest.raises(ValueError, match="wevtcache"):
        evtx.rebuild(output=output, from_raw=small_sample, wevt_cache="invalid.txt")
    assert not output.exists()


def test_total_input_limit_applies_before_writing(small_sample, tmp_path):
    output = tmp_path / "logs"
    with pytest.raises(ValueError, match="at most 65536"):
        evtx.rebuild(output=output, from_log=small_sample, from_raw=repeat(small_sample, 65536))
    assert not output.exists()
