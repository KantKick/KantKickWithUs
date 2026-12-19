//! The Rust port of `luatools.py`.

#![forbid(unsafe_code)]

use regex::Regex;
use serde_json::{Map, Value, json};
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::OnceLock;

// Regex patterns from luatools.py
fn call_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*\((?P<args>[^()]*)\)")
            .expect("valid regex pattern") // INFALLIBLE: hardcoded valid regex from luatools.py
    })
}

fn string_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        // INFALLIBLE: pattern is a hardcoded valid regex from luatools.py
        Regex::new(r#""([^"]*)"|'([^']*)'"#).expect("valid regex pattern")
    })
}

fn number_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        // INFALLIBLE: pattern is a hardcoded valid regex from luatools.py
        Regex::new(r"^-?\d+$").expect("valid regex pattern")
    })
}

fn commented_call_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        // INFALLIBLE: pattern is a hardcoded valid regex from luatools.py
        Regex::new(r"(?m)^[ \t]*(?:--+[ \t]*\[?\[?|--)\s*(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*\((?P<args>[^()]*)\)").expect("valid regex pattern")
    })
}

fn named_addappid_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"(?im)^[ \t]*addappid[ \t]*\([^()]*\)[ \t]*--[ \t]*(?P<name>\S.*?)[ \t]*$")
            .expect("valid regex pattern") // INFALLIBLE: hardcoded valid regex from luatools.py
    })
}

fn comment_tail_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        // INFALLIBLE: pattern is a hardcoded valid regex from luatools.py
        Regex::new(r"\s*\(\d+\)\s*\S*\s*$").expect("valid regex pattern")
    })
}

fn named_addappid_call_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        // INFALLIBLE: pattern is a hardcoded valid regex from luatools.py
        Regex::new(r"(?i)addappid[ \t]*\([ \t]*(\d+)").expect("valid regex pattern")
    })
}

fn manifest_name_regex() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"(?i)(?P<depot>\d+)_(?P<manifest>\d+)\.manifest\s*$")
            .expect("valid regex pattern") // INFALLIBLE: hardcoded valid regex from luatools.py
    })
}

// Argument value type: can be String, i128, or None
#[derive(Clone, Debug)]
enum ArgValue {
    Str(String),
    Int(i128),
    None,
}

fn strip_comments(text: &str) -> String {
    let mut out = String::new();
    let mut in_long = false;
    let mut quote = '\0';

    for line in text.split_inclusive('\n') {
        let mut line_str = line.to_string();
        if in_long {
            if let Some(end) = line_str.find("]]") {
                line_str = line_str[end + 2..].to_string();
                in_long = false;
            } else {
                continue;
            }
        }
        let mut cleaned = String::new();
        let chars: Vec<char> = line_str.chars().collect();
        let mut at = 0;
        while at < chars.len() {
            let ch = chars[at];
            if quote != '\0' {
                cleaned.push(ch);
                if ch == '\\' && at + 1 < chars.len() {
                    cleaned.push(chars[at + 1]);
                    at += 2;
                    continue;
                }
                if ch == quote {
                    quote = '\0';
                }
            } else if ch == '"' || ch == '\'' {
                quote = ch;
                cleaned.push(ch);
            } else if ch == '-' && at + 1 < chars.len() && chars[at + 1] == '-' {
                if at + 3 < chars.len() && chars[at + 2] == '[' && chars[at + 3] == '[' {
                    in_long = true;
                    break;
                }
                break;
            } else {
                cleaned.push(ch);
            }
            at += 1;
        }
        out.push_str(&cleaned);
    }
    out
}

fn argument(token: &str) -> ArgValue {
    let text = token.trim();
    if text.is_empty() || text == "nil" {
        return ArgValue::None;
    }
    if let Some(cap) = string_regex().captures(text) {
        // Check if it's a full match
        if cap.get(0).map(|m| m.as_str()) == Some(text) {
            let s1 = cap.get(1).map(|m| m.as_str()).unwrap_or("");
            let s2 = cap.get(2).map(|m| m.as_str()).unwrap_or("");
            return ArgValue::Str(if !s1.is_empty() {
                s1.to_string()
            } else if !s2.is_empty() {
                s2.to_string()
            } else {
                String::new()
            });
        }
    }
    if number_regex().is_match(text)
        && let Ok(n) = text.parse::<i128>()
    {
        return ArgValue::Int(n);
    }
    ArgValue::None
}

