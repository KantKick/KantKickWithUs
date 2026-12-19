//! The Rust port of `batch.py`.
//!
//! Exports: `read_apps`, `human`, `bar`, `render_table`, `outcome_for`, `summarise`.
//! Widgets use the kept Python `jobs.Job` / `batch.Outcome` objects: job values arrive as
//! recorder object markers and are read through their fields, with the dataclass defaults applied.

#![forbid(unsafe_code)]

mod pinned;

use serde_json::{Map, Value, json};
use std::collections::HashSet;
use std::io::Read;

const FAILURE_LOG_LINES: i64 = 12;
const STATE_WIDTH: i64 = 9;

const QUEUED: &str = "queued";
const RUNNING: &str = "running";
const DONE: &str = "done";
const FAILED: &str = "failed";
const CANCELLED: &str = "cancelled";
/// Python raises MemoryError for a string this large; refusing it keeps the same failure.
const MAX_ALLOC: i64 = 10_000_000_000_000;
const PY_SSIZE_LIMIT: f64 = 9_223_372_036_854_775_808.0; // recorded-literal: 2^63, the first repeat count too big for Python's string repeat
const NOT_DONE: f64 = 0.99;

/// Port of `read_apps` (`batch.py:62`).
pub fn read_apps(path: String) -> Result<Vec<String>, String> {
    let (text, origin) = if path == "-" {
        let mut text = String::new();
        std::io::stdin()
            .read_to_string(&mut text)
            .map_err(|e| format!("SystemExit: cannot read standard input: {e}"))?;
        (text, "standard input".to_string())
    } else {
        let p = py_path_str(&expand_user(&path));
        let bytes = std::fs::read(&p).map_err(|e| {
            format!(
                "SystemExit: cannot read the app list {}: {}",
                p,
                os_error_text(&e, &p)
            )
        })?;
        (String::from_utf8_lossy(&bytes).into_owned(), p.clone())
    };

    let mut out: Vec<String> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    for (index, raw) in py_splitlines(&text).into_iter().enumerate() {
        let number = index + 1;
        let mut line = py_strip(raw).to_string();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if line.contains(' ') {
            let head = line.split_once('#').map(|(head, _)| head).unwrap_or(&line);
            line = py_strip(head).to_string();
            if line.is_empty() {
                continue;
            }
        }
        let key = py_lower(&line);
        if seen.contains(&key) {
            let message = format!(
                "{}:{}: {} is already in the list; skipping it (two jobs writing one directory corrupts it)",
                origin,
                number,
                py_repr_str(&line)
            );
            log_warn(&message);
            continue;
        }
        seen.insert(key);
        out.push(line);
    }
    Ok(out)
}

fn log_warn(_message: &str) {
    // Warnings are diagnostic output only; the batch list is the result this
    // unit returns, so nothing in the port needs a Python log sink.
}

/// Port of `human` (`batch.py:530`).
pub fn human(count: i64) -> Result<String, String> {
    let step = 1024.0_f64;
    let mut value = (count.max(0)) as f64;
    for unit in ["B", "KiB", "MiB", "GiB", "TiB"] {
        if value < step || unit == "TiB" {
            return Ok(if unit == "B" {
                format!("{value:.0} {unit}")
            } else {
                format!("{value:.2} {unit}")
            });
        }
        value /= step;
    }
    Ok(format!("{value:.2} TiB"))
}

/// Port of `bar` (`batch.py:541`).
///
/// `width` defaults to `18` in the source.
pub fn bar(fraction: f64, width: i64) -> Result<String, String> {
    if fraction < 0.0 {
        let spin_chars = ['|', '/', '-', '\\'];
        let index = py_int(&json!(time_now() * 8.0))?.rem_euclid(4) as usize;
        let spin = spin_chars[index].to_string();
        return py_center(&spin, width);
    }
    // Python's `min(fraction, 1.0)` returns the `fraction` object itself when
    // it is already <= 1.0, so an integer fraction keeps integer arithmetic
    // (`int * int`) while a float fraction or a value clamped to 1.0 uses float
    // multiplication. The two raise different errors at the size limits.
    let int_fraction = fraction.fract() == 0.0 && (0.0..=1.0).contains(&fraction);
    let filled = if int_fraction {
        let count = (fraction as i128) * (width as i128);
        if count > i64::MAX as i128 {
            return Err("OverflowError: cannot fit 'int' into an index-sized integer".to_string());
        }
        if count > MAX_ALLOC as i128 {
            return Err("MemoryError: ".to_string());
        }
        count.clamp(i64::MIN as i128, i64::MAX as i128) as i64
    } else {
        let low = py_min(fraction, 1.0);
        let clamped = py_max(0.0, low);
        let product = clamped * width as f64;
        if product.trunc() >= PY_SSIZE_LIMIT {
            return Err("OverflowError: cannot fit 'int' into an index-sized integer".to_string());
        }
        let filled = product.trunc() as i64;
        if filled > MAX_ALLOC {
            return Err("MemoryError: ".to_string());
        }
        filled
    };
    let hashes = if filled > 0 {
        "#".repeat(filled as usize)
    } else {
        String::new()
    };
    let dashes_count = width.checked_sub(filled).unwrap_or(0);
    if dashes_count > MAX_ALLOC {
        return Err("MemoryError: ".to_string());
    }
    let dashes = if dashes_count > 0 {
        "-".repeat(dashes_count as usize)
    } else {
        String::new()
    };
    Ok(format!("{hashes}{dashes}"))
}

fn time_now() -> f64 {
    pinned::now_secs()
}

/// Port of `render_table` (`batch.py:560`).
pub fn render_table(jobs: Vec<Value>, width: i64) -> Result<String, String> {
    let _ = width;
    let jobs: Vec<Value> = jobs.into_iter().map(normalize).collect();
    let mut rows: Vec<String> = Vec::with_capacity(jobs.len());
    for job in &jobs {
        let state_word = state_word(job)?;
        let fraction = job_fraction(job)?;
        let bar_text = bar(fraction, 18)?;
        let title = job_title(job)?;
        let detail = job_detail(job)?;
        rows.push(format!("  {state_word}  {bar_text}  {title}  {detail}"));
    }
    let mut done_count: i64 = 0;
    for job in &jobs {
        let state = job_field(job, "state", json!(QUEUED))?;
        if !is_state(&state, QUEUED) && !is_state(&state, RUNNING) {
            done_count += 1;
        }
    }
    let header = format!("  {done_count}/{} finished", jobs.len());
    let mut lines = vec![header];
    lines.extend(rows);
    Ok(lines.join("\n"))
}

