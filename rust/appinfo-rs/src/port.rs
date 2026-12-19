//! The Rust port of `appinfo.py`.
//!
//! The exported functions do the work in `appinfo.py`: depot and branch discovery
//! over a KeyValues tree, installed-manifest parsing, path safety and plan lines.
//! The Python bindings in `lib.rs` handle the kept dataclasses (`Depot`, `AppInfo`,
//! `DepotEntry`, `InstalledApp`) and the pathlib calls that need Python's exact
//! platform behaviour.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use std::cmp::Ordering;

// Kept foundation code: the text KeyValues parsing `appinfo.py` gets from `vdf`.
// The shapes match `vdf.py`'s `loads` and `loads_blocks`.

fn vdf_error(message: impl Into<String>) -> String {
    format!("vdf.VdfError: {}", message.into())
}

struct VdfReader {
    text: Vec<char>,
    at: usize,
}

impl VdfReader {
    fn new(text: &str) -> Self {
        let text = text.trim_start_matches('\u{feff}');
        Self {
            text: text.chars().collect(),
            at: 0,
        }
    }

    fn eof(&self) -> bool {
        self.at >= self.text.len()
    }

    fn skip(&mut self) {
        while self.at < self.text.len() {
            let c = self.text[self.at];
            if matches!(c, ' ' | '\t' | '\r' | '\n') {
                self.at += 1;
                continue;
            }
            if c == '/' && self.text.get(self.at + 1) == Some(&'/') {
                match self.text[self.at..].iter().position(|&c| c == '\n') {
                    Some(offset) => self.at += offset + 1,
                    None => self.at = self.text.len(),
                }
                continue;
            }
            break;
        }
    }

    fn peek(&mut self) -> char {
        self.skip();
        if self.eof() { '\0' } else { self.text[self.at] }
    }

    fn at_brace(&mut self) -> bool {
        self.peek() == '{'
    }

    fn token(&mut self) -> Result<String, String> {
        self.skip();
        if self.eof() {
            return Err(vdf_error("unexpected end of text"));
        }
        let c = self.text[self.at];
        if c == '"' {
            self.at += 1;
            let mut out = String::new();
            loop {
                if self.eof() {
                    return Err(vdf_error("a quoted key or value never closed"));
                }
                let here = self.text[self.at];
                if here == '\\' && self.at + 1 < self.text.len() {
                    let next = self.text[self.at + 1];
                    out.push(match next {
                        'n' => '\n',
                        't' => '\t',
                        '"' => '"',
                        '\\' => '\\',
                        other => other,
                    });
                    self.at += 2;
                    continue;
                }
                if here == '"' {
                    self.at += 1;
                    return Ok(out);
                }
                out.push(here);
                self.at += 1;
            }
        }
        let start = self.at;
        while self.at < self.text.len()
            && !matches!(self.text[self.at], ' ' | '\t' | '\r' | '\n' | '{' | '}')
        {
            self.at += 1;
        }
        if self.at == start {
            return Err(vdf_error(format!(
                "unexpected {} at offset {}",
                py_repr_char(c),
                start
            )));
        }
        Ok(self.text[start..self.at].iter().collect())
    }
}

fn py_repr_char(c: char) -> String {
    let mut out = String::new();
    out.push('\'');
    match c {
        '\\' => out.push_str("\\\\"),
        '\n' => out.push_str("\\n"),
        '\r' => out.push_str("\\r"),
        '\t' => out.push_str("\\t"),
        '\'' => out.push_str("\\'"),
        c if (c as u32) < 0x20 || c as u32 == 0x7f => {
            out.push_str(&format!("\\x{:02x}", c as u32));
        }
        c => out.push(c),
    }
    out.push('\'');
    out
}

fn vdf_parse_body(reader: &mut VdfReader, top: bool) -> Result<Map<String, Value>, String> {
    let mut out = Map::new();
    loop {
        reader.skip();
        if reader.eof() {
            if top {
                return Ok(out);
            }
            return Err(vdf_error("a block opened with { never closed"));
        }
        if reader.peek() == '}' {
            reader.at += 1;
            return Ok(out);
        }
        let key = reader.token()?;
        if reader.at_brace() {
            reader.at += 1;
            let body = vdf_parse_body(reader, false)?;
            out.insert(key, Value::Object(body));
        } else {
            out.insert(key, Value::String(reader.token()?));
        }
    }
}

/// Port of `vdf.loads` for `appinfo.py`.
pub fn vdf_loads(text: &str) -> Result<Value, String> {
    Ok(Value::Object(vdf_parse_body(
        &mut VdfReader::new(text),
        true,
    )?))
}

/// Port of `vdf.loads_blocks` for `appinfo.py`.
pub fn vdf_loads_blocks(text: &str) -> Result<Value, String> {
    let mut reader = VdfReader::new(text);
    let mut blocks = Map::new();
    loop {
        reader.skip();
        if reader.eof() {
            return Ok(Value::Object(blocks));
        }
        let mut parts = Vec::new();
        loop {
            parts.push(reader.token()?);
            if reader.at_brace() {
                break;
            }
        }
        reader.at += 1;
        let name = parts.join(" ");
        if blocks.contains_key(&name) {
            vdf_parse_body(&mut reader, false)?;
        } else {
            blocks.insert(name, Value::Object(vdf_parse_body(&mut reader, false)?));
        }
    }
}

const DEFAULT_BRANCH: &str = "public";
const FIRST_APP_DEPOT: i64 = 1000;

const MARKER_KEYS: &[&str] = &[
    "$bytes",
    "$codepoints",
    "$complex",
    "$cycle",
    "$date",
    "$datetime",
    "$decimal",
    "$float",
    "$fraction",
    "$int",
    "$num",
    "$numpy",
    "$path",
    "$range",
    "$repr",
    "$set",
    "$time",
    "$timedelta",
    "$tuple",
    "$undefined",
    "$utf16",
    "$uuid",
];

fn type_name(value: &Value) -> String {
    match value {
        Value::Null => "NoneType".to_string(),
        Value::Bool(_) => "bool".to_string(),
        Value::Number(n) => {
            if n.is_i64() || n.is_u64() {
                "int".to_string()
            } else {
                "float".to_string()
            }
        }
        Value::String(_) => "str".to_string(),
        Value::Array(_) => "list".to_string(),
        Value::Object(o) => {
            if o.len() == 2
                && matches!(o.get("$object"), Some(Value::String(_)))
                && matches!(o.get("attrs"), Some(Value::Object(_)))
                && let Some(Value::String(cls)) = o.get("$object")
            {
                return cls.clone();
            }
            if o.len() == 1 {
                let key = o.keys().next().map(String::as_str).unwrap_or("");
                if key == "$object" && matches!(o.get("$object"), Some(Value::Object(_))) {
                    return "dict".to_string();
                }
                return match key {
                    "$dict" => "dict",
                    "$tuple" => "tuple",
                    "$set" => "set",
                    "$path" => "WindowsPath",
                    "$int" => "int",
                    "$float" | "$num" => "float",
                    "$utf16" | "$codepoints" => "str",
                    "$bytes" => "bytes",
                    "$undefined" => "NoneType",
                    _ => "dict",
                }
                .to_string();
            }
            "dict".to_string()
        }
    }
}