fn arguments(raw: &str) -> Vec<ArgValue> {
    let mut out = Vec::new();
    let mut depth: i32 = 0;
    let mut current = String::new();
    let mut quote = '\0';

    for ch in raw.chars() {
        if quote != '\0' {
            current.push(ch);
            if ch == quote {
                quote = '\0';
            }
            continue;
        }
        if ch == '"' || ch == '\'' {
            quote = ch;
            current.push(ch);
            continue;
        }
        if ch == '(' || ch == '[' || ch == '{' {
            depth += 1;
        } else if ch == ')' || ch == ']' || ch == '}' {
            depth -= 1;
        }
        if ch == ',' && depth == 0 {
            out.push(argument(&current));
            current = String::new();
            continue;
        }
        current.push(ch);
    }
    out.push(argument(&current));
    out
}

fn is_number(value: &ArgValue) -> bool {
    match value {
        ArgValue::Int(_) => true,
        ArgValue::Str(s) => {
            let text = s.trim().trim_start_matches('-');
            !text.is_empty() && text.chars().all(|c| c.is_ascii_digit())
        }
        ArgValue::None => false,
    }
}

fn as_int(value: &ArgValue) -> i128 {
    match value {
        ArgValue::Int(n) => *n,
        ArgValue::Str(s) => {
            let trimmed = s.trim();
            let stripped = trimmed.trim_start_matches('-');
            if !stripped.is_empty() && stripped.chars().all(|c| c.is_ascii_digit()) {
                trimmed.parse::<i128>().unwrap_or(0)
            } else {
                0
            }
        }
        ArgValue::None => 0,
    }
}

// DepotKey dataclass as JSON
fn depot_key_json(depot_id: i64, key: &str, encrypted: bool, flag: Option<i64>) -> Value {
    json!({
        "$object": "DepotKey",
        "attrs": {
            "depot_id": depot_id,
            "key": key,
            "encrypted": encrypted,
            "flag": flag
        }
    })
}

// Convert i128 to JSON, using $int marker if outside i64 range
fn int_to_json(n: i128) -> Value {
    if n >= i64::MIN as i128 && n <= i64::MAX as i128 {
        json!(n as i64)
    } else {
        json!({"$int": n.to_string()})
    }
}

// LuaPlan structure
struct LuaPlan {
    appid: i64,
    depots: BTreeMap<i64, i128>,
    unpinned: Vec<i64>,
    keys: BTreeMap<i64, Value>, // DepotKey JSON
    hashes: BTreeMap<i64, String>,
    tokens: BTreeMap<i64, String>,
    names: BTreeMap<i64, String>,
    sizes: BTreeMap<i64, i64>,
    disabled_depots: BTreeMap<i64, i128>,
    disabled_keys: BTreeMap<i64, Value>, // DepotKey JSON
    unknown: Vec<String>,
    source: Option<String>,
}

impl LuaPlan {
    fn new(source: Option<String>, appid: i64) -> Self {
        LuaPlan {
            appid,
            depots: BTreeMap::new(),
            unpinned: Vec::new(),
            keys: BTreeMap::new(),
            hashes: BTreeMap::new(),
            tokens: BTreeMap::new(),
            names: BTreeMap::new(),
            sizes: BTreeMap::new(),
            disabled_depots: BTreeMap::new(),
            disabled_keys: BTreeMap::new(),
            unknown: Vec::new(),
            source,
        }
    }

