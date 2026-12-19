//! The Rust port of `log.py`.
//!
//! The three exported queries (`quiet`, `get_sink`, `capture_sink`) keep their
//! recorded signatures. The rest of the module -- the three writers, the rule,
//! elapsed, the sink setters and the three environment readers -- lives here as
//! plain Rust so a lifted program never has to import `log.py`.
//!
//! A sink is a callable taking one already-formatted line; none of the three
//! Python bindings above can receive one through JSON, so `get_sink` and
//! `capture_sink` keep reporting `None` there, as the bridge always did.

#![forbid(unsafe_code)]

use std::cell::RefCell;
use std::io::{IsTerminal, Write};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Instant;

const ENV_PREFIX: &str = "ZC_";

const NOTED: &str = "note";
const WARNED: &str = "warn";
const FAILED: &str = "error";

/// `log.py`'s `_quiet`: notes dropped, warnings and errors unaffected.
static QUIET: AtomicBool = AtomicBool::new(false);

/// `log.py`'s `_lock`: one stderr write at a time.
static LOCK: Mutex<()> = Mutex::new(());

/// `log.py`'s `_started`: the moment the module loaded.
static STARTED: OnceLock<Instant> = OnceLock::new();

/// A callable taking one already-formatted line, as `set_sink` installs.
pub type Sink = Arc<dyn Fn(&str) + Send + Sync + 'static>;

thread_local! {
    /// `log.py`'s `_local.sink`: this thread's sink, unset until one is installed.
    static SINK: RefCell<Option<Sink>> = const { RefCell::new(None) };
}

fn started() -> Instant {
    *STARTED.get_or_init(Instant::now)
}

/// `log.py`'s `_COLOUR`: colours only when stderr is a terminal and `NO_COLOR`
/// is unset.
fn colour() -> bool {
    static COLOUR: OnceLock<bool> = OnceLock::new();
    *COLOUR
        .get_or_init(|| std::io::stderr().is_terminal() && std::env::var_os("NO_COLOR").is_none())
}

fn tag(level: &str) -> (&'static str, &'static str) {
    match level {
        NOTED => ("  ..", "\x1b[90m"),
        WARNED => ("  !!", "\x1b[33m"),
        FAILED => ("  XX", "\x1b[31m"),
        _ => ("  ..", ""),
    }
}

fn current_sink() -> Option<Sink> {
    SINK.with(|slot| slot.borrow().clone())
}

fn emit(level: &str, prefix: &str, colour_code: &str, message: &str) {
    if QUIET.load(Ordering::Relaxed) && level == NOTED {
        return;
    }
    let guard = LOCK.lock().unwrap_or_else(|error| error.into_inner());
    let line = if colour() && !colour_code.is_empty() {
        format!("{colour_code}{prefix}\x1b[0m {message}\n")
    } else {
        format!("{prefix} {message}\n")
    };
    let mut err = std::io::stderr().lock();
    let _ = err.write_all(line.as_bytes());
    let _ = err.flush();
    drop(guard);
}

fn route(level: &str, message: &str) {
    let (prefix, colour_code) = tag(level);
    if let Some(sink) = current_sink() {
        // A job's log keeps everything, including notes; `--quiet` is about the
        // terminal, not the captured log.
        sink(&format!("{prefix} {message}"));
        return;
    }
    emit(level, prefix, colour_code, message);
}

/// Port of `set_quiet` (`log.py:56`).
pub fn set_quiet(on: bool) {
    QUIET.store(on, Ordering::Relaxed);
}

/// Port of `quiet` (`log.py:62`).
pub fn quiet() -> Result<bool, String> {
    Ok(QUIET.load(Ordering::Relaxed))
}

/// Port of `say` (`log.py:77`).
pub fn say(message: &str) {
    route(NOTED, message);
}

