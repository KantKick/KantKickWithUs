//! The Rust port of `steamapi.py`.
//!
//! Networking and logging are injected callbacks so the parser, cache and query
//! selection logic stay pure Rust. The PyO3 binding wires them to Python's
//! `urllib.request` and the original `log` module, matching the source's
//! stdlib-only transport.

#![forbid(unsafe_code)]

use std::collections::HashMap;
use std::sync::{Mutex, OnceLock};

use serde_json::{Map, Value, json};

pub const USER_AGENT: &str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 \
                         (KHTML, like Gecko) Chrome/122.0 Safari/537.36";
const STORE: &str = "https://store.steampowered.com";
const TIMEOUT: i64 = 20;

static FETCHER: OnceLock<fn(&str, i64) -> Option<String>> = OnceLock::new();
static LOGGER: OnceLock<fn(&str, &str)> = OnceLock::new();
static DETAILS_CACHE: OnceLock<Mutex<HashMap<i64, Option<Value>>>> = OnceLock::new();

/// Install the text transport used for store requests.
pub fn set_fetcher(fetcher: fn(&str, i64) -> Option<String>) {
    let _ = FETCHER.set(fetcher);
}

/// Install the sink for `log.note` / `log.warn` messages.
pub fn set_logger(logger: fn(&str, &str)) {
    let _ = LOGGER.set(logger);
}

fn emit(level: &str, message: &str) {
    if let Some(sink) = LOGGER.get() {
        sink(level, message);
    }
}

fn details_cache() -> &'static Mutex<HashMap<i64, Option<Value>>> {
    DETAILS_CACHE.get_or_init(|| Mutex::new(HashMap::new()))
}

fn cache_get(appid: i64) -> Option<Option<Value>> {
    details_cache()
        .lock()
        .ok()
        .and_then(|guard| guard.get(&appid).cloned())
}

fn cache_set(appid: i64, value: Option<Value>) {
    if let Ok(mut guard) = details_cache().lock() {
        guard.insert(appid, value);
    }
}

fn get_text(url: &str, timeout: i64) -> Option<String> {
    FETCHER.get().copied().and_then(|fetch| fetch(url, timeout))
}

fn get_json(url: &str, timeout: i64) -> Option<Value> {
    let body = get_text(url, timeout)?;
    if body.is_empty() {
        return None;
    }
    match serde_json::from_str::<Value>(&body) {
        Ok(Value::Object(map)) => Some(Value::Object(map)),
        Ok(_) => None,
        Err(_) => {
            emit("note", "store answered with something that is not JSON");
            None
        }
    }
}

fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(flag)) => *flag,
        Some(Value::Number(number)) => number.as_f64().is_some_and(|x| x != 0.0),
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(map)) => !map.is_empty(),
    }
}

fn py_str_value(value: &Value) -> String {
    match value {
        Value::Null => "None".to_string(),
        Value::Bool(true) => "True".to_string(),
        Value::Bool(false) => "False".to_string(),
        Value::Number(number) => number.to_string(),
        Value::String(text) => text.clone(),
        Value::Array(items) => {
            let parts: Vec<String> = items.iter().map(py_repr_value).collect();
            format!("[{}]", parts.join(", "))
        }
        Value::Object(map) => {
            let parts: Vec<String> = map
                .iter()
                .map(|(key, item)| {
                    let quoted = key.replace('\\', "\\\\").replace('\'', "\\'");
                    format!("'{}': {}", quoted, py_repr_value(item))
                })
                .collect();
            format!("{{{}}}", parts.join(", "))
        }
    }
}

fn py_repr_value(value: &Value) -> String {
    match value {
        Value::String(text) => {
            let quoted = text.replace('\\', "\\\\").replace('\'', "\\'");
            format!("'{quoted}'")
        }
        other => py_str_value(other),
    }
}

fn py_int_like(value: &Value) -> Result<i64, String> {
    match value {
        Value::Bool(flag) => Ok(i64::from(*flag)),
        Value::Number(number) => {
            if let Some(value) = number.as_i64() {
                Ok(value)
            } else if let Some(value) = number.as_u64() {
                i64::try_from(value)
                    .map_err(|_| "OverflowError: int too large to convert".to_string())
            } else if let Some(value) = number.as_f64() {
                if value.is_nan() || value.is_infinite() {
                    Err("ValueError: cannot convert float NaN to integer".to_string())
                } else {
                    Ok(value.trunc() as i64)
                }
            } else {
                Err("ValueError: invalid number".to_string())
            }
        }
        Value::String(text) => {
            let trimmed = text.trim();
            let cleaned: String = trimmed.chars().filter(|ch| *ch != '_').collect();
            if cleaned.is_empty() {
                return Err(format!(
                    "ValueError: invalid literal for int() with base 10: '{text}'"
                ));
            }
            cleaned.parse::<i64>().map_err(|_| {
                format!("ValueError: invalid literal for int() with base 10: '{text}'")
            })
        }
        Value::Null => Err(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not 'NoneType'"
                .to_string(),
        ),
        Value::Array(_) | Value::Object(_) => {
            Err("TypeError: int() argument must be a string, a bytes-like object or a real number".to_string())
        }
    }
}

