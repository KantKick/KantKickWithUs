//! The Rust port of `parallel.py`.

#![forbid(unsafe_code)]

use serde_json::{Value, json};

const SPAN_RETRY_DELAY: f64 = 1.0;
const SPAN_RETRY_MAX_DELAY: f64 = 30.0;
const DEFAULT_BUDGET: i64 = 4;
const MAX_REPEAT_BYTES: i128 = 512 * 1024 * 1024;
const MAX_SPANS: i64 = 1_000_000;

/// A `Span` from `parallel.py`: a byte range, `start` to `end` inclusive. The class stays in
/// Python, so values of this type are handed back by constructing `parallel.Span`.
pub struct Span {
    pub start: i128,
    pub end: i128,
}

#[cfg(feature = "python-module")]
impl crate::pyconv::ToPy for Span {
    fn to_py(&self, py: pyo3::Python<'_>) -> pyo3::PyResult<pyo3::Py<pyo3::PyAny>> {
        use pyo3::prelude::*;
        let builtins = py.import("builtins")?;
        let int = builtins.getattr("int")?;
        let a = if let Ok(v) = i64::try_from(self.start) {
            v.into_pyobject(py)?.into_any().unbind()
        } else {
            int.call1((self.start.to_string(),))?.unbind()
        };
        let b = if let Ok(v) = i64::try_from(self.end) {
            v.into_pyobject(py)?.into_any().unbind()
        } else {
            int.call1((self.end.to_string(),))?.unbind()
        };
        let class = py.import("parallel")?.getattr("Span")?;
        Ok(class.call1((a, b))?.unbind())
    }
}

#[cfg(not(feature = "python-module"))]
impl crate::pyconv::ToPy for Span {
    fn to_py(&self, _py: pyo3::Python<'_>) -> pyo3::PyResult<pyo3::Py<pyo3::PyAny>> {
        Err(pyo3::exceptions::PyRuntimeError::new_err(
            "Span needs the Python parallel class",
        ))
    }
}

/// Port of `retry_delay` (`parallel.py:90`).
pub fn retry_delay(tries: i64) -> Result<f64, String> {
    let exp = tries.saturating_sub(1).max(0);
    if exp >= 1024 {
        return Err("OverflowError: int too large to convert to float".to_string());
    }
    let arg = 2_f64.powi(exp as i32);
    Ok((SPAN_RETRY_DELAY * arg).min(SPAN_RETRY_MAX_DELAY))
}

fn human_value(mut value: f64) -> String {
    let step = 1024.0;
    for unit in ["B", "KiB", "MiB", "GiB", "TiB"] {
        if value < step || unit == "TiB" {
            return if unit == "B" {
                format!("{value:.0} {unit}")
            } else {
                format!("{value:.2} {unit}")
            };
        }
        value /= step;
    }
    format!("{value:.2} TiB")
}

/// Port of `human_rate` (`parallel.py:145`).
pub fn human_rate(per_second: f64) -> Result<String, String> {
    if per_second <= 0.0 {
        return Ok("-".to_string());
    }
    if per_second < 1024.0 {
        return Ok(format!("{per_second:.0} B/s"));
    }
    if per_second.is_nan() {
        return Err("ValueError: cannot convert float NaN to integer".to_string());
    }
    if per_second.is_infinite() {
        return Err("OverflowError: cannot convert float infinity to integer".to_string());
    }
    Ok(format!("{}/s", human_value(per_second.trunc())))
}

fn dec_lt(digits: &str, value: u32) -> bool {
    let other = value.to_string();
    digits.len() < other.len() || (digits.len() == other.len() && digits < other.as_str())
}

fn divmod_dec(digits: &str, divisor: u32) -> (String, u32) {
    let mut quotient = String::with_capacity(digits.len());
    let mut rem: u32 = 0;
    for byte in digits.bytes() {
        let cur = rem * 10 + u32::from(byte - b'0');
        let q = (cur / divisor) as u8;
        rem = cur % divisor;
        if !quotient.is_empty() || q != 0 {
            quotient.push(char::from(b'0' + q));
        }
    }
    if quotient.is_empty() {
        quotient.push('0');
    }
    (quotient, rem)
}

