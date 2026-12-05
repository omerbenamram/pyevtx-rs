//! Event messages from provider binaries copied off a Windows system, as Event Viewer shows them.

#![cfg(feature = "wevt_templates")]

use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};

use pyo3::exceptions::{PyTypeError, PyUserWarning};
use pyo3::prelude::*;
use pyo3::sync::MutexExt;
use pyo3_stub_gen::derive::*;

use evtx_rs::wevt_templates::messages::{MessageCatalog, MessageCatalogError};

use crate::file_like::{path_from_pyany, required_path};
use crate::py_err::py_err_from_message_catalog_error;

#[gen_stub_pyclass(module = "evtx._native")]
#[pyclass(module = "evtx", name = "MessageCatalog", frozen)]
/// The event messages of provider binaries copied off a Windows system, such as a copy of
/// `C:\Windows\System32` with its `en-US` folder: the `WEVT_TEMPLATE` manifests of the binaries
/// and the `RT_MESSAGETABLE` strings of the binaries and their `.mui` files.
///
/// Pass it to `PyEvtxParser(..., messages=catalog)`, and each record whose provider is in the
/// catalog gets a `RenderingInfo` element with its message and its level, task, opcode and
/// keyword names, as Event Viewer shows them. A record that an `.MTA` file (`mta=`) already
/// gives one keeps that.
///
/// `MessageCatalog()` is empty. Fill it with `add_path()` and the other `add_` methods, or
/// build one with `MessageCatalog.from_directory()`. A parser that has the catalog keeps the
/// catalog as it was then: what is added later reaches only the parsers created after. So
/// adding to a catalog that a parser still has copies the catalog first: fill it before use.
///
/// Example:
///     >>> catalog = MessageCatalog.from_directory("System32")
///     >>> for record in PyEvtxParser("Security.evtx", messages=catalog).records_json():
///     ...     print(json.loads(record["data"])["Event"]["RenderingInfo"]["Message"])
pub struct PyMessageCatalog {
    /// Copied on write: a parser holds the `Arc` it was given.
    inner: Mutex<Arc<MessageCatalog>>,
}

impl PyMessageCatalog {
    fn wrap(catalog: MessageCatalog) -> Self {
        PyMessageCatalog {
            inner: Mutex::new(Arc::new(catalog)),
        }
    }

    /// The catalog as it is now, without waiting for an `add_` that runs on another thread
    /// while holding the GIL (or, without the GIL, an attached thread state).
    pub(crate) fn snapshot(&self, py: Python<'_>) -> Arc<MessageCatalog> {
        self.inner
            .lock_py_attached(py)
            .unwrap_or_else(PoisonError::into_inner)
            .clone()
    }

    /// Changes the catalog with `change`, detached from Python, which a catalog of a System32
    /// copy takes seconds for. Changes from other threads wait for this one.
    fn change<T: Send>(
        &self,
        py: Python<'_>,
        change: impl FnOnce(&mut MessageCatalog) -> Result<T, MessageCatalogError> + Send,
    ) -> PyResult<T> {
        py.detach(|| {
            let mut guard: MutexGuard<'_, Arc<MessageCatalog>> =
                self.inner.lock().unwrap_or_else(PoisonError::into_inner);
            change(Arc::make_mut(&mut guard))
        })
        .map_err(py_err_from_message_catalog_error)
    }
}

#[gen_stub_pymethods]
#[pymethods]
impl PyMessageCatalog {
    #[new]
    fn new() -> Self {
        Self::wrap(MessageCatalog::new())
    }

    #[staticmethod]
    #[pyo3(signature = (path, locale=None))]
    /// from_directory(path, locale=None)
    /// --
    ///
    /// A catalog of a copy of a Windows binaries folder, such as `C:\Windows\System32`, as
    /// `add_path()` reads a folder.
    fn from_directory(
        py: Python<'_>,
        path: Py<PyAny>,
        locale: Option<String>,
    ) -> PyResult<PyMessageCatalog> {
        let path = required_path(path.bind(py), "path")?;
        catalog_from_directory(py, &path, locale.as_deref()).map(Self::wrap)
    }

    #[pyo3(signature = (path, locale=None))]
    /// add_path(self, path, locale=None)
    /// --
    ///
    /// Adds a folder of binaries, or a single binary.
    ///
    /// Every `.dll`, `.exe` and `.sys` file under a folder, in its subfolders too, that has a
    /// `WEVT_TEMPLATE` manifest adds its providers. Their strings come from the `.mui` file of
    /// the same name in the `locale` subfolder next to the binary (`en-US` when `locale` is
    /// `None`), and from the binary's own message tables. `msobjs.dll`, or its `.mui` file, is
    /// added as a parameter file (see `add_parameter_file()`). Files that aren't binaries, or
    /// whose resources don't parse, are skipped. A provider already in the catalog keeps its
    /// strings.
    ///
    /// A single binary is added the same way, with any name, and its `.mui` file comes from
    /// the `locale` folder next to it.
    ///
    /// Raises `FileNotFoundError` when `path` doesn't exist, `OSError` when it can't be read,
    /// and `ValueError` when a binary given on its own doesn't parse.
    fn add_path(&self, py: Python<'_>, path: Py<PyAny>, locale: Option<String>) -> PyResult<()> {
        let path = required_path(path.bind(py), "path")?;
        self.change(py, |catalog| catalog.add_path(&path, locale.as_deref()))
    }

