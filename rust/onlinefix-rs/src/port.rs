//! The Rust port of `onlinefix.py`: page decoding, anchor parsing, title scoring and URL helpers.
//!
//! Network, filesystem, subprocess and callable-based exports stay in Python. Python's standard
//! library codecs and URL/HTML helpers are supplied by the generated module through callbacks so
//! their exact behavior is preserved.

#![forbid(unsafe_code)]

use regex::Regex;
use serde_json::{Map, Value, json};
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::OnceLock;

const BASE: &str = "https://online-fix.me";
const MARKER: &str = ".onlinefix_applied";
const MATCH_THRESHOLD: f64 = 0.5;
const DOWNLOAD_TEXT: &str = "Скачать фикс с сервера";
const ARCHIVE_SUFFIXES: (&str, &str, &str) = (".rar", ".zip", ".7z");

type DecodeFn = fn(&[u8], &str, bool) -> Result<Option<String>, String>;
type MapFn = fn(&str) -> String;
type JoinFn = fn(&str, &str) -> String;

static DECODE_HELPER: OnceLock<DecodeFn> = OnceLock::new();
static UNESCAPE_HELPER: OnceLock<MapFn> = OnceLock::new();
static URLJOIN_HELPER: OnceLock<JoinFn> = OnceLock::new();
static URLPATH_HELPER: OnceLock<MapFn> = OnceLock::new();

/// Install the Python standard-library helpers used by `decode`, `anchors` and URL parsing.
pub fn set_python_helpers(
    decode: DecodeFn,
    unescape: MapFn,
    urljoin: JoinFn,
    url_path_lower: MapFn,
) {
    let _ = DECODE_HELPER.set(decode);
    let _ = UNESCAPE_HELPER.set(unescape);
    let _ = URLJOIN_HELPER.set(urljoin);
    let _ = URLPATH_HELPER.set(url_path_lower);
}

fn decode_once(raw: &[u8], encoding: &str, replace: bool) -> Result<Option<String>, String> {
    if let Some(helper) = DECODE_HELPER.get() {
        return helper(raw, encoding, replace);
    }
    if encoding.eq_ignore_ascii_case("utf-8") {
        return match String::from_utf8(raw.to_vec()) {
            Ok(text) => Ok(Some(text)),
            Err(_) if replace => Ok(Some(String::from_utf8_lossy(raw).into_owned())),
            Err(_) => Ok(None),
        };
    }
    Ok(None)
}

fn html_unescape(text: &str) -> String {
    match UNESCAPE_HELPER.get() {
        Some(helper) => helper(text),
        None => text.to_string(),
    }
}

fn url_join(base: &str, href: &str) -> String {
    match URLJOIN_HELPER.get() {
        Some(helper) => helper(base, href),
        None => href.to_string(),
    }
}

fn url_path_lower(url: &str) -> String {
    match URLPATH_HELPER.get() {
        Some(helper) => helper(url),
        None => url.to_lowercase(),
    }
}

fn json_type(value: &Value) -> &'static str {
    match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(_) => "dict",
        Value::Number(number) => {
            if number.is_i64() || number.is_u64() {
                "int"
            } else {
                "float"
            }
        }
    }
}

fn tuple_value(items: Vec<Value>) -> Value {
    let mut map = Map::new();
    map.insert("$tuple".to_string(), Value::Array(items));
    Value::Object(map)
}

fn object_value(class: &str, attrs: Value) -> Value {
    let mut map = Map::new();
    map.insert("$object".to_string(), Value::String(class.to_string()));
    map.insert("attrs".to_string(), attrs);
    Value::Object(map)
}

/// Port of `decode` (`onlinefix.py:143`).
pub fn decode(raw: Vec<u8>, charset: String) -> Result<String, String> {
    for encoding in [charset.as_str(), "utf-8", "cp1251"] {
        if encoding.is_empty() {
            continue;
        }
        match decode_once(&raw, encoding, false)? {
            Some(text) => return Ok(text),
            None => continue,
        }
    }
    match decode_once(&raw, "cp1251", true)? {
        Some(text) => Ok(text),
        None => Ok(String::new()),
    }
}