/// Port of `outcome_for` (`batch.py:689`).
pub fn outcome_for(job: Value, app: String) -> Result<Value, String> {
    let job = normalize(job);
    let payload = job_field(&job, "payload", json!({}))?;
    let appid = job_field(&job, "appid", json!(0))?;
    let state = job_field(&job, "state", json!(QUEUED))?;
    let done = job_field(&job, "done", json!(0))?;
    let result = job_field(&job, "result", json!(""))?;
    let error = job_field(&job, "error", json!(""))?;
    let log = job_field(&job, "log", json!([]))?;
    let seconds = job_seconds(&job)?;

    let name = py_str(&or_default(payload_or(&payload, "name")?, json!("")));
    let dest = py_str(&or_default(payload_or(&payload, "dest")?, json!("")));
    let depots = py_list(&or_default(payload_or(&payload, "depots")?, json!([])))?;
    let fix_state = py_str(&or_default(payload_or(&payload, "fix_state")?, json!("")));
    let fix_detail = py_str(&or_default(payload_or(&payload, "fix_detail")?, json!("")));
    let fix_reason = py_str(&or_default(payload_or(&payload, "fix_reason")?, json!("")));
    let detected = py_str(&or_default(payload_or(&payload, "detected")?, json!("")));
    let unpacked = py_list(&or_default(payload_or(&payload, "unpacked")?, json!([])))?;
    let emulated = py_list(&or_default(payload_or(&payload, "emulated")?, json!([])))?;
    let fixes_found = py_int(&or_default(payload_or(&payload, "fixes_found")?, json!(0)))?;
    let fixes_applied = py_list(&or_default(
        payload_or(&payload, "fixes_applied")?,
        json!([]),
    ))?;
    let fixes_reason = py_str(&or_default(
        payload_or(&payload, "fixes_reason")?,
        json!(""),
    ));

    let log_tail = if is_state(&state, DONE) {
        Vec::new()
    } else {
        let slice = py_slice_tail(&log, FAILURE_LOG_LINES)?;
        py_list(&slice)?
    };

    let mut attrs = Map::new();
    attrs.insert("app".to_string(), Value::String(app));
    attrs.insert("appid".to_string(), appid);
    attrs.insert("name".to_string(), Value::String(name));
    attrs.insert("state".to_string(), state);
    attrs.insert("dest".to_string(), Value::String(dest));
    attrs.insert("depots".to_string(), Value::Array(depots));
    attrs.insert("bytes_on_disk".to_string(), done);
    attrs.insert("seconds".to_string(), seconds);
    attrs.insert("detail".to_string(), result);
    attrs.insert("reason".to_string(), error);
    attrs.insert("log".to_string(), Value::Array(log_tail));
    attrs.insert("fix_state".to_string(), Value::String(fix_state));
    attrs.insert("fix_detail".to_string(), Value::String(fix_detail));
    attrs.insert("fix_reason".to_string(), Value::String(fix_reason));
    attrs.insert("detected".to_string(), Value::String(detected));
    attrs.insert("unpacked".to_string(), Value::Array(unpacked));
    attrs.insert("emulated".to_string(), Value::Array(emulated));
    attrs.insert("fixes_found".to_string(), json!(fixes_found));
    attrs.insert("fixes_applied".to_string(), Value::Array(fixes_applied));
    attrs.insert("fixes_reason".to_string(), Value::String(fixes_reason));

    let mut marker = Map::new();
    marker.insert("$object".to_string(), Value::String("Outcome".to_string()));
    marker.insert("attrs".to_string(), Value::Object(attrs));
    Ok(Value::Object(marker))
}

fn payload_or(payload: &Value, key: &str) -> Result<Value, String> {
    match payload {
        Value::Object(map) => {
            if let Some(Value::Array(pairs)) = map.get("$dict") {
                let mut found = None;
                for pair in pairs {
                    if let Some([k, v]) = pair.as_array().map(Vec::as_slice)
                        && k.as_str() == Some(key)
                    {
                        found = Some(v.clone());
                    }
                }
                return Ok(found.unwrap_or(Value::Null));
            }
            Ok(map.get(key).cloned().unwrap_or(Value::Null))
        }
        other => Err(format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(other)
        )),
    }
}

/// Port of `summarise` (`batch.py:721`).
pub fn summarise(outcomes: Vec<Value>) -> Result<Value, String> {
    let outcomes: Vec<Value> = outcomes.into_iter().map(normalize).collect();
    let mut counts: Vec<(Value, i64)> = vec![
        (Value::String(DONE.to_string()), 0),
        (Value::String(FAILED.to_string()), 0),
        (Value::String(CANCELLED.to_string()), 0),
        (Value::String(QUEUED.to_string()), 0),
        (Value::String(RUNNING.to_string()), 0),
    ];
    for outcome in &outcomes {
        let state = outcome_field(outcome, "state", QUEUED)?;
        let key = match &state {
            Value::String(_) => state.clone(),
            other => {
                if is_hashable(other) {
                    other.clone()
                } else {
                    return Err(format!(
                        "TypeError: unhashable type: '{}'",
                        type_name(other)
                    ));
                }
            }
        };
        if let Some(entry) = counts.iter_mut().find(|(name, _)| *name == key) {
            entry.1 += 1;
        } else {
            counts.push((key, 1));
        }
    }
    if counts
        .iter()
        .all(|(key, _)| matches!(key, Value::String(_)))
    {
        let mut map = Map::new();
        for (key, count) in counts {
            if let Value::String(text) = key {
                map.insert(text, json!(count));
            }
        }
        return Ok(Value::Object(map));
    }
    let pairs: Vec<Value> = counts
        .into_iter()
        .map(|(key, count)| Value::Array(vec![key, json!(count)]))
        .collect();
    let mut marker = Map::new();
    marker.insert("$dict".to_string(), Value::Array(pairs));
    Ok(Value::Object(marker))
}

fn is_hashable(value: &Value) -> bool {
    match value {
        Value::Array(_) => false,
        Value::Object(map) => {
            !(map.len() == 1
                && (map.contains_key("$tuple")
                    || map.contains_key("$set")
                    || map.contains_key("$dict")))
        }
        _ => true,
    }
}

