//! The Rust port of `authtime.py`.
//!
//! `when` returns a UTC midnight; `signing_time` reads the Authenticode
//! signingTime (OID 1.2.840.113549.1.9.5) out of a PE file by walking DER
//! TLVs. Datetimes are returned as `{"$datetime": "<isoformat>"}` values,
//! which `lib.rs` turns into real Python datetimes. `None` (Python) means
//! "not answered": every failure mode below returns `Ok(None)` except a
//! non-path `path` argument, where the original raises `TypeError` (and
//! `ValueError` for an embedded NUL).

#![forbid(unsafe_code)]

use serde_json::{Value, json};

const OID_SIGNING_TIME: [u8; 9] = [0x2A, 0x86, 0x48, 0x86, 0xF7, 0x0D, 0x01, 0x09, 0x05];
const TAG_UTCTIME: usize = 0x17;
const TAG_GENERALIZEDTIME: usize = 0x18;
const CONSTRUCTED: usize = 0x20;
const MAX_DEPTH: usize = 24;
const SECURITY_ENTRY: usize = 4;

fn days_in_month(year: i64, month: i64) -> i64 {
    match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => {
            if (year % 4 == 0 && year % 100 != 0) || year % 400 == 0 {
                29
            } else {
                28
            }
        }
        _ => 0,
    }
}

fn valid_datetime(year: i64, month: i64, day: i64, hour: i64, minute: i64, second: i64) -> bool {
    (1..=9999).contains(&year)
        && (1..=12).contains(&month)
        && day >= 1
        && day <= days_in_month(year, month)
        && (0..=23).contains(&hour)
        && (0..=59).contains(&minute)
        && (0..=59).contains(&second)
}

fn datetime_value(year: i64, month: i64, day: i64, hour: i64, minute: i64, second: i64) -> Value {
    json!({
        "$datetime": format!(
            "{year:04}-{month:02}-{day:02}T{hour:02}:{minute:02}:{second:02}+00:00"
        )
    })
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
        Value::Object(o) => {
            if o.len() == 1 {
                match o.keys().next().map(String::as_str) {
                    Some("$dict") => return "dict".to_string(),
                    Some("$tuple") => return "tuple".to_string(),
                    Some("$set") => return "set".to_string(),
                    Some("$bytes") => return "bytes".to_string(),
                    Some("$datetime") => return "datetime".to_string(),
                    Some("$date") => return "date".to_string(),
                    Some("$path") => return "PosixPath".to_string(),
                    _ => {}
                }
            }
            if let Some(Value::String(class)) = o.get("$object") {
                return class.clone();
            }
            "dict".to_string()
        }
    }
}

fn path_type_error(value: &Value) -> String {
    format!(
        "TypeError: argument should be a str or an os.PathLike object where \
         __fspath__ returns a str, not '{}'",
        type_name(value)
    )
}

/// The text of a `path` argument as `pathlib.Path(path)` sees it.
fn path_text(value: &Value) -> Result<String, String> {
    match value {
        Value::String(text) => Ok(text.clone()),
        Value::Object(o) if o.len() == 1 => match o.get("$path") {
            Some(Value::String(text)) => Ok(text.clone()),
            Some(inner) => Err(path_type_error(inner)),
            None => Err(path_type_error(value)),
        },
        _ => Err(path_type_error(value)),
    }
}

fn u16le(data: &[u8], at: usize) -> Option<u16> {
    let bytes = data.get(at..at + 2)?;
    Some(u16::from_le_bytes([bytes[0], bytes[1]]))
}

fn u32le(data: &[u8], at: usize) -> Option<u32> {
    let bytes = data.get(at..at + 4)?;
    Some(u32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]]))
}

