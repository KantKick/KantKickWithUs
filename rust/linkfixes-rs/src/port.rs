//! The Rust port of `linkfixes.py`: catalogue parsing, archive URL resolution and description.
//!
//! Network and download functions stay in Python; the pure parser, URL planner and text
//! formatter are ported here.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};

const SOURCE_HVAUTO: &str = "hvauto";
const SOURCE_CRAK: &str = "crakfiles";
const URL_HVAUTO: &str = "https://raw.githubusercontent.com/KoriaPolis/HVAuto/main/HV.json";
const URL_CRAK: &str =
    "https://raw.githubusercontent.com/KoriaPolis/CrakFiles/main/crackfiles.json";
const GATED_BUZZ: &str = "buzzheavier.com";
const GATED_VIKING: &str = "vikingfile.com";
const FETCHABLE_HOST: &str = "pixeldrain.com";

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

fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(flag)) => *flag,
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(map)) => !map.is_empty(),
        Some(Value::Number(number)) => {
            if let Some(value) = number.as_i64() {
                value != 0
            } else if let Some(value) = number.as_u64() {
                value != 0
            } else {
                number.as_f64().is_some_and(|value| value != 0.0)
            }
        }
    }
}

fn text_field(map: &Map<String, Value>, key: &str) -> String {
    match map.get(key) {
        Some(Value::String(text)) => text.trim().to_string(),
        _ => String::new(),
    }
}

fn strings_field(value: Option<&Value>) -> Vec<Value> {
    let Some(Value::Array(items)) = value else {
        return Vec::new();
    };
    items
        .iter()
        .filter_map(|item| match item {
            Value::String(text) => {
                let trimmed = text.trim();
                if trimmed.is_empty() {
                    None
                } else {
                    Some(Value::String(trimmed.to_string()))
                }
            }
            _ => None,
        })
        .collect()
}

fn object_value(class: &str, attrs: Value) -> Value {
    let mut map = Map::new();
    map.insert("$object".to_string(), Value::String(class.to_string()));
    map.insert("attrs".to_string(), attrs);
    Value::Object(map)
}

fn display(value: Option<&Value>) -> String {
    match value {
        None | Some(Value::Null) => "None".to_string(),
        Some(Value::String(text)) => text.clone(),
        Some(Value::Bool(flag)) => {
            if *flag {
                "True".to_string()
            } else {
                "False".to_string()
            }
        }
        Some(Value::Number(number)) => number.to_string(),
        Some(other) => format!("{other}"),
    }
}

fn source_url(source: &str) -> &str {
    match source {
        SOURCE_HVAUTO => URL_HVAUTO,
        SOURCE_CRAK => URL_CRAK,
        _ => "",
    }
}

fn valid_buildid(text: &str) -> bool {
    !text.is_empty() && text.len() <= 12 && text.chars().all(|ch| ch.is_ascii_digit())
}

fn badge_texts(value: Option<&Value>) -> Result<Vec<Value>, String> {
    let selected = match value {
        Some(value) if truthy(Some(value)) => value,
        _ => return Ok(Vec::new()),
    };
    let mut items: Vec<Value> = Vec::new();
    match selected {
        Value::Array(list) => items.extend(list.iter().cloned()),
        Value::String(text) => {
            for ch in text.chars() {
                items.push(Value::String(ch.to_string()));
            }
        }
        Value::Object(map) => {
            for key in map.keys() {
                items.push(Value::String(key.clone()));
            }
        }
        other => {
            return Err(format!(
                "TypeError: '{}' object is not iterable",
                json_type(other)
            ));
        }
    }
    let mut out: Vec<Value> = Vec::new();
    for item in items {
        let text = match &item {
            Value::String(text) => text.trim().to_string(),
            _ => String::new(),
        };
        if !text.is_empty() {
            out.push(Value::String(text));
        }
    }
    Ok(out)
}

fn parse_fixes(
    source: &str,
    url: &str,
    raw: &[Value],
    entry_name: &str,
    buildid: &str,
    source_crack: Option<&Value>,
    original_download: Option<&Value>,
) -> Result<Vec<Value>, String> {
    let mut out = Vec::new();
    for (index, item) in raw.iter().enumerate() {
        let Some(map) = item.as_object() else {
            return Err(format!(
                "linkfixes.Unreachable: {url} fix {index} of {entry_name:?} is not an object (it is {}). The schema has probably changed. Nothing has been written.",
                json_type(item)
            ));
        };
        let href = text_field(map, "href");
        if href.is_empty() {
            return Err(format!(
                "linkfixes.Unreachable: {url} fix {index} of {entry_name:?} has no href -- there is nothing to fetch, and an entry with no link is not a fix. Nothing has been written."
            ));
        }
        if !map.contains_key("filename") && {
            let name_text = text_field(map, "name");
            name_text.is_empty()
        } {
            return Err(format!(
                "linkfixes.Unreachable: {url} fix {index} of {entry_name:?} carries neither a filename nor a name. The schema has probably changed. Nothing has been written."
            ));
        }
        let badges = badge_texts(map.get("badges"))?;
        let fix_attrs = json!({
            "source": source,
            "name": entry_name,
            "buildid": buildid,
            "url": href,
            "filename": text_field(map, "filename"),
            "size_text": text_field(map, "size"),
            "badges": badges,
            "source_crack": strings_field(source_crack),
            "original_download": strings_field(original_download),
        });
        out.push(object_value("LinkFix", fix_attrs));
    }
    Ok(out)
}

