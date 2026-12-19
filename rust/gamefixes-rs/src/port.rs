//! The Rust port of `gamefixes.py`: catalogue and fix parsing, and fix description.
//!
//! Network, environment and process-cache exports stay in Python; the pure parsers and
//! `describe` are ported here.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use std::collections::HashMap;

const SLOT_MANIFEST: &str = "manifest";
const SLOT_FIX: &str = "fix";

#[derive(Clone, Default)]
struct Tag {
    id: String,
    name: String,
    slug: String,
    color: String,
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

fn object_value(class: &str, attrs: Value) -> Value {
    let mut map = Map::new();
    map.insert("$object".to_string(), Value::String(class.to_string()));
    map.insert("attrs".to_string(), attrs);
    Value::Object(map)
}

fn tag_value(tag: &Tag) -> Value {
    object_value(
        "Tag",
        json!({
            "id": tag.id,
            "name": tag.name,
            "slug": tag.slug,
            "color": tag.color,
        }),
    )
}

fn text_field(map: &Map<String, Value>, key: &str) -> String {
    match map.get(key) {
        Some(Value::String(text)) => text.clone(),
        _ => String::new(),
    }
}

fn tag_from_map(map: &Map<String, Value>) -> Tag {
    Tag {
        id: text_field(map, "id"),
        name: text_field(map, "name"),
        slug: text_field(map, "slug"),
        color: text_field(map, "color"),
    }
}

fn tag_of(value: Option<&Value>) -> Tag {
    match value {
        Some(Value::Object(map)) => tag_from_map(map),
        _ => Tag::default(),
    }
}

fn parse_py_int(text: &str) -> Option<Value> {
    let trimmed = text.trim();
    let (negative, rest) = if let Some(rest) = trimmed.strip_prefix('-') {
        (true, rest)
    } else if let Some(rest) = trimmed.strip_prefix('+') {
        (false, rest)
    } else {
        (false, trimmed)
    };
    if rest.is_empty() {
        return None;
    }
    let mut digits = String::new();
    let mut digit_before = false;
    for ch in rest.chars() {
        if ch == '_' {
            if !digit_before {
                return None;
            }
            digit_before = false;
            continue;
        }
        let digit = ch.to_digit(10)?;
        digits.push(char::from_digit(digit, 10)?);
        digit_before = true;
    }
    if !digit_before || digits.is_empty() {
        return None;
    }
    let signed = if negative {
        format!("-{digits}")
    } else {
        digits
    };
    if let Ok(number) = signed.parse::<i64>() {
        return Some(json!(number));
    }
    let canonical = signed.trim_start_matches('0');
    let canonical = if canonical.is_empty() {
        "0"
    } else if signed.starts_with('-') && canonical != "0" {
        return Some(json!({"$int": format!("-{}", canonical.trim_start_matches('-'))}));
    } else {
        canonical
    };
    Some(json!({"$int": canonical}))
}

fn as_int(value: Option<&Value>) -> Value {
    match value {
        Some(Value::Bool(flag)) => json!(if *flag { 1 } else { 0 }),
        Some(Value::Number(number)) => {
            if let Some(value) = number.as_i64() {
                json!(value)
            } else if let Some(value) = number.as_u64() {
                if value <= i64::MAX as u64 {
                    json!(value as i64)
                } else {
                    json!({"$int": value.to_string()})
                }
            } else {
                match number.as_f64() {
                    Some(value) if value.is_finite() => {
                        let truncated = value.trunc();
                        if truncated >= i64::MIN as f64 && truncated <= i64::MAX as f64 {
                            json!(truncated as i64)
                        } else {
                            json!({"$int": format!("{truncated:.0}")})
                        }
                    }
                    _ => json!(0),
                }
            }
        }
        Some(Value::String(text)) => parse_py_int(text).unwrap_or_else(|| json!(0)),
        _ => json!(0),
    }
}

fn flag(value: Option<&Value>) -> bool {
    match value {
        Some(Value::Bool(flag)) => *flag,
        Some(Value::String(text)) => {
            let lowered = text.trim().to_lowercase();
            lowered == "1" || lowered == "true" || lowered == "yes"
        }
        Some(Value::Number(number)) => {
            if let Some(value) = number.as_i64() {
                value != 0
            } else if let Some(value) = number.as_u64() {
                value != 0
            } else {
                number.as_f64().is_some_and(|value| value != 0.0)
            }
        }
        _ => false,
    }
}

fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(flag)) => *flag,
        Some(Value::Number(number)) => {
            if let Some(value) = number.as_i64() {
                value != 0
            } else if let Some(value) = number.as_u64() {
                value != 0
            } else {
                number.as_f64().is_some_and(|value| value != 0.0)
            }
        }
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(map)) => !map.is_empty(),
    }
}

