use kadasta_ciwg::{Handle, NaiveAos, SharedAos, Soa, corpus};
use std::alloc::{GlobalAlloc, Layout, System};
use std::hint::black_box;
use std::io::{Cursor, Read};
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};

// Requested Rust heap bytes, including collection spare capacity and dictionaries.
// System allocator metadata, stack/code and transient allocator-internal realloc
// copies are outside this counter; the parent also samples OS process memory.
struct Counting;
static LIVE: AtomicUsize = AtomicUsize::new(0);
static PEAK: AtomicUsize = AtomicUsize::new(0);
fn increase(bytes: usize) {
    let live = LIVE.fetch_add(bytes, Ordering::Relaxed) + bytes;
    PEAK.fetch_max(live, Ordering::Relaxed);
}
unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        // SAFETY: forward the caller's GlobalAlloc contract to System unchanged.
        let pointer = unsafe { System.alloc(layout) };
        if !pointer.is_null() {
            increase(layout.size());
        }
        pointer
    }
    unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
        // SAFETY: same allocation contract as the caller.
        let pointer = unsafe { System.alloc_zeroed(layout) };
        if !pointer.is_null() {
            increase(layout.size());
        }
        pointer
    }
    unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
        // SAFETY: pointer and layout are supplied by the GlobalAlloc caller.
        unsafe { System.dealloc(pointer, layout) };
        LIVE.fetch_sub(layout.size(), Ordering::Relaxed);
    }
    unsafe fn realloc(&self, pointer: *mut u8, layout: Layout, size: usize) -> *mut u8 {
        // SAFETY: forward pointer/layout/new-size without altering their contract.
        let result = unsafe { System.realloc(pointer, layout, size) };
        if !result.is_null() {
            if size >= layout.size() {
                increase(size - layout.size());
            } else {
                LIVE.fetch_sub(layout.size() - size, Ordering::Relaxed);
            }
        }
        result
    }
}
#[global_allocator]
static ALLOCATOR: Counting = Counting;

trait Document {
    fn traverse(&self) -> usize;
    fn digest(&self) -> u64;
    fn rename(&mut self, handle: Handle, name: &str) -> Result<(), &'static str>;
    fn compact(&mut self);
    fn dictionary_entries(&self) -> usize;
    fn overlay_entries(&self) -> usize {
        0
    }
}
macro_rules! document {
    ($kind:ty, $dictionary:expr) => {
        impl Document for $kind {
            fn traverse(&self) -> usize {
                <$kind>::traverse(self)
            }
            fn digest(&self) -> u64 {
                <$kind>::digest(self)
            }
            fn rename(&mut self, h: Handle, n: &str) -> Result<(), &'static str> {
                <$kind>::rename(self, h, n)
            }
            fn compact(&mut self) {
                <$kind>::compact(self)
            }
            fn dictionary_entries(&self) -> usize {
                $dictionary(self)
            }
        }
    };
}
document!(NaiveAos, |_: &NaiveAos| 0);
document!(SharedAos, |x: &SharedAos| x.dictionary_len());
impl Document for Soa {
    fn traverse(&self) -> usize {
        Soa::traverse(self)
    }
    fn digest(&self) -> u64 {
        Soa::digest(self)
    }
    fn rename(&mut self, h: Handle, n: &str) -> Result<(), &'static str> {
        Soa::rename(self, h, n)
    }
    fn compact(&mut self) {
        Soa::compact(self)
    }
    fn dictionary_entries(&self) -> usize {
        self.dictionary_len()
    }
    fn overlay_entries(&self) -> usize {
        self.overlay_len()
    }
}