fn make_store_app(
    appid: i64,
    name: Value,
    kind: Value,
    is_free: bool,
    developers: Vec<Value>,
    extra: Value,
) -> Value {
    let attrs = Map::from_iter([
        ("appid".to_string(), json!(appid)),
        ("name".to_string(), name),
        ("type".to_string(), kind),
        ("is_free".to_string(), json!(is_free)),
        ("developers".to_string(), Value::Array(developers)),
        ("extra".to_string(), extra),
    ]);
    json!({"$object": "StoreApp", "attrs": Value::Object(attrs)})
}

fn entry_for(data: &Map<String, Value>, appid: i64) -> Option<&Value> {
    if let Some(entry) = data.get(&appid.to_string())
        && let Some(object) = entry.as_object()
        && truthy(object.get("success"))
    {
        return Some(entry);
    }
    data.values().find(|value| {
        value
            .as_object()
            .is_some_and(|object| truthy(object.get("success")))
    })
}

/// Port of `store_app_from` (`steamapi.py:138`).
pub fn store_app_from(
    data: serde_json::Value,
    appid: i64,
) -> Result<Option<serde_json::Value>, String> {
    let Value::Object(data) = data else {
        return Ok(None);
    };
    let Some(entry) = entry_for(&data, appid) else {
        return Ok(None);
    };
    let Some(body) = entry.get("data").and_then(Value::as_object) else {
        return Ok(None);
    };

    let empty = Map::new();
    let overview = body
        .get("price_overview")
        .filter(|value| truthy(Some(*value)))
        .and_then(Value::as_object)
        .unwrap_or(&empty);

    let resolved_appid = match body.get("steam_appid") {
        Some(value) if truthy(Some(value)) => py_int_like(value)?,
        _ => appid,
    };
    let name = body
        .get("name")
        .filter(|value| truthy(Some(*value)))
        .cloned()
        .unwrap_or_else(|| Value::String(String::new()));
    let kind = body
        .get("type")
        .filter(|value| truthy(Some(*value)))
        .cloned()
        .unwrap_or_else(|| Value::String(String::new()));
    let is_free = truthy(overview.get("is_free")) || truthy(body.get("is_free"));

    let mut developers = Vec::new();
    if let Some(raw) = body.get("developers").filter(|value| truthy(Some(*value))) {
        match raw {
            Value::Array(items) => {
                developers = items
                    .iter()
                    .map(|item| Value::String(py_str_value(item)))
                    .collect();
            }
            Value::String(text) => {
                developers = text
                    .chars()
                    .map(|ch| Value::String(ch.to_string()))
                    .collect();
            }
            Value::Object(map) => {
                developers = map.keys().map(|key| Value::String(key.clone())).collect();
            }
            _ => {
                return Err("TypeError: developers value is not iterable".to_string());
            }
        }
    }

    Ok(Some(make_store_app(
        resolved_appid,
        name,
        kind,
        is_free,
        developers,
        Value::Object(body.clone()),
    )))
}

/// Port of `app_details` (`steamapi.py:168`).
pub fn app_details(appid: i64) -> Result<Option<serde_json::Value>, String> {
    if let Some(cached) = cache_get(appid) {
        return Ok(cached);
    }
    let url = format!("{STORE}/api/appdetails?appids={appid}&filters=basic,price_overview");
    let data = get_json(&url, TIMEOUT).unwrap_or_else(|| Value::Object(Map::new()));
    let info = store_app_from(data, appid)?;
    cache_set(appid, info.clone());
    Ok(info)
}

/// Port of `dlc_ids` (`steamapi.py:182`).
pub fn dlc_ids(appid: i64) -> Result<Vec<i64>, String> {
    let Some(info) = app_details(appid)? else {
        return Ok(Vec::new());
    };
    let Some(raw) = info
        .get("attrs")
        .and_then(Value::as_object)
        .and_then(|attrs| attrs.get("extra"))
        .and_then(Value::as_object)
        .and_then(|extra| extra.get("dlc"))
        .and_then(Value::as_array)
    else {
        return Ok(Vec::new());
    };
    let mut out = Vec::new();
    for value in raw {
        let Ok(number) = py_int_like(value) else {
            continue;
        };
        if number > 0 && !out.contains(&number) {
            out.push(number);
        }
    }
    Ok(out)
}

