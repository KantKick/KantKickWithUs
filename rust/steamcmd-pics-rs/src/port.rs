//! The Rust port of `steamcmd_pics.py`.
//!
//! `find_spec` is Python-specific, so the binding installs a checker as a callback.
//! The VDF renderer is pure Rust.

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use serde_json::{Map, Value};

const CLIENT_MODULES: [&str; 3] = ["steam", "eventemitter", "gevent"];

static FIND_SPEC: OnceLock<fn(&str) -> bool> = OnceLock::new();

/// Install the `importlib.util.find_spec` checker used by `available`.
pub fn set_finder(finder: fn(&str) -> bool) {
    let _ = FIND_SPEC.set(finder);
}

/// Port of `available` (`steamcmd_pics.py:72`).
pub fn available() -> Result<bool, String> {
    let finder = FIND_SPEC.get().copied();
    Ok(CLIENT_MODULES
        .iter()
        .all(|name| finder.is_some_and(|find| find(name))))
}

/// Python's `isinstance(value, Mapping)` as represented by pyconv.
fn as_mapping(value: &Value) -> Option<PyMap<'_>> {
    let Value::Object(object) = value else {
        return None;
    };
    if object.len() == 1 {
        if let Some(inner) = object.get("$object").and_then(Value::as_object) {
            return Some(PyMap::Object(inner));
        }
        if let Some(inner) = object.get("$dict").and_then(Value::as_array) {
            return Some(PyMap::Pairs(inner));
        }
    }
    // An actual Python object crosses as {"$object": "ClassName", "attrs": {...}}.
    if object.len() == 2
        && object.get("$object").is_some_and(Value::is_string)
        && object.contains_key("attrs")
    {
        return None;
    }
    Some(PyMap::Object(object))
}

enum PyMap<'a> {
    Object(&'a Map<String, Value>),
    Pairs(&'a Vec<Value>),
}

impl<'a> PyMap<'a> {
    fn get(&self, wanted: &str) -> Option<&'a Value> {
        match self {
            PyMap::Object(map) => map.get(wanted),
            PyMap::Pairs(pairs) => pairs.iter().find_map(|pair| {
                let [key, value] = pair.as_array()?.as_slice() else {
                    return None;
                };
                (key.as_str() == Some(wanted)).then_some(value)
            }),
        }
    }
}

fn type_name(value: &Value) -> String {
    match value {
        Value::Null => "NoneType".to_string(),
        Value::Bool(_) => "bool".to_string(),
        Value::Number(number) => {
            if number.is_f64() {
                "float".to_string()
            } else {
                "int".to_string()
            }
        }
        Value::String(_) => "str".to_string(),
        Value::Array(_) => "list".to_string(),
        Value::Object(object) => {
            if object.len() == 1
                && let Some(key) = object.keys().next()
            {
                match key.as_str() {
                    "$num" | "$float" => return "float".to_string(),
                    "$int" => return "int".to_string(),
                    "$tuple" => return "tuple".to_string(),
                    "$set" => return "set".to_string(),
                    "$bytes" => return "bytes".to_string(),
                    "$utf16" | "$codepoints" => return "str".to_string(),
                    "$path" => {
                        return if cfg!(windows) {
                            "WindowsPath".to_string()
                        } else {
                            "PosixPath".to_string()
                        };
                    }
                    _ => {}
                }
            }
            if let Some(name) = object.get("$object").and_then(Value::as_str) {
                return name.to_string();
            }
            "dict".to_string()
        }
    }
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64().is_some_and(|x| x != 0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(object) => {
            if object.len() == 1
                && let Some(key) = object.keys().next()
            {
                match key.as_str() {
                    "$tuple" | "$set" | "$bytes" | "$utf16" | "$codepoints" => {
                        return object
                            .get(key)
                            .and_then(Value::as_array)
                            .is_some_and(|items| !items.is_empty());
                    }
                    "$dict" => {
                        return object
                            .get(key)
                            .and_then(Value::as_array)
                            .is_some_and(|items| !items.is_empty());
                    }
                    "$int" | "$num" | "$float" => {
                        return key != "$int"
                            && object.get(key).and_then(Value::as_str) != Some("0");
                    }
                    "$path" => return true,
                    _ => {}
                }
            }
            if object.len() == 1
                && let Some(inner) = object.get("$object")
            {
                return truthy(inner);
            }
            !object.is_empty()
        }
    }
}

