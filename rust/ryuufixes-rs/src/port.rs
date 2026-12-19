//! The Rust port of `ryuufixes.py`.
//!
//! The catalogue parsing and the URL/credential rules are native Rust: no
//! Python calls are made.

#![forbid(unsafe_code)]

use serde_json::{Value, json};

const CATALOGUE: &str = "https://generator.ryuu.lol/files/fixes.json";

fn is_py_space(ch: char) -> bool {
    ch.is_whitespace() || matches!(ch, '\u{1c}'..='\u{1f}')
}

fn py_strip(text: &str) -> String {
    text.trim_matches(is_py_space).to_string()
}

fn type_name(v: &Value) -> String {
    match v {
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
        Value::Object(map) => {
            if map.len() == 1 {
                let key = map.keys().next().map(String::as_str).unwrap_or("");
                match key {
                    "$bytes" => return "bytes".into(),
                    "$tuple" => return "tuple".into(),
                    "$set" => return "set".into(),
                    "$dict" => return "dict".into(),
                    "$path" => return "WindowsPath".into(),
                    "$int" => return "int".into(),
                    "$float" | "$num" => return "float".into(),
                    "$utf16" | "$codepoints" => return "str".into(),
                    _ => {}
                }
            }
            if map.len() == 2
                && let (Some(Value::String(class)), Some(Value::Object(_))) =
                    (map.get("$object"), map.get("attrs"))
            {
                return class.clone();
            }
            "dict".into()
        }
    }
}

fn is_py_dict(v: &Value) -> bool {
    match v {
        Value::Object(map) => {
            if map.len() == 1 {
                if let Some(inner) = map.get("$object") {
                    return inner.is_object();
                }
                if map.keys().next().is_some_and(|k| k.starts_with('$')) {
                    return false;
                }
            }
            !(map.len() == 2 && map.contains_key("$object") && map.contains_key("attrs"))
        }
        _ => false,
    }
}

fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().map(|x| x != 0.0).unwrap_or(false),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(m) => {
            if m.len() == 1
                && let Some((k, inner)) = m.iter().next()
            {
                match (k.as_str(), inner) {
                    ("$bytes", Value::Array(a))
                    | ("$tuple", Value::Array(a))
                    | ("$set", Value::Array(a))
                    | ("$dict", Value::Array(a)) => return !a.is_empty(),
                    ("$int", Value::String(s)) => {
                        return s.trim_start_matches(['+', '-']).chars().any(|c| c != '0');
                    }
                    ("$float", Value::String(s)) => {
                        return s.parse::<f64>().map(|x| x != 0.0).unwrap_or(true);
                    }
                    ("$num", Value::String(s)) => {
                        return matches!(s.as_str(), "NaN" | "Infinity" | "-Infinity");
                    }
                    ("$object", Value::Object(inner)) => return !inner.is_empty(),
                    _ => {}
                }
            }
            !m.is_empty()
        }
    }
}

fn text_field(v: Option<&Value>) -> String {
    match v {
        Some(Value::String(s)) => py_strip(s),
        _ => String::new(),
    }
}

/// `entry.get(key)` on a Python dict carried as JSON.
fn dict_lookup<'a>(v: &'a Value, key: &str) -> Option<&'a Value> {
    let map = v.as_object()?;
    if map.len() == 1 {
        if let Some(Value::Object(inner)) = map.get("$object") {
            return inner.get(key);
        }
        if map.keys().next().is_some_and(|k| k.starts_with('$')) {
            return None;
        }
    }
    if map.len() == 2 && map.contains_key("$object") && map.contains_key("attrs") {
        return None;
    }
    map.get(key)
}

