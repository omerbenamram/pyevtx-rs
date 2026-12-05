"""`MessageCatalog` and `messages=` add the event messages of provider binaries to each record.

The binaries are in evtx's `samples/dlls`, which is too large for the sdist: the tests that read
them run only when `EVTX_SAMPLES` names evtx's `samples/` folder, and are skipped without it.
They compare the messages with the ones Windows wrote to the `.MTA` files of the same logs."""

from __future__ import annotations

import json
import os
import threading
import warnings
from pathlib import Path

import pytest

from evtx import MessageCatalog, PyEvtxParser

LOG = str(Path(__file__).parent.parent / "samples" / "mta" / "classic.evtx")

EVTX_SAMPLES = os.environ.get("EVTX_SAMPLES")
needs_evtx_samples = pytest.mark.skipif(
    not EVTX_SAMPLES, reason="EVTX_SAMPLES names no folder of evtx's samples"
)


def rendering_info(log: str, **kwargs) -> list[dict | None]:
    return [
        json.loads(record["data"])["Event"].get("RenderingInfo")
        for record in PyEvtxParser(log, **kwargs).records_json()
    ]


def test_an_empty_catalog_changes_no_record():
    catalog = MessageCatalog()
    assert catalog.provider_count == 0
    assert repr(catalog) == "MessageCatalog(provider_count=0)"
    with warnings.catch_warnings():
        # An empty catalog given as one is not a mistake, and doesn't warn.
        warnings.simplefilter("error")
        records = list(PyEvtxParser(LOG, messages=catalog).records())
    assert records == list(PyEvtxParser(LOG).records())


def test_a_missing_path_raises_file_not_found(tmp_path):
    missing = tmp_path / "missing"
    with pytest.raises(FileNotFoundError) as raised:
        MessageCatalog.from_directory(missing)
    assert raised.value.filename == str(missing)
    with pytest.raises(FileNotFoundError):
        MessageCatalog().add_path(str(missing))
    with pytest.raises(FileNotFoundError):
        MessageCatalog().add_parameter_file(missing)
    with pytest.raises(FileNotFoundError):
        MessageCatalog().add_provider_files(missing)
    with pytest.raises(FileNotFoundError):
        MessageCatalog().add_classic_source("Source", [missing])
    with pytest.raises(FileNotFoundError):
        PyEvtxParser(LOG, messages=missing)


def test_a_folder_without_binaries_gives_no_providers(tmp_path):
    (tmp_path / "notes.txt").write_text("not a binary")
    # A file in the folder that is named as a binary and isn't one is skipped.
    (tmp_path / "fake.dll").write_bytes(b"not a PE file")
    assert MessageCatalog.from_directory(tmp_path).provider_count == 0
    assert MessageCatalog.from_directory(os.fsencode(tmp_path), locale="de-DE").provider_count == 0


def test_messages_takes_a_path_and_warns_when_it_gives_no_providers(tmp_path):
    with pytest.warns(UserWarning, match="found no event providers"):
        records = list(PyEvtxParser(LOG, messages=str(tmp_path)).records())
    assert records == list(PyEvtxParser(LOG).records())


def test_a_binary_given_on_its_own_that_is_not_one_raises_value_error(tmp_path):
    not_pe = tmp_path / "not_pe.bin"
    not_pe.write_bytes(b"MZ but not much else")
    with pytest.raises(ValueError, match="PE"):
        MessageCatalog().add_path(not_pe)
    with pytest.raises(ValueError, match="PE"):
        MessageCatalog().add_provider_files(not_pe)
    with pytest.raises(ValueError, match="PE"):
        MessageCatalog().add_parameter_file(not_pe)


def test_classic_sources_count_as_providers(tmp_path):
    catalog = MessageCatalog()
    catalog.add_classic_source("Source", [])
    catalog.add_classic_source("SOURCE", ())
    # A message file whose strings don't parse is skipped.
    junk = tmp_path / "junk.dll"
    junk.write_bytes(b"junk")
    catalog.add_classic_source("Other", [junk])
    assert catalog.provider_count == 2


def test_wrong_argument_types_raise_type_error():
    with pytest.raises(TypeError, match="messages must be a MessageCatalog or a path"):
        PyEvtxParser(LOG, messages=42)
    with pytest.raises(TypeError, match="path must be a path"):
        MessageCatalog.from_directory(42)
    with pytest.raises(TypeError, match="path must be a path"):
        MessageCatalog().add_path(None)
    with pytest.raises(TypeError):
        MessageCatalog().add_path(".", locale=1)
    # A path is not a list of paths.
    with pytest.raises(TypeError):
        MessageCatalog().add_classic_source("Source", "file.dll")
    with pytest.raises(TypeError, match="message_files must be a list of paths"):
        MessageCatalog().add_classic_source("Source", [1])
    with pytest.raises(TypeError, match="resource_file must be a path"):
        MessageCatalog().add_provider_files(1)


