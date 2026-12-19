//! The Rust port of `gmrc.py`.
#![forbid(unsafe_code)]
use serde_json::{Value, json};
use std::io::{Cursor, Read};
use std::path::Path;
use std::sync::OnceLock;

pub const USER_AGENT: &str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36";
const PAYLOAD_MAGIC: u32 = 0x71F6_17D0;
const METADATA_MAGIC: u32 = 0x1F48_12BE;
const SIGNATURE_MAGIC: u32 = 0x1B81_B817;
const END_MAGIC: u32 = 0x32C4_15AB;
const CDN_HOSTS: [&str; 1] = ["https://steampipe.akamaized.net"];
const TIMEOUT: i64 = 45;

struct Service {
    url: &'static str,
    agent: Option<&'static str>,
    retry_after: bool,
}

const SERVICES: [Service; 3] = [
    Service {
        url: "https://gmrc.wudrm.com/manifest/{manifest}",
        agent: None,
        retry_after: false,
    },
    Service {
        url: "https://manifest.steam.run/api/manifest/{manifest}",
        agent: None,
        retry_after: false,
    },
    Service {
        url: "https://manifest.manifestdex.com/{manifest}",
        agent: Some("ManifestDeX/1.0"),
        retry_after: true,
    },
];

pub type HttpFn = fn(&str, i64, Option<&str>, bool) -> Option<Vec<u8>>;
static HTTP: OnceLock<HttpFn> = OnceLock::new();

pub fn set_http(fetcher: HttpFn) {
    let _ = HTTP.set(fetcher);
}

fn is_py_space(c: char) -> bool {
    matches!(c, '\t' | '\n' | '\u{0b}' | '\u{0c}' | '\r' | ' ' | '\u{1c}'..='\u{1f}'
        | '\u{85}' | '\u{a0}' | '\u{1680}' | '\u{2000}'..='\u{200a}'
        | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}')
}

fn py_isdigit(s: &str) -> bool {
    !s.is_empty()
        && s.chars().all(|c| {
            c.is_ascii_digit()
                || matches!(c, '²' | '³' | '¹' | '⁰' | '⁴' | '⁵' | '⁶' | '⁷' | '⁸' | '⁹')
                || (!c.is_ascii() && c.is_numeric() && !matches!(c, '½' | '⅓' | '⅔' | '¼' | '¾'))
        })
}

fn parse_code(text: &str) -> String {
    let stripped = text.trim_matches(is_py_space);
    if py_isdigit(stripped) && stripped.chars().count() <= 24 {
        return stripped.to_string();
    }
    let Some(start) = stripped.find("\"content\"") else {
        return String::new();
    };
    let rest = &stripped[start + 9..];
    let Some(open) = rest.find('"') else {
        return String::new();
    };
    let after = &rest[open + 1..];
    let Some(close) = after.find('"') else {
        return String::new();
    };
    let candidate = after[..close].trim_matches(is_py_space);
    if py_isdigit(candidate) && candidate.chars().count() <= 24 {
        candidate.to_string()
    } else {
        String::new()
    }
}

// ------------------------------------------------------------ manifest header

fn sections(data: &[u8]) -> Vec<(u32, Vec<u8>)> {
    let mut out = Vec::new();
    let mut at = 0usize;
    let total = data.len();
    while at + 8 <= total {
        let magic = u32::from_le_bytes([data[at], data[at + 1], data[at + 2], data[at + 3]]);
        let length =
            u32::from_le_bytes([data[at + 4], data[at + 5], data[at + 6], data[at + 7]]) as usize;
        at += 8;
        if magic == END_MAGIC {
            break;
        }
        if length > total - at {
            break;
        }
        if matches!(magic, PAYLOAD_MAGIC | METADATA_MAGIC | SIGNATURE_MAGIC) {
            out.push((magic, data[at..at + length].to_vec()));
        }
        at += length;
    }
    out
}

fn has_magic(raw: &[u8]) -> bool {
    if raw.starts_with(b"PK") {
        return true;
    }
    sections(raw)
        .iter()
        .any(|(magic, _)| *magic == PAYLOAD_MAGIC)
}

fn read_varint(data: &[u8], mut at: usize) -> (i128, usize) {
    let mut value: i128 = 0;
    let mut shift = 0u32;
    for _ in 0..10 {
        if at >= data.len() {
            return (-1, at);
        }
        let byte = data[at];
        at += 1;
        value |= ((byte & 0x7f) as i128) << shift;
        if byte & 0x80 == 0 {
            return (value, at);
        }
        shift += 7;
    }
    (-1, at)
}