fn object_marker(value: &Value) -> Option<(String, Map<String, Value>)> {
    let Value::Object(o) = value else {
        return None;
    };
    if o.len() == 2
        && let (Some(Value::String(cls)), Some(Value::Object(attrs))) =
            (o.get("$object"), o.get("attrs"))
    {
        return Some((cls.clone(), attrs.clone()));
    }
    None
}

/// The entries of a Python dict as the converter sends it. Dataclass markers are
/// not dicts; marker-shaped genuine dicts arrive wrapped under a single `$object`.
fn dict_entries(value: &Value) -> Option<Vec<(Value, Value)>> {
    let Value::Object(o) = value else {
        return None;
    };
    if object_marker(value).is_some() {
        return None;
    }
    if o.len() == 1 {
        if let Some(Value::Object(inner)) = o.get("$object") {
            return Some(
                inner
                    .iter()
                    .map(|(k, v)| (Value::String(k.clone()), v.clone()))
                    .collect(),
            );
        }
        if let Some(Value::Array(pairs)) = o.get("$dict") {
            let mut out = Vec::with_capacity(pairs.len());
            for pair in pairs {
                let arr = pair.as_array()?;
                if arr.len() != 2 {
                    return None;
                }
                out.push((arr[0].clone(), arr[1].clone()));
            }
            return Some(out);
        }
        let key = o.keys().next().map(String::as_str).unwrap_or("");
        if MARKER_KEYS.contains(&key) || key == "$dict" || key == "$object" {
            return None;
        }
    }
    Some(
        o.iter()
            .map(|(k, v)| (Value::String(k.clone()), v.clone()))
            .collect(),
    )
}

fn as_dict_entries(value: &Value) -> Vec<(Value, Value)> {
    dict_entries(value).unwrap_or_default()
}

fn dict_get_value(entries: &[(Value, Value)], key: &Value) -> Value {
    for (k, v) in entries {
        if py_eq(k, key) {
            return v.clone();
        }
    }
    Value::Null
}

fn dict_get_str(entries: &[(Value, Value)], key: &str) -> Value {
    dict_get_value(entries, &Value::String(key.to_string()))
}

fn vdf_get(value: &Value, keys: &[&str]) -> Value {
    let mut current = value.clone();
    for key in keys {
        let Some(entries) = dict_entries(&current) else {
            return Value::Null;
        };
        current = dict_get_str(&entries, key);
        if current.is_null()
            && !entries
                .iter()
                .any(|(k, _)| k == &Value::String((*key).to_string()))
        {
            return Value::Null;
        }
    }
    current
}

fn as_int(value: &Value) -> Result<i64, String> {
    match value {
        Value::Bool(b) => Ok(i64::from(*b)),
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                Ok(i)
            } else if let Some(u) = n.as_u64() {
                i64::try_from(u)
                    .map_err(|_| "OverflowError: integer too large for the port".to_string())
            } else if let Some(f) = n.as_f64() {
                float_to_int(f)
            } else {
                Ok(0)
            }
        }
        Value::String(text) => string_to_int(text),
        Value::Object(o) => {
            if let Some(Value::String(text)) = o.get("$int") {
                return text
                    .parse::<i64>()
                    .map_err(|_| "OverflowError: integer too large for the port".to_string());
            }
            if let Some(Value::String(text)) = o.get("$float") {
                return text
                    .parse::<f64>()
                    .map_err(|_| "ValueError: invalid float".to_string())
                    .and_then(float_to_int);
            }
            if let Some(Value::String(text)) = o.get("$num") {
                return match text.as_str() {
                    "NaN" => Err("ValueError: cannot convert float NaN to integer".to_string()),
                    "Infinity" | "-Infinity" => {
                        Err("OverflowError: cannot convert float infinity to integer".to_string())
                    }
                    "-0" => Ok(0),
                    _ => Ok(0),
                };
            }
            Ok(0)
        }
        _ => Ok(0),
    }
}

fn float_to_int(value: f64) -> Result<i64, String> {
    if value.is_nan() {
        return Err("ValueError: cannot convert float NaN to integer".to_string());
    }
    if value.is_infinite() {
        return Err("OverflowError: cannot convert float infinity to integer".to_string());
    }
    Ok(value.trunc() as i64)
}

fn string_to_int(text: &str) -> Result<i64, String> {
    let trimmed = trim_py(text);
    let without_minus = trimmed.trim_start_matches('-');
    if without_minus.is_empty() || !without_minus.chars().all(char::is_numeric) {
        return Ok(0);
    }
    if trimmed.starts_with("--") || without_minus.chars().any(|c| c.to_digit(10).is_none()) {
        return Err(format!(
            "ValueError: invalid literal for int() with base 10: '{}'",
            trimmed
        ));
    }
    let mut ascii = String::with_capacity(without_minus.len() + 1);
    if trimmed.starts_with('-') {
        ascii.push('-');
    }
    for c in without_minus.chars() {
        if let Some(d) = c.to_digit(10)
            && let Some(ch) = char::from_digit(d, 10)
        {
            ascii.push(ch);
        }
    }
    ascii
        .parse::<i64>()
        .map_err(|_| "OverflowError: integer too large for the port".to_string())
}

fn py_whitespace(ch: char) -> bool {
    ch.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&ch)
}

fn trim_py(text: &str) -> &str {
    text.trim_matches(py_whitespace)
}

fn split_py(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut current = String::new();
    for ch in text.chars() {
        if py_whitespace(ch) {
            if !current.is_empty() {
                out.push(std::mem::take(&mut current));
            }
        } else {
            current.push(ch);
        }
    }
    if !current.is_empty() {
        out.push(current);
    }
    out
}

fn py_lower(text: &str) -> String {
    text.chars().flat_map(char::to_lowercase).collect()
}

fn as_num(value: &Value) -> Option<Num> {
    match value {
        Value::Bool(b) => Some(Num::Int(i128::from(*b))),
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                Some(Num::Int(i128::from(i)))
            } else if let Some(u) = n.as_u64() {
                Some(Num::Int(i128::from(u)))
            } else {
                Some(Num::Float(n.as_f64()?))
            }
        }
        Value::Object(o) if o.len() == 1 => {
            if let Some(Value::String(text)) = o.get("$int") {
                return text
                    .parse::<i128>()
                    .ok()
                    .map(Num::Int)
                    .or_else(|| text.parse::<f64>().ok().map(Num::Float));
            }
            if let Some(Value::String(text)) = o.get("$float") {
                return text.parse::<f64>().ok().map(Num::Float);
            }
            if let Some(Value::String(text)) = o.get("$num") {
                return match text.as_str() {
                    "Infinity" => Some(Num::Float(f64::INFINITY)),
                    "-Infinity" => Some(Num::Float(f64::NEG_INFINITY)),
                    "NaN" => Some(Num::Float(f64::NAN)),
                    "-0" => Some(Num::Float(-0.0)),
                    _ => None,
                };
            }
            None
        }
        _ => None,
    }
}

