//! The Rust port of `keys.py`.
//!
//! Python-side glue in `lib.rs` does pathlib, VDF, logging, cache/network I/O and
//! construction of the kept `Resolution` dataclass. Everything else -- key file
//! and VDF walking, Lua key extraction, pool flattening, resolution state,
//! corroboration and flag-key attachment -- lives here.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};

fn marked(key: &str, value: Value) -> Value {
    Value::Object(Map::from_iter([(key.to_string(), value)]))
}

fn type_name(value: &Value) -> String {
    match value {
        Value::Null => "NoneType".into(),
        Value::Bool(_) => "bool".into(),
        Value::Number(n) => {
            if n.is_f64() {
                "float".into()
            } else {
                "int".into()
            }
        }
        Value::String(_) => "str".into(),
        Value::Array(_) => "list".into(),
        Value::Object(o) => {
            if o.len() == 2
                && let Some(Value::String(class)) = o.get("$object")
            {
                return class.clone();
            }
            if o.len() == 1 {
                return match o.keys().next().map(String::as_str) {
                    Some("$tuple") => "tuple".into(),
                    Some("$set") => "set".into(),
                    Some("$bytes") => "bytes".into(),
                    Some("$path") => "WindowsPath".into(),
                    Some("$int") => "int".into(),
                    Some("$float") | Some("$num") => "float".into(),
                    Some("$object") => "dict".into(),
                    _ => "dict".into(),
                };
            }
            "dict".into()
        }
    }
}

fn key_error(text: &str) -> String {
    format!("KeyError: {text}")
}

fn is_truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                i != 0
            } else if let Some(u) = n.as_u64() {
                u != 0
            } else {
                n.as_f64().is_some_and(|f| f != 0.0)
            }
        }
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => {
            if o.len() == 2 && o.contains_key("$object") && o.contains_key("attrs") {
                return true;
            }
            if o.len() == 2 && o.contains_key("$object") && o.contains_key("$has_state") {
                return true;
            }
            if o.len() == 1
                && let Some(inner) = o.values().next()
            {
                return match inner {
                    Value::Array(a) => !a.is_empty(),
                    Value::Object(m) => !m.is_empty(),
                    Value::String(s) => match o.keys().next().map(String::as_str) {
                        Some("$int") => canonical_int(s) != "0",
                        Some("$float") | Some("$num") => s != "0" && s != "-0",
                        _ => !s.is_empty(),
                    },
                    _ => true,
                };
            }
            !o.is_empty()
        }
    }
}

fn canonical_int(text: &str) -> String {
    let text = text.strip_prefix('+').unwrap_or(text);
    if let Ok(v) = text.parse::<i128>() {
        return v.to_string();
    }
    let (neg, digits) = match text.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, text),
    };
    let digits = digits.trim_start_matches('0');
    if digits.is_empty() {
        "0".into()
    } else if neg {
        format!("-{digits}")
    } else {
        digits.to_string()
    }
}

fn py_whitespace(ch: char) -> bool {
    ch.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&ch)
}

fn py_strip(text: &str) -> &str {
    text.trim_matches(py_whitespace)
}

fn py_lower(text: &str) -> String {
    text.chars().flat_map(char::to_lowercase).collect()
}

fn py_splitlines(text: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut start = 0;
    let bytes = text.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        let ch = text[i..].chars().next().unwrap_or('\0');
        let is_break = matches!(
            ch,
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
        if is_break {
            out.push(&text[start..i]);
            if ch == '\r' && text[i + 1..].starts_with('\n') {
                i += 2;
            } else {
                i += ch.len_utf8();
            }
            start = i;
        } else {
            i += ch.len_utf8();
        }
    }
    if start < text.len() {
        out.push(&text[start..]);
    }
    out
}

fn normalize_float(f: f64) -> Option<String> {
    if f == 0.0 {
        return Some("n:0".into());
    }
    if f.fract() == 0.0 && f.abs() < 1.0e18 {
        return Some(format!("n:{}", f as i128));
    }
    if f.is_nan() {
        return Some("f:nan".into());
    }
    if f.is_infinite() {
        return Some(if f > 0.0 {
            "f:inf".into()
        } else {
            "f:-inf".into()
        });
    }
    Some(format!("f:{f:?}"))
}