/// Port of `dlc_entries` (`steamapi.py:218`).
pub fn dlc_entries(appid: i64) -> Result<Vec<serde_json::Value>, String> {
    let mut out = Vec::new();
    for dlc in dlc_ids(appid)? {
        let info = app_details(dlc)?;
        let name = info
            .as_ref()
            .and_then(|value| value.get("attrs"))
            .and_then(Value::as_object)
            .and_then(|attrs| attrs.get("name"))
            .filter(|value| truthy(Some(*value)))
            .cloned()
            .unwrap_or_else(|| Value::String(String::new()));
        out.push(json!({"$tuple": [json!(dlc), name]}));
    }
    Ok(out)
}

fn is_game_info(info: &Value) -> bool {
    match info
        .get("attrs")
        .and_then(Value::as_object)
        .and_then(|attrs| attrs.get("type"))
    {
        Some(Value::String(kind)) => kind == "game" || kind.is_empty(),
        _ => false,
    }
}

/// Port of `is_valid_game_candidate` (`steamapi.py:238`).
pub fn is_valid_game_candidate(appid: serde_json::Value) -> Result<bool, String> {
    let Ok(number) = py_int_like(&appid) else {
        return Ok(false);
    };
    let info = app_details(number)?;
    Ok(info.as_ref().is_some_and(is_game_info))
}

fn as_game(appid: i64, fallback_name: &str) -> Result<Option<Value>, String> {
    let Some(mut info) = app_details(appid)? else {
        return Ok(None);
    };
    if !is_game_info(&info) {
        return Ok(None);
    }
    let mut changed = false;
    if let Some(attrs) = info.get_mut("attrs").and_then(Value::as_object_mut)
        && !truthy(attrs.get("name"))
        && !fallback_name.is_empty()
    {
        attrs.insert("name".to_string(), Value::String(fallback_name.to_string()));
        changed = true;
    }
    if changed {
        cache_set(appid, Some(info.clone()));
    }
    Ok(Some(info))
}

fn limit_cap(limit: i64) -> usize {
    match limit.saturating_mul(3) {
        value if value > 0 => usize::try_from(value).unwrap_or(usize::MAX),
        _ => 0,
    }
}

fn encode_component(text: &str) -> String {
    let mut out = String::new();
    for byte in text.as_bytes() {
        let value = *byte;
        if value.is_ascii_alphanumeric() || matches!(value, b'-' | b'_' | b'.' | b'~') {
            out.push(value as char);
        } else if value == b' ' {
            out.push('+');
        } else {
            out.push('%');
            for shift in [4, 0] {
                if let Some(digit) = char::from_digit(u32::from((value >> shift) & 0x0F), 16) {
                    out.push(digit.to_ascii_uppercase());
                }
            }
        }
    }
    out
}

fn urlencode(pairs: &[(&str, &str)]) -> String {
    let mut out = String::new();
    for (index, (key, value)) in pairs.iter().enumerate() {
        if index > 0 {
            out.push('&');
        }
        out.push_str(&encode_component(key));
        out.push('=');
        out.push_str(&encode_component(value));
    }
    out
}

fn from_store_search(query: &str, limit: i64) -> Result<Vec<Value>, String> {
    let encoded = urlencode(&[("term", query), ("l", "en"), ("cc", "US")]);
    let url = format!("{STORE}/api/storesearch/?{encoded}");
    let Some(Value::Object(data)) = get_json(&url, TIMEOUT) else {
        return Ok(Vec::new());
    };
    if data.is_empty() {
        return Ok(Vec::new());
    }
    let cap = limit_cap(limit);
    let items = data
        .get("items")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    let mut results = Vec::new();
    for entry in items.into_iter().take(cap) {
        let Some(object) = entry.as_object() else {
            continue;
        };
        let Some(raw_id) = object.get("id") else {
            continue;
        };
        if !truthy(Some(raw_id)) {
            continue;
        }
        let text = py_str_value(raw_id);
        if text.is_empty() || !text.chars().all(|ch| ch.is_ascii_digit()) {
            continue;
        }
        let Ok(number) = text.parse::<i64>() else {
            continue;
        };
        let fallback = object
            .get("name")
            .filter(|value| truthy(Some(*value)))
            .map(py_str_value)
            .unwrap_or_default();
        if let Some(found) = as_game(number, &fallback)? {
            results.push(found);
        }
        if results.len() as i64 >= limit {
            break;
        }
    }
    Ok(results)
}