#[derive(Clone, Copy)]
enum Num {
    Int(i128),
    Float(f64),
}

fn num_partial_cmp(a: Num, b: Num) -> Option<Ordering> {
    match (a, b) {
        (Num::Int(x), Num::Int(y)) => Some(x.cmp(&y)),
        (Num::Float(x), Num::Float(y)) => x.partial_cmp(&y),
        (Num::Int(x), Num::Float(y)) => (x as f64).partial_cmp(&y),
        (Num::Float(x), Num::Int(y)) => x.partial_cmp(&(y as f64)),
    }
}

fn ordering(a: &Value, b: &Value, op: &str) -> Result<Option<Ordering>, String> {
    if let (Some(x), Some(y)) = (as_num(a), as_num(b)) {
        return Ok(num_partial_cmp(x, y));
    }
    if let (Value::String(x), Value::String(y)) = (a, b) {
        return Ok(Some(x.cmp(y)));
    }
    Err(format!(
        "TypeError: '{}' not supported between instances of '{}' and '{}'",
        op,
        type_name(a),
        type_name(b)
    ))
}

fn py_gt(a: &Value, b: &Value) -> Result<bool, String> {
    Ok(ordering(a, b, ">")? == Some(Ordering::Greater))
}

fn py_ge(a: &Value, b: &Value) -> Result<bool, String> {
    Ok(matches!(
        ordering(a, b, ">=")?,
        Some(Ordering::Greater | Ordering::Equal)
    ))
}

fn py_eq(a: &Value, b: &Value) -> bool {
    if let (Some(x), Some(y)) = (as_num(a), as_num(b)) {
        return num_partial_cmp(x, y) == Some(Ordering::Equal);
    }
    match (a, b) {
        (Value::Null, Value::Null) => true,
        (Value::String(x), Value::String(y)) => x == y,
        (Value::Array(x), Value::Array(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(a, b)| py_eq(a, b))
        }
        (Value::Object(x), Value::Object(y)) => {
            if x.len() != y.len() {
                return false;
            }
            x.iter()
                .all(|(k, v)| y.get(k).is_some_and(|other| py_eq(v, other)))
        }
        _ => false,
    }
}

fn py_truthy(value: &Value) -> bool {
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
            if o.len() == 1
                && let Some((marker, inner)) = o.iter().next()
            {
                match marker.as_str() {
                    "$object" => {
                        if let Value::Object(inner_map) = inner {
                            return !inner_map.is_empty();
                        }
                        return true;
                    }
                    "$dict" => return inner.as_array().is_some_and(|a| !a.is_empty()),
                    "$tuple" | "$set" | "$bytes" => {
                        return inner.as_array().is_some_and(|a| !a.is_empty());
                    }
                    "$int" => {
                        return inner
                            .as_str()
                            .and_then(|s| s.parse::<i128>().ok())
                            .is_some_and(|i| i != 0);
                    }
                    "$float" => {
                        return inner
                            .as_str()
                            .and_then(|s| s.parse::<f64>().ok())
                            .is_some_and(|f| f != 0.0);
                    }
                    "$num" => return !matches!(inner.as_str(), Some("0" | "-0" | "NaN")),
                    "$undefined" => return false,
                    "$path" => {
                        return inner.as_str().is_some_and(|s| !s.is_empty());
                    }
                    _ => return true,
                }
            }
            !o.is_empty()
        }
    }
}

fn first_str(value: &Value) -> Value {
    match value {
        Value::String(_) => value.clone(),
        Value::Array(items) => items
            .first()
            .cloned()
            .unwrap_or_else(|| Value::String(String::new())),
        _ => Value::String(String::new()),
    }
}

fn py_str(value: &Value) -> Result<String, String> {
    Ok(match value {
        Value::String(s) => s.clone(),
        Value::Bool(b) => {
            if *b {
                "True".to_string()
            } else {
                "False".to_string()
            }
        }
        Value::Null => "None".to_string(),
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                i.to_string()
            } else if let Some(u) = n.as_u64() {
                u.to_string()
            } else {
                n.as_f64().map(|f| f.to_string()).unwrap_or_default()
            }
        }
        Value::Array(items) => {
            let mut parts = Vec::new();
            for item in items {
                parts.push(py_repr(item)?);
            }
            format!("[{}]", parts.join(", "))
        }
        Value::Object(o) if o.len() == 1 => {
            if let Some(Value::String(text)) = o.get("$int") {
                return Ok(text.clone());
            }
            if let Some(Value::String(text)) = o.get("$utf16") {
                return Ok(text.clone());
            }
            if let Some(Value::String(text)) = o.get("$path") {
                return Ok(text.clone());
            }
            if let Some(Value::Array(_)) = o.get("$bytes") {
                return Ok("b''".to_string());
            }
            "{}".to_string()
        }
        Value::Object(o) => {
            let mut parts = Vec::new();
            for (k, v) in o {
                parts.push(format!(
                    "{}: {}",
                    py_repr(&Value::String(k.clone()))?,
                    py_repr(v)?
                ));
            }
            format!("{{{}}}", parts.join(", "))
        }
    })
}

fn py_repr(value: &Value) -> Result<String, String> {
    Ok(match value {
        Value::String(s) => format!("'{}'", s.replace('\\', "\\\\").replace('\'', "\\'")),
        _ => py_str(value)?,
    })
}

fn py_str_or_empty(value: &Value) -> Result<String, String> {
    if !py_truthy(value) {
        return Ok(String::new());
    }
    py_str(value)
}

fn default_field(class: &str, name: &str) -> Option<Value> {
    match (class, name) {
        ("Depot", "manifest_id") => Some(json!(0)),
        ("Depot", "branch") => Some(json!(DEFAULT_BRANCH)),
        ("Depot", "index") => Some(json!(0)),
        ("Depot", "name") => Some(json!("")),
        ("Depot", "maxsize") => Some(json!(0)),
        ("Depot", "oslist") => Some(json!("")),
        ("Depot", "osarch") => Some(json!("")),
        ("Depot", "language") => Some(json!("")),
        ("Depot", "encrypted") => Some(json!(false)),
        ("Depot", "language_source") => Some(json!("")),
        ("Depot", "content_below_threshold") => Some(json!(false)),
        ("DepotEntry", "depot_id")
        | ("DepotEntry", "manifest_id")
        | ("DepotEntry", "size")
        | ("DepotEntry", "dlcappid") => Some(json!(0)),
        ("AppInfo", "appid") | ("AppInfo", "buildid") => Some(json!(0)),
        ("AppInfo", "name") | ("AppInfo", "type") | ("AppInfo", "installdir") => Some(json!("")),
        ("AppInfo", "branches") | ("AppInfo", "depots") => Some(json!([])),
        ("AppInfo", "source") => Some(json!("")),
        ("InstalledApp", "appid")
        | ("InstalledApp", "state_flags")
        | ("InstalledApp", "buildid")
        | ("InstalledApp", "size_on_disk")
        | ("InstalledApp", "last_updated")
        | ("InstalledApp", "last_played") => Some(json!(0)),
        ("InstalledApp", "name") | ("InstalledApp", "installdir") | ("InstalledApp", "source") => {
            Some(json!(""))
        }
        ("InstalledApp", "depots")
        | ("InstalledApp", "depot_details")
        | ("InstalledApp", "shared_depots") => Some(json!({"$dict": []})),
        ("InstalledApp", "body_read") => Some(json!(true)),
        _ => None,
    }
}