fn parse_object(body: &[u8]) -> Result<Map<String, Value>, String> {
    let text = String::from_utf8_lossy(body).into_owned();
    match serde_json::from_str::<Value>(&text) {
        Ok(Value::Object(map)) => Ok(map),
        Ok(other) => Err(format!(
            "gamefixes.Unreachable: the fix catalogue answered with {}, not an object",
            json_type(&other)
        )),
        Err(error) => Err(format!(
            "gamefixes.Unreachable: the fix catalogue did not answer with JSON ({error})"
        )),
    }
}

/// Port of `parse_catalogue` (`gamefixes.py:283`).
pub fn parse_catalogue(body: Vec<u8>) -> Result<serde_json::Value, String> {
    let data = parse_object(&body)?;
    let raw_games: Vec<&Map<String, Value>> = match data.get("games") {
        Some(Value::Array(items)) => items.iter().filter_map(Value::as_object).collect(),
        _ => Vec::new(),
    };
    let raw_tags: Vec<&Value> = match data.get("tags") {
        Some(Value::Array(items)) => items.iter().collect(),
        _ => Vec::new(),
    };
    let tags: Vec<Tag> = raw_tags.iter().map(|tag| tag_of(Some(tag))).collect();
    let mut by_id: HashMap<String, Tag> = HashMap::new();
    for tag in &tags {
        if !tag.id.is_empty() {
            by_id.insert(tag.id.clone(), tag.clone());
        }
    }
    let mut games: Vec<Value> = Vec::new();
    for raw in raw_games {
        let ids: Vec<&Value> = match raw.get("tags") {
            Some(Value::Array(items)) => items.iter().collect(),
            _ => Vec::new(),
        };
        let mut game_tags: Vec<Value> = Vec::new();
        for entry in ids {
            let Some(entry_map) = entry.as_object() else {
                continue;
            };
            let raw_tag = tag_from_map(entry_map);
            let chosen = by_id.get(&raw_tag.id).cloned().unwrap_or(raw_tag);
            game_tags.push(tag_value(&chosen));
        }
        games.push(object_value(
            "Game",
            json!({
                "appid": text_field(raw, "appid"),
                "name": text_field(raw, "name"),
                "header_image": text_field(raw, "header_image"),
                "fix_count": as_int(raw.get("fixCount")),
                "tags": game_tags,
            }),
        ));
    }
    let tags_json: Vec<Value> = tags.iter().map(tag_value).collect();
    Ok(object_value(
        "Catalogue",
        json!({"games": games, "tags": tags_json}),
    ))
}

/// Port of `parse_fixes` (`gamefixes.py:299`).
pub fn parse_fixes(body: Vec<u8>, appid: String) -> Result<Vec<serde_json::Value>, String> {
    let data = parse_object(&body)?;
    let raw_fixes: Vec<&Value> = match data.get("fixes") {
        Some(Value::Array(items)) => items.iter().collect(),
        _ => Vec::new(),
    };
    let data_appid = text_field(&data, "appid");
    let named = if data_appid.is_empty() {
        appid
    } else {
        data_appid
    };
    let mut out = Vec::new();
    for raw in raw_fixes {
        let Some(map) = raw.as_object() else {
            continue;
        };
        let ids: Vec<&Value> = match map.get("tags") {
            Some(Value::Array(items)) => items.iter().collect(),
            _ => Vec::new(),
        };
        let fix_tags: Vec<Value> = ids
            .iter()
            .filter(|tag| tag.is_object())
            .map(|tag| tag_value(&tag_of(Some(tag))))
            .collect();
        out.push(object_value(
            "Fix",
            json!({
                "id": text_field(map, "id"),
                "appid": named,
                "title": text_field(map, "title"),
                "description": text_field(map, "description"),
                "tags": fix_tags,
                "has_manifest": flag(map.get("hasManifest")),
                "has_fix": flag(map.get("hasFix")),
                "manifest_filename": text_field(map, "manifestFilename"),
                "fix_filename": text_field(map, "fixFilename"),
                "created_at": text_field(map, "createdAt"),
            }),
        ));
    }
    Ok(out)
}