fn outcome_field(outcome: &Value, name: &str, default: &str) -> Result<Value, String> {
    match attr(outcome, name)? {
        Some(value) => Ok(value.clone()),
        None => Ok(Value::String(default.to_string())),
    }
}

fn job_field(job: &Value, name: &str, default: Value) -> Result<Value, String> {
    match attr(job, name)? {
        Some(value) => Ok(value.clone()),
        None => Ok(default),
    }
}

fn job_required(job: &Value, name: &str) -> Result<Value, String> {
    match attr(job, name)? {
        Some(value) => Ok(value.clone()),
        None => Err(format!(
            "AttributeError: '{}' object has no attribute '{}'",
            type_name(job),
            name
        )),
    }
}

fn attr<'a>(obj: &'a Value, name: &str) -> Result<Option<&'a Value>, String> {
    if let Value::Object(map) = obj
        && let Some(Value::String(class)) = map.get("$object")
        && let Some(Value::Object(attrs)) = map.get("attrs")
    {
        let _ = class;
        return Ok(attrs.get(name));
    }
    Err(format!(
        "AttributeError: '{}' object has no attribute '{}'",
        type_name(obj),
        name
    ))
}

fn normalize(value: Value) -> Value {
    match value {
        Value::Array(items) => Value::Array(items.into_iter().map(normalize).collect()),
        Value::Object(mut map) => {
            if map.len() == 1
                && matches!(map.get("$object"), Some(Value::Object(_)))
                && let Some(Value::Object(inner)) = map.remove("$object")
            {
                return normalize(Value::Object(inner));
            }
            Value::Object(
                map.into_iter()
                    .map(|(key, item)| (key, normalize(item)))
                    .collect(),
            )
        }
        other => other,
    }
}

fn is_state(value: &Value, expected: &str) -> bool {
    matches!(value, Value::String(text) if text == expected)
}

fn state_word(job: &Value) -> Result<String, String> {
    let state = job_field(job, "state", json!(QUEUED))?;
    let Value::String(text) = state else {
        return Err(format!(
            "TypeError: '{}' object is not subscriptable",
            type_name(&state)
        ));
    };
    let mut clipped: String = text.chars().take(STATE_WIDTH as usize).collect();
    let len = clipped.chars().count() as i64;
    if len < STATE_WIDTH {
        for _ in 0..(STATE_WIDTH - len) {
            clipped.push(' ');
        }
    }
    Ok(clipped)
}

fn job_title(job: &Value) -> Result<String, String> {
    let payload = job_field(job, "payload", json!({}))?;
    let raw_name = payload_or(&payload, "name")?;
    let name = if truthy(&raw_name) {
        raw_name
    } else {
        Value::String(String::new())
    };
    let chosen = if truthy(&name) {
        py_str(&name)
    } else {
        let title = job_required(job, "title")?;
        py_str(&title)
    };
    Ok(chosen.chars().take(32).collect())
}

fn job_detail(job: &Value) -> Result<String, String> {
    let state = job_field(job, "state", json!(QUEUED))?;
    if is_state(&state, RUNNING) {
        let phase_value = job_field(job, "phase", json!(""))?;
        let phase = if truthy(&phase_value) {
            py_str(&phase_value)
        } else {
            "working".to_string()
        };
        let total = job_field(job, "total", json!(0))?;
        let done = job_field(job, "done", json!(0))?;
        if truthy(&total) {
            return Ok(format!(
                "{phase}  {}/{}",
                human_value(&done)?,
                human_value(&total)?
            ));
        }
        return Ok(format!("{phase}  {}", human_value(&done)?));
    }
    if is_state(&state, DONE) {
        let result = job_field(job, "result", json!(""))?;
        if truthy(&result) {
            return Ok(py_str(&result));
        }
        return Ok("done".to_string());
    }
    if is_state(&state, FAILED) {
        let error = job_field(job, "error", json!(""))?;
        if truthy(&error) {
            let sliced = py_slice_head(&error, 80)?;
            return Ok(py_str(&sliced));
        }
        return Ok("failed".to_string());
    }
    if is_state(&state, CANCELLED) {
        return Ok("stopped".to_string());
    }
    let phase = job_field(job, "phase", json!(""))?;
    if truthy(&phase) {
        Ok(py_str(&phase))
    } else {
        Ok(String::new())
    }
}

fn human_value(value: &Value) -> Result<String, String> {
    human(py_int(value)?)
}

fn job_seconds(job: &Value) -> Result<Value, String> {
    let started = job_field(job, "started", json!(0.0))?;
    if !truthy(&started) {
        return Ok(json!(0.0));
    }
    let finished = job_field(job, "finished", json!(0.0))?;
    let end = if truthy(&finished) {
        finished
    } else {
        json!(time_now())
    };
    py_num_sub(&end, &started)
}

fn job_fraction(job: &Value) -> Result<f64, String> {
    let state = job_field(job, "state", json!(QUEUED))?;
    if is_state(&state, DONE) {
        return Ok(1.0);
    }
    let phase = job_field(job, "phase", json!(""))?;
    let total = job_field(job, "total", json!(0))?;
    let done = job_field(job, "done", json!(0))?;
    if truthy(&total) && truthy(&done) && ladder_of(&phase)?.as_deref() == Some("download") {
        let low = phase_at(&phase)?;
        let span = phase_span(&phase)?;
        let ratio = py_div(&done, &total)?;
        let clamped = py_min(1.0, py_max(0.0, ratio));
        let value = py_min(NOT_DONE, low + span * clamped);
        return Ok(round4(value));
    }
    let base = phase_at(&phase)?;
    if is_state(&state, CANCELLED) || is_state(&state, FAILED) {
        return Ok(round4(py_min(NOT_DONE, base)));
    }
    let mut base = base;
    if base == 0.0 && is_state(&state, RUNNING) {
        base = 0.04;
    }
    Ok(round4(py_min(NOT_DONE, base)))
}

fn round4(x: f64) -> f64 {
    if !x.is_finite() {
        return x;
    }
    let text = format!("{x:.4}");
    text.parse::<f64>().unwrap_or(x)
}