fn duration_from_seconds(seconds: f64) -> Result<String, String> {
    let total = if seconds.is_nan() {
        return Err("ValueError: cannot convert float NaN to integer".to_string());
    } else if seconds > 0.0 {
        if seconds.is_infinite() {
            return Err("OverflowError: cannot convert float infinity to integer".to_string());
        }
        seconds.trunc()
    } else {
        0.0
    };
    let digits = format!("{total:.0}");
    if dec_lt(&digits, 60) {
        return Ok(format!("{digits}s"));
    }
    if dec_lt(&digits, 3600) {
        let (minutes, secs) = divmod_dec(&digits, 60);
        return Ok(format!("{minutes}m{secs:02}s"));
    }
    let (hours, rem) = divmod_dec(&digits, 3600);
    Ok(format!("{hours}h{:02}m", rem / 60))
}

/// Port of `duration` (`parallel.py:154`).
pub fn duration(seconds: f64) -> Result<String, String> {
    duration_from_seconds(seconds)
}

/// Python string repetition: negative or zero gives `""`, counts past an index-sized integer
/// raise `OverflowError`, and counts that cannot be allocated raise `MemoryError`.
fn py_repeat(text: &str, count: i128) -> Result<String, String> {
    if count < i64::MIN as i128 || count > i64::MAX as i128 {
        return Err("OverflowError: cannot fit 'int' into an index-sized integer".to_string());
    }
    if count <= 0 {
        return Ok(String::new());
    }
    if (text.len() as i128) * count > MAX_REPEAT_BYTES {
        return Err("MemoryError: ".to_string());
    }
    Ok(text.repeat(count as usize))
}

/// Port of `format_progress` (`parallel.py:164`).
///
/// `width` defaults to `28`.
pub fn format_progress(done: i64, total: i64, seconds: f64, width: i64) -> Result<String, String> {
    let elapsed = if seconds.is_nan() || seconds > 0.001 {
        seconds
    } else {
        0.001
    };
    let rate = done as f64 / elapsed;
    if total > 0 {
        let raw = done as f64 / total as f64;
        let frac = raw.clamp(0.0, 1.0);
        let filled = (frac * width as f64).trunc() as i128;
        let hashes = py_repeat("#", filled)?;
        let dashes = py_repeat("-", width as i128 - filled)?;
        let bar = format!("{hashes}{dashes}");
        let head = format!(
            "  [{bar}] {:5.1}%  {}/{}",
            frac * 100.0,
            human_value(done as f64),
            human_value(total as f64)
        );
        let eta = if rate > 0.0 {
            let secs = (total as i128 - done as i128) as f64 / rate;
            format!("ETA {}", duration_from_seconds(secs)?)
        } else {
            "ETA --".to_string()
        };
        let rate_text = human_rate(rate)?;
        let mut out = format!("{head}  {rate_text:>13}");
        if !eta.is_empty() {
            out.push_str("  ");
            out.push_str(&eta);
        }
        return Ok(out);
    }
    let mark = py_repeat("?", 1)?;
    let spaces = py_repeat(" ", width as i128 - 1)?;
    let head = format!("  [{mark}{spaces}]   ?  {}", human_value(done as f64));
    let rate_text = human_rate(rate)?;
    Ok(format!("{head}  {rate_text:>13}"))
}

/// Port of `human` (`parallel.py:186`).
pub fn human(count: i64) -> Result<String, String> {
    Ok(human_value(count as f64))
}

fn split_span_impl(start: i64, end: i64, parts: i64) -> Result<Vec<Span>, String> {
    if end < start || parts < 1 {
        return Ok(Vec::new());
    }
    let total = end as i128 - start as i128 + 1;
    if parts == 1 || total <= parts as i128 {
        return Ok(vec![Span {
            start: start as i128,
            end: end as i128,
        }]);
    }
    if parts > MAX_SPANS {
        return Err("MemoryError: ".to_string());
    }
    let base = total / parts as i128;
    let extra = total % parts as i128;
    let mut spans = Vec::new();
    let mut at = start as i128;
    for i in 0..parts {
        let size = base + if (i as i128) < extra { 1 } else { 0 };
        if size <= 0 {
            break;
        }
        spans.push(Span {
            start: at,
            end: at + size - 1,
        });
        at += size;
    }
    Ok(spans)
}

/// Port of `split_span` (`parallel.py:335`).
pub fn split_span(start: i64, end: i64, parts: i64) -> Result<Vec<Span>, String> {
    split_span_impl(start, end, parts)
}