    fn to_json(&self) -> Value {
        let mut attrs = Map::new();
        attrs.insert("appid".to_string(), json!(self.appid));

        let depots: Map<String, Value> = self
            .depots
            .iter()
            .map(|(k, v)| (k.to_string(), int_to_json(*v)))
            .collect();
        attrs.insert("depots".to_string(), Value::Object(depots));

        let mut unpinned_sorted = self.unpinned.clone();
        unpinned_sorted.sort();
        attrs.insert("unpinned".to_string(), json!(unpinned_sorted));

        let keys: Map<String, Value> = self
            .keys
            .iter()
            .map(|(k, v)| (k.to_string(), v.clone()))
            .collect();
        attrs.insert("keys".to_string(), Value::Object(keys));

        let hashes: Map<String, Value> = self
            .hashes
            .iter()
            .map(|(k, v)| (k.to_string(), json!(v)))
            .collect();
        attrs.insert("hashes".to_string(), Value::Object(hashes));

        let tokens: Map<String, Value> = self
            .tokens
            .iter()
            .map(|(k, v)| (k.to_string(), json!(v)))
            .collect();
        attrs.insert("tokens".to_string(), Value::Object(tokens));

        let names: Map<String, Value> = self
            .names
            .iter()
            .map(|(k, v)| (k.to_string(), json!(v)))
            .collect();
        attrs.insert("names".to_string(), Value::Object(names));

        let sizes: Map<String, Value> = self
            .sizes
            .iter()
            .map(|(k, v)| (k.to_string(), json!(v)))
            .collect();
        attrs.insert("sizes".to_string(), Value::Object(sizes));

        let disabled_depots: Map<String, Value> = self
            .disabled_depots
            .iter()
            .map(|(k, v)| (k.to_string(), int_to_json(*v)))
            .collect();
        attrs.insert(
            "disabled_depots".to_string(),
            Value::Object(disabled_depots),
        );

        let disabled_keys: Map<String, Value> = self
            .disabled_keys
            .iter()
            .map(|(k, v)| (k.to_string(), v.clone()))
            .collect();
        attrs.insert("disabled_keys".to_string(), Value::Object(disabled_keys));

        attrs.insert("unknown".to_string(), json!(self.unknown));
        attrs.insert("source".to_string(), json!(self.source));

        json!({
            "$object": "LuaPlan",
            "attrs": attrs
        })
    }
}

fn read_disabled(plan: &mut LuaPlan, text: &str) {
    for cap in commented_call_regex().captures_iter(text) {
        let name = cap.name("name").map(|m| m.as_str()).unwrap_or("");
        let args_raw = cap.name("args").map(|m| m.as_str()).unwrap_or("");
        let args = arguments(args_raw);
        let numbers: Vec<i128> = args.iter().filter(|a| is_number(a)).map(as_int).collect();
        if numbers.is_empty() {
            continue;
        }
        if name == "setManifestid" {
            let depot = numbers[0] as i64;
            let manifest = if args.len() > 1 { as_int(&args[1]) } else { 0 };
            if depot > 0 && manifest > 0 {
                plan.disabled_depots.insert(depot, manifest);
            }
        } else if name == "addappid" {
            let depot = numbers[0] as i64;
            if depot == plan.appid {
                continue;
            }
            let hexarg = args.iter().find_map(|a| {
                if let ArgValue::Str(s) = a {
                    if s.chars().count() == 64 {
                        Some(s.clone())
                    } else {
                        None
                    }
                } else {
                    None
                }
            });
            if let Some(hex) = hexarg {
                let flag = if numbers.len() > 1 {
                    Some(numbers[1] as i64)
                } else {
                    None
                };
                plan.disabled_keys
                    .insert(depot, depot_key_json(depot, &hex, true, flag));
            }
        }
    }
}

fn read_names(plan: &mut LuaPlan, text: &str) {
    for line in text.lines() {
        if let Some(cap) = named_addappid_regex().captures(line) {
            let name_match = cap.name("name").map(|m| m.as_str()).unwrap_or("");
            let head = comment_tail_regex()
                .replace(name_match, "")
                .trim()
                .to_string();
            if head.is_empty() {
                continue;
            }
            let numbers: Vec<String> = named_addappid_call_regex()
                .captures_iter(line)
                .filter_map(|c| c.get(1).map(|m| m.as_str().to_string()))
                .collect();
            if numbers.is_empty() {
                continue;
            }
            let depot: i64 = numbers[0].parse().unwrap_or(0);
            if depot > 0 {
                plan.names.insert(depot, head);
            }
        }
    }
}