/// A pure-Rust phase lookup installed by the front end: `(at, span, ladder)`.
pub type PhaseLookup = fn(&str) -> (f64, f64, Option<&'static str>);

static PHASE_LOOKUP: std::sync::OnceLock<PhaseLookup> = std::sync::OnceLock::new();

/// Install the Rust equivalents of `jobs._phase_at`, `_phase_span` and
/// `_ladder_of` (ported in `jobs-rs`). Without it the Python-module build asks
/// the original `jobs` module, and the pure build reports the missing lookup.
pub fn set_phase_lookup(lookup: PhaseLookup) -> bool {
    PHASE_LOOKUP.set(lookup).is_ok()
}

#[cfg(not(feature = "python-module"))]
fn phase_text(name: &Value) -> Result<String, String> {
    match name {
        Value::String(text) => Ok(text.clone()),
        Value::Array(_) | Value::Object(_) => Err("TypeError: unhashable type".to_string()),
        _ => Err("TypeError: expected string or bytes-like object".to_string()),
    }
}

#[cfg(feature = "python-module")]
fn jobs_phase_f64(name: &Value, func: &str) -> Result<f64, String> {
    use pyo3::prelude::*;
    let result = Python::try_attach(|py| -> PyResult<f64> {
        let module = py.import("jobs")?;
        let arg = crate::pyconv::to_py(py, name)?;
        module.getattr(func)?.call1((arg,))?.extract::<f64>()
    });
    match result {
        Some(Ok(value)) => Ok(value),
        Some(Err(err)) => Err(err.to_string()),
        None => Err("RuntimeError: jobs phase lookup needs the Python binding".to_string()),
    }
}

#[cfg(feature = "python-module")]
fn jobs_ladder(name: &Value) -> Result<Option<String>, String> {
    use pyo3::prelude::*;
    let result = Python::try_attach(|py| -> PyResult<Option<String>> {
        let module = py.import("jobs")?;
        let arg = crate::pyconv::to_py(py, name)?;
        let out = module.getattr("_ladder_of")?.call1((arg,))?;
        if out.is_none() {
            Ok(None)
        } else {
            out.extract::<String>().map(Some)
        }
    });
    match result {
        Some(Ok(value)) => Ok(value),
        Some(Err(err)) => Err(err.to_string()),
        None => Err("RuntimeError: jobs phase lookup needs the Python binding".to_string()),
    }
}

#[cfg(not(feature = "python-module"))]
fn jobs_phase_f64(name: &Value, func: &str) -> Result<f64, String> {
    let lookup = PHASE_LOOKUP.get().ok_or_else(|| {
        "RuntimeError: no phase lookup installed (call set_phase_lookup)".to_string()
    })?;
    let phase = phase_text(name)?;
    let (at, span, _) = lookup(&phase);
    Ok(if func == "_phase_span" { span } else { at })
}

#[cfg(not(feature = "python-module"))]
fn jobs_ladder(name: &Value) -> Result<Option<String>, String> {
    let lookup = PHASE_LOOKUP.get().ok_or_else(|| {
        "RuntimeError: no phase lookup installed (call set_phase_lookup)".to_string()
    })?;
    let phase = phase_text(name)?;
    Ok(lookup(&phase).2.map(str::to_string))
}

fn phase_at(name: &Value) -> Result<f64, String> {
    jobs_phase_f64(name, "_phase_at")
}

fn phase_span(name: &Value) -> Result<f64, String> {
    jobs_phase_f64(name, "_phase_span")
}

fn ladder_of(name: &Value) -> Result<Option<String>, String> {
    jobs_ladder(name)
}

fn py_min(a: f64, b: f64) -> f64 {
    if b < a { b } else { a }
}

fn py_max(a: f64, b: f64) -> f64 {
    if b > a { b } else { a }
}

fn py_center(text: &str, width: i64) -> Result<String, String> {
    let len = text.chars().count() as i64;
    if width <= len {
        return Ok(text.to_string());
    }
    if width > MAX_ALLOC {
        return Err("MemoryError: ".to_string());
    }
    let marg = width - len;
    let left = marg / 2 + (marg & width & 1);
    let right = marg - left;
    let mut out = String::new();
    for _ in 0..left.max(0) {
        out.push(' ');
    }
    out.push_str(text);
    for _ in 0..right.max(0) {
        out.push(' ');
    }
    Ok(out)
}

fn type_name(value: &Value) -> String {
    match value {
        Value::Null => "NoneType".to_string(),
        Value::Bool(_) => "bool".to_string(),
        Value::Number(n) => {
            if n.is_f64() {
                "float".to_string()
            } else {
                "int".to_string()
            }
        }
        Value::String(_) => "str".to_string(),
        Value::Array(_) => "list".to_string(),
        Value::Object(map) => {
            if let Some(Value::String(class)) = map.get("$object") {
                return class.clone();
            }
            if map.len() == 1 {
                if map.contains_key("$tuple") {
                    return "tuple".to_string();
                }
                if map.contains_key("$set") {
                    return "set".to_string();
                }
                if map.contains_key("$dict") {
                    return "dict".to_string();
                }
                if map.contains_key("$bytes") {
                    return "bytes".to_string();
                }
                if map.contains_key("$path") {
                    return py_path_type().to_string();
                }
                if map.contains_key("$float") || map.contains_key("$num") {
                    return "float".to_string();
                }
                if map.contains_key("$int") {
                    return "int".to_string();
                }
            }
            "dict".to_string()
        }
    }
}

#[cfg(windows)]
fn py_path_type() -> &'static str {
    "WindowsPath"
}

#[cfg(not(windows))]
fn py_path_type() -> &'static str {
    "PosixPath"
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => {
            if n.is_f64() {
                let f = n.as_f64().unwrap_or(0.0);
                f != 0.0
            } else {
                n.as_i64().map_or_else(|| n.as_u64() != Some(0), |i| i != 0)
            }
        }
        Value::String(s) => !s.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => {
            if map.len() == 1 {
                if let Some(inner) = map.get("$num") {
                    return !matches!(inner.as_str(), Some("-0"));
                }
                if let Some(inner) = map.get("$float") {
                    return inner
                        .as_str()
                        .and_then(|s| s.parse::<f64>().ok())
                        .is_none_or(|f| f != 0.0);
                }
                if let Some(inner) = map.get("$int") {
                    return inner.as_str().is_none_or(|s| {
                        !s.trim_start_matches('-').trim_start_matches('0').is_empty()
                    });
                }
                if let Some(Value::Array(items)) = map.get("$bytes") {
                    return !items.is_empty();
                }
                if let Some(Value::Array(items)) = map.get("$tuple") {
                    return !items.is_empty();
                }
                if let Some(Value::Array(items)) = map.get("$set") {
                    return !items.is_empty();
                }
                if let Some(Value::Array(items)) = map.get("$dict") {
                    return !items.is_empty();
                }
                if map.contains_key("$path") {
                    return true;
                }
            }
            !map.is_empty()
        }
    }
}