fn py_float_text(value: f64) -> String {
    if value.is_nan() {
        return "nan".to_string();
    }
    if value.is_infinite() {
        return if value.is_sign_negative() {
            "-inf".to_string()
        } else {
            "inf".to_string()
        };
    }
    if value == 0.0 && value.is_sign_negative() {
        return "-0.0".to_string();
    }
    let text = value.to_string();
    if text.contains('.') || text.contains('e') || text.contains('E') {
        text
    } else {
        format!("{text}.0")
    }
}

fn py_repr_string(text: &str) -> String {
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
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '"' if quote == '"' => out.push_str("\\\""),
            '\'' if quote == '\'' => out.push_str("\\'"),
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

fn py_repr(value: &Value) -> String {
    match value {
        Value::String(text) => py_repr_string(text),
        other => py_str_value(other).unwrap_or_default(),
    }
}

fn py_str_value(value: &Value) -> Result<String, String> {
    match value {
        Value::Null => Ok("None".to_string()),
        Value::Bool(true) => Ok("True".to_string()),
        Value::Bool(false) => Ok("False".to_string()),
        Value::Number(number) => {
            if number.is_f64() {
                Ok(py_float_text(number.as_f64().unwrap_or(f64::NAN)))
            } else {
                Ok(number.to_string())
            }
        }
        Value::String(text) => Ok(text.clone()),
        Value::Array(items) => {
            let parts: Vec<String> = items.iter().map(py_repr).collect();
            Ok(format!("[{}]", parts.join(", ")))
        }
        Value::Object(object) => {
            if object.len() == 1
                && let Some((key, inner)) = object.iter().next()
            {
                match key.as_str() {
                    "$int" => return Ok(inner.as_str().unwrap_or_default().to_string()),
                    "$num" => {
                        return Ok(match inner.as_str() {
                            Some("NaN") => "nan".to_string(),
                            Some("Infinity") => "inf".to_string(),
                            Some("-Infinity") => "-inf".to_string(),
                            Some("-0") => "-0.0".to_string(),
                            _ => inner.as_str().unwrap_or_default().to_string(),
                        });
                    }
                    "$float" => {
                        return Ok(py_float_text(
                            inner
                                .as_str()
                                .and_then(|text| text.parse().ok())
                                .unwrap_or(f64::NAN),
                        ));
                    }
                    "$tuple" => {
                        let items = inner.as_array().map(Vec::as_slice).unwrap_or_default();
                        let parts: Vec<String> = items.iter().map(py_repr).collect();
                        return Ok(if parts.len() == 1 {
                            format!("({},)", parts[0])
                        } else {
                            format!("({})", parts.join(", "))
                        });
                    }
                    "$set" => {
                        let items = inner.as_array().map(Vec::as_slice).unwrap_or_default();
                        if items.is_empty() {
                            return Ok("set()".to_string());
                        }
                        let parts: Vec<String> = items.iter().map(py_repr).collect();
                        return Ok(format!("{{{}}}", parts.join(", ")));
                    }
                    "$bytes" => {
                        let bytes: Vec<u8> = inner
                            .as_array()
                            .map(|items| {
                                items
                                    .iter()
                                    .filter_map(Value::as_u64)
                                    .map(|b| b as u8)
                                    .collect()
                            })
                            .unwrap_or_default();
                        return Ok(format!("{bytes:?}"));
                    }
                    "$dict" => {
                        let pairs = inner.as_array().map(Vec::as_slice).unwrap_or_default();
                        let parts: Vec<String> = pairs
                            .iter()
                            .filter_map(|pair| {
                                let [key, value] = pair.as_array()?.as_slice() else {
                                    return None;
                                };
                                Some(format!("{}: {}", py_repr(key), py_repr(value)))
                            })
                            .collect();
                        return Ok(format!("{{{}}}", parts.join(", ")));
                    }
                    "$object" if inner.is_object() => return py_str_value(inner),
                    _ => {}
                }
            }
            if let Some(name) = object.get("$object").and_then(Value::as_str)
                && let Some(Value::Object(attrs)) = object.get("attrs")
            {
                let fields: Vec<String> = attrs
                    .iter()
                    .map(|(key, value)| format!("{key}={}", py_repr(value)))
                    .collect();
                return Ok(format!("{name}({})", fields.join(", ")));
            }
            let parts: Vec<String> = object
                .iter()
                .map(|(key, value)| format!("{}: {}", py_repr_string(key), py_repr(value)))
                .collect();
            Ok(format!("{{{}}}", parts.join(", ")))
        }
    }
}

fn scalar(value: &Value) -> Result<String, String> {
    match value {
        Value::Bool(flag) => Ok(if *flag {
            "1".to_string()
        } else {
            "0".to_string()
        }),
        Value::Number(number) if number.is_f64() => {
            let float = number.as_f64().unwrap_or(f64::NAN);
            if float.is_nan() {
                return Err("ValueError: cannot convert float NaN to integer".to_string());
            }
            if float.is_infinite() {
                return Err("OverflowError: cannot convert float infinity to integer".to_string());
            }
            let truncated = float.trunc();
            if truncated == 0.0 {
                Ok("0".to_string())
            } else {
                Ok(format!("{truncated:.0}"))
            }
        }
        Value::Object(object) if object.len() == 1 && object.contains_key("$num") => {
            match object.get("$num").and_then(Value::as_str) {
                Some("NaN") => Err("ValueError: cannot convert float NaN to integer".to_string()),
                Some("Infinity") | Some("-Infinity") => {
                    Err("OverflowError: cannot convert float infinity to integer".to_string())
                }
                Some("-0") => Ok("0".to_string()),
                other => Err(format!(
                    "ValueError: invalid literal for int() with base 10: '{}'",
                    other.unwrap_or("")
                )),
            }
        }
        other => py_str_value(other),
    }
}

fn escape(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '"' => out.push_str("\\\""),
            '\n' => out.push_str("\\n"),
            '\t' => out.push_str("\\t"),
            other => out.push(other),
        }
    }
    out
}