fn attr_get(value: &Value, name: &str) -> Result<Value, String> {
    if let Some((class, attrs)) = object_marker(value) {
        if let Some(found) = attrs.get(name) {
            return Ok(found.clone());
        }
        if let Some(default) = default_field(&class, name) {
            return Ok(default);
        }
        return Err(format!(
            "AttributeError: '{}' object has no attribute '{}'",
            class, name
        ));
    }
    Err(format!(
        "AttributeError: '{}' object has no attribute '{}'",
        type_name(value),
        name
    ))
}

fn class_name(value: &Value) -> Option<String> {
    object_marker(value).map(|(class, _)| class)
}

fn depot_marker(
    depot_id: Value,
    manifest_id: Value,
    branch: Value,
    index: Value,
    name: Value,
    maxsize: Value,
    oslist: Value,
    osarch: Value,
    language: Value,
    encrypted: Value,
    language_source: Value,
    content_below_threshold: Value,
) -> Value {
    let mut attrs = Map::new();
    attrs.insert("depot_id".to_string(), depot_id);
    attrs.insert("manifest_id".to_string(), manifest_id);
    attrs.insert("branch".to_string(), branch);
    attrs.insert("index".to_string(), index);
    attrs.insert("name".to_string(), name);
    attrs.insert("maxsize".to_string(), maxsize);
    attrs.insert("oslist".to_string(), oslist);
    attrs.insert("osarch".to_string(), osarch);
    attrs.insert("language".to_string(), language);
    attrs.insert("encrypted".to_string(), encrypted);
    attrs.insert("language_source".to_string(), language_source);
    attrs.insert(
        "content_below_threshold".to_string(),
        content_below_threshold,
    );
    Value::Object(Map::from_iter([
        ("$object".to_string(), Value::String("Depot".to_string())),
        ("attrs".to_string(), Value::Object(attrs)),
    ]))
}

fn normalize_depot(value: &Value) -> Result<Value, String> {
    let Some((class, attrs)) = object_marker(value) else {
        return Ok(value.clone());
    };
    if class != "Depot" {
        return Ok(value.clone());
    }
    let ordered = [
        "depot_id",
        "manifest_id",
        "branch",
        "index",
        "name",
        "maxsize",
        "oslist",
        "osarch",
        "language",
        "encrypted",
        "language_source",
        "content_below_threshold",
    ];
    let mut out = Map::new();
    for field in ordered {
        let field_value = attrs
            .get(field)
            .cloned()
            .or_else(|| default_field("Depot", field))
            .unwrap_or(Value::Null);
        out.insert(field.to_string(), field_value);
    }
    for (key, field_value) in attrs {
        if !ordered.contains(&key.as_str()) {
            out.insert(key, field_value);
        }
    }
    Ok(Value::Object(Map::from_iter([
        ("$object".to_string(), Value::String("Depot".to_string())),
        ("attrs".to_string(), Value::Object(out)),
    ])))
}

fn depot_entry_marker(depot_id: i64, manifest_id: i64, size: i64, dlcappid: i64) -> Value {
    let mut attrs = Map::new();
    attrs.insert("depot_id".to_string(), json!(depot_id));
    attrs.insert("manifest_id".to_string(), json!(manifest_id));
    attrs.insert("size".to_string(), json!(size));
    attrs.insert("dlcappid".to_string(), json!(dlcappid));
    Value::Object(Map::from_iter([
        (
            "$object".to_string(),
            Value::String("DepotEntry".to_string()),
        ),
        ("attrs".to_string(), Value::Object(attrs)),
    ]))
}

fn appinfo_marker(
    appid: i64,
    name: Value,
    app_type: Value,
    installdir: Value,
    branches: Vec<String>,
    depots: Vec<Value>,
    buildid: i64,
    source: &str,
) -> Value {
    let mut attrs = Map::new();
    attrs.insert("appid".to_string(), json!(appid));
    attrs.insert("name".to_string(), name);
    attrs.insert("type".to_string(), app_type);
    attrs.insert("installdir".to_string(), installdir);
    attrs.insert(
        "branches".to_string(),
        Value::Array(branches.into_iter().map(Value::String).collect()),
    );
    attrs.insert("depots".to_string(), Value::Array(depots));
    attrs.insert("buildid".to_string(), json!(buildid));
    attrs.insert("source".to_string(), Value::String(source.to_string()));
    Value::Object(Map::from_iter([
        ("$object".to_string(), Value::String("AppInfo".to_string())),
        ("attrs".to_string(), Value::Object(attrs)),
    ]))
}

fn installed_app_marker(
    appid: i64,
    name: String,
    installdir: String,
    state_flags: i64,
    buildid: i64,
    size_on_disk: i64,
    last_updated: i64,
    last_played: i64,
    depots: Vec<(i64, i64)>,
    depot_details: Vec<(i64, Value)>,
    shared_depots: Vec<(i64, i64)>,
    source: &str,
    body_read: bool,
) -> Value {
    let mut attrs = Map::new();
    attrs.insert("appid".to_string(), json!(appid));
    attrs.insert("name".to_string(), Value::String(name));
    attrs.insert("installdir".to_string(), Value::String(installdir));
    attrs.insert("state_flags".to_string(), json!(state_flags));
    attrs.insert("buildid".to_string(), json!(buildid));
    attrs.insert("size_on_disk".to_string(), json!(size_on_disk));
    attrs.insert("last_updated".to_string(), json!(last_updated));
    attrs.insert("last_played".to_string(), json!(last_played));
    attrs.insert(
        "depots".to_string(),
        json!({"$dict": depots
            .into_iter()
            .map(|(d, m)| json!([d, m]))
            .collect::<Vec<_>>()}),
    );
    attrs.insert(
        "depot_details".to_string(),
        json!({"$dict": depot_details
            .into_iter()
            .map(|(d, e)| json!([d, e]))
            .collect::<Vec<_>>()}),
    );
    attrs.insert(
        "shared_depots".to_string(),
        json!({"$dict": shared_depots
            .into_iter()
            .map(|(d, o)| json!([d, o]))
            .collect::<Vec<_>>()}),
    );
    attrs.insert("source".to_string(), Value::String(source.to_string()));
    attrs.insert("body_read".to_string(), json!(body_read));
    Value::Object(Map::from_iter([
        (
            "$object".to_string(),
            Value::String("InstalledApp".to_string()),
        ),
        ("attrs".to_string(), Value::Object(attrs)),
    ]))
}