fn py_str(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Null => "None".to_string(),
        Value::Bool(b) => if *b { "True" } else { "False" }.to_string(),
        Value::Number(n) => {
            if n.is_f64() {
                py_float_repr(n.as_f64().unwrap_or(0.0))
            } else if let Some(i) = n.as_i64() {
                i.to_string()
            } else {
                n.to_string()
            }
        }
        Value::Array(items) => {
            let parts: Vec<String> = items.iter().map(py_repr).collect();
            format!("[{}]", parts.join(", "))
        }
        Value::Object(map) => py_marker_or_dict_str(map),
    }
}

fn py_marker_or_dict_str(map: &Map<String, Value>) -> String {
    if map.len() == 1 {
        if let Some(Value::String(inner)) = map.get("$path") {
            return inner.clone();
        }
        if let Some(inner) = map.get("$float")
            && let Some(text) = inner.as_str()
        {
            return text.to_string();
        }
        if let Some(inner) = map.get("$num")
            && let Some(text) = inner.as_str()
        {
            return text.to_string();
        }
        if let Some(inner) = map.get("$int")
            && let Some(text) = inner.as_str()
        {
            return text.to_string();
        }
        if let Some(Value::Array(items)) = map.get("$tuple") {
            return py_tuple_repr(items);
        }
        if let Some(Value::Array(pairs)) = map.get("$dict") {
            return py_dict_repr(pairs);
        }
    }
    let pairs: Vec<String> = map
        .iter()
        .map(|(key, item)| format!("{}: {}", py_repr_str(key), py_repr(item)))
        .collect();
    format!("{{{}}}", pairs.join(", "))
}

fn py_repr(value: &Value) -> String {
    match value {
        Value::String(text) => py_repr_str(text),
        other => py_str(other),
    }
}

fn py_tuple_repr(items: &[Value]) -> String {
    if items.len() == 1 {
        return format!("({},)", py_repr(&items[0]));
    }
    let parts: Vec<String> = items.iter().map(py_repr).collect();
    format!("({})", parts.join(", "))
}

fn py_dict_repr(pairs: &[Value]) -> String {
    let parts: Vec<String> = pairs
        .iter()
        .filter_map(|pair| pair.as_array())
        .filter(|pair| pair.len() == 2)
        .map(|pair| format!("{}: {}", py_repr(&pair[0]), py_repr(&pair[1])))
        .collect();
    format!("{{{}}}", parts.join(", "))
}

fn py_float_repr(value: f64) -> String {
    if value.is_nan() {
        return "nan".to_string();
    }
    if value.is_infinite() {
        return if value > 0.0 { "inf" } else { "-inf" }.to_string();
    }
    if value == 0.0 {
        return if value.is_sign_negative() {
            "-0.0"
        } else {
            "0.0"
        }
        .to_string();
    }
    let sci = format!("{value:e}");
    let (mantissa, exponent_text) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exponent: i32 = exponent_text.parse().unwrap_or(0);
    let negative = mantissa.starts_with('-');
    let digits_part = mantissa.trim_start_matches('-');
    let digits: String = digits_part.chars().filter(|c| *c != '.').collect();
    if !(-4..16).contains(&exponent) {
        let mant = if digits.len() == 1 {
            digits.clone()
        } else {
            format!("{}.{}", &digits[..1], &digits[1..])
        };
        let sign = if exponent < 0 { '-' } else { '+' };
        let abs = exponent.abs();
        return format!(
            "{}{}e{}{:02}",
            if negative { "-" } else { "" },
            mant,
            sign,
            abs
        );
    }
    let mut out = String::new();
    if negative {
        out.push('-');
    }
    if exponent >= 0 {
        let int_len = (exponent + 1) as usize;
        if digits.len() <= int_len {
            out.push_str(&digits);
            for _ in 0..(int_len - digits.len()) {
                out.push('0');
            }
            out.push_str(".0");
        } else {
            out.push_str(&digits[..int_len]);
            out.push('.');
            out.push_str(&digits[int_len..]);
        }
    } else {
        out.push_str("0.");
        for _ in 0..(-exponent - 1) {
            out.push('0');
        }
        out.push_str(&digits);
    }
    out
}

enum PNum {
    Int(i64),
    Float(f64),
}

fn as_pnum(value: &Value) -> Option<PNum> {
    match value {
        Value::Bool(b) => Some(PNum::Int(if *b { 1 } else { 0 })),
        Value::Number(n) => {
            if n.is_f64() {
                n.as_f64().map(PNum::Float)
            } else {
                n.as_i64().map(PNum::Int)
            }
        }
        Value::Object(map) if map.len() == 1 => {
            if let Some(Value::String(text)) = map.get("$int") {
                return text.parse::<i64>().ok().map(PNum::Int);
            }
            if let Some(Value::String(text)) = map.get("$float") {
                return text.parse::<f64>().ok().map(PNum::Float);
            }
            if let Some(Value::String(text)) = map.get("$num") {
                let f = match text.as_str() {
                    "NaN" => f64::NAN,
                    "Infinity" => f64::INFINITY,
                    "-Infinity" => f64::NEG_INFINITY,
                    "-0" => -0.0,
                    _ => text.parse::<f64>().ok()?,
                };
                return Some(PNum::Float(f));
            }
            None
        }
        _ => None,
    }
}