    #[pyo3(signature = (resource_file, message_files=None))]
    /// add_provider_files(self, resource_file, message_files=None)
    /// --
    ///
    /// Adds the manifest providers of `resource_file`, the path of a binary with a
    /// `WEVT_TEMPLATE` resource, with strings from its own message table and from
    /// `message_files`, a list of paths of binaries (such as its `.mui` files) whose strings
    /// come first. Returns how many providers it added: a provider already in the catalog
    /// keeps its strings, unless it has none.
    ///
    /// Raises `OSError` when a file can't be read (`FileNotFoundError` when it is missing),
    /// and `ValueError` when `resource_file` doesn't parse. A message file whose strings don't
    /// parse is skipped.
    fn add_provider_files(
        &self,
        py: Python<'_>,
        resource_file: Py<PyAny>,
        #[gen_stub(override_type(type_repr = "typing.Optional[typing.Sequence[typing.Any]]", imports = ("typing")))]
        message_files: Option<Vec<Py<PyAny>>>,
    ) -> PyResult<usize> {
        let resource_file = required_path(resource_file.bind(py), "resource_file")?;
        let message_files = paths(py, &message_files.unwrap_or_default(), "message_files")?;
        self.change(py, |catalog| {
            let resource_file = read(&resource_file)?;
            let message_files = read_all(&message_files)?;
            let message_files: Vec<&[u8]> = message_files.iter().map(Vec::as_slice).collect();
            catalog.add_provider_files(&resource_file, &message_files)
        })
    }

    /// add_classic_source(self, name, message_files)
    /// --
    ///
    /// Adds a classic event source: an event log provider without a manifest, matched by the
    /// `Name` of a record's `Provider`, in any case. `message_files` is a list of paths of the
    /// binaries with its strings (its `EventMessageFile`s). Its events' message ids are
    /// `(Qualifiers << 16) | EventID`.
    ///
    /// Raises `OSError` when a file can't be read (`FileNotFoundError` when it is missing). A
    /// message file whose strings don't parse is skipped.
    fn add_classic_source(
        &self,
        py: Python<'_>,
        name: String,
        #[gen_stub(override_type(type_repr = "typing.Sequence[typing.Any]", imports = ("typing")))]
        message_files: Vec<Py<PyAny>>,
    ) -> PyResult<()> {
        let message_files = paths(py, &message_files, "message_files")?;
        self.change(py, |catalog| {
            let message_files = read_all(&message_files)?;
            let message_files: Vec<&[u8]> = message_files.iter().map(Vec::as_slice).collect();
            catalog.add_classic_source(&name, &message_files);
            Ok(())
        })
    }

    /// add_parameter_file(self, path)
    /// --
    ///
    /// Adds a parameter message file, a binary whose strings replace `%%<id>` in messages and
    /// event data, as `msobjs.dll` does for the Security log (Windows' `ParameterMessageFile`).
    ///
    /// Raises `OSError` when the file can't be read (`FileNotFoundError` when it is missing),
    /// and `ValueError` when its strings don't parse.
    fn add_parameter_file(&self, py: Python<'_>, path: Py<PyAny>) -> PyResult<()> {
        let path = required_path(path.bind(py), "path")?;
        self.change(py, |catalog| catalog.add_parameter_file(&read(&path)?))
    }

    /// The number of manifest providers and classic event sources in the catalog.
    #[getter]
    fn provider_count(&self, py: Python<'_>) -> usize {
        self.snapshot(py).provider_count()
    }

    fn __repr__(&self, py: Python<'_>) -> String {
        format!("MessageCatalog(provider_count={})", self.provider_count(py))
    }
}

/// The catalog of the folder or binary `path`, read detached from Python.
fn catalog_from_directory(
    py: Python<'_>,
    path: &Path,
    locale: Option<&str>,
) -> PyResult<MessageCatalog> {
    py.detach(|| MessageCatalog::from_directory(path, locale))
        .map_err(py_err_from_message_catalog_error)
}

/// The paths of `files`, a list of them, which the argument `name` is.
fn paths(py: Python<'_>, files: &[Py<PyAny>], name: &str) -> PyResult<Vec<PathBuf>> {
    files
        .iter()
        .map(|file| required_path(file.bind(py), name))
        .collect::<PyResult<_>>()
        .map_err(|e| {
            if e.is_instance_of::<PyTypeError>(py) {
                PyTypeError::new_err(format!(
                    "{name} must be a list of paths (str, bytes or os.PathLike)"
                ))
            } else {
                e
            }
        })
}

fn read(path: &Path) -> Result<Vec<u8>, MessageCatalogError> {
    std::fs::read(path).map_err(|source| MessageCatalogError::Io {
        path: path.to_path_buf(),
        source,
    })
}

fn read_all(paths: &[PathBuf]) -> Result<Vec<Vec<u8>>, MessageCatalogError> {
    paths.iter().map(|path| read(path)).collect()
}

/// The catalog that the `messages` argument of `PyEvtxParser` is: a `MessageCatalog`, or the
/// path of a folder or binary, read as `MessageCatalog.from_directory(path)` reads it. A path
/// that gives no providers emits a `UserWarning`, since it is likely the wrong folder.
pub(crate) fn message_catalog_from_pyobject(
    obj: &Bound<'_, PyAny>,
) -> PyResult<Arc<MessageCatalog>> {
    let py = obj.py();
    if let Ok(catalog) = obj.cast::<PyMessageCatalog>() {
        return Ok(catalog.get().snapshot(py));
    }
    let Some(path) = path_from_pyany(obj)? else {
        return Err(PyTypeError::new_err(
            "messages must be a MessageCatalog or a path (str, bytes or os.PathLike)",
        ));
    };
    let catalog = catalog_from_directory(py, &path, None)?;
    if catalog.provider_count() == 0 {
        let message = format!(
            "found no event providers in `{}`: no record gets a message",
            path.display()
        );
        PyErr::warn(
            py,
            &py.get_type::<PyUserWarning>(),
            &std::ffi::CString::new(message).unwrap_or_default(),
            1,
        )?;
    }
    Ok(Arc::new(catalog))
}
