from __future__ import annotations

import errno
from pathlib import Path

import pytest

from evtx import PyEvtxParser, WevtCache


def read_wevtcache_entry_count(path: Path) -> int:
    data = path.read_bytes()
    assert data[:8] == b"WEVTCACH"
    version = int.from_bytes(data[8:12], "little")
    assert version == 1
    return int.from_bytes(data[12:16], "little")


def test_wevt_cache_smoke(tmp_path: Path, small_sample: str):
    # An empty cache is valid; this is a smoke test that the API surface exists and
    # attaching it to the parser doesn't change baseline parsing behavior.
    cache_path = tmp_path / "cache.wevtcache"
    WevtCache().dump(cache_path, overwrite=True)

    cache = WevtCache.load(cache_path)
    parser = PyEvtxParser(small_sample, wevt_cache=cache)
    records = list(parser.records())
    assert len(records) == 7

    # Also allow passing the cache path directly (str or Path).
    parser2 = PyEvtxParser(small_sample, wevt_cache=cache_path)
    records2 = list(parser2.records())
    assert len(records2) == 7


def test_wevt_cache_resolve_template_guid(tmp_path: Path):
    cache_path = tmp_path / "cache.wevtcache"
    WevtCache().dump(cache_path, overwrite=True)
    cache = WevtCache.load(cache_path)

    with pytest.raises(KeyError):
        cache.resolve_template_guid("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", 1, 2)


def test_wevt_cache_render_template_xml_errors_without_template(tmp_path: Path):
    cache_path = tmp_path / "cache.wevtcache"
    WevtCache().dump(cache_path, overwrite=True)
    cache = WevtCache.load(cache_path)

    with pytest.raises(KeyError):
        cache.render_template_xml("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", [])


def test_wevt_cache_add_dll_is_strict(tmp_path: Path, repo_root: Path):
    pe_fixture = repo_root / "tests" / "fixtures" / "wevt_template_minimal_pe.bin"
    assert pe_fixture.exists()

    cache = WevtCache()
    with pytest.raises(RuntimeError):
        cache.add_dll(pe_fixture)

    # Dumping an (empty) cache should still create a valid .wevtcache file.
    out_file = tmp_path / "cache.wevtcache"
    cache.dump(out_file, overwrite=True)
    assert out_file.exists()
    assert read_wevtcache_entry_count(out_file) == 0


def test_wevt_cache_add_is_transactional(tmp_path: Path, repo_root: Path):
    """Failed add_dll leaves cache unchanged (no partial state)."""
    pe_fixture = repo_root / "tests" / "fixtures" / "wevt_template_minimal_pe.bin"
    assert pe_fixture.exists()

    cache = WevtCache()

    # Verify cache is empty before
    with pytest.raises(KeyError):
        cache.resolve_template_guid("00000000-0000-0000-0000-000000000000", 1, 0)

    # This should fail
    with pytest.raises(RuntimeError):
        cache.add_dll(pe_fixture)

    # Cache should still be empty after failed add - no partial state
    with pytest.raises(KeyError):
        cache.resolve_template_guid("00000000-0000-0000-0000-000000000000", 1, 0)

    # Verify dump produces empty cache
    out_file = tmp_path / "cache.wevtcache"
    cache.dump(out_file, overwrite=True)
    assert read_wevtcache_entry_count(out_file) == 0


def test_wevt_cache_add_dir_of_a_missing_directory_raises(tmp_path: Path):
    cache = WevtCache()
    missing = tmp_path / "missing"
    with pytest.raises(FileNotFoundError, match="missing") as raised:
        cache.add_dir(missing)
    assert raised.value.errno == errno.ENOENT
    assert raised.value.filename == str(missing)
    with pytest.raises(FileNotFoundError, match="missing"):
        cache.add_dir(str(missing), recursive=False)

    # A directory with nothing to add is not an error.
    empty = tmp_path / "empty"
    empty.mkdir()
    assert cache.add_dir(empty) == 0


# Service Control Manager's 7045 ("A service was installed in the system"): record 52 of
# `samples/mta/system-sample.evtx` installed this driver.
SCM_PROVIDER = "{555908d1-a6d7-4695-8e1e-26931d2012f4}"
SERVICE_INSTALLED = """<?xml version="1.0" encoding="utf-8"?>
<EventData>
  <Data Name="ServiceName">Microsoft Tunnel Miniport Adapter Driver</Data>
  <Data Name="ImagePath">\\SystemRoot\\System32\\drivers\\tunnel.sys</Data>
  <Data Name="ServiceType">kernel mode driver</Data>
  <Data Name="StartType">demand start</Data>
  <Data Name="AccountName"></Data>
</EventData>
"""


@pytest.fixture
def services_cache(tmp_path: Path, repo_root: Path) -> WevtCache:
    """A cache of `services.exe`'s templates, written as a `.wevtcache` file with one entry:
    version 1 of the format, which evtx's `wevt_templates::wevtcache` documents."""
    crim = (repo_root / "tests" / "fixtures" / "services_wevt_template.bin").read_bytes()
    path = tmp_path / "services.wevtcache"
    entry = bytes([1]) + len(crim).to_bytes(8, "little") + crim
    path.write_bytes(b"WEVTCACH" + (1).to_bytes(4, "little") + (1).to_bytes(4, "little") + entry)
    return WevtCache.load(path)


def test_render_record_xml_uses_the_event_data_instance(services_cache: WevtCache, repo_root: Path):
    sample = repo_root / "samples" / "mta" / "system-sample.evtx"
    template_guid = services_cache.resolve_template_guid(SCM_PROVIDER, 7045, 0)

    # By default, the values are those of the instance of that template, not of the record's
    # first instance, which is its `System` element's.
    assert services_cache.render_record_xml(sample, 52, template_guid=template_guid) == SERVICE_INSTALLED
    assert (
        services_cache.render_record_xml(sample, 52, provider_guid=SCM_PROVIDER, event_id=7045, version=0)
        == SERVICE_INSTALLED
    )
    assert services_cache.render_record_xml(sample, 52, template_instance_index=1, template_guid=template_guid) == SERVICE_INSTALLED

    # An index still picks that instance, whatever its template.
    system_values = services_cache.render_record_xml(sample, 52, template_instance_index=0, template_guid=template_guid)
    # The record's level and event ID, where the service's name and start type belong.
    assert '<Data Name="ServiceName">4</Data>' in system_values
    assert '<Data Name="StartType">7045</Data>' in system_values

    # A template that the cache doesn't have is a `KeyError`, as in `render_template_xml`.
    with pytest.raises(KeyError, match="not found"):
        services_cache.render_record_xml(sample, 52, template_guid="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")

    with pytest.raises(ValueError, match="no TemplateInstance at index 2"):
        services_cache.render_record_xml(sample, 52, template_instance_index=2, template_guid=template_guid)

    # Record 48 is a 7000, of another template: a log's copy of a template can have another
    # GUID than the manifest's, so the values are then those of the second instance.
    other = services_cache.render_record_xml(sample, 48, template_guid=template_guid)
    assert '<Data Name="ServiceName">CldFlt</Data>' in other