/// Port of `parse_lua` (`luatools.py:441`).
pub fn parse_lua(text: String, source: Option<String>, appid: i64) -> Result<Value, String> {
    let mut plan = LuaPlan::new(source, appid);
    let stripped = strip_comments(&text);

    for cap in call_regex().captures_iter(&stripped) {
        let name = cap.name("name").map(|m| m.as_str()).unwrap_or("");
        let args_raw = cap.name("args").map(|m| m.as_str()).unwrap_or("");
        let args = arguments(args_raw);
        let numbers: Vec<i128> = args.iter().filter(|a| is_number(a)).map(as_int).collect();

        if name == "addappid" {
            if numbers.is_empty() {
                let trimmed = args_raw.trim();
                let truncated: String = trimmed.chars().take(40).collect();
                plan.unknown.push(format!("{}({})", name, truncated));
                continue;
            }
            let appid_val = numbers[0] as i64;
            if plan.appid == 0 {
                plan.appid = appid_val;
            }
            if appid_val != plan.appid {
                plan.unpinned.push(appid_val);
                let hexarg = args.iter().find_map(|a| {
                    if let ArgValue::Str(s) = a {
                        if s.chars().count() == 64 {
                            Some(s.clone())
                        } else {
                            None
                        }
                    } else {
                        None
                    }
                });
                let flag = if numbers.len() > 1 {
                    Some(numbers[1] as i64)
                } else {
                    None
                };
                if let Some(hex) = hexarg {
                    plan.keys
                        .insert(appid_val, depot_key_json(appid_val, &hex, true, flag));
                    plan.hashes.remove(&appid_val);
                } else if let Some(f) = flag {
                    plan.unknown
                        .push(format!("addappid({}, {}) has no key", appid_val, f));
                }
            }
            continue;
        }

        if name == "addtoken" {
            if !numbers.is_empty() && !args.is_empty() {
                if let Some(ArgValue::Str(token)) = args.last() {
                    if !token.is_empty() {
                        plan.tokens.insert(numbers[0] as i64, token.clone());
                    } else {
                        let trimmed = args_raw.trim();
                        let truncated: String = trimmed.chars().take(40).collect();
                        plan.unknown.push(format!("{}({})", name, truncated));
                    }
                } else {
                    let trimmed = args_raw.trim();
                    let truncated: String = trimmed.chars().take(40).collect();
                    plan.unknown.push(format!("{}({})", name, truncated));
                }
            } else {
                let trimmed = args_raw.trim();
                let truncated: String = trimmed.chars().take(40).collect();
                plan.unknown.push(format!("{}({})", name, truncated));
            }
            continue;
        }

        if name == "setManifestid" {
            let depot = if !args.is_empty() {
                as_int(&args[0]) as i64
            } else {
                0
            };
            let manifest = if args.len() > 1 { as_int(&args[1]) } else { 0 };
            if depot > 0 && manifest > 0 {
                plan.depots.insert(depot, manifest);
                plan.unpinned.retain(|d| *d != depot);
                if args.len() > 2 {
                    let size = as_int(&args[2]) as i64;
                    if size > 0 {
                        plan.sizes.insert(depot, size);
                    }
                }
            } else {
                let trimmed = args_raw.trim();
                let truncated: String = trimmed.chars().take(40).collect();
                plan.unknown.push(format!("{}({})", name, truncated));
            }
            continue;
        }

        if [
            "addappid_auto",
            "setManifestPassword",
            "oslist",
            "addlanguage",
            "setDlcFlag",
            "noVerifySignatures",
            "setFreeLicense",
            "login",
            "sha",
        ]
        .contains(&name)
        {
            continue;
        }
        let trimmed = args_raw.trim();
        let truncated: String = trimmed.chars().take(40).collect();
        plan.unknown.push(format!("{}({})", name, truncated));
    }

    read_disabled(&mut plan, &text);
    read_names(&mut plan, &text);
    Ok(plan.to_json())
}

