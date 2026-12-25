//! Rebuild EVTX logs on disk or in memory with the same report as `evtx_dump rebuild`.

use std::fs::File;
use std::io::{self, Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};

use evtx_rs::carve::{CarveOptions, CarvedEvtx};
use evtx_rs::rebuild::{
    CarveInput, EvtxInput, MemoryFile, OnExisting, OutputDir, Rebuild, RebuildError,
    RebuildErrorKind, RebuildReport,
};
use pyo3::exceptions::{PyOSError, PyRuntimeError, PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict};
use pyo3_stub_gen::derive::{gen_stub_pyfunction, gen_type_alias_from_python};

use crate::file_like::{path_from_pyany, required_path, FileOrFileLike, Raised};
use crate::parser::resolve_ansi_codec;
use crate::py_err::{error_message, py_err_from_path_io_err};

type Output<'py> = (Bound<'py, PyDict>, Bound<'py, PyDict>);

gen_type_alias_from_python!(
    "evtx._native",
    r#"
    import os
    from typing import TypeAlias
    _Path: TypeAlias = str | bytes | os.PathLike[str] | os.PathLike[bytes]
    "#
);

/// Rebuild EVTX logs in `output` and return `rebuild-report.json` as a dict.
/// Give `from_log` EVTX paths, `from_raw` raw sources to scan, or both. Each
/// accepts a single path or an iterable. With `from_raw`, a `wevt_cache` can
/// supply templates for lone records. Check `report["incomplete"]` for losses.
/// It is also `True` when a raw source has a chunk that is cut short and the search for
/// its rest stopped at a limit, as records of it may be missing. `searches_stopped` in
/// that source's entry of `report["inputs"]` counts these chunks.
/// Existing files raise FileExistsError unless `overwrite=True`. Input and
/// cache paths stay protected. A fatal I/O error raises OSError with the
/// report so far in its `report` attribute.
#[gen_stub_pyfunction(module = "evtx._native")]
#[gen_stub(override_return_type(type_repr = "dict[str, typing.Any]", imports = ("typing")))]
#[pyfunction(signature = (
    *, output, from_log=None, from_raw=None, overwrite=false, recover_records=false,
    validate_checksums=false, number_of_threads=None, ansi_codec=None, wevt_cache=None
))]
#[allow(clippy::too_many_arguments)]
pub(crate) fn rebuild<'py>(
    py: Python<'py>,
    #[gen_stub(override_type(type_repr = "_Path"))] output: &Bound<'py, PyAny>,
    #[gen_stub(override_type(type_repr = "_Path | typing.Iterable[_Path] | None", imports = ("typing")))]
    from_log: Option<&Bound<'py, PyAny>>,
    #[gen_stub(override_type(type_repr = "_Path | typing.Iterable[_Path] | None", imports = ("typing")))]
    from_raw: Option<&Bound<'py, PyAny>>,
    overwrite: bool,
    recover_records: bool,
    validate_checksums: bool,
    number_of_threads: Option<usize>,
    ansi_codec: Option<String>,
    #[gen_stub(override_type(type_repr = "WevtCache | _Path | None"))] wevt_cache: Option<
        Py<PyAny>,
    >,
) -> PyResult<Bound<'py, PyDict>> {
    let path = required_path(output, "output")?;
    if path.as_os_str().is_empty() {
        return Err(PyValueError::new_err("output must not be an empty path"));
    }
    let mut dir = OutputDir::new(path);
    if overwrite {
        dir = dir.on_existing(OnExisting::Replace);
    }
    let (report, _) = run(
        py,
        Some(dir),
        from_log,
        from_raw,
        recover_records,
        validate_checksums,
        number_of_threads,
        ansi_codec,
        wevt_cache,
    )?;
    Ok(report)
}

/// Return `(report, files)`, where `files` maps each rebuilt EVTX file name to its bytes.
/// Accepts the same inputs and parsing options as `rebuild`, plus seekable binary
/// streams such as io.BytesIO in either input. Streams stay open and may be read
/// more than once. Their labels are `from_log[0]`, `from_raw[0]`, etc.
/// Check `report["incomplete"]` for skipped inputs and lost data. As with `rebuild`, it is
/// also `True` when `searches_stopped` of a raw source is not 0. A fatal error
/// rereading a path raises OSError with `report` and `files` for completed logs.
/// Exceptions raised by a Python stream propagate to the caller.
#[gen_stub_pyfunction(module = "evtx._native")]
#[gen_stub(override_return_type(type_repr = "tuple[dict[str, typing.Any], dict[str, bytes]]", imports = ("typing")))]
#[pyfunction(signature = (
    *, from_log=None, from_raw=None, recover_records=false, validate_checksums=false,
    number_of_threads=None, ansi_codec=None, wevt_cache=None
))]
#[allow(clippy::too_many_arguments)]
pub(crate) fn rebuild_to_memory<'py>(
    py: Python<'py>,
    #[gen_stub(override_type(type_repr = "_Path | typing.BinaryIO | typing.Iterable[_Path | typing.BinaryIO] | None", imports = ("typing")))]
    from_log: Option<&Bound<'py, PyAny>>,
    #[gen_stub(override_type(type_repr = "_Path | typing.BinaryIO | typing.Iterable[_Path | typing.BinaryIO] | None", imports = ("typing")))]
    from_raw: Option<&Bound<'py, PyAny>>,
    recover_records: bool,
    validate_checksums: bool,
    number_of_threads: Option<usize>,
    ansi_codec: Option<String>,
    #[gen_stub(override_type(type_repr = "WevtCache | _Path | None"))] wevt_cache: Option<
        Py<PyAny>,
    >,
) -> PyResult<Output<'py>> {
    run(
        py,
        None,
        from_log,
        from_raw,
        recover_records,
        validate_checksums,
        number_of_threads,
        ansi_codec,
        wevt_cache,
    )
}