def test_threads_can_add_to_one_catalog():
    catalog = MessageCatalog()
    names = [f"Source{i}" for i in range(8)]

    def add(name: str) -> None:
        for _ in range(50):
            catalog.add_classic_source(name, [])
            assert catalog.provider_count >= 1

    threads = [threading.Thread(target=add, args=(name,)) for name in names]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert catalog.provider_count == len(names)


@pytest.fixture(scope="module")
def samples() -> Path:
    assert EVTX_SAMPLES
    samples = Path(EVTX_SAMPLES)
    # The binaries are in Git LFS, and a checkout without it has a text file for each.
    with open(samples / "dlls" / "adtschema.dll", "rb") as binary:
        if binary.read(2) != b"MZ":
            pytest.fail(f"{samples / 'dlls'} holds Git LFS pointers: run `git lfs pull` in that checkout")
    return samples


@pytest.fixture(scope="module")
def catalog(samples: Path) -> MessageCatalog:
    return MessageCatalog.from_directory(samples / "dlls")


def mta_rendering_info(samples: Path, sample: str) -> list[dict | None]:
    mta = samples / "mta" / "LocaleMetaData" / f"{sample}_1033.MTA"
    return rendering_info(str(samples / "mta" / f"{sample}.evtx"), mta=mta)


@needs_evtx_samples
def test_security_messages_match_windows(samples: Path, catalog: MessageCatalog):
    assert catalog.provider_count > 0
    log = str(samples / "mta" / "security-sample.evtx")
    ours = rendering_info(log, messages=catalog)
    windows = mta_rendering_info(samples, "security-sample")
    assert len(ours) == len(windows)

    same = 0
    differ = []
    for ours_info, windows_info in zip(ours, windows):
        if ours_info is None:
            continue
        for field in ("Level", "Task", "Opcode", "Keywords"):
            if ours_info.get(field) is not None:
                assert ours_info[field] == windows_info[field], field
        message = ours_info.get("Message")
        if message is None:
            continue
        if message == windows_info.get("Message"):
            same += 1
        else:
            differ.append(message)
    # 56 of them, when this was written. Not a count to hold evtx's samples to: CI reads them
    # from its `master`.
    assert same >= 50
    # The others (3) name `%%1793` ("<value not set>"), whose string is in `msobjs.dll`, which
    # the samples don't have.
    assert all("%%" in message for message in differ)


@needs_evtx_samples
def test_messages_takes_the_path_of_a_folder(samples: Path, catalog: MessageCatalog):
    log = str(samples / "mta" / "security-sample.evtx")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        from_path = rendering_info(log, messages=samples / "dlls")
    assert from_path == rendering_info(log, messages=catalog)
    # And in XML.
    record = next(PyEvtxParser(log, messages=catalog).records())
    assert "<RenderingInfo" in record["data"]


@needs_evtx_samples
def test_mta_strings_win(samples: Path, catalog: MessageCatalog):
    log = str(samples / "mta" / "security-sample.evtx")
    mta = samples / "mta" / "LocaleMetaData" / "security-sample_1033.MTA"
    assert rendering_info(log, mta=mta, messages=catalog) == rendering_info(log, mta=mta)


@needs_evtx_samples
def test_service_control_manager_names_match_windows(samples: Path, catalog: MessageCatalog):
    """The Service Control Manager's events have qualifiers and get no opcode, as Windows
    gives them."""
    log = str(samples / "mta" / "system-sample.evtx")
    ours = rendering_info(log, messages=catalog)
    windows = mta_rendering_info(samples, "system-sample")
    compared = 0
    for ours_info, windows_info in zip(ours, windows):
        if ours_info is None:
            continue
        for field in ("Level", "Task", "Opcode", "Keywords"):
            assert ours_info.get(field) == windows_info.get(field), field
        compared += 1
    # 6 of them, when this was written.
    assert compared > 0


@needs_evtx_samples
def test_a_single_binary_and_locales(samples: Path):
    catalog = MessageCatalog()
    catalog.add_path(samples / "dlls" / "adtschema.dll")
    assert catalog.provider_count == 1
    # Added again, the provider keeps its strings.
    catalog.add_path(samples / "dlls" / "adtschema.dll", locale="de-DE")
    assert catalog.provider_count == 1

    by_files = MessageCatalog()
    assert by_files.add_provider_files(samples / "dlls" / "adtschema.dll") == 1
    assert by_files.add_provider_files(samples / "dlls" / "adtschema.dll", []) == 0
    log = str(samples / "mta" / "security-sample.evtx")
    assert rendering_info(log, messages=by_files) == rendering_info(log, messages=catalog)


@needs_evtx_samples
def test_a_parser_keeps_the_catalog_as_it_was(samples: Path):
    catalog = MessageCatalog()
    log = str(samples / "mta" / "security-sample.evtx")
    parser = PyEvtxParser(log, messages=catalog)
    catalog.add_path(samples / "dlls")
    assert catalog.provider_count > 0
    assert all(
        json.loads(record["data"])["Event"].get("RenderingInfo") is None
        for record in parser.records_json()
    )
    assert any(info is not None for info in rendering_info(log, messages=catalog))