/// Port of `normalize_oslist` (`appinfo.py:86`).
pub fn normalize_oslist(value: String) -> Result<String, String> {
    let lowered = py_lower(&value).replace('+', " ");
    let mut tokens = Vec::new();
    for chunk in lowered.split(',') {
        tokens.extend(split_py(chunk));
    }
    let mut folded: Vec<&str> = Vec::new();
    for token in tokens {
        let canonical = match token.as_str() {
            "windows" | "win" | "win32" | "win64" => "windows",
            "linux" | "linux32" | "linux64" => "linux",
            "macos" | "macosx" | "osx" | "mac" | "mac64" => "macos",
            _ => continue,
        };
        if !folded.contains(&canonical) {
            folded.push(canonical);
        }
    }
    Ok(folded.join(","))
}

fn manifest_of(value: &Value) -> Result<i64, String> {
    if let Some(entries) = dict_entries(value) {
        return as_int(&dict_get_str(&entries, "manifest"));
    }
    let number = as_int(value)?;
    if number > 0 { Ok(number) } else { Ok(0) }
}

fn is_branch_value(value: &Value) -> Result<bool, String> {
    let Some(entries) = dict_entries(value) else {
        return Ok(false);
    };
    for (_, item) in entries {
        if manifest_of(&item)? > 0 {
            return Ok(true);
        }
    }
    Ok(false)
}

fn content_below_threshold(depots: &Value, appid: i64) -> Result<bool, String> {
    if !(appid > 0 && appid < FIRST_APP_DEPOT) {
        return Ok(false);
    }
    let mut numbered = Vec::new();
    for (key, body) in as_dict_entries(depots) {
        let manifests = vdf_get(&body, &["manifests"]);
        if !as_dict_entries(&manifests).is_empty() {
            numbered.push(as_int(&key)?);
        }
    }
    Ok(!numbered.is_empty() && numbered.iter().all(|d| *d > 0 && *d < FIRST_APP_DEPOT))
}

fn branch_or_default(branch: &Value) -> Value {
    if py_truthy(branch) {
        branch.clone()
    } else {
        Value::String(DEFAULT_BRANCH.to_string())
    }
}

/// Port of `parse_app_info_print` (`appinfo.py:350`).
pub fn parse_app_info_print(blocks: Option<Value>, appid: i64) -> Result<Option<Value>, String> {
    let Some(blocks) = blocks else {
        return Ok(None);
    };
    let Some(block_entries) = dict_entries(&blocks) else {
        return Ok(None);
    };
    if block_entries.is_empty() {
        return Ok(None);
    }
    let mut chosen_key = String::new();
    let mut body: Option<Value> = None;
    for (key_value, value) in block_entries {
        let Some(entries) = dict_entries(&value) else {
            continue;
        };
        if entries.is_empty() {
            continue;
        }
        let key = match &key_value {
            Value::String(s) => s.clone(),
            _ => py_str(&key_value)?,
        };
        let wanted_prefix = format!("AppID {appid} ");
        if appid != 0 && key.starts_with(&wanted_prefix) {
            chosen_key = key;
            body = Some(value);
            break;
        }
        if chosen_key.is_empty() && key.starts_with("AppID ") {
            chosen_key = key;
            body = Some(value);
        }
    }
    let Some(body) = body else {
        return Ok(None);
    };
    let final_appid = if appid != 0 {
        appid
    } else {
        appid_from_header(&chosen_key)?
    };
    let name = first_str(&vdf_get(&body, &["common", "name"]));
    let app_type = first_str(&vdf_get(&body, &["common", "type"]));
    let installdir = first_str(&vdf_get(&body, &["config", "installdir"]));
    let common_buildid = as_int(&vdf_get(&body, &["common", "buildid"]))?;
    let buildid = if common_buildid != 0 {
        common_buildid
    } else {
        branch_buildid(&vdf_get(&body, &["depots"]))?
    };
    let depots_value = vdf_get(&body, &["depots"]);
    let depots = parse_depots(depots_value.clone(), final_appid)?;
    let branches = discover_branches(depots_value)?;
    Ok(Some(appinfo_marker(
        final_appid,
        name,
        app_type,
        installdir,
        branches,
        depots,
        buildid,
        "app_info_print",
    )))
}

fn branch_buildid(depots: &Value) -> Result<i64, String> {
    let branches_value = vdf_get(depots, &["branches"]);
    let branch_entries = as_dict_entries(&branches_value);
    let mut order = vec![
        Value::String(DEFAULT_BRANCH.to_string()),
        Value::String("public".to_string()),
    ];
    order.extend(branch_entries.iter().map(|(k, _)| k.clone()));
    for branch in order {
        let branch_value = dict_get_value(&branch_entries, &branch);
        let entries = as_dict_entries(&branch_value);
        let build = as_int(&dict_get_str(&entries, "buildid"))?;
        if build > 0 {
            return Ok(build);
        }
    }
    Ok(0)
}

fn appid_from_header(header: &str) -> Result<i64, String> {
    let parts = split_py(header);
    if parts.len() >= 2 && py_lower(&parts[0]).to_uppercase() == "APPID" {
        return as_int(&Value::String(parts[1].clone()));
    }
    Ok(0)
}

/// Port of `discover_branches` (`appinfo.py:451`).
pub fn discover_branches(depots: Value) -> Result<Vec<String>, String> {
    let mut found: Vec<String> = Vec::new();
    for (_, depot) in as_dict_entries(&depots) {
        let manifests = vdf_get(&depot, &["manifests"]);
        for (key, value) in as_dict_entries(&manifests) {
            if is_branch_value(&value)? {
                let branch = match key {
                    Value::String(s) => s,
                    other => py_str(&other)?,
                };
                if !found.contains(&branch) {
                    found.push(branch);
                }
            }
        }
    }
    if !found.iter().any(|b| b == DEFAULT_BRANCH) {
        found.insert(0, DEFAULT_BRANCH.to_string());
    }
    Ok(found)
}

/// Port of `parse_depots` (`appinfo.py:508`).
pub fn parse_depots(depots: Value, appid: i64) -> Result<Vec<Value>, String> {
    let content_below = content_below_threshold(&depots, appid)?;
    let mut out = Vec::new();
    for (depot_key, depot_body) in as_dict_entries(&depots) {
        let depot_id = as_int(&depot_key)?;
        if depot_id <= 0 {
            continue;
        }
        let Some(body) = dict_entries(&depot_body) else {
            continue;
        };
        if body.is_empty() {
            continue;
        }
        let name = first_str(&dict_get_str(&body, "name"));
        let maxsize = as_int(&dict_get_str(&body, "maxsize"))?;
        let mut oslist = first_str(&dict_get_str(&body, "oslist"));
        if !py_truthy(&oslist) {
            oslist = first_str(&vdf_get(&depot_body, &["config", "oslist"]));
        }
        let mut osarch = first_str(&dict_get_str(&body, "osarch"));
        if !py_truthy(&osarch) {
            osarch = first_str(&vdf_get(&depot_body, &["config", "osarch"]));
        }
        let mut language = first_str(&dict_get_str(&body, "language"));
        if !py_truthy(&language) {
            language = first_str(&vdf_get(&depot_body, &["config", "language"]));
        }
        let manifests_value = dict_get_str(&body, "manifests");
        let Some(manifests) = dict_entries(&manifests_value) else {
            continue;
        };
        if manifests.is_empty() {
            continue;
        }
        for (branch, entries) in manifests {
            if !is_branch_value(&entries)? {
                continue;
            }
            let entries_map = dict_entries(&entries).unwrap_or_default();
            let gid = if dict_entries(&entries).is_some() {
                as_int(&dict_get_str(&entries_map, "gid"))?
            } else {
                0
            };
            if gid > 0 {
                let named_size = as_int(&dict_get_str(&entries_map, "size"))?;
                let final_size = if named_size != 0 { named_size } else { maxsize };
                out.push(depot_marker(
                    json!(depot_id),
                    json!(gid),
                    branch_or_default(&branch),
                    json!(0),
                    name.clone(),
                    json!(final_size),
                    oslist.clone(),
                    osarch.clone(),
                    language.clone(),
                    json!(false),
                    json!(""),
                    json!(content_below),
                ));
                continue;
            }
            for (manifest_key, value) in entries_map {
                let manifest_id = manifest_of(&value)?;
                if manifest_id <= 0 {
                    continue;
                }
                let index = as_int(&manifest_key)?;
                out.push(depot_marker(
                    json!(depot_id),
                    json!(manifest_id),
                    branch_or_default(&branch),
                    json!(index),
                    name.clone(),
                    json!(maxsize),
                    oslist.clone(),
                    osarch.clone(),
                    language.clone(),
                    json!(false),
                    json!(""),
                    json!(content_below),
                ));
            }
        }
    }
    Ok(out)
}

