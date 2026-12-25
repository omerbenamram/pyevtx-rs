//! Keep the carver available for inspection after the iterator takes the parser.

use std::io::{self, Read, Seek, SeekFrom};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{
    Arc, Mutex, MutexGuard, PoisonError, RwLock, RwLockWriteGuard, TryLockError, Weak,
};

use evtx_rs::carve::{
    CarveOptions, CarvedEvtx, ChunkOrigin, DefinitionSite, LoneRecord, LoneTemplate, MatchedBy,
    TemplateOrigin,
};
use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;

use crate::file_like::{Raised, ReadSeek};
use crate::records::write_timestamp;

// Only Reader owns the source. Keeping a parser for its report must not keep
// a file open or a Python file-like object alive once the iterator is gone.
struct Source {
    file: Mutex<Box<dyn ReadSeek>>,
    scanning: AtomicBool,
    raised: Raised,
}

impl Source {
    fn file(&self) -> MutexGuard<'_, Box<dyn ReadSeek>> {
        self.file.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

struct Interruptible(Weak<Source>);

impl Interruptible {
    fn source(&self) -> io::Result<Arc<Source>> {
        self.0
            .upgrade()
            .ok_or_else(|| io::Error::other("carved source was closed"))
    }
}

impl Read for Interruptible {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let source = self.source()?;
        if source.scanning.load(Ordering::Relaxed) {
            source.raised.check_signals()?;
        }
        let mut file = source.file();
        file.read(buf)
    }
}

impl Seek for Interruptible {
    fn seek(&mut self, pos: SeekFrom) -> io::Result<u64> {
        self.source()?.file().seek(pos)
    }
}

type Carver = CarvedEvtx<Interruptible>;

pub(crate) struct Carved {
    pub(crate) chunk_offsets: Vec<u64>,
    pub(crate) unreadable_bytes: u64,
    carver: Arc<RwLock<Carver>>,
}

impl Carved {
    pub(crate) fn scan(
        py: Python<'_>,
        file: Box<dyn ReadSeek>,
        raised: &Raised,
        options: CarveOptions,
    ) -> PyResult<(Self, Box<dyn ReadSeek>)> {
        let source = Arc::new(Source {
            file: Mutex::new(file),
            scanning: AtomicBool::new(true),
            raised: raised.clone(),
        });
        let input = Interruptible(Arc::downgrade(&source));
        let carver = py.detach(|| CarvedEvtx::with_options(input, options));
        source.scanning.store(false, Ordering::Relaxed);
        // What read() raised, even if the scan skipped past it as past a bad sector.
        if let Some(error) = raised.take() {
            return Err(error);
        }
        let carver = carver?;
        let found = Self {
            chunk_offsets: carver.chunk_offsets().to_vec(),
            unreadable_bytes: carver.unreadable_bytes(),
            carver: Arc::new(RwLock::new(carver)),
        };
        let reader = Reader {
            carver: found.carver.clone(),
            _source: source,
        };
        Ok((found, Box::new(reader)))
    }

    pub(crate) fn report(&self) -> PyResult<Report> {
        // Reports can run together. Never wait for a read, because a Python
        // file's read() can itself ask for a report, even from another thread.
        let carver = match self.carver.try_read() {
            Ok(guard) => guard,
            Err(TryLockError::Poisoned(err)) => err.into_inner(),
            Err(TryLockError::WouldBlock) => {
                return Err(PyRuntimeError::new_err(
                    "the carved source is in use, try again after reading",
                ))
            }
        };
        let losses = carver.lone_record_losses();
        Ok(Report {
            chunk_origins: carver.chunk_origins().map(Origin::from).collect(),
            lone_records: carver.lone_records().iter().map(Record::from).collect(),
            lone_record_losses: Losses {
                too_large: losses.too_large,
                unreadable: losses.unreadable,
                changed: losses.changed,
                unparsable: losses.unparsable,
                total: losses.total(),
            },
            template_manifests: carver
                .template_manifests()
                .iter()
                .map(|m| Manifest {
                    offset: m.offset,
                    size: m.size,
                    template_count: m.template_count,
                })
                .collect(),
            unreadable_bytes: self.unreadable_bytes,
            searches_stopped: carver.searches_stopped(),
        })
    }
}

// The iterator has the only reader. It can only wait on a report, which
// neither calls Python nor needs the GIL while it holds the lock.
struct Reader {
    carver: Arc<RwLock<Carver>>,
    _source: Arc<Source>,
}

impl Reader {
    fn carver(&self) -> RwLockWriteGuard<'_, Carver> {
        self.carver.write().unwrap_or_else(PoisonError::into_inner)
    }
}