fn hash_key(value: &Value) -> Option<String> {
    match value {
        Value::Null => Some("N".into()),
        Value::Bool(true) => Some("n:1".into()),
        Value::Bool(false) => Some("n:0".into()),
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                Some(format!("n:{i}"))
            } else if let Some(u) = n.as_u64() {
                Some(format!("n:{u}"))
            } else {
                n.as_f64().and_then(normalize_float)
            }
        }
        Value::String(s) => Some(format!("s:{s}")),
        Value::Array(_) => None,
        Value::Object(o) => {
            if o.len() == 2 && o.contains_key("$object") && o.contains_key("attrs") {
                return Some(format!(
                    "o:{}",
                    serde_json::to_string(value).unwrap_or_default()
                ));
            }
            if o.len() == 1 {
                let (marker, inner) = o.iter().next()?;
                return match marker.as_str() {
                    "$int" => inner.as_str().map(|s| format!("n:{}", canonical_int(s))),
                    "$float" => inner
                        .as_str()
                        .and_then(|s| s.parse::<f64>().ok())
                        .and_then(normalize_float),
                    "$num" => match inner.as_str() {
                        Some("-0") => Some("n:0".into()),
                        Some("NaN") => Some("f:nan".into()),
                        Some("Infinity") => Some("f:inf".into()),
                        Some("-Infinity") => Some("f:-inf".into()),
                        _ => None,
                    },
                    "$tuple" => {
                        let items = inner.as_array()?;
                        let mut parts = Vec::with_capacity(items.len());
                        for item in items {
                            parts.push(hash_key(item)?);
                        }
                        Some(format!("t:[{}]", parts.join(",")))
                    }
                    "$path" => inner.as_str().map(|s| format!("p:{s}")),
                    _ => None,
                };
            }
            None
        }
    }
}

fn dict_entries(value: &Value) -> Option<Vec<(Value, Value)>> {
    let Value::Object(o) = value else {
        return None;
    };
    if o.len() == 1 {
        if let Some(Value::Array(pairs)) = o.get("$dict") {
            let mut entries = Vec::with_capacity(pairs.len());
            for pair in pairs {
                let arr = pair.as_array()?;
                if arr.len() != 2 {
                    return None;
                }
                entries.push((arr[0].clone(), arr[1].clone()));
            }
            return Some(entries);
        }
        if let Some(Value::Object(inner)) = o.get("$object") {
            return Some(
                inner
                    .iter()
                    .map(|(k, v)| (Value::String(k.clone()), v.clone()))
                    .collect(),
            );
        }
    }
    if o.len() == 2 && o.contains_key("$object") {
        return None;
    }
    if o.keys().all(|k| k.starts_with('$')) && o.len() == 1 {
        return None;
    }
    Some(
        o.iter()
            .map(|(k, v)| (Value::String(k.clone()), v.clone()))
            .collect(),
    )
}

pub fn dict_len(value: &Value) -> Option<usize> {
    dict_entries(value).map(|e| e.len())
}

fn dict_get(value: &Value, key: &Value) -> Result<Option<Value>, String> {
    let entries = dict_entries(value).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(value)
        )
    })?;
    let kh =
        hash_key(key).ok_or_else(|| format!("TypeError: unhashable type: '{}'", type_name(key)))?;
    for (k, v) in entries {
        if let Some(h) = hash_key(&k)
            && h == kh
        {
            return Ok(Some(v));
        }
    }
    Ok(None)
}

fn dict_contains(value: &Value, key: &Value) -> Result<bool, String> {
    let entries = dict_entries(value).ok_or_else(|| {
        format!(
            "TypeError: argument of type '{}' is not a container or iterable",
            type_name(value)
        )
    })?;
    let kh =
        hash_key(key).ok_or_else(|| format!("TypeError: unhashable type: '{}'", type_name(key)))?;
    for (k, _) in entries {
        if hash_key(&k).as_deref() == Some(kh.as_str()) {
            return Ok(true);
        }
    }
    Ok(false)
}

fn dict_set(value: &mut Value, key: Value, val: Value) -> Result<(), String> {
    let Some(entries) = dict_entries(value) else {
        return Err(format!(
            "TypeError: '{}' object does not support item assignment",
            type_name(value)
        ));
    };
    let kh = hash_key(&key)
        .ok_or_else(|| format!("TypeError: unhashable type: '{}'", type_name(&key)))?;
    let mut updated = entries.clone();
    let mut found = false;
    for (k, v) in &mut updated {
        if hash_key(k).as_deref() == Some(kh.as_str()) {
            *v = val.clone();
            found = true;
            break;
        }
    }
    if !found {
        updated.push((key.clone(), val.clone()));
    }
    let mut map = Map::new();
    map.insert(
        "$dict".into(),
        Value::Array(
            updated
                .into_iter()
                .map(|(k, v)| Value::Array(vec![k, v]))
                .collect(),
        ),
    );
    *value = Value::Object(map);
    Ok(())
}

fn seq_items(value: &Value) -> Result<Vec<Value>, String> {
    match value {
        Value::Array(items) => Ok(items.clone()),
        Value::String(text) => Ok(text.chars().map(|c| Value::String(c.to_string())).collect()),
        Value::Object(o) => {
            if o.len() == 1 {
                let (marker, inner) = match o.iter().next() {
                    Some(pair) => pair,
                    None => return Err(not_iterable(value)),
                };
                match marker.as_str() {
                    "$tuple" | "$set" | "$bytes" => {
                        return inner.as_array().cloned().ok_or_else(|| not_iterable(value));
                    }
                    _ => {}
                }
            }
            if let Some(entries) = dict_entries(value) {
                return Ok(entries.into_iter().map(|(k, _)| k).collect());
            }
            Err(not_iterable(value))
        }
        _ => Err(not_iterable(value)),
    }
}