fn render_entries(
    lines: &mut Vec<String>,
    entries: &[(Value, Value)], // key/value pairs; string keys built once here
    depth: usize,
) -> Result<(), String> {
    let pad = "\t".repeat(depth);
    for (key, value) in entries {
        let key_text = match key {
            Value::String(text) => text.clone(),
            other => py_str_value(other)?,
        };
        if let Some(nested) = as_mapping(value) {
            lines.push(format!("{pad}\"{}\"", escape(&key_text)));
            lines.push(format!("{pad}{{"));
            let nested_entries = mapping_entries(&nested);
            render_entries(lines, &nested_entries, depth + 1)?;
            lines.push(format!("{pad}}}"));
        } else {
            let scalar_text = scalar(value)?;
            lines.push(format!(
                "{pad}\"{}\"\t\t\"{}\"",
                escape(&key_text),
                escape(&scalar_text)
            ));
        }
    }
    Ok(())
}

fn mapping_entries(mapping: &PyMap<'_>) -> Vec<(Value, Value)> {
    match mapping {
        PyMap::Object(map) => map
            .iter()
            .map(|(key, value)| (Value::String(key.clone()), value.clone()))
            .collect(),
        PyMap::Pairs(pairs) => pairs
            .iter()
            .filter_map(|pair| {
                let [key, value] = pair.as_array()?.as_slice() else {
                    return None;
                };
                Some((key.clone(), value.clone()))
            })
            .collect(),
    }
}

/// Port of `render` (`steamcmd_pics.py:151`).
///
/// `appid` defaults to `0` in the source.
pub fn render(body: serde_json::Value, appid: i64) -> Result<String, String> {
    let Some(top) = as_mapping(&body) else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(&body)
        ));
    };

    let mut name = String::new();
    if let Some(common_value) = top.get("common")
        && let Some(common) = as_mapping(common_value)
        && let Some(raw_name) = common.get("name")
        && truthy(raw_name)
    {
        name = scalar(raw_name)?;
    }

    let header = if appid != 0 {
        format!("AppID {appid}")
    } else {
        "AppID".to_string()
    };
    let mut lines = vec![format!("{header} \"{}\"", escape(&name)), "{".to_string()];
    let entries = mapping_entries(&top);
    render_entries(&mut lines, &entries, 1)?;
    lines.push("}".to_string());
    Ok(format!("{}\n", lines.join("\n")))
}