fn skip_field(data: &[u8], at: usize, wire: i128) -> i128 {
    match wire {
        0 => {
            let (_, next) = read_varint(data, at);
            next as i128
        }
        1 => (at + 8) as i128,
        5 => (at + 4) as i128,
        2 => {
            let (length, next) = read_varint(data, at);
            if length < 0 {
                -1
            } else {
                next as i128 + length
            }
        }
        _ => -1,
    }
}

struct Info {
    depot_id: u128,
    manifest_id: u128,
}

fn parse_metadata(meta: &[u8]) -> Option<Info> {
    let mut info = Info {
        depot_id: 0,
        manifest_id: 0,
    };
    let mut at = 0usize;
    while at < meta.len() {
        let (tag, next) = read_varint(meta, at);
        at = next;
        if tag < 0 {
            return None;
        }
        let (field, wire) = (tag >> 3, tag & 7);
        if wire == 0 {
            let (value, next) = read_varint(meta, at);
            at = next;
            if value < 0 {
                return None;
            }
            match field {
                1 => info.depot_id = value as u128,
                2 => info.manifest_id = value as u128,
                _ => {}
            }
        } else {
            let skipped = skip_field(meta, at, wire);
            if skipped < 0 {
                return None;
            }
            at = skipped as usize;
        }
    }
    Some(info)
}

fn unwrap_zip(raw: &[u8]) -> Option<Vec<u8>> {
    let mut archive = zip::ZipArchive::new(Cursor::new(raw)).ok()?;
    let mut names: Vec<String> = Vec::new();
    for name in archive.file_names() {
        let name = name.ok()?.into_owned();
        if !name.ends_with('/') {
            names.push(name);
        }
    }
    names.sort_by(|a, b| {
        let a_manifest = a.to_lowercase().ends_with(".manifest");
        let b_manifest = b.to_lowercase().ends_with(".manifest");
        (!a_manifest).cmp(&(!b_manifest)).then_with(|| a.cmp(b))
    });
    let mut file = archive.by_name(names.first()?).ok()?;
    let mut out = Vec::new();
    file.read_to_end(&mut out).ok()?;
    Some(out)
}

fn read_from_bytes(raw: &[u8]) -> Result<Option<Info>, String> {
    if raw.len() < 8 {
        return Ok(None);
    }
    let owned;
    let data: &[u8] = if raw.starts_with(b"PK") {
        match unwrap_zip(raw) {
            Some(inner) => {
                owned = inner;
                &owned
            }
            None => return Err("TypeError: object of type 'NoneType' has no len()".to_string()),
        }
    } else {
        raw
    };
    for (magic, payload) in sections(data) {
        if magic != METADATA_MAGIC {
            continue;
        }
        return Ok(parse_metadata(&payload));
    }
    Ok(None)
}

fn manifest_is(raw: &[u8], depot_id: i64, manifest_id: i64) -> Result<bool, String> {
    let Some(info) = read_from_bytes(raw)? else {
        return Ok(false);
    };
    Ok(
        info.depot_id == depot_id as i128 as u128
            && info.manifest_id == manifest_id as i128 as u128,
    )
}

fn manifest_name(depot_id: i64, manifest_id: i64) -> String {
    format!("{depot_id}_{manifest_id}.manifest")
}

fn is_falsy(value: &Value) -> bool {
    match value {
        Value::Null => true,
        Value::Bool(b) => !b,
        Value::Number(n) => n.as_f64().is_some_and(|x| x == 0.0),
        Value::String(s) => s.is_empty(),
        Value::Array(a) => a.is_empty(),
        Value::Object(o) => o.is_empty(),
    }
}

fn out_path(out: &Value) -> Result<Option<String>, String> {
    if is_falsy(out) {
        return Ok(None);
    }
    match out {
        Value::String(s) => Ok(Some(crate::py_path_str(s)?)),
        Value::Object(o) if o.len() == 1 && o.contains_key("$path") => match o.get("$path") {
            Some(Value::String(s)) => Ok(Some(crate::py_path_str(s)?)),
            _ => Err("TypeError: expected str, bytes or os.PathLike object".to_string()),
        },
        _ => Err("TypeError: expected str, bytes or os.PathLike object".to_string()),
    }
}

fn cached_manifest(
    out: &Value,
    depot_id: i64,
    manifest_id: i64,
) -> Result<Option<(Vec<u8>, String)>, String> {
    let Some(base_text) = out_path(out)? else {
        return Ok(None);
    };
    let sub = Path::new(&base_text).join(".zaku").join("depotcache");
    let target = sub.join(manifest_name(depot_id, manifest_id));
    if !target.is_file() {
        return Ok(None);
    }
    let Ok(raw) = std::fs::read(&target) else {
        return Ok(None);
    };
    if raw.is_empty() || !manifest_is(&raw, depot_id, manifest_id)? {
        return Ok(None);
    }
    let source = format!(
        "cache {}/{}",
        sub.display(),
        manifest_name(depot_id, manifest_id)
    );
    Ok(Some((raw, source)))
}