fn py_div(a: &Value, b: &Value) -> Result<f64, String> {
    let left = as_pnum(a).ok_or_else(|| {
        format!(
            "TypeError: unsupported operand type(s) for /: '{}' and '{}'",
            type_name(a),
            type_name(b)
        )
    })?;
    let right = as_pnum(b).ok_or_else(|| {
        format!(
            "TypeError: unsupported operand type(s) for /: '{}' and '{}'",
            type_name(a),
            type_name(b)
        )
    })?;
    let (left_f, right_f, both_int) = match (left, right) {
        (PNum::Int(x), PNum::Int(y)) => (x as f64, y as f64, true),
        (PNum::Int(x), PNum::Float(y)) => (x as f64, y, false),
        (PNum::Float(x), PNum::Int(y)) => (x, y as f64, false),
        (PNum::Float(x), PNum::Float(y)) => (x, y, false),
    };
    if right_f == 0.0 {
        let message = if both_int {
            "ZeroDivisionError: division by zero"
        } else {
            "ZeroDivisionError: float division by zero"
        };
        return Err(message.to_string());
    }
    Ok(left_f / right_f)
}

fn py_num_sub(a: &Value, b: &Value) -> Result<Value, String> {
    let left = as_pnum(a).ok_or_else(|| {
        format!(
            "TypeError: unsupported operand type(s) for -: '{}' and '{}'",
            type_name(a),
            type_name(b)
        )
    })?;
    let right = as_pnum(b).ok_or_else(|| {
        format!(
            "TypeError: unsupported operand type(s) for -: '{}' and '{}'",
            type_name(a),
            type_name(b)
        )
    })?;
    match (left, right) {
        (PNum::Int(x), PNum::Int(y)) => match x.checked_sub(y) {
            Some(diff) => Ok(json!(diff)),
            None => Ok(json!(x as f64 - y as f64)),
        },
        (PNum::Int(x), PNum::Float(y)) => Ok(json!(x as f64 - y)),
        (PNum::Float(x), PNum::Int(y)) => Ok(json!(x - y as f64)),
        (PNum::Float(x), PNum::Float(y)) => Ok(json!(x - y)),
    }
}

fn py_int(value: &Value) -> Result<i64, String> {
    match value {
        Value::Bool(b) => Ok(if *b { 1 } else { 0 }),
        Value::Number(n) => {
            if n.is_f64() {
                let f = n.as_f64().unwrap_or(f64::NAN);
                if f.is_nan() {
                    return Err("ValueError: cannot convert float NaN to integer".to_string());
                }
                if f.is_infinite() {
                    return Err(
                        "OverflowError: cannot convert float infinity to integer".to_string()
                    );
                }
                Ok(f.trunc() as i64)
            } else if let Some(i) = n.as_i64() {
                Ok(i)
            } else {
                Err("OverflowError: int too large for the port".to_string())
            }
        }
        Value::String(text) => py_int_from_str(text),
        other => {
            if let Some(num) = as_pnum(other) {
                return match num {
                    PNum::Int(i) => Ok(i),
                    PNum::Float(f) => py_int(&json!(f)),
                };
            }
            Err(format!(
                "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
                type_name(other)
            ))
        }
    }
}

fn py_int_from_str(text: &str) -> Result<i64, String> {
    let stripped = py_strip(text);
    let invalid = || {
        format!(
            "ValueError: invalid literal for int() with base 10: {}",
            py_repr_str(text)
        )
    };
    if stripped.is_empty() {
        return Err(invalid());
    }
    let mut chars = stripped.chars().peekable();
    let mut sign = 1i64;
    if let Some(c) = chars.peek()
        && (*c == '+' || *c == '-')
    {
        if *c == '-' {
            sign = -1;
        }
        chars.next();
    }
    let mut digits = String::new();
    let mut prev_digit = false;
    for c in chars {
        if c == '_' {
            if !prev_digit {
                return Err(invalid());
            }
            prev_digit = false;
            continue;
        }
        if let Some(d) = py_decimal_digit(c) {
            digits.push(char::from_digit(d, 10).unwrap_or('0'));
            prev_digit = true;
        } else {
            return Err(invalid());
        }
    }
    if digits.is_empty() || !prev_digit {
        return Err(invalid());
    }
    let value = digits.parse::<i128>().map_err(|_| invalid())?;
    let signed = value * i128::from(sign);
    i64::try_from(signed).map_err(|_| "OverflowError: int too large for the port".to_string())
}

fn py_decimal_digit(c: char) -> Option<u32> {
    if let Some(d) = c.to_digit(10) {
        return Some(d);
    }
    // Common Unicode decimal digit blocks.
    const BLOCKS: &[(u32, u32)] = &[
        (0x0660, 0x0669),
        (0x06F0, 0x06F9),
        (0x0966, 0x096F),
        (0x09E6, 0x09EF),
        (0x0A66, 0x0A6F),
        (0x0AE6, 0x0AEF),
        (0x0BE6, 0x0BEF),
        (0x0C66, 0x0C6F),
        (0x0CE6, 0x0CEF),
        (0x0D66, 0x0D6F),
        (0x0E50, 0x0E59),
        (0x0ED0, 0x0ED9),
        (0x0F20, 0x0F29),
        (0xFF10, 0xFF19),
    ];
    let code = c as u32;
    for (start, end) in BLOCKS {
        if (*start..=*end).contains(&code) {
            return Some(code - start);
        }
    }
    None
}

fn py_list(value: &Value) -> Result<Vec<Value>, String> {
    match value {
        Value::Array(items) => Ok(items.clone()),
        Value::String(text) => Ok(text.chars().map(|c| Value::String(c.to_string())).collect()),
        Value::Object(map) => {
            if map.len() == 1 {
                if let Some(Value::Array(items)) = map.get("$tuple") {
                    return Ok(items.clone());
                }
                if let Some(Value::Array(items)) = map.get("$set") {
                    return Ok(items.clone());
                }
                if let Some(Value::Array(pairs)) = map.get("$dict") {
                    let mut keys = Vec::new();
                    for pair in pairs {
                        if let Some([key, _]) = pair.as_array().map(Vec::as_slice) {
                            keys.push(key.clone());
                        }
                    }
                    return Ok(keys);
                }
                if map.contains_key("$object") || map.contains_key("$path") {
                    return Err(format!(
                        "TypeError: '{}' object is not iterable",
                        type_name(value)
                    ));
                }
            }
            let keys: Vec<Value> = map.keys().map(|key| Value::String(key.clone())).collect();
            Ok(keys)
        }
        other => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(other)
        )),
    }
}

fn or_default(value: Value, default: Value) -> Value {
    if truthy(&value) { value } else { default }
}