/// Port of `is_branch` (`appinfo.py:614`).
pub fn is_branch(value: Value) -> Result<bool, String> {
    is_branch_value(&value)
}

fn installed_from_state(
    state_entries: &[(Value, Value)],
) -> Result<Vec<(i64, i64, Value)>, String> {
    let installed_value = dict_get_str(state_entries, "InstalledDepots");
    let mut out = Vec::new();
    for (key, value) in as_dict_entries(&installed_value) {
        let depot_id = as_int(&key)?;
        if depot_id <= 0 {
            continue;
        }
        if let Some(nested) = dict_entries(&value) {
            let manifest = as_int(&dict_get_str(&nested, "manifest"))?;
            if manifest <= 0 {
                continue;
            }
            let size = as_int(&dict_get_str(&nested, "size"))?;
            let dlcappid = as_int(&dict_get_str(&nested, "dlcappid"))?;
            out.push((
                depot_id,
                manifest,
                depot_entry_marker(depot_id, manifest, size, dlcappid),
            ));
        } else {
            let manifest = as_int(&value)?;
            if manifest > 0 {
                out.push((
                    depot_id,
                    manifest,
                    depot_entry_marker(depot_id, manifest, 0, 0),
                ));
            }
        }
    }
    Ok(out)
}

/// Port of `parse_installed_depots` (`appinfo.py:780`).
pub fn parse_installed_depots(state: Value) -> Result<Value, String> {
    let Some(entries) = dict_entries(&state) else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(&state)
        ));
    };
    let installed = installed_from_state(&entries)?;
    let pairs: Vec<Value> = installed
        .into_iter()
        .map(|(depot, _, entry)| json!([depot, entry]))
        .collect();
    Ok(json!({"$dict": pairs}))
}

fn shared_from_state(state_entries: &[(Value, Value)]) -> Result<Vec<(i64, i64)>, String> {
    let shared_value = dict_get_str(state_entries, "SharedDepots");
    let mut out = Vec::new();
    for (key, value) in as_dict_entries(&shared_value) {
        let depot_id = as_int(&key)?;
        let owner = as_int(&value)?;
        if depot_id > 0 && owner > 0 {
            out.push((depot_id, owner));
        }
    }
    Ok(out)
}

/// Port of `parse_shared_depots` (`appinfo.py:836`).
pub fn parse_shared_depots(state: Value) -> Result<Value, String> {
    let Some(entries) = dict_entries(&state) else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(&state)
        ));
    };
    let shared = shared_from_state(&entries)?;
    let pairs: Vec<Value> = shared.into_iter().map(|(d, o)| json!([d, o])).collect();
    Ok(json!({"$dict": pairs}))
}

fn looks_like_app_state(entries: &[(Value, Value)]) -> bool {
    const KEYS: &[&str] = &[
        "appid",
        "installdir",
        "name",
        "StateFlags",
        "InstalledDepots",
        "buildid",
        "SizeOnDisk",
        "Universe",
        "LastUpdated",
        "LastPlayed",
    ];
    KEYS.iter().any(|wanted| {
        entries
            .iter()
            .any(|(k, _)| matches!(k, Value::String(s) if s == wanted))
    })
}

/// Port of `parse_appmanifest` (`appinfo.py:852`).
pub fn parse_appmanifest(tree: Option<Value>, source: String) -> Result<Value, String> {
    let bad = || {
        installed_app_marker(
            0,
            String::new(),
            String::new(),
            0,
            0,
            0,
            0,
            0,
            Vec::new(),
            Vec::new(),
            Vec::new(),
            &source,
            false,
        )
    };
    let Some(tree) = tree else {
        return Ok(bad());
    };
    let tree_entries = dict_entries(&tree);
    let appstate = tree_entries
        .as_ref()
        .map(|entries| dict_get_str(entries, "AppState"))
        .unwrap_or(Value::Null);
    let mut state_entries = as_dict_entries(&appstate);
    if state_entries.is_empty() {
        let bare_entries = tree_entries.unwrap_or_default();
        if looks_like_app_state(&bare_entries) {
            state_entries = bare_entries;
        } else {
            return Ok(bad());
        }
    }
    let details = installed_from_state(&state_entries)?;
    let shared = shared_from_state(&state_entries)?;
    let depots: Vec<(i64, i64)> = details
        .iter()
        .map(|(depot, manifest, _)| (*depot, *manifest))
        .collect();
    let depot_details: Vec<(i64, Value)> = details
        .into_iter()
        .map(|(depot, _, entry)| (depot, entry))
        .collect();
    let appid = as_int(&dict_get_str(&state_entries, "appid"))?;
    let name = py_str_or_empty(&dict_get_str(&state_entries, "name"))?;
    let installdir = py_str_or_empty(&dict_get_str(&state_entries, "installdir"))?;
    let state_flags = as_int(&dict_get_str(&state_entries, "StateFlags"))?;
    let buildid = as_int(&dict_get_str(&state_entries, "buildid"))?;
    let size_on_disk = as_int(&dict_get_str(&state_entries, "SizeOnDisk"))?;
    let last_updated = as_int(&dict_get_str(&state_entries, "LastUpdated"))?;
    let last_played = as_int(&dict_get_str(&state_entries, "LastPlayed"))?;
    Ok(installed_app_marker(
        appid,
        name,
        installdir,
        state_flags,
        buildid,
        size_on_disk,
        last_updated,
        last_played,
        depots,
        depot_details,
        shared,
        &source,
        true,
    ))
}

fn stem_tail(stem: &str) -> String {
    stem.chars().skip("appmanifest_".chars().count()).collect()
}