/// Port of `rule` (`log.py:89`).
///
/// `title` defaults to `""` in the source.
pub fn rule(title: &str) {
    if QUIET.load(Ordering::Relaxed) {
        return;
    }
    if !title.is_empty() {
        let dashes = 58usize.saturating_sub(title.chars().count());
        route(NOTED, &format!("-- {title} {}", "-".repeat(dashes)));
    } else {
        let guard = LOCK.lock().unwrap_or_else(|error| error.into_inner());
        let mut err = std::io::stderr().lock();
        let _ = err.write_all(b"\n");
        let _ = err.flush();
        drop(guard);
    }
}

/// Port of `elapsed` (`log.py:106`).
pub fn elapsed() -> String {
    let seconds = Instant::now().duration_since(started()).as_secs();
    if seconds < 60 {
        return format!("{seconds}s");
    }
    if seconds < 3600 {
        return format!("{}m{:02}s", seconds / 60, seconds % 60);
    }
    format!("{}h{:02}m", seconds / 3600, (seconds % 3600) / 60)
}

/// Port of `set_sink` (`log.py:135`). Only the calling thread is affected.
pub fn set_sink(sink: Option<Sink>) {
    SINK.with(|slot| *slot.borrow_mut() = sink);
}

/// Port of `get_sink` (`log.py:144`).
pub fn get_sink() -> Result<serde_json::Value, String> {
    // A callable cannot cross as JSON; a bridge caller never installs one, so
    // the recorded answer is always None. Rust callers use `current_sink`.
    Ok(serde_json::Value::Null)
}

/// Port of `capture_sink` (`log.py:148`). Must be called on the parent thread.
pub fn capture_sink() -> Result<serde_json::Value, String> {
    Ok(serde_json::Value::Null)
}

/// The calling thread's sink, for a Rust caller that hands it to a thread it
/// spawns (the Rust counterpart of `capture_sink`).
pub fn captured_sink() -> Option<Sink> {
    current_sink()
}

/// Port of `using_sink` (`log.py:164`): installs `sink` for the lifetime of the
/// returned guard and restores whatever the thread had before.
pub struct SinkGuard {
    previous: Option<Sink>,
}

impl Drop for SinkGuard {
    fn drop(&mut self) {
        let previous = self.previous.take();
        SINK.with(|slot| *slot.borrow_mut() = previous);
    }
}

/// Port of `using_sink` (`log.py:164`).
pub fn using_sink(sink: Option<Sink>) -> SinkGuard {
    let previous = current_sink();
    SINK.with(|slot| *slot.borrow_mut() = sink);
    SinkGuard { previous }
}

/// Port of `note` (`log.py:191`).
pub fn note(message: &str) {
    route(NOTED, message);
}

/// Port of `warn` (`log.py:196`).
pub fn warn(message: &str) {
    route(WARNED, message);
}

/// Port of `error` (`log.py:201`).
pub fn error(message: &str) {
    route(FAILED, message);
}

/// Port of `env_int` (`log.py:208`).
pub fn env_int(name: &str, default: i64) -> i64 {
    let raw = std::env::var(format!("{ENV_PREFIX}{name}")).unwrap_or_default();
    let raw = raw.trim();
    if !raw.is_empty()
        && raw.chars().all(|ch| ch.is_ascii_digit())
        && let Ok(value) = raw.parse::<i64>()
        && value > 0
    {
        return value;
    }
    default
}

/// Port of `env_flag` (`log.py:219`).
///
/// `default` defaults to `false` in the source.
pub fn env_flag(name: &str, default: bool) -> bool {
    match std::env::var(format!("{ENV_PREFIX}{name}")) {
        Ok(raw) => matches!(
            raw.trim().to_lowercase().as_str(),
            "1" | "true" | "yes" | "on"
        ),
        Err(_) => default,
    }
}

/// Port of `env_path` (`log.py:227`).
///
/// `default` defaults to `""` in the source.
pub fn env_path(name: &str, default: &str) -> String {
    let raw = std::env::var(format!("{ENV_PREFIX}{name}")).unwrap_or_default();
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        default.to_string()
    } else {
        trimmed.to_string()
    }
}