fn py_slice_head(value: &Value, count: i64) -> Result<Value, String> {
    match value {
        Value::String(text) => {
            let clipped: String = text.chars().take(count.max(0) as usize).collect();
            Ok(Value::String(clipped))
        }
        Value::Array(items) => {
            let end = (count.max(0) as usize).min(items.len());
            Ok(Value::Array(items[..end].to_vec()))
        }
        Value::Object(map) if map.len() == 1 && map.contains_key("$tuple") => {
            let items = match map.get("$tuple") {
                Some(Value::Array(items)) => items.clone(),
                _ => Vec::new(),
            };
            let end = (count.max(0) as usize).min(items.len());
            Ok(Value::Array(items[..end].to_vec()))
        }
        other => Err(format!(
            "TypeError: '{}' object is not subscriptable",
            type_name(other)
        )),
    }
}

fn py_slice_tail(value: &Value, count: i64) -> Result<Value, String> {
    match value {
        Value::Array(items) => {
            let len = items.len() as i64;
            let start = (len - count).max(0) as usize;
            Ok(Value::Array(items[start..].to_vec()))
        }
        Value::String(text) => {
            let chars: Vec<char> = text.chars().collect();
            let len = chars.len() as i64;
            let start = (len - count).max(0) as usize;
            Ok(Value::String(chars[start..].iter().collect()))
        }
        Value::Object(map) if map.len() == 1 && map.contains_key("$tuple") => {
            let items = match map.get("$tuple") {
                Some(Value::Array(items)) => items.clone(),
                _ => Vec::new(),
            };
            let len = items.len() as i64;
            let start = (len - count).max(0) as usize;
            Ok(Value::Array(items[start..].to_vec()))
        }
        other => Err(format!(
            "TypeError: '{}' object is not subscriptable",
            type_name(other)
        )),
    }
}

fn py_lower(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    for (index, c) in chars.iter().enumerate() {
        if *c == 'Σ' {
            let before = index > 0 && is_cased(&chars[index - 1]);
            let after = chars[index + 1..].iter().any(is_cased);
            if before && !after {
                out.push('ς');
                continue;
            }
        }
        for lower in c.to_lowercase() {
            out.push(lower);
        }
    }
    out
}

fn is_cased(c: &char) -> bool {
    c.is_alphabetic()
}

fn py_splitlines(text: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut start = 0;
    let mut chars = text.char_indices().peekable();
    while let Some((index, c)) = chars.next() {
        let line_break = matches!(
            c,
            '\n' | '\r'
                | '\u{0b}'
                | '\u{0c}'
                | '\u{1c}'
                | '\u{1d}'
                | '\u{1e}'
                | '\u{85}'
                | '\u{2028}'
                | '\u{2029}'
        );
        if line_break {
            out.push(&text[start..index]);
            let mut end = index + c.len_utf8();
            if c == '\r'
                && let Some(&(next_index, '\n')) = chars.peek()
            {
                chars.next();
                end = next_index + 1;
            }
            start = end;
        }
    }
    if start < text.len() {
        out.push(&text[start..]);
    }
    out
}

fn py_strip(text: &str) -> &str {
    text.trim_matches(py_space)
}

fn py_space(c: char) -> bool {
    matches!(
        c,
        ' ' | '\t'
            | '\n'
            | '\u{0b}'
            | '\u{0c}'
            | '\r'
            | '\u{1c}'..='\u{1f}'
            | '\u{85}'
            | '\u{a0}'
            | '\u{1680}'
            | '\u{2000}'..='\u{200a}'
            | '\u{2028}'
            | '\u{2029}'
            | '\u{202f}'
            | '\u{205f}'
            | '\u{3000}'
    )
}