fn parse_fixes(raw: &[Value], appid: &str) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    for (index, item) in raw.iter().enumerate() {
        if !is_py_dict(item) {
            return Err(format!(
                "ryuufixes.Unreachable: {CATALOGUE} app {appid} fix {index} is not an object (it is {}). The schema has probably changed. Nothing has been written.",
                type_name(item)
            ));
        }
        let href = text_field(dict_lookup(item, "href"));
        let filename = text_field(dict_lookup(item, "filename"));
        if href.is_empty() || filename.is_empty() {
            let href_repr = py_repr_text(&href);
            let filename_repr = py_repr_text(&filename);
            return Err(format!(
                "ryuufixes.Unreachable: {CATALOGUE} app {appid} fix {index} has no href or no filename (href={href_repr}, filename={filename_repr}). The schema has probably changed. Nothing has been written."
            ));
        }
        let note = dict_lookup(item, "extra_steps");
        let steps = text_field(note);
        let has_note = match note {
            Some(Value::String(_)) => !steps.is_empty(),
            Some(other) => truthy(other),
            None => false,
        };
        let bad_iterable = || {
            let kind = match dict_lookup(item, "badges") {
                Some(other) => type_name(other),
                None => "NoneType".to_string(),
            };
            format!("TypeError: '{kind}' object is not iterable")
        };
        let iter_values: Vec<Value> = match dict_lookup(item, "badges") {
            None => Vec::new(),
            Some(v) if !truthy(v) => Vec::new(),
            Some(Value::String(s)) => s.chars().map(|c| Value::String(c.to_string())).collect(),
            Some(Value::Array(a)) => a.clone(),
            Some(Value::Object(m)) if m.len() == 1 => {
                let Some((k, inner)) = m.iter().next() else {
                    return Err(bad_iterable());
                };
                match (k.as_str(), inner) {
                    ("$tuple", Value::Array(a))
                    | ("$set", Value::Array(a))
                    | ("$bytes", Value::Array(a))
                    | ("$dict", Value::Array(a)) => a.clone(),
                    ("$object", Value::Object(inner)) => {
                        inner.keys().map(|k| Value::String(k.clone())).collect()
                    }
                    (key, _) if key.starts_with('$') => return Err(bad_iterable()),
                    _ => m.keys().map(|k| Value::String(k.clone())).collect(),
                }
            }
            Some(Value::Object(m))
                if m.len() == 2
                    && ((m.contains_key("$object") && m.contains_key("attrs"))
                        || (m.contains_key("$repr") && m.contains_key("text"))) =>
            {
                return Err(bad_iterable());
            }
            Some(Value::Object(m)) => m.keys().map(|k| Value::String(k.clone())).collect(),
            Some(_) => return Err(bad_iterable()),
        };
        let badges: Vec<Value> = iter_values
            .iter()
            .map(|b| text_field(Some(b)))
            .filter(|s| !s.is_empty())
            .map(Value::String)
            .collect();
        let fix = json!({
            "appid": appid,
            "name": "",
            "url": href,
            "filename": filename,
            "size_text": text_field(dict_lookup(item, "size")),
            "badges": badges,
            "steps": steps,
            "extra_steps": has_note,
        });
        out.push(json!({"$object": "RyuuFix", "attrs": fix}));
    }
    Ok(out)
}

fn py_repr_text(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::new();
    out.push(quote);
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if (c as u32) < 0x20 || c as u32 == 0x7f => {
                out.push_str(&format!("\\x{:02x}", c as u32));
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

/// Port of `parse_catalogue` (`ryuufixes.py:202`).
pub fn parse_catalogue(payload: Value) -> Result<Vec<Value>, String> {
    let Value::Array(entries) = payload else {
        return Err(format!(
            "ryuufixes.Unreachable: {CATALOGUE} did not return a JSON array (it returned {}). Refusing rather than reporting an empty catalogue. Nothing has been written.",
            type_name(&payload)
        ));
    };
    if entries.is_empty() {
        return Err(format!(
            "ryuufixes.Unreachable: {CATALOGUE} returned an empty array. It listed 512 games with a fix when this was measured on 2026-10-23, so an empty answer is far more likely to be a broken response than a service that has withdrawn every fix. Refusing rather than reporting an empty catalogue. Nothing has been written."
        ));
    }
    let mut games = Vec::new();
    for (index, entry) in entries.iter().enumerate() {
        if !is_py_dict(entry) {
            return Err(format!(
                "ryuufixes.Unreachable: {CATALOGUE} entry {index} is not an object (it is {}). The schema has probably changed. Nothing has been written.",
                type_name(entry)
            ));
        }
        let appid = text_field(dict_lookup(entry, "appid"));
        let raw_fixes = dict_lookup(entry, "fixes");
        let fixes = match (appid.is_empty(), raw_fixes.and_then(Value::as_array)) {
            (false, Some(list)) => parse_fixes(list, &appid)?,
            _ => {
                let fixes_name = raw_fixes
                    .map(type_name)
                    .unwrap_or_else(|| "NoneType".into());
                let appid_repr = py_repr_text(&appid);
                return Err(format!(
                    "ryuufixes.Unreachable: {CATALOGUE} entry {index} has no appid or no fixes list (appid={appid_repr}, fixes={fixes_name}). The schema has probably changed. Nothing has been written."
                ));
            }
        };
        let game = json!({
            "appid": appid,
            "name": text_field(dict_lookup(entry, "name")),
            "fixes": fixes,
        });
        games.push(json!({"$object": "RyuuGame", "attrs": game}));
    }
    Ok(games)
}