fn anchor_pairs(html: &str) -> Result<Vec<(String, String)>, String> {
    let pattern = Regex::new(r#"(?is)<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>"#)
        .map_err(|error| format!("RuntimeError: {error}"))?;
    let tags = Regex::new(r"<[^>]+>").map_err(|error| format!("RuntimeError: {error}"))?;
    let mut out = Vec::new();
    for captures in pattern.captures_iter(html) {
        let (Some(href), Some(inner)) = (captures.get(1), captures.get(2)) else {
            continue;
        };
        let stripped = tags.replace_all(inner.as_str(), " ");
        let unescaped = html_unescape(&stripped);
        let text = unescaped.split_whitespace().collect::<Vec<_>>().join(" ");
        out.push((href.as_str().to_string(), text));
    }
    Ok(out)
}

/// Port of `anchors` (`onlinefix.py:186`).
pub fn anchors(html: String) -> Result<Vec<serde_json::Value>, String> {
    let pairs = anchor_pairs(&html)?;
    Ok(pairs
        .into_iter()
        .map(|(href, text)| tuple_value(vec![Value::String(href), Value::String(text)]))
        .collect())
}

fn normalize_title(text: &str) -> String {
    text.to_lowercase()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

struct SequenceMatcher {
    a: Vec<char>,
    b: Vec<char>,
    b2j: HashMap<char, Vec<usize>>,
}

impl SequenceMatcher {
    fn new(a: &str, b: &str) -> Self {
        let a_chars: Vec<char> = a.chars().collect();
        let b_chars: Vec<char> = b.chars().collect();
        let mut b2j: HashMap<char, Vec<usize>> = HashMap::new();
        for (index, ch) in b_chars.iter().enumerate() {
            b2j.entry(*ch).or_default().push(index);
        }
        if b_chars.len() >= 200 {
            let ntest = b_chars.len() / 100 + 1;
            b2j.retain(|_, indices| indices.len() <= ntest);
        }
        Self {
            a: a_chars,
            b: b_chars,
            b2j,
        }
    }

    fn find_longest_match(
        &self,
        alo: usize,
        ahi: usize,
        blo: usize,
        bhi: usize,
    ) -> (usize, usize, usize) {
        let mut besti = alo;
        let mut bestj = blo;
        let mut bestsize = 0usize;
        let mut j2len: HashMap<usize, usize> = HashMap::new();
        for i in alo..ahi {
            let mut newj2len: HashMap<usize, usize> = HashMap::new();
            if let Some(indices) = self.b2j.get(&self.a[i]) {
                for &j in indices {
                    if j < blo {
                        continue;
                    }
                    if j >= bhi {
                        break;
                    }
                    let previous = if j == 0 {
                        0
                    } else {
                        j2len.get(&(j - 1)).copied().unwrap_or(0)
                    };
                    let k = previous + 1;
                    newj2len.insert(j, k);
                    if k > bestsize {
                        besti = i + 1 - k;
                        bestj = j + 1 - k;
                        bestsize = k;
                    }
                }
            }
            j2len = newj2len;
        }
        while besti > alo && bestj > blo && self.a[besti - 1] == self.b[bestj - 1] {
            besti -= 1;
            bestj -= 1;
            bestsize += 1;
        }
        while besti + bestsize < ahi
            && bestj + bestsize < bhi
            && self.a[besti + bestsize] == self.b[bestj + bestsize]
        {
            bestsize += 1;
        }
        (besti, bestj, bestsize)
    }

    fn matching_blocks(&self) -> Vec<(usize, usize, usize)> {
        let la = self.a.len();
        let lb = self.b.len();
        let mut queue: Vec<(usize, usize, usize, usize)> = vec![(0, la, 0, lb)];
        let mut blocks: Vec<(usize, usize, usize)> = Vec::new();
        while let Some((alo, ahi, blo, bhi)) = queue.pop() {
            let (i, j, k) = self.find_longest_match(alo, ahi, blo, bhi);
            if k > 0 {
                blocks.push((i, j, k));
                if alo < i && blo < j {
                    queue.push((alo, i, blo, j));
                }
                if i + k < ahi && j + k < bhi {
                    queue.push((i + k, ahi, j + k, bhi));
                }
            }
        }
        blocks.sort_unstable();
        let mut collapsed: Vec<(usize, usize, usize)> = Vec::new();
        let mut i1 = 0usize;
        let mut j1 = 0usize;
        let mut k1 = 0usize;
        for (i2, j2, k2) in blocks {
            if i1 + k1 == i2 && j1 + k1 == j2 {
                k1 += k2;
            } else {
                if k1 > 0 {
                    collapsed.push((i1, j1, k1));
                }
                i1 = i2;
                j1 = j2;
                k1 = k2;
            }
        }
        if k1 > 0 {
            collapsed.push((i1, j1, k1));
        }
        collapsed.push((la, lb, 0));
        collapsed
    }

    fn ratio(&self) -> f64 {
        let matches: usize = self.matching_blocks().iter().map(|block| block.2).sum();
        2.0 * (matches as f64) / ((self.a.len() + self.b.len()) as f64)
    }
}

/// Port of `ratio` (`onlinefix.py:196`).
pub fn ratio(want: String, got: String) -> Result<f64, String> {
    let left = normalize_title(&want);
    let right = normalize_title(&got);
    if left.is_empty() || right.is_empty() {
        return Ok(0.0);
    }
    Ok(SequenceMatcher::new(&left, &right).ratio())
}

fn hit_value(title: &str, url: &str, ratio: f64) -> Value {
    object_value("Hit", json!({"title": title, "url": url, "ratio": ratio}))
}

/// Port of `search_hits` (`onlinefix.py:205`).
pub fn search_hits(html: String, name: String) -> Result<Vec<serde_json::Value>, String> {
    let base = format!("{BASE}/");
    let mut seen: Vec<(String, String, f64)> = Vec::new();
    let mut index_by_url: HashMap<String, usize> = HashMap::new();
    for (href, text) in anchor_pairs(&html)? {
        if !href.contains("/games/") {
            continue;
        }
        let joined = url_join(&base, &href);
        let url = match joined.split_once('#') {
            Some((before, _)) => before.to_string(),
            None => joined,
        };
        match index_by_url.get(&url).copied() {
            Some(index) => {
                if text.chars().count() > seen[index].0.chars().count() {
                    let score = ratio(name.clone(), text.clone())?;
                    seen[index] = (text, url, score);
                }
            }
            None => {
                let score = ratio(name.clone(), text.clone())?;
                let position = seen.len();
                index_by_url.insert(url.clone(), position);
                seen.push((text, url, score));
            }
        }
    }
    Ok(seen
        .into_iter()
        .map(|(title, url, score)| hit_value(&title, &url, score))
        .collect())
}

fn hit_marker(map: &Map<String, Value>) -> Option<&Map<String, Value>> {
    if map.get("$object").and_then(Value::as_str) == Some("Hit") {
        return Some(map);
    }
    if map.len() == 1
        && let Some(Value::Object(inner)) = map.get("$object")
        && inner.get("$object").and_then(Value::as_str) == Some("Hit")
    {
        return Some(inner);
    }
    None
}

fn hit_attrs(value: &Value) -> Result<Map<String, Value>, String> {
    match value {
        Value::Object(map) => {
            if let Some(marker) = hit_marker(map) {
                match marker.get("attrs") {
                    Some(Value::Object(attrs)) => Ok(attrs.clone()),
                    _ => Err("AttributeError: 'dict' object has no attribute 'ratio'".to_string()),
                }
            } else {
                Err("AttributeError: 'dict' object has no attribute 'ratio'".to_string())
            }
        }
        other => Err(format!(
            "AttributeError: '{}' object has no attribute 'ratio'",
            json_type(other)
        )),
    }
}

/// Port of `best` (`onlinefix.py:243`).
pub fn best(
    hits: Vec<serde_json::Value>,
    name: String,
) -> Result<Option<serde_json::Value>, String> {
    let name_given = !name.is_empty();
    let mut scored: Vec<(&Value, f64)> = Vec::new();
    for hit in &hits {
        let attrs = hit_attrs(hit)?;
        let value = hit_ratio_from_map_from_attrs(&attrs)?;
        if !name_given || value != 0.0 {
            scored.push((hit, value));
        }
    }
    if scored.is_empty() {
        return Ok(None);
    }
    let mut winner = 0usize;
    for index in 1..scored.len() {
        if scored[index].1 > scored[winner].1 {
            winner = index;
        }
    }
    if scored[winner].1 >= MATCH_THRESHOLD {
        let attrs = hit_attrs(scored[winner].0)?;
        return Ok(Some(object_value("Hit", Value::Object(attrs))));
    }
    Ok(None)
}

fn marker_floats(value: &Value) -> Option<f64> {
    let Value::Object(map) = value else {
        return None;
    };
    if map.len() != 1 {
        return None;
    }
    if let Some(Value::String(text)) = map.get("$num") {
        return Some(match text.as_str() {
            "NaN" => f64::NAN,
            "Infinity" => f64::INFINITY,
            "-Infinity" => f64::NEG_INFINITY,
            "-0" => -0.0,
            _ => 0.0,
        });
    }
    if let Some(Value::String(text)) = map.get("$float") {
        return text.parse::<f64>().ok();
    }
    None
}

fn hit_ratio_from_map_from_attrs(attrs: &Map<String, Value>) -> Result<f64, String> {
    match attrs.get("ratio") {
        None => Ok(0.0),
        Some(Value::Number(number)) => Ok(number.as_f64().unwrap_or(0.0)),
        Some(Value::Bool(flag)) => Ok(if *flag { 1.0 } else { 0.0 }),
        Some(Value::Null) => Ok(0.0),
        Some(value @ Value::Object(_)) if marker_floats(value).is_some() => {
            Ok(marker_floats(value).unwrap_or(0.0))
        }
        Some(other) => Err(format!(
            "TypeError: '{}' object cannot be interpreted as a number",
            json_type(other)
        )),
    }
}

/// Port of `fix_link` (`onlinefix.py:251`).
pub fn fix_link(html: String, page_url: String) -> Result<String, String> {
    let needle = DOWNLOAD_TEXT.to_lowercase();
    for (href, text) in anchor_pairs(&html)? {
        if text.to_lowercase().contains(&needle) {
            return Ok(url_join(&page_url, &href));
        }
    }
    Ok(String::new())
}

/// Port of `listing_links` (`onlinefix.py:263`).
pub fn listing_links(html: String, url: String) -> Result<serde_json::Value, String> {
    let mut dirs: Vec<Value> = Vec::new();
    let mut files: Vec<Value> = Vec::new();
    for (href, _text) in anchor_pairs(&html)? {
        if href.starts_with("..") {
            continue;
        }
        let target = url_join(&url, &href);
        let path = url_path_lower(&target);
        if path.ends_with('/') {
            dirs.push(Value::String(target));
        } else if path.ends_with(ARCHIVE_SUFFIXES.0)
            || path.ends_with(ARCHIVE_SUFFIXES.1)
            || path.ends_with(ARCHIVE_SUFFIXES.2)
        {
            files.push(Value::String(target));
        }
    }
    Ok(tuple_value(vec![Value::Array(dirs), Value::Array(files)]))
}

fn path_argument(value: &Value) -> Result<String, String> {
    match value {
        Value::String(text) => Ok(text.clone()),
        Value::Object(map) if map.len() == 1 => match map.get("$path") {
            Some(Value::String(text)) => Ok(text.clone()),
            Some(Value::Object(inner)) => match inner.get("$bytes") {
                Some(Value::Array(bytes)) => {
                    let raw: Vec<u8> = bytes
                        .iter()
                        .filter_map(Value::as_u64)
                        .map(|byte| byte as u8)
                        .collect();
                    Ok(String::from_utf8_lossy(&raw).into_owned())
                }
                _ => Err(path_type_error("dict")),
            },
            _ => Err(path_type_error("dict")),
        },
        other => Err(path_type_error(json_type(other))),
    }
}

fn path_type_error(kind: &str) -> String {
    format!(
        "TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not '{kind}'"
    )
}

/// Port of `applied` (`onlinefix.py:521`).
pub fn applied(game_dir: serde_json::Value) -> Result<bool, String> {
    let directory = path_argument(&game_dir)?;
    let candidate = PathBuf::from(directory).join(MARKER);
    Ok(candidate.is_file())
}