fn not_iterable(value: &Value) -> String {
    format!("TypeError: '{}' object is not iterable", type_name(value))
}

fn py_equal(a: &Value, b: &Value) -> bool {
    hash_key(a).is_some() && hash_key(a) == hash_key(b)
}

fn compare_values(a: &Value, b: &Value) -> Result<std::cmp::Ordering, String> {
    let num = |v: &Value| -> Option<f64> {
        match v {
            Value::Bool(x) => Some(if *x { 1.0 } else { 0.0 }),
            Value::Number(n) => n.as_f64(),
            Value::Object(o) if o.len() == 1 => match o.get("$int").and_then(Value::as_str) {
                Some(s) => canonical_int(s).parse::<f64>().ok(),
                None => match o.get("$float").and_then(Value::as_str) {
                    Some(s) => s.parse::<f64>().ok(),
                    None => None,
                },
            },
            _ => None,
        }
    };
    match (a, b) {
        (Value::String(x), Value::String(y)) => Ok(x.cmp(y)),
        _ => {
            if let (Some(x), Some(y)) = (num(a), num(b)) {
                return Ok(x.partial_cmp(&y).unwrap_or(std::cmp::Ordering::Equal));
            }
            Err(format!(
                "'<' not supported between instances of '{}' and '{}'",
                py_type_label(a),
                py_type_label(b)
            ))
        }
    }
}

fn py_type_label(value: &Value) -> String {
    match value {
        Value::Object(o) if o.len() == 1 && o.contains_key("$float") => "float".into(),
        _ => type_name(value),
    }
}

fn sorted_unique(items: Vec<Value>) -> Result<Vec<Value>, String> {
    let mut unique: Vec<Value> = Vec::new();
    let mut hashes: Vec<String> = Vec::new();
    for item in items {
        let h = hash_key(&item)
            .ok_or_else(|| format!("TypeError: unhashable type: '{}'", type_name(&item)))?;
        if !hashes.contains(&h) {
            hashes.push(h);
            unique.push(item);
        }
    }
    unique.sort_by(|a, b| match compare_values(a, b) {
        Ok(ord) => ord,
        Err(_) => std::cmp::Ordering::Equal,
    });
    for pair in unique.windows(2) {
        compare_values(&pair[0], &pair[1])?;
    }
    Ok(unique)
}

fn wanted_items(wanted: Option<&Value>) -> Result<Vec<Value>, String> {
    match wanted {
        None => Ok(Vec::new()),
        Some(v) if !is_truthy(v) => Ok(Vec::new()),
        Some(v) => seq_items(v),
    }
}

fn sorted_wanted_set(wanted: Option<&Value>) -> Result<Vec<Value>, String> {
    let items = wanted_items(wanted)?;
    sorted_unique(items)
}

/// Port of the key-file line loop (`keys.py:271`).
pub fn from_keys_file(text: String) -> Result<Value, String> {
    let mut out: Vec<(Value, Value)> = Vec::new();
    for line in py_splitlines(&text) {
        let rest = py_strip(line);
        if rest.is_empty() {
            continue;
        }
        let digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
        if digits.is_empty() || digits.len() > 10 {
            continue;
        }
        let after_digits = rest[digits.len()..].trim_start_matches(py_whitespace);
        let Some(after_semi) = after_digits.strip_prefix(';') else {
            continue;
        };
        let key = after_semi.trim_matches(py_whitespace);
        if key.chars().count() != 64 || !key.bytes().all(|b| b.is_ascii_hexdigit()) {
            continue;
        }
        let Ok(depot) = digits.parse::<i64>() else {
            continue;
        };
        let key_val = Value::String(key.to_string());
        if !out.iter().any(|(k, _)| *k == json!(depot)) {
            out.push((json!(depot), key_val));
        }
    }
    let mut map = Map::new();
    map.insert(
        "$dict".into(),
        Value::Array(
            out.into_iter()
                .map(|(k, v)| Value::Array(vec![k, v]))
                .collect(),
        ),
    );
    Ok(Value::Object(map))
}

fn unescape_object(value: &Value) -> &Value {
    if let Value::Object(o) = value
        && o.len() == 1
        && let Some(inner @ Value::Object(_)) = o.get("$object")
    {
        return inner;
    }
    value
}

fn object_attrs<'a>(value: &'a Value, class_name: &str) -> Option<&'a Map<String, Value>> {
    let value = unescape_object(value);
    let Value::Object(o) = value else {
        return None;
    };
    if o.get("$object").and_then(Value::as_str) == Some(class_name) {
        return o.get("attrs").and_then(Value::as_object);
    }
    None
}

fn attr_of<'a>(attrs: &'a Map<String, Value>, name: &str) -> Option<&'a Value> {
    attrs.get(name)
}

