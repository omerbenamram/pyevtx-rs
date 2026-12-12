#![allow(clippy::new_ret_no_self)]
#![deny(unused_must_use)]
#![cfg_attr(not(debug_assertions), deny(clippy::dbg_macro))]

mod carve;
mod doc;
mod file_like;
mod header;
mod parser;
mod pool;
mod py_err;
mod rebuild;
mod records;

#[cfg(feature = "wevt_templates")]
mod messages;
#[cfg(feature = "wevt_templates")]
mod wevt_cache;
#[cfg(feature = "wevt_templates")]
mod wevt_manifest;

use pyo3::prelude::*;
use pyo3_stub_gen::define_stub_info_gatherer;

#[pymodule(gil_used = false)]
#[pyo3(name = "_native")]
fn evtx(_py: Python<'_>, m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(rebuild::rebuild, m)?)?;
    m.add_function(wrap_pyfunction!(rebuild::rebuild_to_memory, m)?)?;
    m.add_class::<crate::parser::PyEvtxParser>()?;
    m.add_class::<crate::records::PyRecordsIterator>()?;
    m.add_class::<crate::header::PyFileHeader>()?;
    m.add_class::<crate::header::PyChunkHeader>()?;
    #[cfg(feature = "wevt_templates")]
    m.add_class::<crate::wevt_cache::PyWevtCache>()?;
    #[cfg(feature = "wevt_templates")]
    m.add_class::<crate::messages::PyMessageCatalog>()?;
    #[cfg(feature = "wevt_templates")]
    {
        m.add_class::<crate::wevt_manifest::PyWevtManifest>()?;
        m.add_class::<crate::wevt_manifest::PyWevtProvider>()?;
        m.add_class::<crate::wevt_manifest::PyWevtEvent>()?;
        m.add_class::<crate::wevt_manifest::PyWevtTemplate>()?;
        m.add_class::<crate::wevt_manifest::PyWevtTemplateItem>()?;
    }
    Ok(())
}

define_stub_info_gatherer!(stub_info);
