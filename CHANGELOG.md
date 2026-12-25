# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.19.0 - 2026-12-25]

This package now uses [evtx 0.18.0](https://github.com/omerbenamram/evtx/releases/tag/v0.18.0). Install it with `python -m pip install evtx==0.19.0`.

The parser reads records that it used to lose. Records after a record with a damaged size were lost without an error. So were the records after a record with the same record ID as the last record of its chunk. A record whose header holds a time past the year 9999 raised an error.

`carve=True` and `from_raw` in the rebuild functions now recover compressed logs that Windows wrote on a volume with clusters smaller than 4 KiB. On excerpts of three such volumes, with 126 records each, version 0.18.0 of this package returned 3 records with 512-byte clusters, 40 with 1 KiB and 61 with 2 KiB. This version returns all 126.

A log in a raw source is often fragmented, so the parser searches for the rest of a chunk that is cut short. `carve_report()` now says when that search stopped at a limit, because records of that chunk may then be missing.

```python
import evtx

parser = evtx.PyEvtxParser("disk.raw", carve=True)
print(sum(1 for _ in parser.records_json()), "records")
stopped = parser.carve_report()["searches_stopped"]
if stopped:
    print(stopped, "chunks may be missing records")
```

Two changes can break a caller that reads `incomplete` from a rebuild report, or `extents` and `compressed_len` from `carve_report()`: see "Breaking changes" below.

The wheels that are built without a profile read a log faster: those for Windows, Linux ARM64 and Linux with musl, the universal2 wheels for macOS, and a build from the sdist. On a 30 MB Security log on Linux x86-64, `records()` and `records_json()` on one thread took 4 to 12% less time than version 0.18.0 of this package built the same way. The wheels for Linux x86-64 with glibc and for macOS on Apple silicon are built with a profile, and they were not timed.

### Breaking changes

- `rebuild` and `rebuild_to_memory` report `incomplete` as `True` when the search for the rest of a chunk that is cut short stopped at a limit, also when nothing else was lost. Such a source could give `False` before, so a script that takes `incomplete` as a failure now fails for it. Each `from_raw` entry of `report["inputs"]` has the number of these chunks in the new key `searches_stopped`: read it to tell this case from lost records.
- For a chunk that NTFS compressed, `extents` and `compressed_len` in `carve_report()` now include the clusters that Windows left free between the compressed pieces of the chunk. The earlier version gave one range for each piece, and this one gives one range over all of them. A caller that reads the source bytes of a chunk through `extents` gets those clusters too, and nothing in the report tells them from the chunk's own. A caller that took more than one range as the sign of a fragmented log now sees one range for such a chunk. `compressed_len` can be larger than the 65,536 bytes of a chunk.

### Added

- `PyEvtxParser.carve_report()` says when the search for the rest of a chunk that is cut short stopped at a limit: `search_stopped` is `True` in that chunk's entry of `chunk_origins`, and the new key `searches_stopped` counts these chunks. Records of these chunks may then be missing from what the parser returns.

### Changed

- This package now uses [evtx 0.18.0](https://github.com/omerbenamram/evtx/releases/tag/v0.18.0), which reads records faster in a build without a profile: the introduction of this section has the numbers.

### Fixed

- A record whose header holds a time past the year 9999 is read like any other. The parser raised `RuntimeError` for it, or left it out with a warning with `skip_errors=True`, and a rebuild lost it. Python now gets the record with the `timestamp` `9999-12-30T22:00:00.999999999Z UTC`, the latest time that the parser can hold, in place of the time that is stored. A rebuild report gives the same time, without the ` UTC`.
- Records after a record with a damaged size are read. When the size was too large, the parser skipped the whole records inside it without an error, also with `recover_records=True`.
- `recover_records=True` recovers a deleted record that starts inside the end of a live one, as a chunk that was copied while Windows wrote to it can have.
- A chunk is read to its last record when an earlier record has the same record ID as the last one. The parser stopped at the earlier record without an error, and `recover_records=True` returned the rest with `recovered` set to `True`. They are now live records, with `recovered` set to `False`.
- A log whose file header gives a wrong size for itself is read like any other. When the log was shorter than that size, reading its records raised `RuntimeError`. A longer log lost the error for a damaged last chunk, and `recover_records=True` recovered nothing from that chunk.
- `carve=True` and `from_raw` in both rebuild functions recover compressed logs from NTFS volumes that Windows wrote with clusters smaller than 4 KiB. The scan missed most of their records, because it did not look past the clusters that Windows leaves free between the compressed pieces of a log.
- `carve=True` and `from_raw` no longer mix two chunks of a compressed log that is fragmented on the volume. A record at the break could come out with text from both chunks, followed by the records of the other chunk.
- `carve=True` and `from_raw` no longer take the bytes after a compressed chunk that is cut short for the chunk's own when a record of another log lies there. Those bytes came out as records of the chunk, some with wrong values, and records that the chunk never had were reported as lost.
- `carve=True`, `rebuild` and `rebuild_to_memory` work when the system refuses to start a thread, as it does at a limit on the threads of a user or of a container. They raised `pyo3_runtime.PanicException`.

## [0.18.0 - 2026-12-12]

This package now uses [evtx 0.17.0](https://github.com/omerbenamram/evtx/releases/tag/v0.17.0).
You can inspect where carved events came from and turn a mix of EVTX files
and raw bytes into logs that other tools can open. Install it with `python -m pip install evtx==0.18.0`.
Use a fresh output directory for this example.

```python
import evtx

parser = evtx.PyEvtxParser("disk.raw", carve=True)
print(sum(1 for _ in parser.records_json()), "events")
print(parser.carve_report()["lone_record_losses"])

report = evtx.rebuild(
    from_log=["Security.evtx", "System.evtx"],
    from_raw="disk.raw",
    output="rebuilt",
)
print(sum(item["duplicates"] for item in report["inputs"]), "duplicates")
if report["incomplete"]:
    print(report["inputs"])
```

For smaller inputs, keep the rebuilt logs in memory and open each one directly.

```python
from io import BytesIO
import evtx

report, files = evtx.rebuild_to_memory(from_log="Security.evtx")
for name, data in sorted(files.items()):
    parser = evtx.PyEvtxParser(BytesIO(data))
    print(name, sum(1 for _ in parser.records()))
```

### Breaking changes

- The return type of `ChunkHeader.offset` now allows `None`. Physical chunks still
  report their byte offsets, including zero. When a carved chunk has no entry in
  `carved_chunk_offsets`, `chunks()` gives it `offset=None`. Check for `None` before
  using the offset to seek in the source.

### Added

- `evtx.rebuild` rebuilds logs from EVTX files and raw sources, writes them to
  a directory and returns the same report as `evtx_dump rebuild`. The report
  identifies duplicate records, missing IDs, skipped inputs and lost data.
  Existing files are protected by default. Even with `overwrite=True`, input
  files and a supplied template cache stay protected.
- `evtx.rebuild_to_memory` returns the report and a dict of EVTX file names
  to bytes. It also accepts seekable binary streams such as `io.BytesIO`.
- In both rebuild functions, `recover_records=True` searches slack for records.
  Set `validate_checksums`, `number_of_threads` and `ansi_codec` independently.
  A `wevt_cache` can supply templates for raw inputs.
  Check `report["incomplete"]` for partial results. If an I/O error stops a
  rebuild, its `OSError` carries the partial report in `.report`. With
  `rebuild_to_memory`, `.files` holds the completed logs. A Python stream's
  own exception propagates to the caller.
- With `carve=True`, the parser now reassembles fragmented chunks, decodes
  NTFS-compressed chunks and reads isolated records even when no chunk survives.
  It uses `wevt_cache` and provider manifests found in the source to recover
  missing templates. Values without a template appear under `UnknownTemplate`.
  The new keyword-only `scan="records"` skips manifests. `scan="chunks"` also
  skips isolated records and most joins of uncompressed fragments.
- `PyEvtxParser.carve_report()` gives each chunk's source ranges and compression,
  isolated records and their template sources, provider manifests, unreadable
  bytes and counts of isolated records lost by reason. Call it after iteration
  for the final counts. It returns `None` without carving.

## [0.17.0 - 2026-12-05]

This release brings two features of evtx 0.16 to Python: carving logs out of raw data, and the
message text that Event Viewer shows. It also fixes the event data that
`WevtCache.render_record_xml` rendered, which changes its default output.

### Breaking changes

- `WevtCache.render_record_xml` rendered the event data with the values of the record's first
  template instance. That instance belongs to the record's `System` element, so every field
  showed a `System` value. It now takes the values of the instance that has the GUID of the
  template being rendered, or of the second instance when none has it, as
  `evtx_dump apply-wevt-cache` does. `template_instance_index` now defaults to `None`, not
  `0`. Pass `template_instance_index=0` for the instance it took before.

### Added

- `PyEvtxParser(..., carve=True)` carves EVTX chunks out of raw data, such as a disk image,
  unallocated space, a memory dump or a log whose file header is gone, and parses them as a
  log. Copies of a chunk are parsed once. `carved_chunk_offsets` is a tuple of where in the input
  each chunk was found, and `carved_unreadable_bytes` how much of the input could not be
  read. Both are `None` without `carve`. The `offset` of a header from `chunks()` is where its
  chunk was found, and `header` describes the log made of the carved chunks. Finding no chunk
  gives no records, not an error. Ctrl-C stops the scan.

- `MessageCatalog` and `PyEvtxParser(..., messages=...)` add the message text that Event Viewer
  shows to each record, from provider binaries copied off a Windows system (their
  `WEVT_TEMPLATE` manifests and message tables, with their `.mui` files). Each record whose
  provider is in the catalog gets a `RenderingInfo` element with its message and its level,
  task, opcode and keyword names, as with `mta=`, whose strings win. `messages=` takes a
  `MessageCatalog` or the path of a folder of binaries, such as a copy of
  `C:\Windows\System32`. A path that gives no providers emits a `UserWarning`. Building a
  catalog releases the GIL. This is evtx's `evtx_dump --messages`.

### Fixed

- On Windows, an `OSError` that names a path (from `WevtCache.add_dll` and `add_dir`) took
  the Windows error code for its `errno`. So a folder whose parent is missing raised
  `ProcessLookupError`, and a file that the user has no right to open raised an `OSError`
  with `errno` 5. The code is now the exception's `winerror`, and Python gives it the
  matching `errno` and class, such as `FileNotFoundError` and `PermissionError`.

## [0.16.0 - 2026-12-05]

This release is built on evtx 0.16.1, which fixes many ways a damaged or crafted log could
lose records, render the wrong data or give output that isn't well-formed. It also fixes a
hang after `fork`, takes paths that aren't UTF-8, and adds a source distribution.

### Breaking changes

evtx 0.16 changes the XML and JSON that `records()` and `records_json()` return. The output
for every sample log is the same as before. These are the changes most likely to reach a
caller; [the evtx 0.16 notes](https://github.com/omerbenamram/evtx/releases/tag/v0.16.0) list
every one.

- JSON: an array value with one item, of an integer or Bool type, is a number or a bool, as
  each item of a longer array is. It was a string (`"5"`).
- JSON: in an `EventData` or `UserData` that has a named `Data`, two things are no longer
  dropped: a `Data` with text and no name, and the attributes of a `Data` other than `Name`.
  Each is a member, as any other element is (`"Data":"text"`).
- JSON: no two members of one object share a key. A repeated name is numbered on until its key
  is new (`D`, `D_1`, `D_1_1`).
- A record with an element or attribute name that isn't an XML name (one with a quote, a space,
  `<`, `>` or `=` in it) fails, where the name was written as it was.
- A record with a value that needs more bytes than its descriptor gives it fails. It used to
  render with data that was not its own.
- XML: a character that XML doesn't allow is `_` in a CDATA section and a processing instruction
  too, and a reference to an entity XML doesn't define is written as its text (`&amp;name;`).
- A log whose last chunk is cut off by the end of the file (an interrupted copy) gives the
  records of that chunk that fit. They were dropped without an error.
- The record that the end of the file cuts into raises `RuntimeError`, where iteration used
  to end quietly before the chunk. With `skip_errors=True` it is a `RuntimeWarning`.
- `chunks()` lists a cut-off last chunk, and `validate_checksums=True` fails it as a whole.
- A chunk whose string table is damaged gives its records, where it failed as a whole.
- An element that depends on a BinXML value with nothing in it is left out, as one that
  depends on a NULL value is.

### Added

- Releases have a source distribution on PyPI next to the wheels. Until now
  there were only wheels, so `pip install evtx` failed with "no matching
  distribution" on a platform without one; it now builds the package there,
  which needs a Rust compiler. CI builds the sdist, builds a wheel from it
  alone and runs the tests on that wheel before a release.

### Changed

- Built on evtx 0.16.1 (it was 0.15.1) and pyo3-file 0.19.0 (it was 0.18.0). evtx no longer
  depends on `winstructs`, so it is not compiled into the wheels. What evtx 0.16
  adds (carving chunks out of raw data, event message text from provider binaries) is not in
  the Python API yet.
- An exception that a file-like object's `read()` or `seek()` raises now reaches the caller
  as it is: the same exception object, whatever its type. It used to come out as a new
  `OSError` with the message in it (from `PyEvtxParser(...)`), or as a `RuntimeError` that
  said `Reached EOF` (from the records iterators), which `skip_errors=True` then skipped:
  a `KeyboardInterrupt` during a read went unseen and the log just looked shorter.
  `skip_errors=True` never skips such an exception, and it ends the iteration: the next
  `next()` raises `StopIteration`. With several threads it is raised at once, ahead of the
  records of chunks read before it. An `InterruptedError` is not raised: the read is tried
  again. Code that caught `OSError` for a file object closed too early now gets the
  `ValueError` that Python raises for it.
- A build from the source distribution uses the dependency versions of the `Cargo.lock` that
  it ships, which are the ones the wheels were built and tested with. It used to resolve the
  newest versions that `Cargo.toml` allows.
- The package no longer says that it supports PyPy. The classifier was there,
  but no PyPy wheel was ever built or tested. Building on PyPy from the source
  distribution is untested.
- CI tests the abi3 wheel on Python 3.11, 3.12, 3.13 and 3.14 as well as 3.10,
  the version it is built with. Before, a wheel that every Python from 3.10 up
  installs was tested on 3.10 alone, next to the free-threaded 3.14 wheel.

### Fixed

- A read that fails while a chunk is read (a disk that can't be read, a file-like object that
  returns more bytes than it was asked for) raises `OSError`, as one that fails while the
  parser is created does. It raised `RuntimeError`, so `skip_errors=True` skipped it like a
  damaged record and the log just looked shorter.
- Parsing in a forked child process hung forever once the parent had created a
  parser: a `multiprocessing` pool with the fork start method (the default on
  Linux before Python 3.14) never returned. 0.15.0 parses chunks on rayon's
  global thread pool, whose threads don't exist in the child. Chunks are now
  parsed on a pool of pyevtx's own, which a forked child replaces with a new
  one, and which is started by the first parse instead of by creating a parser.
  0.14.1 and earlier are not affected. An iterator that was already going when
  the process forked raises one `RuntimeError` in the child for the chunks that
  were being parsed, instead of waiting for them forever, and then goes on.
  The pool still has `RAYON_NUM_THREADS` threads when that is set.
- The type stubs said that a record could be `None` and was otherwise `Any`,
  so type checkers rejected `record["data"]` in a loop over `records()` or
  `records_json()`. A record is now typed as `dict[str, Any]`, which is what
  the iterators have always returned. `next()` on a `PyEvtxParser` itself,
  which always raises `NotImplementedError`, is typed as `NoReturn` instead of
  as returning a record. Nothing changes at run time.

- A log whose path isn't valid UTF-8 couldn't be opened, which on Linux is any
  file name with bytes that aren't UTF-8: the path was converted with U+FFFD
  in their place, and `PyEvtxParser` raised `FileNotFoundError` for a file
  that is there. A `bytes` path raised `TypeError: Object does not have a
  .read() method`. Paths are now taken as `open()` takes them, as a `str`
  (with surrogate escapes, as `os.listdir` and `pathlib` give such names),
  `bytes`, or an `os.PathLike` of either, and reach the file system byte for
  byte. This goes for `PyEvtxParser`'s log, `mta` and `wevt_cache`, and for
  `WevtCache.load`, `dump`, `add_dll`, `add_dir` and `render_record_xml`. On
  Unix, a `str` with a lone surrogate that no file name encodes to raises
  `UnicodeEncodeError`, where it was taken as a file that isn't there. A
  `bytes` object with a NUL byte in it, such as a log's contents, raises a
  `TypeError` that says to pass `io.BytesIO(data)`.
- A file-like object whose `read()` or `seek()` advanced the records iterator
  that was reading it hung the thread forever: the iterator waited for itself.
  That call now raises `RuntimeError`. If `read()` handles the error the
  iterator goes on, and if it lets it out, the read fails as any read that
  raises does. A `read()` that advances the iterator on another thread and
  waits for it still waits forever.
- The classes said they were builtins: `PyEvtxParser.__module__` was
  `'builtins'` and its repr `<class 'builtins.PyEvtxParser'>`. `PyEvtxParser`,
  `PyRecordsIterator`, `FileHeader`, `ChunkHeader` and `WevtCache` now have
  `__module__ == 'evtx'`, and `Manifest`, `Provider`, `Event`, `Template` and
  `TemplateItem` have `'evtx.wevt'`, the modules they are imported from.
- A file object opened in text mode raised an `OSError` about whatever its
  encoding made of the log (`'utf-8' codec can't decode byte 0x80`, or `buffer
  size must be at least 4 bytes`). It now raises a `TypeError` that says to
  open the file in binary mode. Code that caught `OSError` for this needs to
  catch `TypeError`.
- `WevtCache.add_dir` returned `0` for a directory that doesn't exist, as if
  it had no templates. It now raises `FileNotFoundError`, and `OSError` for a
  path or a directory under it that can't be read, with `errno` and `filename`
  set. A directory that may not be there, such as `C:\Windows\SysWOW64`,
  needs an `os.path.isdir` check or an `except FileNotFoundError` around it.

## [0.15.0 - 2026-11-01]

This release is built on evtx 0.15.1, in which records render as Windows
renders them in many more ways. All the breaking changes of this round are in
this one release. Breaking changes says what to change when upgrading; the
sections after it give the details.

### Breaking changes

The XML and JSON that `records()` and `records_json()` return, from evtx 0.15
([its notes](https://github.com/omerbenamram/evtx/releases/tag/v0.15.0) give
every change):

- Timestamps have seven fractional digits (`2016-07-08T18:12:51.6816408Z`).
  Code that parses them with exactly six needs to accept seven. The `timestamp`
  of a record dict is unchanged.
- GUIDs are lowercase and in braces (`{54849625-5478-4994-a5ba-3e3b0328c30d}`).
- Elements that depend on a NULL value are left out, as Windows leaves them
  out: the `<Binary></Binary>` and `<Data></Data>` of values that were never
  set, and unset optional `System` fields. Code that reads them needs to handle
  their absence.
- In JSON, consecutive `Data` elements of one name are one member whose value
  is an array, and a name that comes back later is numbered `_1`, `_2`: in
  event 4648 of some logs, the second `LogonGuid` is `LogonGuid_1`.
- XML writes empty elements as `<X/>`, or as `<X></X>` when their content is
  empty, with nothing inside them when indented.
- Characters that XML doesn't allow are `_` in XML, and lone surrogates are `_`
  in XML and U+FFFD in JSON.
- A log that has wrapped around comes out oldest record first.
- The walk over a chunk's records resyncs past a corrupt record header, so more
  records come out. With `recover_records=True`, the records that the resync
  skips come out as recovered.
- A record fails with an error once its output passes 16 MiB, or once its tree
  takes more than 2^18 nodes. The samples' records stay far below both.

The Python API:

- Each record dict has a `recovered` key, `False` except for the records that
  `recover_records=True` adds. Code that compares whole dicts needs it.
- An error about a record says where the record is: `Failed to read the record
  at offset 0x200 of chunk 1 (file offset 0x11200)`. A chunk that can't be
  parsed says `Failed to parse chunk number 1 (record IDs 8..14)`, where it
  said `Failed to parse chunk containing record IDs 8..14`. Code that matches
  the messages needs the new text.
- `number_of_threads` takes effect, and its default, `0`, parses with one
  thread per core, where 0.14 parsed on the calling thread alone. Pass
  `number_of_threads=1` to parse on one thread.

### Added

- `PyEvtxParser(recover_records=True)` also yields the records left in
  unallocated chunk space, such as a cleared chunk's, as `evtx_dump
  --recover-records` does. Each record dict has a new `recovered` key, `True`
  for those records and `False` for live ones. Carved records that can't be
  parsed are left out, as in evtx.
- `PyEvtxParser(mta=path)` adds the localized strings of a LocaleMetaData
  `.MTA` file to each record as a `RenderingInfo` element. A file that can't
  be read raises `OSError` (`FileNotFoundError` when missing), and one that
  isn't an `.MTA` file raises `ValueError`.
- `PyEvtxParser.header` is what the log's file header says, as a
  `FileHeader`: its version, flags, chunk numbers and next record ID, and
  whether its CRC32 matches. `PyEvtxParser.chunks()` returns a `ChunkHeader`
  for each chunk, without parsing records: its number and offset in the file,
  its record numbers and IDs, its flags, and whether its header's and records'
  CRC32s match, much as `evtx_dump info` shows them.

### Changed

- Update the Rust parser to `evtx 0.15.1`, the first published release of
  evtx's 0.15 changes (0.15.0's Windows build failed). Breaking changes says
  what they change in the XML and JSON.
- `number_of_threads` works: it had no effect, and records were parsed one
  chunk at a time on the calling thread, with the GIL held. The records
  iterators now parse that many chunks at a time on Rust threads, with the
  GIL released, while the records of the chunks before them are returned.
  The default, `0`, uses one thread per core: on 4 cores, iterating over a
  31 MB log is 3.1 times as fast in JSON and twice as fast in XML.
  `number_of_threads=1` parses on the calling thread, as before, but with the
  GIL released. Threads can share an iterator: a call to `next()` waits for
  the one before it to return, as it did when the GIL was held throughout, and
  on free-threaded Python too.
- Switched to upstream `pyo3-stub-gen` 0.23.2, which supports PyO3 0.30, and
  removed the vendored copy under `vendor/`. Generated stubs are unchanged.

### Fixed

- `PyEvtxParser`'s docstring listed 3 of its 8 arguments, with a signature
  that marked them positional-only. It now describes all of them, and
  `inspect.signature(PyEvtxParser)` gives the real one.
- The `WevtCache.resolve_template_guid` example called `from_system()` and
  `get_template()`, which don't exist. It now uses `load()` and
  `render_template_xml()`.

### Security

- Crafted files could hang pyevtx, abort Python or take gigabytes of memory.
  evtx 0.15 fixes them, and [its
  notes](https://github.com/omerbenamram/evtx/releases/tag/v0.15.0) give each
  one:
  - `WevtCache.load()`, and a `.wevtcache` path passed as `wevt_cache`, trusted
    each entry's length and allocated that many bytes before reading them. On a
    25-byte file, 0.14.1 asked for 4 GiB, which aborts Python under a 2 GB
    memory limit ([evtx#334](https://github.com/omerbenamram/evtx/issues/334)).
    It now raises `ValueError`. The WEVT manifests that `load()`, `add_dll()`
    and `add_dir()` read could reserve room for 4 billion entries the same way.
  - A chunk whose string table links back to a string it already listed made
    parsing loop forever.
  - A crafted record could render to gigabytes, build a tree of gigabytes, or
    nest elements deep enough to overflow the stack, and crafted templates could
    keep hundreds of megabytes of compiled templates. evtx now caps each of
    these.
- Refreshed `Cargo.lock` (`crossbeam-epoch` 0.9.21, RUSTSEC-2026-0204) and
  `uv.lock` (development tools only: `jupyterlab`, `notebook`, `mistune`,
  `tornado`, `urllib3`, `soupsieve`; `setuptools` dropped) to clear
  Dependabot alerts.

## [0.14.1 - 2026-10-29]

### Changed

- Update the Rust parser to `evtx 0.14.0`. JSON output no longer repeats a key
  when an element holds two substitutions whose nested templates have elements
  with the same name: those names are numbered (`Name`, `Name_1`), as they are
  elsewhere (evtx #302).

## [0.14.0 - 2026-10-22]

### Changed

- Update the Rust parser to `evtx 0.13.0`.
- Update to PyO3 0.30.1 and pyo3-file 0.18.0.
- **Breaking:** `ansi_codec` now takes a WHATWG Encoding Standard label, since
  evtx decodes ANSI strings with `encoding_rs` instead of the unmaintained
  `encoding` crate (RUSTSEC-2021-0153). Common labels such as `windows-1252`,
  `windows-1251` and `utf-8` work as before, and `ascii` and `iso-8859-1`
  resolve to windows-1252. Code pages outside the standard (`big5-2003`, `hz`,
  `mac-cyrillic`, `mac-roman`, `pua-mapped-binary`) and non-ASCII-compatible
  encodings such as UTF-16 raise `ValueError`.

## [0.13.0 - 2026-09-22]

### Changed

- Update the Rust parser to `evtx 0.12.3`, including faster record rendering and
  malformed-input handling fixes.
- Update to PyO3 0.29.2, pyo3-file 0.17.0, and pyo3-stub-gen 0.23.0.
- Keep the existing Python API and Python 3.10+ stable-ABI wheel support.

## [0.11.1]

### Added

- Detect Windows import collisions between `pyevtx-rs` (`evtx`) and `python-evtx`
  (`Evtx`) and report actionable install guidance.
- Add repo-local Zed settings so Rust format-on-save uses the language server
  formatter.

### Changed

- Apply `rustfmt` to the Rust sources so editor format-on-save behavior starts
  from a clean baseline.

## [0.11.0]

### Added

- **`evtx.wevt` manifest introspection API** (pyfwevt-like):
  - `Manifest.parse(crim_blob)` to parse WEVT_TEMPLATE resources from PE files
  - `Provider`, `Event`, `Template`, `TemplateItem` classes for navigating manifest structure
  - `Template.to_xml()` for offline BinXML rendering without event data
- **`.wevtcache` file support**:
  - `WevtCache` class for building, saving, and loading `.wevtcache` files
  - `WevtCache.add_pe_file()` and `WevtCache.add_crim_blob()` for populating caches
  - `PyEvtxParser.with_wevt_cache()` for attaching cache to enable offline message rendering
- `py.typed` marker for PEP 561 compliance (better IDE type checking support)

### Changed

- Restructured as proper Python package with `evtx._native` extension module
- Update evtx library to 0.11.0
- Minimum Python version is now 3.10 (to match `abi3-py310` build target)

### Fixed

- `WevtCache.add_dll()` / `add_crim_blob()` are now transactional (all-or-nothing on error)
- CI modernization: updated to latest GitHub Actions runners and tooling

## [0.10.0]

- Update evtx library to 0.10.0 (latest).
- Expose `WevtCache` for working with offline WEVT template caches (feature `wevt_templates`).
- Ship generated Python type stubs (`evtx.pyi`) (via `pyo3-stub-gen`).

## [0.8.6]

- Update PyO3 Version to 0.22.2.
- Update evtx library to 0.8.3.

## [0.8.5]

- Update evtx library to 0.8.2.


## [0.8.4]

- Update PyO3 Version to 0.21.
- Update evtx library to 0.8.2.

## [0.8.3]

- Preserve record order during chunk iteration.

## [0.8.2]

- Update PyO3 version

## [0.8.1]

- Wheels are now published using abi3 tag, which means a single wheel can be used for all interpreters.
- Added profile guided optimization for the wheels - should yield a 10% improvement in performance.

## [0.8.0]

- Updated release to match `evtx 0.8.0`
- Added m1 builds

## [0.7.4]

- The parser's settings are now passed correctly to the iterator.

## [0.7.3] - 2022-02-13

- Publish python 3.10 wheels.

## [0.7.2] - 2020-07-13

- Bump to evtx library 0.7.2, and update PyO3
- Publish python 3.9 wheels.

## [0.6.11] - 2020-07-13

Bump to evtx library 0.6.8, and update PyO3.

## [0.6.10] - 2020-07-13

Updated wheels to rust stable, support python 3.8.

## [0.6.5] - 2020-01-14

Updated release to match `evtx 0.6.5` - also opts out of `evtx_dump`
dependencies.

## [0.6.3] - 2019-12-17

Updated release to match `evtx 0.6.3`

## [0.6.2] - 2019-12-17

Updated release to match `evtx 0.6.2`

## [0.4.0] - 2019-06-02

### Added

- PyEvtxParser now supports settings number of worker threads, and underlying
  ansi strings codec.

## [0.3.2] - 2019-05-20

### Added

- PyEvtxParser now supports file-like objects.