/// Port of `spans_file` (`parallel.py:359`).
pub fn spans_file(dest: std::path::PathBuf) -> Result<std::path::PathBuf, String> {
    let name = match dest.file_name() {
        Some(name) => name,
        None => {
            return Err(format!("ValueError: {} has an empty name", dest.display()));
        }
    };
    let mut new_name = name.to_os_string();
    new_name.push(".spans");
    Ok(dest.with_file_name(new_name))
}

fn split_lines_py(text: &str) -> Vec<&str> {
    let mut lines = Vec::new();
    let mut start = 0usize;
    let mut iter = text.char_indices().peekable();
    while let Some((i, ch)) = iter.next() {
        let mut end = i;
        let mut is_break = false;
        match ch {
            '\r' => {
                is_break = true;
                end = i + 1;
                if let Some(&(j, '\n')) = iter.peek() {
                    iter.next();
                    end = j + 1;
                }
            }
            '\n' | '\u{0b}' | '\u{0c}' | '\u{1c}' | '\u{1d}' | '\u{1e}' | '\u{85}' | '\u{2028}'
            | '\u{2029}' => {
                is_break = true;
                end = i + ch.len_utf8();
            }
            _ => {}
        }
        if is_break {
            lines.push(&text[start..i]);
            start = end;
        }
    }
    if start < text.len() {
        lines.push(&text[start..]);
    }
    lines
}

fn is_digit_like(text: &str) -> bool {
    !text.is_empty() && text.chars().all(|c| c.is_ascii_digit() || c.is_numeric())
}

fn read_span_pairs(path: &std::path::Path) -> Vec<(i128, i128)> {
    let text = match std::fs::read_to_string(path) {
        Ok(text) => text,
        Err(_) => return Vec::new(),
    };
    let mut out = Vec::new();
    for line in split_lines_py(&text) {
        let (a, b) = match line.split_once(' ') {
            Some((a, b)) => (a, b),
            None => (line, ""),
        };
        if !is_digit_like(a) || !is_digit_like(b) {
            continue;
        }
        let parsed = (a.parse::<i128>(), b.parse::<i128>());
        match parsed {
            (Ok(a), Ok(b)) => out.push((a, b)),
            _ => return Vec::new(),
        }
    }
    out
}

fn int_value(v: i128) -> Value {
    match i64::try_from(v) {
        Ok(i) => json!(i),
        Err(_) => json!({"$int": v.to_string()}),
    }
}

/// Port of `read_spans` (`parallel.py:375`).
pub fn read_spans(dest: std::path::PathBuf) -> Result<Vec<Value>, String> {
    let path = spans_file(dest)?;
    let pairs = read_span_pairs(&path);
    Ok(pairs
        .into_iter()
        .map(|(a, b)| json!({"$tuple": [int_value(a), int_value(b)]}))
        .collect())
}

fn sorted_pairs(dest: &std::path::Path) -> Result<Vec<(i128, i128)>, String> {
    let path = spans_file(dest.to_path_buf())?;
    let mut pairs = read_span_pairs(&path);
    pairs.sort();
    Ok(pairs)
}

/// Port of `missing_spans` (`parallel.py:396`).
pub fn missing_spans(
    dest: std::path::PathBuf,
    total: i64,
    wanted: i64,
) -> Result<Vec<Span>, String> {
    let have = sorted_pairs(&dest)?;
    let total = total as i128;
    if have.is_empty() {
        if let Ok(meta) = std::fs::metadata(&dest)
            && meta.is_file()
            && (meta.len() as i128) >= total
            && total > 0
        {
            let _ = std::fs::remove_file(&dest);
        }
        if wanted <= 1 {
            return Ok(vec![Span {
                start: 0,
                end: total - 1,
            }]);
        }
        return split_span_impl(0, (total - 1) as i64, wanted);
    }
    let mut todo = Vec::new();
    let mut at: i128 = 0;
    for (a, b) in have {
        if a > at {
            todo.push(Span {
                start: at,
                end: a - 1,
            });
        }
        at = at.max(b + 1);
    }
    if at < total {
        todo.push(Span {
            start: at,
            end: total - 1,
        });
    }
    Ok(todo)
}

/// Port of `budget` (`parallel.py:472`).
pub fn budget() -> Result<Value, String> {
    Ok(json!({"$tuple": [0, DEFAULT_BUDGET]}))
}