/// Port of `parse` (`linkfixes.py:303`).
pub fn parse(source: String, payload: serde_json::Value) -> Result<serde_json::Value, String> {
    if source != SOURCE_HVAUTO && source != SOURCE_CRAK {
        return Err(format!(
            "linkfixes.Unreachable: {source:?} is not a source here. It is 'hvauto' or 'crakfiles'."
        ));
    }
    let url = source_url(&source);
    let raw_entries = match &payload {
        Value::Array(items) => items,
        other => {
            return Err(format!(
                "linkfixes.Unreachable: {url} did not return a JSON array (it returned {}). Refusing rather than reporting an empty catalogue. Nothing has been written.",
                json_type(other)
            ));
        }
    };
    if raw_entries.is_empty() {
        return Err(format!(
            "linkfixes.Unreachable: {url} returned an empty array. It listed entries when this was measured on 2026-10-25, so an empty answer is far more likely to be a broken response than a catalogue that withdrew everything. Refusing rather than reporting an empty catalogue. Nothing has been written."
        ));
    }
    let mut entries: Vec<Value> = Vec::new();
    for (index, raw) in raw_entries.iter().enumerate() {
        let Some(map) = raw.as_object() else {
            return Err(format!(
                "linkfixes.Unreachable: {url} entry {index} is not an object (it is {}). The schema has probably changed. Nothing has been written.",
                json_type(raw)
            ));
        };
        let name = text_field(map, "name");
        let raw_fixes = map.get("fixes");
        if name.is_empty() || !matches!(raw_fixes, Some(Value::Array(_))) {
            return Err(format!(
                "linkfixes.Unreachable: {url} entry {index} has no name or no fixes list (name={name:?}, fixes={}). The schema has probably changed. Nothing has been written.",
                raw_fixes.map(json_type).unwrap_or("NoneType")
            ));
        }
        let Some(Value::Array(fix_items)) = raw_fixes else {
            return Err(format!(
                "linkfixes.Unreachable: {url} entry {index} has no name or no fixes list. The schema has probably changed. Nothing has been written."
            ));
        };
        let buildid = text_field(map, "buildid");
        if !buildid.is_empty() && !valid_buildid(&buildid) {
            return Err(format!(
                "linkfixes.Unreachable: {url} entry {index} has buildid {buildid:?}, which is not a number. A build id, an app id and a depot id are different numbers and this parser will not guess which was sent. Nothing has been written."
            ));
        }
        let fixes = parse_fixes(
            &source,
            url,
            fix_items,
            &name,
            &buildid,
            map.get("source_crack"),
            map.get("original_download"),
        )?;
        entries.push(object_value(
            "Entry",
            json!({"name": name, "buildid": buildid, "fixes": fixes}),
        ));
    }
    Ok(object_value(
        "Catalogue",
        json!({"source": source, "entries": entries}),
    ))
}

fn marker_attrs<'a>(
    value: &'a Value,
    class: &str,
    attribute: &str,
) -> Result<&'a Map<String, Value>, String> {
    if let Value::Object(map) = value {
        if map.get("$object").and_then(Value::as_str) == Some(class) {
            if let Some(Value::Object(attrs)) = map.get("attrs") {
                return Ok(attrs);
            }
            return Err(format!(
                "AttributeError: 'dict' object has no attribute '{attribute}'"
            ));
        }
        if map.len() == 1
            && let Some(Value::Object(inner)) = map.get("$object")
            && inner.get("$object").and_then(Value::as_str) == Some(class)
        {
            if let Some(Value::Object(attrs)) = inner.get("attrs") {
                return Ok(attrs);
            }
            return Err(format!(
                "AttributeError: 'dict' object has no attribute '{attribute}'"
            ));
        }
        return Err(format!(
            "AttributeError: 'dict' object has no attribute '{attribute}'"
        ));
    }
    Err(format!(
        "AttributeError: '{}' object has no attribute '{attribute}'",
        json_type(value)
    ))
}

fn fix_string(attrs: &Map<String, Value>, key: &str) -> String {
    match attrs.get(key) {
        Some(Value::String(text)) => text.clone(),
        _ => String::new(),
    }
}

fn fix_host(attrs: &Map<String, Value>) -> Result<String, String> {
    let url = match attrs.get("url") {
        None => String::new(),
        Some(Value::String(text)) => text.clone(),
        Some(other) => {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'split'",
                json_type(other)
            ));
        }
    };
    let Some((_, rest)) = url.split_once("//") else {
        return Ok(String::new());
    };
    let host = rest.split_once('/').map_or(rest, |(before, _)| before);
    Ok(host.to_lowercase())
}