/// `(file offset, size)` of the PE certificate table.
fn certificate_table(data: &[u8]) -> Result<(usize, usize), String> {
    if data.len() < 0x40 || &data[..2] != b"MZ" {
        return Err("authtime.Malformed: no MZ header".to_string());
    }
    let e_lfanew = u32le(data, 0x3C).unwrap_or(0) as usize;
    if e_lfanew + 24 > data.len() || data.get(e_lfanew..e_lfanew + 4) != Some(b"PE\0\0".as_slice())
    {
        return Err("authtime.Malformed: no PE signature".to_string());
    }
    let optional = e_lfanew + 24;
    if optional + 2 > data.len() {
        return Err("authtime.Malformed: truncated optional header".to_string());
    }
    let magic = u16le(data, optional).unwrap_or(0);
    let (dirs_at, count_at) = match magic {
        0x10B => (96usize, 92usize),
        0x20B => (112usize, 108usize),
        other => {
            return Err(format!(
                "authtime.Malformed: unknown optional-header magic {other:#06x}"
            ));
        }
    };
    let count_at = optional + count_at;
    if count_at + 4 > data.len() {
        return Err("authtime.Malformed: truncated optional header".to_string());
    }
    let count = u32le(data, count_at).unwrap_or(0) as usize;
    if count <= SECURITY_ENTRY {
        return Ok((0, 0));
    }
    let entry = optional + dirs_at + SECURITY_ENTRY * 8;
    if entry + 8 > data.len() {
        return Err("authtime.Malformed: truncated data directory".to_string());
    }
    let offset = u32le(data, entry).unwrap_or(0) as usize;
    let size = u32le(data, entry + 4).unwrap_or(0) as usize;
    Ok((offset, size))
}

/// One TLV at `at`: `(tag, value_at, value_end, next_at)`.
fn read_tlv(data: &[u8], mut at: usize, end: usize) -> Result<(usize, usize, usize, usize), ()> {
    if at + 2 > end {
        return Err(());
    }
    let tag = data[at] as usize;
    let first = data[at + 1] as usize;
    at += 2;
    let length = if first < 0x80 {
        first
    } else {
        let howmany = first & 0x7F;
        if howmany == 0 || howmany > 4 || at + howmany > end {
            return Err(());
        }
        let mut length: usize = 0;
        for &byte in &data[at..at + howmany] {
            length = (length << 8) | byte as usize;
        }
        at += howmany;
        length
    };
    let stop = at + length;
    if stop > end {
        return Err(());
    }
    Ok((tag, at, stop, stop))
}

/// `bytes.decode("ascii", "replace")`: one U+FFFD per non-ASCII byte.
fn ascii_replace(bytes: &[u8]) -> String {
    bytes
        .iter()
        .map(|&b| if b < 0x80 { b as char } else { '\u{FFFD}' })
        .collect()
}

fn py_whitespace(ch: char) -> bool {
    ch.is_whitespace() || ('\u{1C}'..='\u{1F}').contains(&ch)
}

fn py_strip(text: &str) -> &str {
    text.trim_matches(py_whitespace)
}

/// The first UTCTime or GeneralizedTime in `[at, end)`, as `(tag, text)`.
fn time_value(data: &[u8], mut at: usize, end: usize, depth: usize) -> Option<(usize, String)> {
    while at + 2 <= end {
        let (tag, inner_at, inner_end, nxt) = read_tlv(data, at, end).ok()?;
        if tag == TAG_UTCTIME || tag == TAG_GENERALIZEDTIME {
            let text = ascii_replace(&data[inner_at..inner_end]);
            return Some((tag, py_strip(&text).to_string()));
        }
        if tag & CONSTRUCTED != 0
            && depth < MAX_DEPTH
            && let Some(found) = time_value(data, inner_at, inner_end, depth + 1)
        {
            return Some(found);
        }
        at = nxt;
    }
    None
}

/// Walk the TLVs in `[at, end)`, returning the first `signingTime` found.
fn search(data: &[u8], mut at: usize, end: usize, depth: usize) -> Option<(usize, String)> {
    while at + 2 <= end {
        let (tag, inner_at, inner_end, nxt) = read_tlv(data, at, end).ok()?;
        if tag == 0x06 && data[inner_at..inner_end] == OID_SIGNING_TIME[..] {
            if nxt < end {
                let (_, value_at, value_end, _) = read_tlv(data, nxt, end).ok()?;
                if let Some(found) = time_value(data, value_at, value_end, depth + 1) {
                    return Some(found);
                }
            }
        } else if tag & CONSTRUCTED != 0
            && depth < MAX_DEPTH
            && let Some(found) = search(data, inner_at, inner_end, depth + 1)
        {
            return Some(found);
        }
        at = nxt;
    }
    None
}