/// Port of `read_lua` (`luatools.py:638`).
pub fn read_lua(path: Value, appid: i64) -> Result<Value, String> {
    // path can be a string or a {"$path": ...} marker; other types raise TypeError like Python's Path()
    let path_str = if let Some(s) = path.as_str() {
        s.to_string()
    } else if let Some(obj) = path.as_object() {
        if let Some(p) = obj.get("$path") {
            if let Some(s) = p.as_str() {
                s.to_string()
            } else if let Some(bytes_obj) = p.as_object() {
                if let Some(bytes) = bytes_obj.get("$bytes").and_then(|v| v.as_array()) {
                    let byte_vec: Vec<u8> = bytes
                        .iter()
                        .filter_map(|b| b.as_u64().map(|n| n as u8))
                        .collect();
                    String::from_utf8_lossy(&byte_vec).to_string()
                } else {
                    return Err("TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not 'dict'".to_string());
                }
            } else {
                return Err("TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not 'dict'".to_string());
            }
        } else {
            return Err("TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not 'dict'".to_string());
        }
    } else if path.is_null() {
        return Err("TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not 'NoneType'".to_string());
    } else if path.as_bool().is_some() {
        return Err("TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not 'bool'".to_string());
    } else if path.is_number() {
        return Err("TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not 'int'".to_string());
    } else if path.is_array() {
        return Err("TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not 'list'".to_string());
    } else {
        return Err("TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str".to_string());
    };

    let expanded = expanduser(&path_str);
    let path_buf = PathBuf::from(&expanded);

    let text = match std::fs::read_to_string(&path_buf) {
        Ok(t) => t,
        Err(e) => {
            // Python's read_text with errors="replace" - need to handle encoding
            // For now, try to read bytes and lossy convert
            match std::fs::read(&path_buf) {
                Ok(bytes) => String::from_utf8_lossy(&bytes).to_string(),
                Err(_) => {
                    return Err(format!("OSError: cannot read {}: {}", expanded, e));
                }
            }
        }
    };

    let mut final_appid = appid;
    if final_appid == 0
        && let Some(stem) = path_buf.file_stem().and_then(|s| s.to_str())
        && !stem.is_empty()
        && stem.chars().all(|c| c.is_ascii_digit())
        && let Ok(n) = stem.parse::<i64>()
    {
        final_appid = n;
    }

    parse_lua(text, Some(expanded), final_appid)
}

fn expanduser(path: &str) -> String {
    if path.starts_with('~')
        && let Some(home) = std::env::var_os("HOME").or_else(|| std::env::var_os("USERPROFILE"))
    {
        let home_str = home.to_string_lossy().to_string();
        if path == "~" {
            return home_str;
        } else if path.starts_with("~/") || path.starts_with("~\\") {
            return format!("{}{}", home_str, path.strip_prefix('~').unwrap_or(path));
        }
    }
    path.to_string()
}

/// Port of `from_manifest_name` (`luatools.py:679`).
pub fn from_manifest_name(name: String) -> Result<Value, String> {
    // Python: str(name).replace("\\", "/").rsplit("/", 1)[-1]
    let normalized = name.replace('\\', "/");
    let basename = normalized.rsplit('/').next().unwrap_or(&normalized);

    if let Some(cap) = manifest_name_regex().captures(basename) {
        let depot_str = cap.name("depot").map(|m| m.as_str()).unwrap_or("0");
        let manifest_str = cap.name("manifest").map(|m| m.as_str()).unwrap_or("0");
        let depot: i64 = depot_str.parse().unwrap_or(0);
        let manifest: i64 = manifest_str.parse().unwrap_or(0);
        return Ok(json!({"$tuple": [depot, manifest]}));
    }

    Err(format!(
        "ValueError: {:?} does not look like <depot>_<manifest>.manifest, so there is no depot or manifest id in it to read",
        name
    ))
}