/// Port of `read_appmanifest` (`appinfo.py:912`).
pub fn read_appmanifest(path: Value) -> Result<Value, String> {
    let entries = dict_entries(&path).unwrap_or_default();
    let source = match dict_get_str(&entries, "source") {
        Value::String(source) => source,
        _ => String::new(),
    };
    let stem = match dict_get_str(&entries, "stem") {
        Value::String(stem) => stem,
        _ => String::new(),
    };
    let tree = match dict_get_str(&entries, "tree") {
        Value::Null => None,
        tree => Some(tree),
    };
    let mut app = parse_appmanifest(tree, source.clone())?;
    let body_read = object_marker(&app)
        .and_then(|(_, attrs)| attrs.get("body_read").and_then(Value::as_bool))
        .unwrap_or(false);
    let attrs = match &mut app {
        Value::Object(o) => match o.get_mut("attrs") {
            Some(Value::Object(attrs)) => attrs,
            _ => return Ok(app),
        },
        _ => return Ok(app),
    };
    if !body_read {
        let tail = stem_tail(&stem);
        if !tail.is_empty()
            && tail.chars().all(|c| c.is_ascii_digit())
            && let Ok(number) = tail.parse::<i64>()
        {
            attrs.insert("appid".to_string(), json!(number));
        }
        let old_source = attrs
            .get("source")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        attrs.insert(
            "source".to_string(),
            Value::String(format!("{old_source} (name and depots unreadable)")),
        );
    } else if attrs.get("appid").and_then(Value::as_i64) == Some(0)
        && stem.starts_with("appmanifest_")
    {
        let tail = stem_tail(&stem);
        if !tail.is_empty()
            && tail.chars().all(|c| c.is_ascii_digit())
            && let Ok(number) = tail.parse::<i64>()
        {
            attrs.insert("appid".to_string(), json!(number));
        }
    }
    Ok(app)
}

/// Port of `safe_segment` (`appinfo.py:940`).
pub fn safe_segment(name: String) -> Result<String, String> {
    let text = trim_py(&name);
    if text.is_empty() || text == "." || text == ".." {
        return Ok(String::new());
    }
    if text.chars().any(|c| {
        matches!(
            c,
            '/' | '\\' | ':' | '\0' | '*' | '?' | '"' | '<' | '>' | '|'
        )
    }) {
        return Ok(String::new());
    }
    if text.starts_with('.') {
        return Ok(String::new());
    }
    Ok(text.to_string())
}

/// Port of `destination` (`appinfo.py:970`).
pub fn destination(
    _root: Value,
    appid: i64,
    installdir: String,
    name: String,
) -> Result<Value, String> {
    let install_segment = safe_segment(installdir)?;
    let name_segment = safe_segment(name)?;
    let folder = if !install_segment.is_empty() {
        install_segment
    } else if !name_segment.is_empty() {
        name_segment
    } else {
        format!("app_{appid}")
    };
    Ok(Value::String(folder))
}

fn hash_key(value: &Value) -> Result<String, String> {
    match value {
        Value::Null => Ok("N".to_string()),
        Value::Bool(b) => Ok(format!("n:{}", i64::from(*b))),
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                Ok(format!("n:{i}"))
            } else if let Some(u) = n.as_u64() {
                Ok(format!("n:{u}"))
            } else if let Some(f) = n.as_f64() {
                if f.fract() == 0.0 && f.abs() < 1.0e38 {
                    Ok(format!("n:{}", f as i128))
                } else {
                    Ok(format!("f:{}", f.to_bits()))
                }
            } else {
                Err("TypeError: unhashable type: 'float'".to_string())
            }
        }
        Value::String(s) => Ok(format!("s:{s}")),
        Value::Object(o) => {
            if let Some(Value::String(text)) = o.get("$int") {
                return Ok(format!(
                    "n:{}",
                    text.parse::<i128>()
                        .map(|v| v.to_string())
                        .unwrap_or_else(|_| text.clone())
                ));
            }
            if let Some(Value::String(text)) = o.get("$float") {
                return text
                    .parse::<f64>()
                    .map(|f| format!("f:{}", f.to_bits()))
                    .map_err(|_| "TypeError: unhashable type: 'float'".to_string());
            }
            if let Some(Value::String(text)) = o.get("$path") {
                return Ok(format!("p:{text}"));
            }
            if let Some(Value::Array(items)) = o.get("$tuple") {
                let mut parts = Vec::new();
                for item in items {
                    parts.push(hash_key(item)?);
                }
                return Ok(format!("t:[{}]", parts.join(",")));
            }
            Err(format!(
                "TypeError: unhashable type: '{}'",
                type_name(value)
            ))
        }
        Value::Array(_) => Err("TypeError: unhashable type: 'list'".to_string()),
    }
}

/// Port of `latest_per_depot` (`appinfo.py:994`).
pub fn latest_per_depot(depots: Vec<Value>, branch: Option<String>) -> Result<Vec<Value>, String> {
    let branch_filter = branch.as_deref().filter(|b| !b.is_empty());
    let mut best: Vec<(String, Value)> = Vec::new();
    for depot in &depots {
        if let Some(branch_name) = branch_filter {
            let depot_branch = attr_get(depot, "branch")?;
            if !py_eq(&depot_branch, &Value::String(branch_name.to_string())) {
                continue;
            }
        }
        let depot_id = attr_get(depot, "depot_id")?;
        let key = hash_key(&depot_id)?;
        if let Some(pos) = best.iter().position(|(k, _)| *k == key) {
            let current = &best[pos].1;
            let current_index = attr_get(current, "index")?;
            let this_index = attr_get(depot, "index")?;
            if py_gt(&this_index, &current_index)? {
                best[pos].1 = depot.clone();
            }
        } else {
            best.push((key, depot.clone()));
        }
    }
    let mut items: Vec<Value> = best.into_iter().map(|(_, depot)| depot).collect();
    sort_by_depot_id(&mut items)?;
    let mut out = Vec::with_capacity(items.len());
    for depot in items {
        out.push(normalize_depot(&depot)?);
    }
    Ok(out)
}

fn sort_by_depot_id(items: &mut [Value]) -> Result<(), String> {
    let mut keys = Vec::with_capacity(items.len());
    for item in items.iter() {
        keys.push(attr_get(item, "depot_id")?);
    }
    let mut order: Vec<usize> = (0..items.len()).collect();
    let mut error: Option<String> = None;
    order.sort_by(|&a, &b| {
        if error.is_some() {
            return Ordering::Equal;
        }
        match ordering(&keys[a], &keys[b], "<") {
            Ok(Some(ord)) => ord,
            Ok(None) => Ordering::Equal,
            Err(err) => {
                error = Some(err);
                Ordering::Equal
            }
        }
    });
    if let Some(err) = error {
        return Err(err);
    }
    let reordered: Vec<Value> = order.into_iter().map(|i| items[i].clone()).collect();
    for (slot, value) in items.iter_mut().zip(reordered) {
        *slot = value;
    }
    Ok(())
}

fn depot_known(value: &Value) -> Result<bool, String> {
    if let Some(class) = class_name(value) {
        if class != "Depot" {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'known'",
                class
            ));
        }
        let manifest_id = attr_get(value, "manifest_id")?;
        return py_gt(&manifest_id, &json!(0));
    }
    Err(format!(
        "AttributeError: '{}' object has no attribute 'known'",
        type_name(value)
    ))
}