/// Python's `int(text)` for the short ASCII slices `_parse_time` cuts:
/// surrounding whitespace, one sign, digits with single underscores between.
fn py_int_small(text: &str) -> Option<i64> {
    let text = py_strip(text);
    let mut chars = text.chars().peekable();
    let mut negative = false;
    if let Some('+') = chars.peek() {
        chars.next();
    } else if let Some('-') = chars.peek() {
        chars.next();
        negative = true;
    }
    let mut value = 0i64;
    let mut seen_digit = false;
    let mut previous_underscore = false;
    for ch in chars {
        if ch == '_' {
            if !seen_digit || previous_underscore {
                return None;
            }
            previous_underscore = true;
            continue;
        }
        let digit = ch.to_digit(10)?;
        value = value * 10 + digit as i64;
        seen_digit = true;
        previous_underscore = false;
    }
    if !seen_digit || previous_underscore {
        return None;
    }
    Some(if negative { -value } else { value })
}

fn char_slice(chars: &[char], start: usize, end: usize) -> String {
    chars[start..end].iter().collect()
}

/// A DER `UTCTime` or `GeneralizedTime` as a UTC datetime value.
fn parse_time(tag: usize, text: &str) -> Option<Value> {
    let mut body: String = text.trim_end_matches('Z').to_string();
    if let Some(dot) = body.find('.') {
        body.truncate(dot);
    }
    let chars: Vec<char> = body.chars().collect();
    let (year, rest): (i64, &[char]) = if tag == TAG_GENERALIZEDTIME {
        if chars.len() != 12 && chars.len() != 14 {
            return None;
        }
        (py_int_small(&char_slice(&chars, 0, 4))?, &chars[4..])
    } else {
        if chars.len() != 10 && chars.len() != 12 {
            return None;
        }
        let two = py_int_small(&char_slice(&chars, 0, 2))?;
        let year = if two >= 50 { 1900 + two } else { 2000 + two };
        (year, &chars[2..])
    };
    let month = py_int_small(&char_slice(rest, 0, 2))?;
    let day = py_int_small(&char_slice(rest, 2, 4))?;
    let hour = py_int_small(&char_slice(rest, 4, 6))?;
    let minute = py_int_small(&char_slice(rest, 6, 8))?;
    let second = if rest.len() >= 10 {
        py_int_small(&char_slice(rest, 8, 10))?
    } else {
        0
    };
    if valid_datetime(year, month, day, hour, minute, second) {
        Some(datetime_value(year, month, day, hour, minute, second))
    } else {
        None
    }
}

/// Port of `when` (`authtime.py:75`): a UTC midnight on the given date.
pub fn when(year: i64, month: i64, day: i64) -> Result<Value, String> {
    // CPython's datetime converts each field through a C `long` first
    // (32-bit on Windows), so anything past that overflows before the
    // range checks below.
    if !(i32::MIN as i64..=i32::MAX as i64).contains(&year)
        || !(i32::MIN as i64..=i32::MAX as i64).contains(&month)
        || !(i32::MIN as i64..=i32::MAX as i64).contains(&day)
    {
        return Err("OverflowError: Python int too large to convert to C long".to_string());
    }
    if !(1..=9999).contains(&year) {
        return Err(format!("ValueError: year must be in 1..9999, not {year}"));
    }
    if !(1..=12).contains(&month) {
        return Err(format!("ValueError: month must be in 1..12, not {month}"));
    }
    let limit = days_in_month(year, month);
    if day < 1 || day > limit {
        return Err(format!(
            "ValueError: day {day} must be in range 1..{limit} for month {month} in year {year}"
        ));
    }
    Ok(datetime_value(year, month, day, 0, 0, 0))
}

/// Port of `signing_time` (`authtime.py:233`): when `path` was signed.
pub fn signing_time(path: Value) -> Result<Option<Value>, String> {
    let text = path_text(&path)?;
    if text.contains('\0') {
        return Err("ValueError: embedded null character".to_string());
    }
    let Ok(data) = std::fs::read(&text) else {
        return Ok(None);
    };
    let Ok((offset, size)) = certificate_table(&data) else {
        return Ok(None);
    };
    if size == 0 {
        return Ok(None);
    }
    if offset + 8 > data.len() {
        return Ok(None);
    }
    let length = u32le(&data, offset).unwrap_or(0) as usize;
    let body_at = offset + 8;
    let span = length.min(size).saturating_sub(8);
    let body_end = body_at + span;
    if body_at >= body_end || body_end > data.len() {
        return Ok(None);
    }
    Ok(search(&data, body_at, body_end, 0).and_then(|(tag, text)| parse_time(tag, &text)))
}