fn display(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Bool(flag) => {
            if *flag {
                "True".to_string()
            } else {
                "False".to_string()
            }
        }
        Value::Number(number) => number.to_string(),
        Value::Null => "None".to_string(),
        Value::Array(items) => {
            let parts: Vec<String> = items.iter().map(display).collect();
            format!("[{}]", parts.join(", "))
        }
        Value::Object(map) => {
            let parts: Vec<String> = map
                .iter()
                .map(|(key, value)| format!("'{}': {}", key, display(value)))
                .collect();
            format!("{{{}}}", parts.join(", "))
        }
    }
}

fn tag_name(item: &Value, index: usize) -> Result<String, String> {
    match item {
        Value::Object(map) => {
            let is_tag = map.get("$object").and_then(Value::as_str) == Some("Tag");
            if is_tag && map.contains_key("attrs") {
                match map.get("attrs") {
                    Some(Value::Object(attrs)) => match attrs.get("name") {
                        None => Ok(String::new()),
                        Some(Value::String(name)) => Ok(name.clone()),
                        Some(other) => Err(format!(
                            "TypeError: sequence item {index}: expected str instance, {} found",
                            json_type(other)
                        )),
                    },
                    _ => Err("AttributeError: 'dict' object has no attribute 'name'".to_string()),
                }
            } else {
                Err("AttributeError: 'dict' object has no attribute 'name'".to_string())
            }
        }
        other => Err(format!(
            "AttributeError: '{}' object has no attribute 'name'",
            json_type(other)
        )),
    }
}

/// Port of `describe` (`gamefixes.py:565`).
pub fn describe(fix: serde_json::Value) -> Result<String, String> {
    let attrs: Map<String, Value> = match &fix {
        Value::Object(map)
            if map.get("$object").and_then(Value::as_str) == Some("Fix")
                && map.contains_key("attrs") =>
        {
            match map.get("attrs") {
                Some(Value::Object(attrs)) => attrs.clone(),
                _ => {
                    return Err(
                        "AttributeError: 'dict' object has no attribute 'has_slot'".to_string()
                    );
                }
            }
        }
        other => {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'has_slot'",
                json_type(other)
            ));
        }
    };
    let has_manifest = truthy(attrs.get("has_manifest"));
    let has_fix = truthy(attrs.get("has_fix"));
    let tag_values: Vec<&Value> = match attrs.get("tags") {
        None => Vec::new(),
        Some(Value::Array(items)) => items.iter().collect(),
        Some(Value::Null) => {
            return Err("TypeError: 'NoneType' object is not iterable".to_string());
        }
        Some(Value::String(text)) => {
            if text.is_empty() {
                Vec::new()
            } else {
                return Err("AttributeError: 'str' object has no attribute 'name'".to_string());
            }
        }
        Some(Value::Number(_)) | Some(Value::Bool(_)) => {
            return Err(format!(
                "TypeError: '{}' object is not iterable",
                json_type(attrs.get("tags").unwrap_or(&Value::Null))
            ));
        }
        Some(Value::Object(_)) => {
            return Err("AttributeError: 'dict' object has no attribute 'name'".to_string());
        }
    };
    let mut names: Vec<String> = Vec::with_capacity(tag_values.len());
    for (index, item) in tag_values.iter().enumerate() {
        names.push(tag_name(item, index)?);
    }
    let joined = names.join(", ");
    let tags_text = if joined.is_empty() {
        "untagged".to_string()
    } else {
        joined
    };
    let title = attrs.get("title");
    let build = if truthy(title) {
        format!("build {}", display(title.unwrap_or(&Value::Null)))
    } else {
        "no build id".to_string()
    };
    let mut slots: Vec<&str> = Vec::new();
    if has_manifest {
        slots.push(SLOT_MANIFEST);
    }
    if has_fix {
        slots.push(SLOT_FIX);
    }
    let slot_text = if slots.is_empty() {
        "none".to_string()
    } else {
        slots.join("+")
    };
    Ok(format!("{build}  [{tags_text}]  slots: {slot_text}"))
}