// Rebuild takes this many inputs in total. Bound the iteration even for a generator.
const MAX_INPUTS: usize = 65_536;

// Check for a single path or stream first. Both strings and files are iterable.
// Disk output requires paths so the writer can protect every input by file identity.
fn sources(
    value: Option<&Bound<'_, PyAny>>,
    name: &str,
    memory: bool,
) -> PyResult<Vec<FileOrFileLike>> {
    let Some(value) = value else {
        return Ok(Vec::new());
    };
    let invalid = || {
        let kind = if memory {
            "path or seekable binary stream"
        } else {
            "path"
        };
        PyTypeError::new_err(format!("{name} must be a {kind} or an iterable of them"))
    };
    let single = |obj: &Bound<'_, PyAny>| {
        if let Some(path) = path_from_pyany(obj)? {
            return Ok(Some(FileOrFileLike::File(path)));
        }
        if obj.hasattr("read")? {
            if !memory {
                return Err(PyTypeError::new_err(format!(
                    "{name} requires paths on disk. Pass streams to rebuild_to_memory"
                )));
            }
            return FileOrFileLike::from_pyobject(obj.clone().unbind()).map(Some);
        }
        Ok(None)
    };
    if let Some(input) = single(value)? {
        return Ok(vec![input]);
    }
    let items = value.try_iter().map_err(|err| {
        if err.is_instance_of::<PyTypeError>(value.py()) {
            invalid()
        } else {
            err
        }
    })?;
    let mut inputs = Vec::new();
    for item in items.take(MAX_INPUTS + 1) {
        inputs.push(single(&item?)?.ok_or_else(invalid)?);
    }
    Ok(inputs)
}

// Rebuild queues chunks on Rayon's global pool. Unlike the iterator pool in
// pool.rs, that pool cannot be replaced after fork. Parse inline in a child
// that inherited a pool whose workers stayed in the parent.
fn threads(requested: Option<usize>) -> usize {
    static OWNER: AtomicU32 = AtomicU32::new(0);
    let count = crate::pool::num_threads();
    let count = match requested.unwrap_or(0) {
        0 => count,
        n => n.min(count),
    };
    if count > 1 {
        let pid = std::process::id();
        if let Err(owner) = OWNER.compare_exchange(0, pid, Ordering::Relaxed, Ordering::Relaxed) {
            if owner != pid {
                return 1;
            }
        }
    }
    count
}

fn carve_options(cache: Option<Py<PyAny>>) -> PyResult<(CarveOptions, Option<PathBuf>)> {
    let Some(cache) = cache else {
        return Ok((CarveOptions::new(), None));
    };
    #[cfg(feature = "wevt_templates")]
    {
        let (cache, path) = crate::wevt_cache::wevt_cache_and_path(cache)?;
        Ok((CarveOptions::new().wevt_cache(cache), path))
    }
    #[cfg(not(feature = "wevt_templates"))]
    {
        let _ = cache;
        Err(pyo3::exceptions::PyNotImplementedError::new_err(
            "WEVT support is not enabled in this build (compile with `wevt_templates`)",
        ))
    }
}

// A rebuild can spend hours reading raw images outside Python. Check for
// Ctrl-C on each block. All its readers stop at the first Python exception.
struct Interruptible<'a, R>(R, &'a Raised);

impl<R: Read> Read for Interruptible<'_, R> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        self.1.check_signals()?;
        self.0.read(buf)
    }
}

impl<R: Seek> Seek for Interruptible<'_, R> {
    fn seek(&mut self, pos: SeekFrom) -> io::Result<u64> {
        self.0.seek(pos)
    }
}

