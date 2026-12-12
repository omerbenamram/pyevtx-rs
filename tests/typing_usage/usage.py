"""Typed use of the public API. It is type-checked by tests/test_typing.py, and never run."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from typing import Any

from evtx import MessageCatalog, PyEvtxParser, PyRecordsIterator, rebuild, rebuild_to_memory


def rebuild_logs(paths: list[Path], raw: Path, output: Path) -> list[bytes]:
    report: dict[str, Any] = rebuild(from_log=paths, from_raw=raw, output=output)
    in_memory, files = rebuild_to_memory(from_log=iter(paths), from_raw=raw)
    assert report == in_memory
    by_stream: tuple[dict[str, Any], dict[str, bytes]] = rebuild_to_memory(
        from_log=BytesIO(next(iter(files.values()))), from_raw=b"disk.raw"
    )
    assert by_stream[0]["inputs"]
    return [files[file["file_name"]] for log in report["logs"] for file in log["files"]]


def record_ids(path: Path) -> list[int]:
    ids: list[int] = []
    for record in PyEvtxParser(path).records_json():
        # A record is a plain dict, so it goes wherever one does and can be added to.
        row: dict[str, Any] = record
        row["parsed"] = len(record["data"])
        ids.append(record["event_record_id"])
    return ids


def all_records(path: Path) -> list[dict[str, Any]]:
    return list(PyEvtxParser(path).records())


def first_xml(path: str) -> str:
    records = PyEvtxParser(path).records()
    again: PyRecordsIterator = iter(records)
    data: str = next(again)["data"]
    return data.upper()


def iterate_parser(path: str) -> list[str]:
    # Iterating the parser itself gives the XML records.
    return [str(record["data"]) for record in PyEvtxParser(path)]


def carved_offsets(path: Path) -> tuple[int, ...]:
    parser = PyEvtxParser(path, carve=True, scan="records")
    report: dict[str, Any] | None = parser.carve_report()
    assert report is not None
    assert report["template_manifests"] == []
    unreadable: int | None = parser.carved_unreadable_bytes
    assert unreadable is not None
    return parser.carved_chunk_offsets or ()


def with_messages(path: Path, binaries: Path) -> list[str]:
    catalog = MessageCatalog.from_directory(binaries, locale="en-US")
    catalog.add_path(binaries / "services.exe")
    providers: int = catalog.provider_count
    assert providers >= 0
    return [record["data"] for record in PyEvtxParser(path, messages=catalog).records_json()]