/// Port of `from_lua` (`keys.py:279`).
pub fn from_lua(plan: Option<Value>) -> Result<Value, String> {
    let Some(plan) = plan else {
        return Ok(marked("$dict", Value::Array(Vec::new())));
    };
    if plan.is_null() {
        return Ok(marked("$dict", Value::Array(Vec::new())));
    }
    let Some(attrs) = object_attrs(&plan, "LuaPlan") else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'all_keys'",
            type_name(&plan)
        ));
    };
    let empty = Map::new();
    let empty_val = Value::Object(empty);
    let disabled = attr_of(attrs, "disabled_keys").unwrap_or(&empty_val);
    let active = attr_of(attrs, "keys").unwrap_or(&empty_val);
    let mut all: Vec<(Value, Value)> = Vec::new();
    let mut push_or_set = |pair: (Value, Value)| {
        if let Some((_, v)) = all
            .iter_mut()
            .find(|(k, _)| hash_key(k).is_some() && hash_key(k) == hash_key(&pair.0))
        {
            *v = pair.1;
        } else {
            all.push(pair);
        }
    };
    for entries in [disabled, active] {
        let Some(pairs) = dict_entries(entries) else {
            continue;
        };
        for pair in pairs {
            push_or_set(pair);
        }
    }
    let mut out: Vec<(Value, Value)> = Vec::new();
    for (depot, key_obj) in all {
        let attrs = object_attrs(&key_obj, "DepotKey").ok_or_else(|| {
            format!(
                "AttributeError: '{}' object has no attribute 'encrypted'",
                type_name(&key_obj)
            )
        })?;
        let encrypted = attr_of(attrs, "encrypted")
            .cloned()
            .unwrap_or(Value::Bool(false));
        if !is_truthy(&encrypted) {
            continue;
        }
        let key_val = attr_of(attrs, "key")
            .cloned()
            .unwrap_or(Value::String(String::new()));
        if is_truthy(&key_val) {
            out.push((depot, key_val));
        }
    }
    Ok(marked(
        "$dict",
        Value::Array(
            out.into_iter()
                .map(|(k, v)| Value::Array(vec![k, v]))
                .collect(),
        ),
    ))
}

fn tree_node(value: &Value) -> Option<Vec<(String, Value)>> {
    let Value::Object(o) = value else {
        return None;
    };
    if o.len() == 2 && o.contains_key("$object") {
        return None;
    }
    if o.len() == 1 {
        if let Some(Value::Object(inner)) = o.get("$object") {
            return Some(inner.iter().map(|(k, v)| (k.clone(), v.clone())).collect());
        }
        if let Some(Value::Array(pairs)) = o.get("$dict") {
            let mut out = Vec::with_capacity(pairs.len());
            for pair in pairs {
                if let Some(arr) = pair.as_array()
                    && arr.len() == 2
                    && let Some(k) = arr[0].as_str()
                {
                    out.push((k.to_string(), arr[1].clone()));
                }
            }
            return Some(out);
        }
    }
    Some(o.iter().map(|(k, v)| (k.clone(), v.clone())).collect())
}

fn walk_tree(node: &Value, out: &mut Vec<(String, Value)>, depth: usize) {
    if depth > 512 {
        return;
    }
    let Some(entries) = tree_node(node) else {
        return;
    };
    for (name, value) in entries {
        out.push((name, value.clone()));
        if tree_node(&value).is_some() {
            walk_tree(&value, out, depth + 1);
        }
    }
}

fn depot_id_valid(text: &str) -> bool {
    !text.is_empty() && text.len() <= 10 && text.bytes().all(|b| b.is_ascii_digit())
}

fn key_valid(text: &str) -> bool {
    text.len() == 64 && text.bytes().all(|b| b.is_ascii_hexdigit())
}

/// Port of the tree walk in `from_config_vdf` (`keys.py:320`). `prepared` holds
/// `display`, `encoding` and the parsed `tree`; returns `{"keys", "note"}`.
pub fn from_config_vdf(prepared: Value) -> Result<Value, String> {
    let display = prepared
        .get("display")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let encoding = prepared
        .get("encoding")
        .and_then(Value::as_str)
        .unwrap_or("text");
    let empty = Value::Null;
    let tree = prepared.get("tree").unwrap_or(&empty);
    let mut flat = Vec::new();
    walk_tree(tree, &mut flat, 0);
    let mut keys: Vec<(Value, Value)> = Vec::new();
    for (name, value) in flat {
        if py_lower(py_strip(&name)) != "depots" {
            continue;
        }
        let Some(table) = tree_node(&value) else {
            continue;
        };
        for (depot_text, entry) in table {
            if !depot_id_valid(&depot_text) {
                continue;
            }
            let Some(entry_fields) = tree_node(&entry) else {
                continue;
            };
            let mut key_val = None;
            for (k, v) in entry_fields {
                if k == "DecryptionKey" {
                    if let Some(s) = v.as_str()
                        && key_valid(s)
                    {
                        key_val = Some(s.to_string());
                    }
                    break;
                }
            }
            let Some(key_val) = key_val else {
                continue;
            };
            let Ok(depot) = depot_text.parse::<i64>() else {
                continue;
            };
            if !keys.iter().any(|(k, _)| *k == json!(depot)) {
                keys.push((json!(depot), Value::String(key_val)));
            }
        }
    }
    let note = if keys.is_empty() {
        String::new()
    } else {
        format!("depot keys: {} from {display} ({encoding})", keys.len())
    };
    Ok(json!({
        "keys": marked(
            "$dict",
            Value::Array(
                keys.into_iter()
                    .map(|(k, v)| Value::Array(vec![k, v]))
                    .collect()
            ),
        ),
        "note": note,
    }))
}