struct Config {
    backend: String,
    shape: String,
    nodes: usize,
    iterations: usize,
    hold_ms: u64,
    file: Option<PathBuf>,
}
fn config() -> Result<Config, String> {
    let mut result = Config {
        backend: "ciwg".into(),
        shape: "repeated".into(),
        nodes: 10_000,
        iterations: 64,
        hold_ms: 80,
        file: None,
    };
    for argument in std::env::args().skip(1) {
        let (key, value) = argument
            .split_once('=')
            .ok_or("arguments must use --key=value")?;
        match key {
            "--backend" => result.backend = value.into(),
            "--corpus" => result.shape = value.into(),
            "--nodes" => result.nodes = value.parse().map_err(|_| "invalid node count")?,
            "--iterations" => {
                result.iterations = value.parse().map_err(|_| "invalid iterations")?
            }
            "--hold-ms" => result.hold_ms = value.parse().map_err(|_| "invalid hold")?,
            "--corpus-file" => result.file = Some(value.into()),
            _ => return Err(format!("unknown argument: {key}")),
        }
    }
    if !["owned", "aos", "ciwg"].contains(&result.backend.as_str()) {
        return Err("unknown backend".into());
    }
    if ![
        "repeated",
        "unique",
        "deep",
        "article-table",
        "unique-mutation",
    ]
    .contains(&result.shape.as_str())
    {
        return Err("unknown corpus".into());
    }
    if !(1..=100_000).contains(&result.nodes)
        || !(16..=256).contains(&result.iterations)
        || result.hold_ms > 1000
    {
        return Err("parameters outside bounded prototype limits".into());
    }
    Ok(result)
}
fn read_corpus(path: &std::path::Path) -> Result<Vec<kadasta_ciwg::CorpusNode>, String> {
    if std::fs::metadata(path).map_err(|e| e.to_string())?.len() > 32 * 1024 * 1024 {
        return Err("snapshot exceeds 32 MiB".into());
    }
    let data = std::fs::read(path).map_err(|e| e.to_string())?;
    let mut input = Cursor::new(data.as_slice());
    let mut magic = [0; 7];
    input.read_exact(&mut magic).map_err(|e| e.to_string())?;
    if &magic != b"CIWG01\n" {
        return Err("invalid snapshot format".into());
    }
    fn number(input: &mut Cursor<&[u8]>) -> Result<u32, String> {
        let mut value = [0; 4];
        input.read_exact(&mut value).map_err(|e| e.to_string())?;
        Ok(u32::from_le_bytes(value))
    }
    fn string(input: &mut Cursor<&[u8]>) -> Result<String, String> {
        let count = number(input)? as usize;
        if count > 1_048_576 {
            return Err("snapshot string exceeds bound".into());
        }
        let mut value = vec![0; count];
        input.read_exact(&mut value).map_err(|e| e.to_string())?;
        String::from_utf8(value).map_err(|e| e.to_string())
    }
    let count = number(&mut input)? as usize;
    if !(1..=100_000).contains(&count) {
        return Err("snapshot node count outside bound".into());
    }
    let mut result = Vec::with_capacity(count);
    for index in 0..count {
        let parent = number(&mut input)?;
        if (index == 0 && parent != u32::MAX) || (index > 0 && parent as usize >= index) {
            return Err("snapshot is not a rooted ordered tree".into());
        }
        result.push(kadasta_ciwg::CorpusNode {
            name: string(&mut input)?,
            text: string(&mut input)?,
            parent: if parent == u32::MAX {
                None
            } else {
                Some(parent as usize)
            },
        });
    }
    if input.position() != data.len() as u64 {
        return Err("trailing snapshot bytes".into());
    }
    Ok(result)
}
fn quantile(samples: &mut [Duration], numerator: usize) -> u128 {
    samples.sort_unstable();
    let rank = (samples.len() * numerator).div_ceil(100).saturating_sub(1);
    samples[rank.min(samples.len() - 1)].as_nanos()
}
fn benchmark<D: Document>(config: &Config, build: impl FnOnce(&[kadasta_ciwg::CorpusNode]) -> D) {
    // Allocate instrumentation before taking the representation baseline.
    let mut reads = Vec::with_capacity(config.iterations);
    let mut digests = Vec::with_capacity(config.iterations);
    let mut hot_digests = Vec::with_capacity(config.iterations);
    let mut mutations = Vec::with_capacity(config.iterations);
    let mut compactions = Vec::with_capacity(3);
    let baseline = LIVE.load(Ordering::Relaxed);
    PEAK.store(baseline, Ordering::Relaxed);
    let build_start = Instant::now();
    let input = match &config.file {
        Some(path) => read_corpus(path).expect("valid owned snapshot"),
        None => {
            assert!(
                ["repeated", "unique", "deep"].contains(&config.shape.as_str()),
                "fixture requires --corpus-file"
            );
            corpus(&config.shape, config.nodes)
        }
    };
    let nodes = input.len();
    let input_bytes = LIVE.load(Ordering::Relaxed) - baseline;
    let mut document = build(&input);
    drop(input);
    let build_ns = build_start.elapsed().as_nanos();
    let retained = LIVE.load(Ordering::Relaxed) - baseline;
    let construction_peak = PEAK.load(Ordering::Relaxed) - baseline;
    assert_eq!(document.traverse(), nodes, "unreachable nodes");
    let initial_digest = document.digest();
    // The parent's coarse process-memory samples include this quiescent interval.
    std::thread::sleep(Duration::from_millis(config.hold_ms));
    for _ in 0..4 {
        black_box(document.traverse());
        black_box(document.digest());
    }
    PEAK.store(LIVE.load(Ordering::Relaxed), Ordering::Relaxed);
    for _ in 0..config.iterations {
        let start = Instant::now();
        assert_eq!(black_box(document.traverse()), nodes);
        reads.push(start.elapsed());
        let start = Instant::now();
        assert_eq!(black_box(document.digest()), initial_digest);
        digests.push(start.elapsed());
    }
    let read_peak = PEAK.load(Ordering::Relaxed) - baseline;
    PEAK.store(LIVE.load(Ordering::Relaxed), Ordering::Relaxed);
    let names = [
        "mutation-alpha",
        "mutation-beta",
        "mutation-gamma",
        "mutation-delta",
    ];
    for index in 0..config.iterations {
        let handle = Handle {
            document: 1,
            slot: ((index * 37) % nodes) as u32,
            generation: 1,
        };
        let start = Instant::now();
        document
            .rename(handle, names[index % names.len()])
            .expect("valid synthetic handle");
        mutations.push(start.elapsed());
    }
    let mutated_digest = document.digest();
    let overlay_entries = document.overlay_entries();
    let live_mutated = LIVE.load(Ordering::Relaxed) - baseline;
    let mutation_peak = PEAK.load(Ordering::Relaxed) - baseline;
    for _ in 0..config.iterations {
        let start = Instant::now();
        assert_eq!(black_box(document.digest()), mutated_digest);
        hot_digests.push(start.elapsed());
    }
    PEAK.store(LIVE.load(Ordering::Relaxed), Ordering::Relaxed);
    for _ in 0..3 {
        let start = Instant::now();
        document.compact();
        compactions.push(start.elapsed());
        assert_eq!(document.traverse(), nodes, "compaction lost nodes");
        assert_eq!(
            document.digest(),
            mutated_digest,
            "compaction changed semantics"
        );
    }
    let compact_peak = PEAK.load(Ordering::Relaxed) - baseline;
    let live_compacted = LIVE.load(Ordering::Relaxed) - baseline;
    let dictionary_entries = document.dictionary_entries();
    drop(document);
    let remaining_after_drop = LIVE.load(Ordering::Relaxed).saturating_sub(baseline);
    let read_p50 = quantile(&mut reads, 50);
    let read_p95 = quantile(&mut reads, 95);
    let digest_p50 = quantile(&mut digests, 50);
    let digest_p95 = quantile(&mut digests, 95);
    let hot_digest_p95 = quantile(&mut hot_digests, 95);
    let mutation_p50 = quantile(&mut mutations, 50);
    let mutation_p95 = quantile(&mut mutations, 95);
    let compaction_p50 = quantile(&mut compactions, 50);
    let compaction_p95 = quantile(&mut compactions, 95);
    println!(
        concat!(
            "{{\"schema\":\"kadasta.ciwg-bench/1\",\"backend\":\"{}\",\"corpus\":\"{}\",",
            "\"nodes\":{},\"iterations\":{},\"initial_digest\":{},\"mutated_digest\":{},",
            "\"requested_live_bytes\":{},\"input_bytes\":{},\"construction_peak_bytes\":{},",
            "\"read_peak_bytes\":{},\"mutation_peak_bytes\":{},\"compaction_peak_bytes\":{},",
            "\"live_mutated_bytes\":{},\"live_compacted_bytes\":{},\"remaining_after_drop_bytes\":{},",
            "\"dictionary_entries\":{},\"overlay_entries_before_compaction\":{},\"build_ns\":{},",
            "\"read_p50_ns\":{},\"read_p95_ns\":{},\"digest_p50_ns\":{},\"digest_p95_ns\":{},\"hot_digest_p95_ns\":{},",
            "\"mutation_p50_ns\":{},\"mutation_p95_ns\":{},\"compaction_p50_ns\":{},\"compaction_p95_ns\":{}}}"
        ),
        config.backend,
        config.shape,
        nodes,
        config.iterations,
        initial_digest,
        mutated_digest,
        retained,
        input_bytes,
        construction_peak,
        read_peak,
        mutation_peak,
        compact_peak,
        live_mutated,
        live_compacted,
        remaining_after_drop,
        dictionary_entries,
        overlay_entries,
        build_ns,
        read_p50,
        read_p95,
        digest_p50,
        digest_p95,
        hot_digest_p95,
        mutation_p50,
        mutation_p95,
        compaction_p50,
        compaction_p95
    );
}
fn main() {
    let config = match config() {
        Ok(value) => value,
        Err(error) => {
            eprintln!("{error}");
            std::process::exit(2)
        }
    };
    match config.backend.as_str() {
        "owned" => benchmark(&config, NaiveAos::from_corpus),
        "aos" => benchmark(&config, SharedAos::from_corpus),
        "ciwg" => benchmark(&config, Soa::from_corpus),
        _ => unreachable!(),
    }
}