impl Read for Reader {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        self.carver().read(buf)
    }
}

impl Seek for Reader {
    fn seek(&mut self, pos: SeekFrom) -> io::Result<u64> {
        self.carver().seek(pos)
    }
}

#[derive(IntoPyObject)]
pub(crate) struct Report {
    chunk_origins: Vec<Origin>,
    lone_records: Vec<Record>,
    lone_record_losses: Losses,
    template_manifests: Vec<Manifest>,
    unreadable_bytes: u64,
    searches_stopped: u64,
}

#[derive(IntoPyObject)]
struct Origin {
    kind: &'static str,
    offset: Option<u64>,
    extents: Vec<(u64, u64)>,
    compression: Option<Compression>,
    search_stopped: bool,
}

impl From<ChunkOrigin<'_>> for Origin {
    fn from(origin: ChunkOrigin<'_>) -> Self {
        let kind = match origin {
            ChunkOrigin::Carved(chunk) => {
                return Self {
                    kind: "carved",
                    offset: Some(chunk.offset),
                    extents: chunk.extents.iter().map(|r| (r.start, r.end)).collect(),
                    compression: chunk.compression.map(|c| Compression {
                        compressed_len: c.compressed_len,
                        cluster_size: c.cluster_size,
                    }),
                    search_stopped: chunk.search_stopped,
                }
            }
            ChunkOrigin::LoneRecords => "lone_records",
            _ => "unknown",
        };
        Self {
            kind,
            offset: None,
            extents: vec![],
            compression: None,
            search_stopped: false,
        }
    }
}

#[derive(IntoPyObject)]
struct Compression {
    compressed_len: u64,
    cluster_size: Option<u32>,
}

#[derive(IntoPyObject)]
struct Record {
    offset: u64,
    size: u32,
    event_record_id: u64,
    timestamp: String,
    chunk: Option<u64>,
    template: Template,
    nested_templates: Vec<Template>,
    has_synthetic_template: bool,
}

impl From<&LoneRecord> for Record {
    fn from(record: &LoneRecord) -> Self {
        let mut timestamp = String::new();
        write_timestamp(&mut timestamp, &record.timestamp);
        Self {
            offset: record.offset,
            size: record.size,
            event_record_id: record.event_record_id,
            timestamp,
            chunk: record.chunk,
            template: Template::from(&record.template),
            nested_templates: record.nested_templates.iter().map(Template::from).collect(),
            has_synthetic_template: record.has_synthetic_template(),
        }
    }
}

#[derive(IntoPyObject)]
struct Template {
    source: &'static str,
    offset: Option<u64>,
    guid: Option<String>,
    matched_by: Option<&'static str>,
}

impl From<&LoneTemplate> for Template {
    fn from(template: &LoneTemplate) -> Self {
        let mut matched_by = None;
        let (source, offset, guid) = match *template {
            LoneTemplate::Defined(DefinitionSite::InRecord) => ("in_record", None, None),
            LoneTemplate::Defined(DefinitionSite::LostChunk { offset }) => {
                ("lost_chunk", Some(offset), None)
            }
            LoneTemplate::Defined(DefinitionSite::CarvedChunk { offset }) => {
                ("carved_chunk", Some(offset), None)
            }
            LoneTemplate::Matched {
                ref origin,
                matched_by: how,
            } => {
                matched_by = Some(match how {
                    MatchedBy::Guid => "guid",
                    MatchedBy::IdAndValueTypes => "id_and_value_types",
                    _ => "unknown",
                });
                match origin {
                    TemplateOrigin::CarvedChunk { offset } => ("carved_chunk", Some(*offset), None),
                    TemplateOrigin::LoneRecord { offset } => ("lone_record", Some(*offset), None),
                    TemplateOrigin::WevtCache { guid } => {
                        ("wevt_cache", None, Some(guid.to_string()))
                    }
                    TemplateOrigin::Manifest { offset, guid } => {
                        ("manifest", Some(*offset), Some(guid.to_string()))
                    }
                    _ => ("unknown", None, None),
                }
            }
            LoneTemplate::Synthetic => ("synthetic", None, None),
            _ => ("unknown", None, None),
        };
        Self {
            source,
            offset,
            guid,
            matched_by,
        }
    }
}

#[derive(IntoPyObject)]
struct Losses {
    too_large: u64,
    unreadable: u64,
    changed: u64,
    unparsable: u64,
    total: u64,
}

#[derive(IntoPyObject)]
struct Manifest {
    offset: u64,
    size: u32,
    template_count: usize,
}