fn parse_depot_int(text: &str) -> Option<i64> {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return None;
    }
    let (neg, body) = match trimmed.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, trimmed.strip_prefix('+').unwrap_or(trimmed)),
    };
    if body.is_empty() || !body.chars().all(|c| c.is_ascii_digit()) {
        return None;
    }
    let n: i64 = body.parse().ok()?;
    Some(if neg { -n } else { n })
}

/// Port of `_flatten` (`keys.py:404`): `{d: "hex"}` or `{d: {"key": "hex"}}`.
pub fn flatten(data: &Value) -> Result<Value, String> {
    let Some(entries) = dict_entries(data) else {
        return Ok(marked("$dict", Value::Array(Vec::new())));
    };
    let mut out: Vec<(Value, Value)> = Vec::new();
    let mut seen: std::collections::HashSet<i64> = std::collections::HashSet::new();
    for (depot_key, entry) in entries {
        let value: Option<String> = match &entry {
            Value::String(s) => Some(s.clone()),
            Value::Object(o) => {
                if let Some(fields) = tree_node(&entry) {
                    let _ = o;
                    fields
                        .into_iter()
                        .find(|(k, _)| k == "key")
                        .and_then(|(_, v)| v.as_str().map(str::to_string))
                } else {
                    None
                }
            }
            _ => None,
        };
        let Some(value) = value else {
            continue;
        };
        if !key_valid(&value) {
            continue;
        }
        let Some(depot_str) = depot_key.as_str() else {
            continue;
        };
        let Some(depot_id) = parse_depot_int(depot_str) else {
            continue;
        };
        if seen.insert(depot_id) {
            out.push((json!(depot_id), Value::String(value)));
        }
    }
    Ok(marked(
        "$dict",
        Value::Array(
            out.into_iter()
                .map(|(k, v)| Value::Array(vec![k, v]))
                .collect(),
        ),
    ))
}

fn resolution_type(res: &Value) -> String {
    if object_attrs(res, "Resolution").is_some() {
        "Resolution".into()
    } else {
        type_name(res)
    }
}

/// A Resolution-shaped value (`{"$object": "Resolution", "attrs": ...}`) with
/// every dataclass field at its default, as `resolve` creates it.
pub fn new_resolution() -> Value {
    let empty = marked("$dict", Value::Array(Vec::new()));
    let attrs = json!({
        "keys": empty,
        "origins": marked("$dict", Value::Array(Vec::new())),
        "states": marked("$dict", Value::Array(Vec::new())),
        "relevant": [],
        "config_vdf": "",
        "config_vdf_error": "",
        "keydb": "",
        "keydb_error": "",
        "keydb_entries": 0,
        "manifesthub": "",
        "manifesthub_error": "",
        "manifesthub_entries": 0,
        "conflicts": [],
        "missing": [],
    });
    json!({"$object": "Resolution", "attrs": attrs, "$has_state": true})
}

pub fn resolution_attrs(res: &Value) -> Option<&Map<String, Value>> {
    object_attrs(res, "Resolution")
}

pub fn resolution_attrs_mut(res: &mut Value) -> Option<&mut Map<String, Value>> {
    let Value::Object(o) = res else {
        return None;
    };
    if o.get("$object").and_then(Value::as_str) != Some("Resolution") {
        return None;
    }
    o.get_mut("attrs").and_then(Value::as_object_mut)
}

fn missing_attr(res: &Value, name: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{name}'",
        resolution_type(res)
    )
}

fn field<'a>(res: &'a Value, name: &str) -> Result<&'a Value, String> {
    resolution_attrs(res)
        .and_then(|a| a.get(name))
        .ok_or_else(|| missing_attr(res, name))
}

fn field_mut<'a>(res: &'a mut Value, name: &str) -> Result<&'a mut Value, String> {
    let ty = resolution_type(res);
    resolution_attrs_mut(res)
        .and_then(|a| a.get_mut(name))
        .ok_or_else(|| format!("AttributeError: '{ty}' object has no attribute '{name}'"))
}

fn as_lower(value: &Value) -> Result<String, String> {
    match value {
        Value::String(s) => Ok(py_lower(s)),
        _ => Err(format!(
            "AttributeError: '{}' object has no attribute 'lower'",
            type_name(value)
        )),
    }
}