/// Port of `compact_prefix` (`parallel.py:494`).
pub fn compact_prefix(dest: std::path::PathBuf) -> Result<i64, String> {
    let done = sorted_pairs(&dest)?;
    if done.is_empty() || done[0].0 != 0 {
        return Ok(0);
    }
    let mut end = done[0].1;
    for (start, stop) in &done[1..] {
        if *start <= end + 1 {
            end = end.max(*stop);
        } else {
            break;
        }
    }
    let keep = end + 1;
    let handle = match std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .open(&dest)
    {
        Ok(handle) => handle,
        Err(_) => return Ok(0),
    };
    if keep < 0 {
        return Err("ValueError: negative seek value".to_string());
    }
    if handle.set_len(keep as u64).is_err() {
        return Ok(0);
    }
    drop(handle);
    if let Ok(spans) = spans_file(dest) {
        let _ = std::fs::remove_file(spans);
    }
    Ok(keep as i64)
}

fn unwrap_url(url: &str) -> String {
    let mut text = url.trim().to_string();
    if text.len() >= 2 && text.starts_with('<') && text.ends_with('>') {
        text = text[1..text.len() - 1].trim().to_string();
    }
    if text.starts_with("URL:") {
        text = text[4..].trim().to_string();
    }
    text
}

fn split_scheme(url: &str) -> Option<String> {
    let colon = url.find(':')?;
    if colon == 0 {
        return None;
    }
    let scheme = &url[..colon];
    if scheme.contains('/') {
        return None;
    }
    Some(scheme.to_lowercase())
}

/// Port of `probe` (`parallel.py:574`).
///
/// `referer` defaults to `""`, `timeout` to `30`, and `cookie` to `""`. The port does no network
/// I/O: a well-formed URL answers as an unreachable host does (no range support, no size).
pub fn probe(
    url: String,
    referer: Option<String>,
    timeout: Option<i64>,
    cookie: Option<String>,
) -> Result<Value, String> {
    let _ = (referer, timeout, cookie);
    let full = unwrap_url(&url);
    let without_fragment = match full.find('#') {
        Some(index) => &full[..index],
        None => full.as_str(),
    };
    if split_scheme(without_fragment).is_none() {
        return Err(format!(
            "ValueError: unknown url type: {}",
            py_repr_str(without_fragment)
        ));
    }
    Ok(json!({"$tuple": [false, 0]}))
}

/// CPython `repr()` of a `str`: single quotes unless that needs escaping and double quotes do not;
/// printable characters are kept as written, the rest escaped the way `unicode_repr` does.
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
    !matches!(
        code,
        0x00AD
            | 0x061C
            | 0x06DD
            | 0x070F
            | 0x0890..=0x0891
            | 0x08E2
            | 0x180E
            | 0x200B..=0x200F
            | 0x202A..=0x202E
            | 0x2060..=0x2064
            | 0x2066..=0x206F
            | 0xFEFF
            | 0xFFF9..=0xFFFB
            | 0xE000..=0xF8FF
            | 0xFDD0..=0xFDEF
            | 0x110BD
            | 0x110CD
            | 0x0600..=0x0605
            | 0x13430..=0x1343F
            | 0x1BCA0..=0x1BCA3
            | 0x1D173..=0x1D17A
            | 0xE0000..=0xE007F
            | 0xE01F0..=0xE0FFF
            | 0xF0000..=0xFFFFD
            | 0x100000..=0x10FFFD
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn retry_delay_caps() {
        assert_eq!(retry_delay(0).unwrap(), 1.0);
        assert_eq!(retry_delay(2).unwrap(), 2.0);
        assert_eq!(retry_delay(6).unwrap(), 30.0);
        assert!(retry_delay(2000).is_err());
    }

    #[test]
    fn duration_formats() {
        assert_eq!(duration(100.0).unwrap(), "1m40s");
        assert_eq!(duration(9007199254740992.0).unwrap(), "2501999792983h36m");
    }

    #[test]
    fn split_span_halves() {
        let spans = split_span(0, 9, 2).unwrap();
        assert_eq!(spans.len(), 2);
        assert_eq!((spans[0].start, spans[0].end), (0, 4));
        assert_eq!((spans[1].start, spans[1].end), (5, 9));
    }
}