fn cache_manifest(out: &Value, depot_id: i64, manifest_id: i64, raw: &[u8]) -> Result<(), String> {
    let Some(base_text) = out_path(out)? else {
        return Ok(());
    };
    let sub = Path::new(&base_text).join(".zaku").join("depotcache");
    let _ = std::fs::create_dir_all(&sub);
    let target = sub.join(manifest_name(depot_id, manifest_id));
    let temp = target.with_extension("part");
    if std::fs::write(&temp, raw).is_ok() {
        let _ = std::fs::rename(&temp, &target);
    }
    Ok(())
}

fn http_get(
    url: &str,
    timeout: i64,
    agent: Option<&str>,
    retry_after: bool,
) -> Result<Option<Vec<u8>>, String> {
    if timeout < -9_223_372_036 {
        return Err("OverflowError: timestamp too large to convert to C PyTime_t".to_string());
    }
    if timeout < 0 {
        return Err("ValueError: Timeout value out of range".to_string());
    }
    if timeout > 2_147_483 {
        return Err("OverflowError: timeout doesn't fit into C timeval".to_string());
    }
    Ok(HTTP
        .get()
        .and_then(|fetch| fetch(url, timeout, agent, retry_after)))
}

/// Port of `manifest_url` (`gmrc.py:110`).
pub fn manifest_url(
    depot_id: i64,
    manifest_id: i64,
    code: String,
    host: Option<String>,
) -> Result<String, String> {
    let host = host.unwrap_or_else(|| CDN_HOSTS[0].to_string());
    Ok(format!(
        "{host}/depot/{depot_id}/manifest/{manifest_id}/5/{code}"
    ))
}

/// Port of `request_code` (`gmrc.py:116`).
pub fn request_code(manifest_id: i64, timeout: Option<i64>) -> Result<Value, String> {
    let timeout = timeout.unwrap_or(TIMEOUT);
    for service in &SERVICES {
        let url = service.url.replace("{manifest}", &manifest_id.to_string());
        let Some(body) = http_get(&url, timeout, service.agent, service.retry_after)? else {
            continue;
        };
        if body.is_empty() {
            continue;
        }
        let text = String::from_utf8_lossy(&body);
        let code = parse_code(&text);
        if !code.is_empty() {
            return Ok(json!({"$tuple": [code, url]}));
        }
    }
    Ok(json!({"$tuple": ["", ""]}))
}

fn tuple_out(raw: Option<Vec<u8>>, source: String) -> Value {
    match raw {
        Some(bytes) => json!({"$tuple": [json!({"$bytes": bytes}), source]}),
        None => json!({"$tuple": [null, source]}),
    }
}

/// Port of `fetch_manifest` (`gmrc.py:140`).
pub fn fetch_manifest(
    depot_id: i64,
    manifest_id: i64,
    out: Value,
    timeout: Option<i64>,
) -> Result<Value, String> {
    let timeout = timeout.unwrap_or(TIMEOUT);
    if let Some((raw, source)) = cached_manifest(&out, depot_id, manifest_id)? {
        return Ok(tuple_out(Some(raw), source));
    }
    let pair = request_code(manifest_id, Some(timeout))?;
    let code = pair
        .get("$tuple")
        .and_then(|t| t.get(0))
        .and_then(Value::as_str)
        .unwrap_or("");
    if code.is_empty() {
        return Ok(tuple_out(None, String::new()));
    }
    for host in CDN_HOSTS {
        let url = manifest_url(
            depot_id,
            manifest_id,
            code.to_string(),
            Some(host.to_string()),
        )?;
        let Some(body) = http_get(&url, timeout, None, false)? else {
            continue;
        };
        if body.is_empty() || !has_magic(&body) || !manifest_is(&body, depot_id, manifest_id)? {
            continue;
        }
        if !is_falsy(&out) {
            cache_manifest(&out, depot_id, manifest_id, &body)?;
        }
        return Ok(tuple_out(Some(body), url));
    }
    Ok(tuple_out(None, String::new()))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn checks() {
        assert_eq!(parse_code("  12345 \n"), "12345");
        assert_eq!(parse_code("{\"content\": \"987\"}"), "987");
        assert_eq!(parse_code("nope"), "");
        assert_eq!(
            manifest_url(1, 2, "c".into(), None).unwrap(),
            "https://steampipe.akamaized.net/depot/1/manifest/2/5/c"
        );
        assert_eq!(parse_metadata(&[8, 1, 16, 2]).unwrap().depot_id, 1);
    }
}