#[allow(clippy::too_many_arguments)]
fn run<'py>(
    py: Python<'py>,
    dir: Option<OutputDir>,
    from_log: Option<&Bound<'py, PyAny>>,
    from_raw: Option<&Bound<'py, PyAny>>,
    recover_records: bool,
    validate_checksums: bool,
    number_of_threads: Option<usize>,
    ansi_codec: Option<String>,
    wevt_cache: Option<Py<PyAny>>,
) -> PyResult<Output<'py>> {
    let logs = sources(from_log, "from_log", dir.is_none())?;
    let raw = sources(from_raw, "from_raw", dir.is_none())?;
    if logs.len() + raw.len() > MAX_INPUTS {
        return Err(PyValueError::new_err(format!(
            "a rebuild takes at most {MAX_INPUTS} inputs"
        )));
    }
    if logs.is_empty() && raw.is_empty() {
        return Err(PyValueError::new_err(
            "provide at least one from_log or from_raw input",
        ));
    }
    if raw.is_empty() && wevt_cache.is_some() {
        return Err(PyValueError::new_err("wevt_cache requires from_raw"));
    }
    let codec = resolve_ansi_codec(ansi_codec)?;
    let (options, cache_path) = carve_options(wevt_cache)?;
    // The writer cannot see paths opened inside our interruptible readers.
    let dir = dir.map(|dir| {
        let paths = logs.iter().chain(&raw).filter_map(|input| match input {
            FileOrFileLike::File(path) => Some(path),
            FileOrFileLike::FileLike(_) => None,
        });
        dir.protect(paths).protect(cache_path)
    });

    // Rust reports identify inputs with UTF-8 labels. Retain the original
    // filename only when that label cannot be the path itself.
    let mut filenames = Vec::new();
    let mut label_for = |path: &Path| match path.to_str() {
        Some(name) => name.to_owned(),
        None => {
            let label = format!("{path:?}");
            filenames.push((label.clone(), path.to_owned()));
            label
        }
    };
    // Rebuild contains non-Send readers, so construct it on this side of detach.
    let result = py.detach(move || {
        let raised = &Raised::default();
        let mut rebuild = Rebuild::new()
            .threads(threads(number_of_threads))
            .recover_records(recover_records)
            .validate_checksums(validate_checksums)
            .ansi_codec(codec);
        for (i, input) in logs.into_iter().enumerate() {
            rebuild = rebuild.evtx(match input {
                FileOrFileLike::File(path) => EvtxInput::open_with(label_for(&path), move || {
                    Ok(Interruptible(File::open(&path)?, raised))
                }),
                stream => EvtxInput::from_reader(
                    format!("from_log[{i}]"),
                    Interruptible(stream.into_reader(raised)?, raised),
                ),
            });
        }
        for (i, input) in raw.into_iter().enumerate() {
            let options = options.clone();
            let label = match &input {
                FileOrFileLike::File(path) => label_for(path),
                FileOrFileLike::FileLike(_) => format!("from_raw[{i}]"),
            };
            rebuild = rebuild.carve(CarveInput::from_fn(label, move || {
                let reader = Interruptible(input.into_reader(raised)?, raised);
                CarvedEvtx::with_options(reader, options)
            }));
        }
        let result = match dir {
            Some(dir) => rebuild.write_to(&dir).map(|report| (report, Vec::new())),
            None => rebuild.write_to_memory().map(|out| (out.report, out.files)),
        };
        // A failed Python callback can look like a bad sector to the carver.
        if let Some(error) = raised.take() {
            return Err(error);
        }
        Ok(result)
    })?;
    output(py, result, &filenames)
}

fn output<'py>(
    py: Python<'py>,
    result: Result<(RebuildReport, Vec<MemoryFile>), RebuildError>,
    filenames: &[(String, PathBuf)],
) -> PyResult<Output<'py>> {
    let (report, files, error) = match result {
        Ok((report, files)) => (report, files, None),
        Err(error) => {
            let exception = match &error.kind {
                RebuildErrorKind::CreateDir { path, source }
                | RebuildErrorKind::Write { path, source } => py_err_from_path_io_err(path, source),
                RebuildErrorKind::OpenInput { input, source }
                | RebuildErrorKind::ReadInput { input, source, .. } => {
                    let path = filenames
                        .iter()
                        .find(|(label, _)| label == input)
                        .map_or_else(|| Path::new(input), |(_, path)| path.as_path());
                    py_err_from_path_io_err(path, source)
                }
                _ => PyOSError::new_err(error_message(&error)),
            };
            (*error.report, error.files, Some(exception))
        }
    };
    // Use the crate's serializer, including its computed fields and timestamp format.
    let json = py
        .detach(move || serde_json::to_string(&report))
        .map_err(|err| PyRuntimeError::new_err(err.to_string()))?;
    let report = py
        .import("json")?
        .call_method1("loads", (json,))?
        .cast_into::<PyDict>()?;
    let contents = PyDict::new(py);
    for file in files {
        contents.set_item(file.file_name, PyBytes::new(py, &file.bytes))?;
    }
    if let Some(error) = error {
        error.value(py).setattr("report", report)?;
        error.value(py).setattr("files", contents)?;
        return Err(error);
    }
    Ok((report, contents))
}