fn fix_extension(attrs: &Map<String, Value>) -> Result<String, String> {
    let filename = match attrs.get("filename") {
        None => String::new(),
        Some(Value::String(text)) => text.clone(),
        Some(other) => {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'lower'",
                json_type(other)
            ));
        }
    };
    let lowered = filename.to_lowercase();
    let Some((_, tail)) = lowered.rsplit_once('.') else {
        return Ok(String::new());
    };
    Ok(format!(".{tail}"))
}

fn fix_applicable(attrs: &Map<String, Value>) -> Result<bool, String> {
    Ok(fix_extension(attrs)? == ".zip")
}

fn pixeldrain_id(url: &str) -> String {
    let trimmed = url.trim();
    let Some(rest) = trimmed
        .strip_prefix("https://")
        .or_else(|| trimmed.strip_prefix("http://"))
    else {
        return String::new();
    };
    let rest = rest.strip_prefix("www.").unwrap_or(rest);
    let Some(rest) = rest.strip_prefix("pixeldrain.com/u/") else {
        return String::new();
    };
    let rest = rest.strip_suffix('/').unwrap_or(rest);
    if rest.is_empty()
        || !rest
            .chars()
            .all(|ch| ch.is_ascii_alphanumeric() || ch == '_' || ch == '-')
    {
        return String::new();
    }
    rest.to_string()
}

/// Port of `file_url` (`linkfixes.py:458`).
pub fn file_url(fix: serde_json::Value) -> Result<String, String> {
    let attrs = marker_attrs(&fix, "LinkFix", "host")?;
    let host = fix_host(attrs)?;
    let name = fix_string(attrs, "name");
    let url = fix_string(attrs, "url");
    if host == GATED_BUZZ || host == GATED_VIKING {
        let reason = if host == GATED_BUZZ {
            "Cloudflare's 'Just a moment...' interstitial answers 403 to a plain client; passing it needs a browser"
        } else {
            "the file page redirects (302) into a gated link that a plain client cannot follow"
        };
        return Err(format!(
            "linkfixes.NotFetchable: {name} is hosted on {host}: {reason}. The entry is listed and cannot be fetched by this tool. Open {url} in a browser, or wait for another source to carry the same fix."
        ));
    }
    if host != FETCHABLE_HOST {
        let shown = if host.is_empty() {
            "a URL with no host".to_string()
        } else {
            host.clone()
        };
        return Err(format!(
            "linkfixes.NotFetchable: {name} is hosted on {shown}, which this tool has no reader for. Known hosts: {FETCHABLE_HOST}. Nothing has been written."
        ));
    }
    let file_id = pixeldrain_id(&url);
    if file_id.is_empty() {
        return Err(format!(
            "linkfixes.NotFetchable: {url} is on {host} but is not a /u/<id> link, which is the only shape this tool can turn into a download. Nothing has been written."
        ));
    }
    Ok(format!("https://pixeldrain.com/api/file/{file_id}"))
}

fn align_right(text: &str, width: usize) -> String {
    let len = text.chars().count();
    if len >= width {
        text.to_string()
    } else {
        format!("{}{}", " ".repeat(width - len), text)
    }
}

/// Port of `describe` (`linkfixes.py:642`).
pub fn describe(fix: serde_json::Value) -> Result<String, String> {
    let attrs = marker_attrs(&fix, "LinkFix", "size_text")?;
    let size_text = attrs.get("size_text");
    let size = if truthy(size_text) {
        format!("  {}", display(size_text))
    } else {
        String::new()
    };
    let badges_value = attrs.get("badges");
    let badges = if truthy(badges_value) {
        let joined = match badges_value {
            Some(Value::Array(items)) => {
                let parts: Vec<String> = items.iter().map(|item| display(Some(item))).collect();
                parts.join(", ")
            }
            Some(Value::String(text)) => text
                .chars()
                .map(|ch| ch.to_string())
                .collect::<Vec<_>>()
                .join(", "),
            Some(other) => {
                return Err(format!(
                    "TypeError: '{}' object is not iterable",
                    json_type(other)
                ));
            }
            None => String::new(),
        };
        format!("  [{joined}]")
    } else {
        String::new()
    };
    let filename_value = attrs.get("filename");
    let name = if truthy(filename_value) {
        display(filename_value)
    } else {
        "(no file name in the catalogue)".to_string()
    };
    let applicable = fix_applicable(attrs)?;
    let tail = if applicable {
        ""
    } else {
        "  (cannot be applied -- see below)"
    };
    let host = fix_host(attrs)?;
    let buildid_value = attrs.get("buildid");
    let build = if truthy(buildid_value) {
        display(buildid_value)
    } else {
        "(none)".to_string()
    };
    let build = align_right(&build, 8);
    Ok(format!("build {build}  {name}{size}{badges}  {host}{tail}"))
}