fn py_str(value: &Value) -> String {
    match value {
        Value::Null => "None".into(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                i.to_string()
            } else {
                format!("{:?}", n.as_f64().unwrap_or(0.0))
            }
        }
        Value::String(s) => s.clone(),
        Value::Array(items) => {
            let inner: Vec<String> = items.iter().map(py_str).collect();
            format!("[{}]", inner.join(", "))
        }
        Value::Object(o) if o.len() == 1 => match o.keys().next().map(String::as_str) {
            Some("$int") => o["$int"].as_str().unwrap_or("0").to_string(),
            Some("$float") => o["$float"].as_str().unwrap_or("0.0").to_string(),
            Some("$num") => match o["$num"].as_str() {
                Some("NaN") => "nan".into(),
                Some("Infinity") => "inf".into(),
                Some("-Infinity") => "-inf".into(),
                _ => "-0.0".into(),
            },
            Some("$tuple") => {
                let items = o["$tuple"].as_array().cloned().unwrap_or_default();
                let inner: Vec<String> = items.iter().map(py_str).collect();
                if inner.len() == 1 {
                    format!("({},)", inner[0])
                } else {
                    format!("({})", inner.join(", "))
                }
            }
            _ => serde_json::to_string(value).unwrap_or_default(),
        },
        _ => serde_json::to_string(value).unwrap_or_default(),
    }
}

fn dict_from_pairs(pairs: Vec<(Value, Value)>) -> Value {
    marked(
        "$dict",
        Value::Array(
            pairs
                .into_iter()
                .map(|(k, v)| Value::Array(vec![k, v]))
                .collect(),
        ),
    )
}

/// First writer wins per depot, in sorted depot order (`keys.py:534`).
pub fn offer(res: &mut Value, keys: &Value, origin: &str) -> Result<(), String> {
    let Some(entries) = dict_entries(keys) else {
        return Ok(());
    };
    let mut items: Vec<(Value, Value)> = entries;
    let mut sort_error: Option<String> = None;
    items.sort_by(|a, b| match compare_values(&a.0, &b.0) {
        Ok(ord) => ord,
        Err(e) => {
            sort_error.get_or_insert(e);
            std::cmp::Ordering::Equal
        }
    });
    if let Some(e) = sort_error {
        return Err(format!("TypeError: {e}"));
    }
    for pair in items.windows(2) {
        compare_values(&pair[0].0, &pair[1].0).map_err(|e| format!("TypeError: {e}"))?;
    }
    let mut key_pairs = dict_entries(field(res, "keys")?).unwrap_or_default();
    let mut origin_pairs = dict_entries(field(res, "origins")?).unwrap_or_default();
    let mut state_pairs = dict_entries(field(res, "states")?).unwrap_or_default();
    let mut seen: std::collections::HashSet<String> =
        key_pairs.iter().filter_map(|(k, _)| hash_key(k)).collect();
    let trusted = matches!(origin, "--depotkey" | "provider" | "lua" | "config.vdf");
    let state = if trusted { "ok" } else { "suspect" };
    for (depot, key) in items {
        if !is_truthy(&key) {
            continue;
        }
        let h = hash_key(&depot)
            .ok_or_else(|| format!("TypeError: unhashable type: '{}'", type_name(&depot)))?;
        if !seen.insert(h) {
            continue;
        }
        key_pairs.push((depot.clone(), key));
        origin_pairs.push((depot.clone(), json!(origin)));
        state_pairs.push((depot, json!(state)));
    }
    *field_mut(res, "keys")? = dict_from_pairs(key_pairs);
    *field_mut(res, "origins")? = dict_from_pairs(origin_pairs);
    *field_mut(res, "states")? = dict_from_pairs(state_pairs);
    Ok(())
}

/// Whether any wanted depot is still `suspect` in `res.states` (`keys.py:585`).
pub fn has_suspect_candidates(res: &Value, wanted: Option<&Value>) -> Result<bool, String> {
    let states = field(res, "states")?;
    for depot in wanted_items(wanted)? {
        if let Some(v) = dict_get(states, &depot)?
            && v == json!("suspect")
        {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Port of `corroborate` (`keys.py:494`).
pub fn corroborate(res: &mut Value, second: Value, wanted: Option<Value>) -> Result<(), String> {
    let depots = sorted_wanted_set(wanted.as_ref())?;
    let is_marker = resolution_attrs(res).is_some();
    for depot in depots {
        if !is_marker {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'state'",
                resolution_type(res)
            ));
        }
        let has_state = res
            .get("$has_state")
            .and_then(Value::as_bool)
            .unwrap_or(true);
        if !has_state {
            return Err(missing_attr(res, "state"));
        }
        let states = field(res, "states")?;
        let state = dict_get(states, &depot)?;
        if state != Some(json!("suspect")) {
            continue;
        }
        let keys = field(res, "keys")?;
        let ours = dict_get(keys, &depot)?.unwrap_or(Value::Null);
        if !is_truthy(&ours) {
            continue;
        }
        let theirs = dict_get(&second, &depot)?.unwrap_or(Value::Null);
        if !is_truthy(&theirs) {
            continue;
        }
        if as_lower(&ours)? == as_lower(&theirs)? {
            dict_set(field_mut(res, "states")?, depot, json!("corroborated"))?;
        } else {
            let conflicts = field_mut(res, "conflicts")?;
            let Value::Array(items) = conflicts else {
                return Err(format!(
                    "AttributeError: '{}' object has no attribute 'append'",
                    resolution_type(res)
                ));
            };
            if !items.iter().any(|d| py_equal(d, &depot)) {
                items.push(depot);
            }
        }
    }
    if !is_marker {
        return Err(missing_attr(res, "conflicts"));
    }
    let conflicts = field_mut(res, "conflicts")?;
    let Value::Array(items) = conflicts else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'sort'",
            resolution_type(res)
        ));
    };
    let mut sorted = items.clone();
    let mut sort_error: Option<String> = None;
    sorted.sort_by(|a, b| match compare_values(a, b) {
        Ok(ord) => ord,
        Err(e) => {
            sort_error.get_or_insert(e);
            std::cmp::Ordering::Equal
        }
    });
    if let Some(e) = sort_error {
        return Err(format!("TypeError: {e}"));
    }
    for pair in sorted.windows(2) {
        compare_values(&pair[0], &pair[1]).map_err(|e| format!("TypeError: {e}"))?;
    }
    *items = sorted;
    Ok(())
}