fn scan_pattern(body: &str, prefix: &str, quote: bool) -> Vec<i64> {
    let mut found = Vec::new();
    let mut cursor = 0usize;
    while let Some(relative) = body.get(cursor..).and_then(|rest| rest.find(prefix)) {
        let prefix_start = cursor + relative;
        let digits_start = prefix_start + prefix.len();
        let mut end = digits_start;
        while let Some(byte) = body.as_bytes().get(end) {
            if byte.is_ascii_digit() {
                end += 1;
            } else {
                break;
            }
        }
        if end > digits_start {
            let closed = !quote || body.as_bytes().get(end).copied() == Some(b'"');
            if closed {
                if let Ok(number) = body[digits_start..end].parse::<i64>() {
                    found.push(number);
                }
                cursor = end + usize::from(quote);
                continue;
            }
        }
        cursor = prefix_start + 1;
    }
    found
}

fn appids_from_markup(body: &str) -> Vec<i64> {
    let mut found = Vec::new();
    for number in scan_pattern(body, "data-ds-appid=\"", true) {
        if !found.contains(&number) {
            found.push(number);
        }
    }
    if !found.is_empty() {
        return found;
    }
    for number in scan_pattern(body, "/app/", false) {
        if !found.contains(&number) {
            found.push(number);
        }
    }
    found
}

fn from_suggest_markup(query: &str, limit: i64) -> Result<Vec<Value>, String> {
    let encoded = urlencode(&[("term", query), ("f", "games"), ("cc", "US"), ("l", "en")]);
    let url = format!("{STORE}/search/suggest?{encoded}");
    let Some(body) = get_text(&url, TIMEOUT) else {
        return Ok(Vec::new());
    };
    if body.is_empty() {
        return Ok(Vec::new());
    }
    let cap = limit_cap(limit);
    let mut candidates = Vec::new();
    let first = body.trim_start().chars().next();
    if (first.is_none() || matches!(first, Some('{') | Some('[')))
        && let Ok(Value::Object(data)) = serde_json::from_str::<Value>(&body)
        && let Some(Value::Array(ids)) = data.get("ids")
    {
        for entry in ids.iter().take(cap) {
            let Some(object) = entry.as_object() else {
                continue;
            };
            let Some(raw) = object.get("id") else {
                continue;
            };
            if !truthy(Some(raw)) {
                continue;
            }
            let text = py_str_value(raw);
            if !text.is_empty()
                && text.chars().all(|ch| ch.is_ascii_digit())
                && let Ok(number) = text.parse::<i64>()
            {
                candidates.push(number);
            }
        }
    }
    if candidates.is_empty() {
        candidates = appids_from_markup(&body).into_iter().take(cap).collect();
    }

    let mut results = Vec::new();
    for appid in candidates {
        if let Some(found) = as_game(appid, "")? {
            results.push(found);
        }
        if results.len() as i64 >= limit {
            break;
        }
    }
    Ok(results)
}

/// Port of `search` (`steamapi.py:326`).
///
/// `limit` defaults to `8` in the source.
pub fn search(query: String, limit: i64) -> Result<Vec<serde_json::Value>, String> {
    let query = query.trim().to_string();
    if query.is_empty() {
        return Ok(Vec::new());
    }
    let results = from_store_search(&query, limit)?;
    if !results.is_empty() {
        return Ok(results);
    }
    emit(
        "note",
        "store search returned nothing usable; trying the suggest endpoint",
    );
    from_suggest_markup(&query, limit)
}

/// Port of `resolve` (`steamapi.py:338`).
pub fn resolve(query: String) -> Result<Option<serde_json::Value>, String> {
    let query = query.trim().to_string();
    if query.is_empty() {
        return Ok(None);
    }
    if query.chars().all(|ch| ch.is_ascii_digit())
        && let Ok(appid) = query.parse::<i64>()
    {
        let info = app_details(appid)?;
        if let Some(info) = &info {
            if is_game_info(info) {
                return Ok(Some(info.clone()));
            }
            let kind = info
                .get("attrs")
                .and_then(Value::as_object)
                .and_then(|attrs| attrs.get("type"))
                .and_then(Value::as_str)
                .filter(|text| !text.is_empty())
                .unwrap_or("unknown");
            emit(
                "warn",
                &format!("app id {query} is a {kind} entry, not a game"),
            );
        } else {
            emit("warn", &format!("app id {query} is not on the store"));
        }
    }
    let candidates = search(query.clone(), 8)?;
    if candidates.is_empty() {
        return Ok(None);
    }
    for candidate in &candidates {
        let name = candidate
            .get("attrs")
            .and_then(Value::as_object)
            .and_then(|attrs| attrs.get("name"))
            .and_then(Value::as_str);
        if let Some(name) = name
            && !name.is_empty()
            && name.to_lowercase() == query.to_lowercase()
        {
            return Ok(Some(candidate.clone()));
        }
    }
    let mut candidates = candidates;
    if candidates.is_empty() {
        Ok(None)
    } else {
        Ok(Some(candidates.remove(0)))
    }
}