fn py_repr_str(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::with_capacity(text.len() + 2);
    out.push(quote);
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if !py_printable(c) => {
                let code = c as u32;
                if code < 0x100 {
                    out.push_str(&format!("\\x{code:02x}"));
                } else if code < 0x10000 {
                    out.push_str(&format!("\\u{code:04x}"));
                } else {
                    out.push_str(&format!("\\U{code:08x}"));
                }
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

fn py_printable(ch: char) -> bool {
    if ch == ' ' {
        return true;
    }
    if ch.is_control() || ch.is_whitespace() {
        return false;
    }
    let code = ch as u32;
    !(matches!(
        code,
        0x00AD | 0x061C | 0x06DD | 0x070F | 0x08E2 | 0x180E | 0xFEFF | 0xFFF9
            ..=0xFFFB | 0x110BD | 0x110CD
    ) || matches!(
        code,
        0x0600..=0x0605
            | 0x0890..=0x0891
            | 0x200B..=0x200F
            | 0x202A..=0x202E
            | 0x2060..=0x2064
            | 0x2066..=0x206F
            | 0x13430..=0x1343F
            | 0x1BCA0..=0x1BCA3
            | 0x1D173..=0x1D17A
            | 0xE0000..=0xE007F
            | 0xE01F0..=0xE0FFF
            | 0xF0000..=0xFFFFD
            | 0x100000..=0x10FFFD
    ))
}

fn os_error_text(error: &std::io::Error, path: &str) -> String {
    let code = error.raw_os_error().unwrap_or(0);
    let message = match code {
        2 => "No such file or directory",
        13 => "Permission denied",
        5 => "Permission denied",
        21 => "Is a directory",
        3 => "No such process",
        24 => "Too many open files",
        _ => "",
    };
    if message.is_empty() {
        format!("{error}")
    } else {
        format!("[Errno {code}] {message}: {}", py_repr_str(path))
    }
}

#[cfg(windows)]
fn py_path_str(text: &str) -> String {
    win_path(text)
}

#[cfg(not(windows))]
fn py_path_str(text: &str) -> String {
    posix_path(text)
}

#[cfg(windows)]
fn win_basename(text: &str) -> String {
    let trimmed = text.trim_end_matches(['\\', '/']);
    match trimmed.rfind(['\\', '/']) {
        Some(index) => trimmed[index + 1..].to_string(),
        None => trimmed.to_string(),
    }
}

#[cfg(windows)]
fn win_dirname(text: &str) -> String {
    let trimmed = text.trim_end_matches(['\\', '/']);
    if trimmed.len() == 2 && trimmed.as_bytes()[1] == b':' {
        return format!("{trimmed}\\");
    }
    match trimmed.rfind(['\\', '/']) {
        Some(0) => "\\".to_string(),
        Some(index) if index == 2 && trimmed.as_bytes()[1] == b':' => trimmed[..=index].to_string(),
        Some(index) => trimmed[..index].to_string(),
        None => String::new(),
    }
}

#[cfg(windows)]
fn expand_user(text: &str) -> String {
    let Some(rest) = text.strip_prefix('~') else {
        return text.to_string();
    };
    let mut i = 1usize;
    for (offset, ch) in rest.char_indices() {
        if ch == '\\' || ch == '/' {
            break;
        }
        i = 1 + offset + ch.len_utf8();
    }
    let mut userhome = match std::env::var("USERPROFILE") {
        Ok(profile) if !profile.is_empty() => profile,
        _ => {
            let drive = std::env::var("HOMEDRIVE").unwrap_or_default();
            let Ok(home) = std::env::var("HOMEPATH") else {
                return text.to_string();
            };
            if drive.is_empty() && home.is_empty() {
                return text.to_string();
            }
            if !drive.is_empty() && !home.is_empty() && !home.starts_with(['\\', '/']) {
                format!("{drive}\\{home}")
            } else {
                format!("{drive}{home}")
            }
        }
    };
    if i > 1 {
        let target = &text[1..i];
        let current = std::env::var("USERNAME").ok();
        if current.as_deref() != Some(target) {
            if current.as_deref() != Some(win_basename(&userhome).as_str()) {
                return text.to_string();
            }
            let parent = win_dirname(&userhome);
            userhome = if parent.is_empty() {
                target.to_string()
            } else {
                format!("{parent}\\{target}")
            };
        }
    }
    format!("{userhome}{}", &text[i..])
}

#[cfg(not(windows))]
fn expand_user(text: &str) -> String {
    let Some(rest) = text.strip_prefix('~') else {
        return text.to_string();
    };
    let (user, tail) = match rest.find('/') {
        Some(index) => (&rest[..index], &rest[index..]),
        None => (rest, ""),
    };
    if user.is_empty() {
        if let Ok(home) = std::env::var("HOME") {
            if !home.is_empty() {
                return format!("{home}{tail}");
            }
        }
        return text.to_string();
    }
    if let Ok(passwd) = std::fs::read_to_string("/etc/passwd") {
        for line in passwd.lines() {
            let fields: Vec<&str> = line.split(':').collect();
            if fields.len() >= 6 && fields[0] == user {
                return format!("{}{tail}", fields[5]);
            }
        }
    }
    text.to_string()
}

#[cfg(windows)]
fn win_path(text: &str) -> String {
    let text = text.replace('/', "\\");
    if text.is_empty() {
        return ".".to_string();
    }
    let mut rest = text.as_str();
    let mut anchor = String::new();
    let mut rooted = false;
    if rest.starts_with("\\\\?\\") || rest.starts_with("\\\\.\\") {
        anchor = rest[..4].to_string();
        rest = &rest[4..];
    } else if let Some(after) = rest.strip_prefix("\\\\") {
        let mut parts = after.splitn(3, '\\');
        let server = parts.next().unwrap_or("");
        let share = parts.next().unwrap_or("");
        if !server.is_empty() && !share.is_empty() {
            anchor = format!("\\\\{server}\\{share}");
            rest = parts.next().unwrap_or("");
            rooted = true;
        } else {
            anchor = "\\\\".to_string();
            rest = after;
            rooted = true;
        }
    }
    if anchor.is_empty() {
        let bytes = rest.as_bytes();
        if bytes.len() >= 2 && bytes[1] == b':' && bytes[0].is_ascii_alphabetic() {
            anchor = rest[..2].to_string();
            rest = &rest[2..];
            rooted = rest.starts_with('\\');
        } else if rest.starts_with('\\') {
            rooted = true;
        }
    }
    let mut parts: Vec<&str> = Vec::new();
    for part in rest.split('\\') {
        match part {
            "" | "." => {}
            ".." => parts.push(".."),
            other => parts.push(other),
        }
    }
    let unc = anchor.starts_with("\\\\")
        && !anchor.starts_with("\\\\?\\")
        && !anchor.starts_with("\\\\.\\");
    let mut out = anchor;
    if rooted && !unc {
        out.push('\\');
    }
    if unc && !parts.is_empty() {
        out.push('\\');
    }
    out.push_str(&parts.join("\\"));
    if out.is_empty() { ".".to_string() } else { out }
}

#[cfg(not(windows))]
fn posix_path(text: &str) -> String {
    if text.is_empty() {
        return ".".to_string();
    }
    let rooted = text.starts_with('/');
    let double = text.starts_with("//") && !text.starts_with("///");
    let mut parts: Vec<&str> = Vec::new();
    for part in text.split('/') {
        match part {
            "" | "." => {}
            ".." => parts.push(".."),
            other => parts.push(other),
        }
    }
    let mut out = String::new();
    if double {
        out.push('/');
    }
    if rooted {
        out.push('/');
    }
    out.push_str(&parts.join("/"));
    if out.is_empty() { "/".to_string() } else { out }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn human_units() {
        assert_eq!(human(0).unwrap(), "0 B");
        assert_eq!(human(1024).unwrap(), "1.00 KiB");
        assert_eq!(human(1152).unwrap(), "1.12 KiB");
        assert_eq!(human(-5).unwrap(), "0 B");
    }

    #[test]
    fn bar_fills_and_spins() {
        assert_eq!(bar(0.0, 4).unwrap(), "----");
        assert_eq!(bar(1.0, 4).unwrap(), "####");
        assert_eq!(bar(0.5, 18).unwrap(), "#########---------");
    }

    #[test]
    fn read_apps_fixture() {
        let app = std::env::temp_dir().join("batch-rs-test-apps.txt");
        let _ = std::fs::write(&app, "# c\n620\n  730  # x\n730\nbad#nospace\n");
        let listed = read_apps(app.to_string_lossy().into_owned()).unwrap();
        assert_eq!(listed, vec!["620", "730", "bad#nospace"]);
        let _ = std::fs::remove_file(&app);
    }

    #[test]
    fn summarise_counts() {
        let outcomes = vec![
            json!({"$object": "Outcome", "attrs": {"state": "done"}}),
            json!({"$object": "Outcome", "attrs": {"state": "weird"}}),
        ];
        let counts = summarise(outcomes).unwrap();
        assert_eq!(counts["done"], json!(1));
        assert_eq!(counts["weird"], json!(1));
        assert_eq!(counts["queued"], json!(0));
    }
}