fn len_of(value: &Value) -> Result<usize, String> {
    match value {
        Value::String(s) => Ok(s.chars().count()),
        Value::Array(items) => Ok(items.len()),
        Value::Object(o) => {
            if o.len() == 1
                && let Some(inner @ Value::Array(_)) = o.values().next()
                && let Value::Array(items) = inner
            {
                return Ok(items.len());
            }
            if let Some(entries) = dict_entries(value) {
                Ok(entries.len())
            } else {
                Err(format!(
                    "TypeError: object of type '{}' has no len()",
                    type_name(value)
                ))
            }
        }
        _ => Err(format!(
            "TypeError: object of type '{}' has no len()",
            type_name(value)
        )),
    }
}

fn index_zero(value: &Value) -> Result<Value, String> {
    match value {
        Value::String(s) => s
            .chars()
            .next()
            .map(|c| Value::String(c.to_string()))
            .ok_or_else(|| "IndexError: string index out of range".into()),
        Value::Array(items) => items
            .first()
            .cloned()
            .ok_or_else(|| "IndexError: list index out of range".into()),
        Value::Object(o) => {
            if o.len() == 1 {
                if let Some(Value::Array(items)) = o.get("$tuple") {
                    return items
                        .first()
                        .cloned()
                        .ok_or_else(|| "IndexError: tuple index out of range".into());
                }
                if let Some(Value::Array(_)) = o.get("$set") {
                    return Err(format!(
                        "TypeError: '{}' object is not subscriptable",
                        type_name(value)
                    ));
                }
            }
            if dict_entries(value).is_some() {
                return dict_get(value, &json!(0))?.ok_or_else(|| key_error("0"));
            }
            Err(format!(
                "TypeError: '{}' object is not subscriptable",
                type_name(value)
            ))
        }
        _ => Err(format!(
            "TypeError: '{}' object is not subscriptable",
            type_name(value)
        )),
    }
}

/// Port of `attach_flag_key` (`keys.py:635`).
pub fn attach_flag_key(res: &mut Value, key: Value, depots: Value) -> Result<(), String> {
    if !is_truthy(&key) || !is_truthy(&depots) {
        return Ok(());
    }
    if len_of(&depots)? != 1 {
        return Ok(());
    }
    let depot = index_zero(&depots)?;
    let is_marker = resolution_attrs(res).is_some();
    if !is_marker {
        if matches!(res, Value::Object(_)) {
            return Err(
                "TypeError: argument of type 'builtin_function_or_method' is not a container or iterable"
                    .into(),
            );
        }
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'keys'",
            resolution_type(res)
        ));
    }
    let exists = dict_contains(field(res, "keys")?, &depot)?;
    if exists {
        let has_state = res
            .get("$has_state")
            .and_then(Value::as_bool)
            .unwrap_or(true);
        if !has_state {
            return Err(missing_attr(res, "state"));
        }
        let states = field(res, "states")?;
        if dict_get(states, &depot)? == Some(json!("ok")) {
            return Ok(());
        }
    }
    dict_set(field_mut(res, "keys")?, depot.clone(), key)?;
    dict_set(
        field_mut(res, "origins")?,
        depot.clone(),
        json!("--depotkey"),
    )?;
    dict_set(field_mut(res, "states")?, depot.clone(), json!("ok"))?;
    let missing = field(res, "missing")?;
    let Value::Array(old_missing) = missing else {
        return Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(missing)
        ));
    };
    let filtered: Vec<Value> = old_missing
        .iter()
        .filter(|d| !py_equal(d, &depot))
        .cloned()
        .collect();
    *field_mut(res, "missing")? = Value::Array(filtered);
    Ok(())
}