fn depot_is_content(value: &Value) -> Result<bool, String> {
    if let Some(class) = class_name(value) {
        if class != "Depot" {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'is_content'",
                class
            ));
        }
    } else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'is_content'",
            type_name(value)
        ));
    }
    let depot_id = attr_get(value, "depot_id")?;
    hash_key(&depot_id)?;
    for runtime in 1..=6 {
        if py_eq(&depot_id, &json!(runtime)) {
            return Ok(false);
        }
    }
    if py_ge(&depot_id, &json!(FIRST_APP_DEPOT))? {
        return Ok(true);
    }
    let below = attr_get(value, "content_below_threshold")?;
    Ok(py_truthy(&below))
}

fn iterable_value_items(value: &Value) -> Result<Vec<Value>, String> {
    match value {
        Value::Array(items) => Ok(items.clone()),
        Value::String(text) => Ok(text.chars().map(|c| Value::String(c.to_string())).collect()),
        Value::Object(o) => {
            if let Some(entries) = dict_entries(value) {
                return Ok(entries.into_iter().map(|(k, _)| k).collect());
            }
            if let Some(Value::Array(items)) = o.get("$tuple") {
                return Ok(items.clone());
            }
            if let Some(Value::Array(items)) = o.get("$set") {
                return Ok(items.clone());
            }
            if let Some(Value::Array(items)) = o.get("$bytes") {
                return Ok(items.clone());
            }
            Err(format!(
                "TypeError: '{}' object is not iterable",
                type_name(value)
            ))
        }
        _ => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(value)
        )),
    }
}

fn content_depots(app: &Value, branch: Option<&str>) -> Result<Vec<Value>, String> {
    let class = class_name(app);
    if class.as_deref() != Some("AppInfo") {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'content_depots'",
            class.unwrap_or_else(|| type_name(app))
        ));
    }
    let depots_value = attr_get(app, "depots")?;
    let depots = iterable_value_items(&depots_value)?;
    let latest = latest_per_depot(depots, branch.map(str::to_string))?;
    let mut out = Vec::new();
    for depot in latest {
        if depot_is_content(&depot)? && depot_known(&depot)? {
            out.push(depot);
        }
    }
    Ok(out)
}

/// Port of `plan_lines` (`appinfo.py:1020`).
pub fn plan_lines(
    app: Value,
    depots: Option<Vec<Value>>,
    branch: Option<String>,
) -> Result<Vec<String>, String> {
    let mut chosen = match depots {
        Some(depots) => depots,
        None => content_depots(&app, branch.as_deref())?,
    };
    sort_by_depot_id(&mut chosen)?;
    let branch_value = match &branch {
        Some(text) => Value::String(text.clone()),
        None => Value::Null,
    };
    let mut out = Vec::new();
    for depot in chosen {
        if !depot_known(&depot)? {
            continue;
        }
        let depot_branch = attr_get(&depot, "branch")?;
        if !py_eq(&depot_branch, &branch_value) {
            continue;
        }
        let depot_id = attr_get(&depot, "depot_id")?;
        let manifest_id = attr_get(&depot, "manifest_id")?;
        out.push(format!("{} {}", py_str(&depot_id)?, py_str(&manifest_id)?));
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes_platform_aliases_in_first_seen_order() {
        assert_eq!(
            normalize_oslist("win64+OSX".to_string()),
            Ok("windows,macos".to_string())
        );
        assert_eq!(
            normalize_oslist("steamos,linux64".to_string()),
            Ok("linux".to_string())
        );
        assert_eq!(
            normalize_oslist("  Windows , mac ".to_string()),
            Ok("windows,macos".to_string())
        );
    }

    #[test]
    fn refuses_unsafe_segments() {
        assert_eq!(safe_segment("../etc".to_string()), Ok(String::new()));
        assert_eq!(safe_segment("Name".to_string()), Ok("Name".to_string()));
        assert_eq!(safe_segment(".hidden".to_string()), Ok(String::new()));
    }

    #[test]
    fn finds_branches_and_depots_in_app_info() {
        let depots = json!({
            "1001": {
                "name": "Game",
                "maxsize": "100",
                "config": {"oslist": "windows,linux"},
                "manifests": {
                    "public": {"0": "11", "1": "12"},
                    "beta": {"0": "21"}
                }
            },
            "timeupdated": "1700000000"
        });
        assert_eq!(
            discover_branches(depots.clone()),
            Ok(vec!["public".to_string(), "beta".to_string()])
        );
        match parse_depots(depots, 480) {
            Ok(rows) => {
                assert_eq!(rows.len(), 3);
                if let Some(first) = rows.first() {
                    assert_eq!(attr_get(first, "depot_id"), Ok(json!(1001)));
                    assert_eq!(attr_get(first, "manifest_id"), Ok(json!(11)));
                    assert_eq!(attr_get(first, "index"), Ok(json!(0)));
                    assert_eq!(attr_get(first, "oslist"), Ok(json!("windows,linux")));
                }
            }
            Err(error) => panic!("parse_depots failed: {error}"),
        }
    }

    #[test]
    fn parses_installed_manifest_shapes() {
        let tree = json!({"AppState": {
            "appid": "440",
            "name": "TF2",
            "StateFlags": "4",
            "InstalledDepots": {
                "441": "123",
                "442": {"manifest": "456", "size": "789", "dlcappid": "442"}
            },
            "SharedDepots": {"443": "228980"}
        }});
        match parse_appmanifest(Some(tree), "test.acf".to_string()) {
            Ok(app) => {
                assert_eq!(attr_get(&app, "appid"), Ok(json!(440)));
                assert_eq!(attr_get(&app, "name"), Ok(json!("TF2")));
                assert_eq!(attr_get(&app, "state_flags"), Ok(json!(4)));
                assert_eq!(attr_get(&app, "body_read"), Ok(json!(true)));
                assert_eq!(
                    attr_get(&app, "depots"),
                    Ok(json!({"$dict": [[441, 123], [442, 456]]}))
                );
            }
            Err(error) => panic!("parse_appmanifest failed: {error}"),
        }
    }

    #[test]
    fn finds_latest_manifest_per_depot() {
        let depots = vec![
            depot_marker(
                json!(1001),
                json!(10),
                json!("public"),
                json!(0),
                json!("Game"),
                json!(5),
                json!("windows"),
                json!(""),
                json!(""),
                json!(false),
                json!(""),
                json!(false),
            ),
            depot_marker(
                json!(1001),
                json!(11),
                json!("public"),
                json!(2),
                json!("Game"),
                json!(5),
                json!("windows"),
                json!(""),
                json!(""),
                json!(false),
                json!(""),
                json!(false),
            ),
        ];
        match latest_per_depot(depots, Some("public".to_string())) {
            Ok(rows) => {
                assert_eq!(rows.len(), 1);
                assert_eq!(
                    rows.first().map(|d| attr_get(d, "manifest_id")),
                    Some(Ok(json!(11)))
                );
            }
            Err(error) => panic!("latest_per_depot failed: {error}"),
        }
    }
}