/// Tail of `resolve` (`keys.py:590`): conflict warning, missing/relevant sets and
/// the suspect warnings. Returns the `log.warn` texts in order.
pub fn finish_resolution(
    res: &mut Value,
    wanted: Option<&Value>,
    allow_suspect: bool,
) -> Result<Vec<Value>, String> {
    let mut logs: Vec<Value> = Vec::new();
    let conflicts = match field(res, "conflicts")? {
        Value::Array(items) => items.clone(),
        _ => Vec::new(),
    };
    if !conflicts.is_empty() {
        let shown: Vec<String> = conflicts.iter().take(6).map(py_str).collect();
        let more = if conflicts.len() <= 6 {
            String::new()
        } else {
            format!(" and {} more", conflicts.len() - 6)
        };
        logs.push(Value::String(format!(
            "depot keys: ManifestHub disagrees with the community pool for {}{more}; keeping the community value and treating it as suspect (--allow-suspect-key still opts in)",
            shown.join(", ")
        )));
    }
    let keys_snapshot = field(res, "keys")?.clone();
    let mut missing: Vec<Value> = Vec::new();
    for depot in wanted_items(wanted)? {
        if !dict_contains(&keys_snapshot, &depot)? {
            missing.push(depot);
        }
    }
    let relevant = sorted_wanted_set(wanted)?;
    *field_mut(res, "missing")? = Value::Array(missing);
    *field_mut(res, "relevant")? = Value::Array(relevant.clone());
    if !allow_suspect {
        let mut candidates: Vec<Value> = Vec::new();
        match wanted {
            None => candidates.extend(relevant.iter().cloned()),
            Some(w) => {
                for depot in seq_items(w)? {
                    let states = field(res, "states")?;
                    if dict_get(states, &depot)? == Some(json!("suspect")) {
                        candidates.push(depot);
                    }
                }
            }
        }
        let states = field(res, "states")?.clone();
        let mut sus: Vec<Value> = Vec::new();
        for depot in candidates {
            if dict_get(&states, &depot)? == Some(json!("suspect")) {
                sus.push(depot);
            }
        }
        let mut sort_error: Option<String> = None;
        sus.sort_by(|a, b| match compare_values(a, b) {
            Ok(ord) => ord,
            Err(e) => {
                sort_error.get_or_insert(e);
                std::cmp::Ordering::Equal
            }
        });
        if let Some(e) = sort_error {
            return Err(format!("TypeError: {e}"));
        }
        for pair in sus.windows(2) {
            compare_values(&pair[0], &pair[1]).map_err(|e| format!("TypeError: {e}"))?;
        }
        for depot in sus {
            if conflicts.iter().any(|d| py_equal(d, &depot)) {
                continue;
            }
            logs.push(Value::String(format!(
                "depot {}: the only candidate comes from the community key database, which records no provenance. Not using it without --allow-suspect-key.",
                py_str(&depot)
            )));
        }
    }
    Ok(logs)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn key_file_lua_and_flatten() {
        let parsed = from_keys_file(
            "1001;aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n1001;bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\n".into(),
        );
        assert_eq!(
            parsed,
            Ok(
                json!({"$dict": [[1001, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]]})
            )
        );
        let plan = json!({"$object": "LuaPlan", "attrs": {"keys": {"$dict": [[1, {"$object": "DepotKey", "attrs": {"key": "k", "encrypted": true}}]]}}});
        assert_eq!(from_lua(Some(plan)), Ok(json!({"$dict": [[1, "k"]]})));
        let flat = flatten(
            &json!({"1": {"key": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}, "bad": "x"}),
        );
        assert_eq!(
            flat,
            Ok(
                json!({"$dict": [[1, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]]})
            )
        );
    }

    #[test]
    fn resolve_state_corroborate_and_flag_key() {
        let mut res = new_resolution();
        offer(
            &mut res,
            &json!({"$dict": [[7, "old"], [8, "side"]]}),
            "lua",
        )
        .unwrap();
        offer(
            &mut res,
            &json!({"$dict": [[7, "new"], [9, "pool"]]}),
            "keydb",
        )
        .unwrap();
        assert_eq!(
            resolution_attrs(&res).unwrap()["keys"],
            json!({"$dict": [[7, "old"], [8, "side"], [9, "pool"]]})
        );
        let second = json!({"$dict": [[9, "POOL"], [7, "new"]]});
        corroborate(&mut res, second, Some(json!([7, 9]))).unwrap();
        finish_resolution(&mut res, Some(&json!([7, 9, 10])), false).unwrap();
        let attrs = resolution_attrs(&res).unwrap();
        assert_eq!(attrs["missing"], json!([10]));
        assert_eq!(attrs["relevant"], json!([7, 9, 10]));
        let mut res2 = new_resolution();
        attach_flag_key(&mut res2, json!("--flag"), json!([5])).unwrap();
        assert_eq!(
            resolution_attrs(&res2).unwrap()["keys"],
            json!({"$dict": [[5, "--flag"]]})
        );
    }
}
