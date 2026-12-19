//! The Rust port of `buildinfo.py`.

#![forbid(unsafe_code)]

use serde_json::{Map, Value};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Component, Path, PathBuf};

const INFO_VERSION: i64 = 1;
const INFO_NAME: &str = "Zakuinfo.txt";
const INFO_JSON_DIR: &str = ".zaku";
const INFO_JSON_NAME: &str = "build.json";

#[derive(Clone)]
struct Depot {
    depot_id: Value,
    manifest_id: Value,
    size_on_disk: Value,
    built: Value,
    name: Value,
    source: Value,
}

#[derive(Clone, Default)]
struct RecordData {
    appid: i64,
    name: String,
    branch: String,
    buildid: i64,
    fetched_at: String,
    dest: String,
    depots: Vec<Depot>,
    size_on_disk: i64,
    transferred: i64,
    key_origins: Vec<(String, Value)>,
    tool_version: String,
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(value) => *value,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

fn type_name(value: &Value) -> &'static str {
    match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(number) => {
            if number.is_i64() || number.is_u64() {
                "int"
            } else {
                "float"
            }
        }
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(_) => "dict",
    }
}

fn parse_py_int(text: &str) -> Option<i64> {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return None;
    }
    trimmed.replace('_', "").parse::<i64>().ok()
}

fn py_int(value: &Value) -> Result<i64, String> {
    match value {
        Value::Bool(value) => Ok(if *value { 1 } else { 0 }),
        Value::Number(number) => {
            if let Some(value) = number.as_i64() {
                return Ok(value);
            }
            if let Some(value) = number.as_u64() {
                return i64::try_from(value)
                    .map_err(|_| "OverflowError: int too large".to_string());
            }
            match number.as_f64() {
                Some(value) if value.is_finite() => Ok(value.trunc() as i64),
                _ => Err("ValueError: cannot convert float NaN or infinity to integer".to_string()),
            }
        }
        Value::String(text) => parse_py_int(text)
            .ok_or_else(|| format!("ValueError: invalid literal for int() with base 10: '{text}'")),
        other => Err(format!(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
            type_name(other)
        )),
    }
}

fn py_str(value: &Value) -> String {
    match value {
        Value::Null => "None".to_string(),
        Value::Bool(value) => if *value { "True" } else { "False" }.to_string(),
        Value::Number(number) => number.to_string(),
        Value::String(text) => text.clone(),
        other => serde_json::to_string(other).unwrap_or_default(),
    }
}

fn or_str(value: Option<&Value>) -> String {
    match value {
        Some(value) if truthy(value) => py_str(value),
        _ => String::new(),
    }
}

fn int_or_zero(value: Option<&Value>) -> Result<i64, String> {
    match value {
        Some(value) if truthy(value) => py_int(value),
        _ => Ok(0),
    }
}

fn int_attr(value: Option<&Value>) -> i64 {
    match value {
        Some(value) if truthy(value) => py_int(value).unwrap_or(0),
        _ => 0,
    }
}

fn str_attr(value: Option<&Value>) -> String {
    match value {
        Some(Value::String(text)) => text.clone(),
        Some(value) if truthy(value) => py_str(value),
        _ => String::new(),
    }
}

fn attrs_of<'a>(value: &'a Value, class: &str) -> Option<&'a Map<String, Value>> {
    let map = value.as_object()?;
    if let (Some(Value::String(found)), Some(Value::Object(attrs))) =
        (map.get("$object"), map.get("attrs"))
        && found == class
    {
        return Some(attrs);
    }
    if let Some(Value::Object(inner)) = map.get("$object")
        && let (Some(Value::String(found)), Some(Value::Object(attrs))) =
            (inner.get("$object"), inner.get("attrs"))
        && found == class
    {
        return Some(attrs);
    }
    None
}

fn depot_from_value(value: &Value) -> Option<Depot> {
    let attrs = match attrs_of(value, "DepotEntry") {
        Some(attrs) => attrs,
        None => value.as_object()?,
    };
    let field = |name: &str, default: Value| attrs.get(name).cloned().unwrap_or(default);
    Some(Depot {
        depot_id: field("depot_id", Value::from(0)),
        manifest_id: field("manifest_id", Value::from(0)),
        size_on_disk: field("size_on_disk", Value::from(0)),
        built: field("built", Value::String(String::new())),
        name: field("name", Value::String(String::new())),
        source: field("source", Value::String(String::new())),
    })
}

fn record_from_marker(value: &Value) -> Result<RecordData, String> {
    let attrs =
        attrs_of(value, "Record").ok_or_else(|| "AttributeError: expected a Record".to_string())?;
    let depots = match attrs.get("depots") {
        Some(Value::Array(items)) => items.iter().filter_map(depot_from_value).collect(),
        _ => Vec::new(),
    };
    let mut key_origins = Vec::new();
    if let Some(Value::Object(map)) = attrs.get("key_origins") {
        for (key, item) in map {
            key_origins.push((key.clone(), item.clone()));
        }
    }
    Ok(RecordData {
        appid: int_attr(attrs.get("appid")),
        name: str_attr(attrs.get("name")),
        branch: str_attr(attrs.get("branch")),
        buildid: int_attr(attrs.get("buildid")),
        fetched_at: str_attr(attrs.get("fetched_at")),
        dest: str_attr(attrs.get("dest")),
        depots,
        size_on_disk: int_attr(attrs.get("size_on_disk")),
        transferred: int_attr(attrs.get("transferred")),
        key_origins,
        tool_version: str_attr(attrs.get("tool_version")),
    })
}

impl Depot {
    fn to_marker(&self) -> Value {
        let attrs = Map::from_iter([
            ("depot_id".to_string(), self.depot_id.clone()),
            ("manifest_id".to_string(), self.manifest_id.clone()),
            ("size_on_disk".to_string(), self.size_on_disk.clone()),
            ("built".to_string(), self.built.clone()),
            ("name".to_string(), self.name.clone()),
            ("source".to_string(), self.source.clone()),
        ]);
        Value::Object(Map::from_iter([
            (
                "$object".to_string(),
                Value::String("DepotEntry".to_string()),
            ),
            ("attrs".to_string(), Value::Object(attrs)),
        ]))
    }

    fn to_dict_value(&self) -> Value {
        Value::Object(Map::from_iter([
            ("depot".to_string(), self.depot_id.clone()),
            ("manifest".to_string(), self.manifest_id.clone()),
            ("size_on_disk".to_string(), self.size_on_disk.clone()),
            ("built".to_string(), self.built.clone()),
            ("name".to_string(), self.name.clone()),
            ("source".to_string(), self.source.clone()),
        ]))
    }
}

impl RecordData {
    fn to_marker(&self) -> Value {
        let depots: Vec<Value> = self.depots.iter().map(Depot::to_marker).collect();
        let mut key_origins = Map::new();
        for (key, value) in &self.key_origins {
            key_origins.insert(key.clone(), value.clone());
        }
        let attrs = Map::from_iter([
            ("appid".to_string(), Value::from(self.appid)),
            ("name".to_string(), Value::String(self.name.clone())),
            ("branch".to_string(), Value::String(self.branch.clone())),
            ("buildid".to_string(), Value::from(self.buildid)),
            (
                "fetched_at".to_string(),
                Value::String(self.fetched_at.clone()),
            ),
            ("dest".to_string(), Value::String(self.dest.clone())),
            ("depots".to_string(), Value::Array(depots)),
            ("size_on_disk".to_string(), Value::from(self.size_on_disk)),
            ("transferred".to_string(), Value::from(self.transferred)),
            ("key_origins".to_string(), Value::Object(key_origins)),
            (
                "tool_version".to_string(),
                Value::String(self.tool_version.clone()),
            ),
        ]);
        Value::Object(Map::from_iter([
            ("$object".to_string(), Value::String("Record".to_string())),
            ("attrs".to_string(), Value::Object(attrs)),
        ]))
    }

    fn to_dict_value(&self) -> Value {
        let depots: Vec<Value> = self.depots.iter().map(Depot::to_dict_value).collect();
        let mut key_origins = Map::new();
        for (key, value) in &self.key_origins {
            key_origins.insert(key.clone(), value.clone());
        }
        Value::Object(Map::from_iter([
            ("version".to_string(), Value::from(INFO_VERSION)),
            ("appid".to_string(), Value::from(self.appid)),
            ("name".to_string(), Value::String(self.name.clone())),
            ("branch".to_string(), Value::String(self.branch.clone())),
            ("buildid".to_string(), Value::from(self.buildid)),
            (
                "fetched_at".to_string(),
                Value::String(self.fetched_at.clone()),
            ),
            ("dest".to_string(), Value::String(self.dest.clone())),
            ("depots".to_string(), Value::Array(depots)),
            ("size_on_disk".to_string(), Value::from(self.size_on_disk)),
            ("transferred".to_string(), Value::from(self.transferred)),
            ("key_origins".to_string(), Value::Object(key_origins)),
            (
                "tool_version".to_string(),
                Value::String(self.tool_version.clone()),
            ),
        ]))
    }
}

fn record_from_dict(raw: &Map<String, Value>) -> Result<RecordData, String> {
    let mut depots = Vec::new();
    if let Some(value) = raw.get("depots")
        && truthy(value)
    {
        match value {
            Value::Array(items) => {
                for item in items {
                    let Value::Object(entry) = item else {
                        continue;
                    };
                    depots.push(Depot {
                        depot_id: Value::from(int_or_zero(entry.get("depot"))?),
                        manifest_id: Value::from(int_or_zero(entry.get("manifest"))?),
                        size_on_disk: Value::from(int_or_zero(entry.get("size_on_disk"))?),
                        built: Value::String(or_str(entry.get("built"))),
                        name: Value::String(or_str(entry.get("name"))),
                        source: Value::String(or_str(entry.get("source"))),
                    });
                }
            }
            Value::String(_) | Value::Object(_) => {}
            other => {
                return Err(format!(
                    "TypeError: '{}' object is not iterable",
                    type_name(other)
                ));
            }
        }
    }
    let mut key_origins = Vec::new();
    if let Some(value) = raw.get("key_origins")
        && truthy(value)
    {
        let Value::Object(map) = value else {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'items'",
                type_name(value)
            ));
        };
        for (key, item) in map {
            let text = py_str(item);
            let stripped = text.trim_start_matches('-');
            if !stripped.is_empty() && stripped.chars().all(|ch| ch.is_ascii_digit()) {
                key_origins.push((key.clone(), Value::from(py_int(item)?)));
            }
        }
    }
    Ok(RecordData {
        appid: int_or_zero(raw.get("appid"))?,
        name: or_str(raw.get("name")),
        branch: or_str(raw.get("branch")),
        buildid: int_or_zero(raw.get("buildid"))?,
        fetched_at: or_str(raw.get("fetched_at")),
        dest: or_str(raw.get("dest")),
        depots,
        size_on_disk: int_or_zero(raw.get("size_on_disk"))?,
        transferred: int_or_zero(raw.get("transferred"))?,
        key_origins,
        tool_version: or_str(raw.get("tool_version")),
    })
}

fn human(size: i64) -> String {
    let mut value = size.max(0) as f64;
    for unit in ["B", "KiB", "MiB", "GiB", "TiB"] {
        if value < 1024.0 || unit == "TiB" {
            if unit == "B" {
                return format!("{} B", value as i64);
            }
            return format!("{value:.2} {unit}");
        }
        value /= 1024.0;
    }
    format!("{value:.2} TiB")
}

fn human_value(value: &Value) -> String {
    human(py_int(value).unwrap_or(0))
}

fn commas(value: i64) -> String {
    let negative = value < 0;
    let digits = if negative {
        value.unsigned_abs().to_string()
    } else {
        value.to_string()
    };
    let mut out = String::new();
    for (index, ch) in digits.chars().enumerate() {
        if index > 0 && (digits.len() - index) % 3 == 0 {
            out.push(',');
        }
        out.push(ch);
    }
    if negative { format!("-{out}") } else { out }
}

fn rjust(text: &str, width: usize) -> String {
    let count = text.chars().count();
    if count >= width {
        text.to_string()
    } else {
        format!("{}{text}", " ".repeat(width - count))
    }
}

fn ljust(text: &str, width: usize) -> String {
    let count = text.chars().count();
    if count >= width {
        text.to_string()
    } else {
        format!("{text}{}", " ".repeat(width - count))
    }
}

fn render_record(record: &RecordData) -> String {
    let mut lines: Vec<String> = Vec::new();
    let trimmed = record.name.trim();
    let title = if !trimmed.is_empty() {
        trimmed.to_string()
    } else if record.appid != 0 {
        format!("app {}", record.appid)
    } else {
        "this folder".to_string()
    };
    let version = if record.tool_version.is_empty() {
        "(unknown version)"
    } else {
        &record.tool_version
    };
    lines.push(format!("{title} -- fetched by zakuro-cli {version}"));
    lines.push(String::new());
    let fetched = if record.fetched_at.is_empty() {
        "(not recorded)"
    } else {
        &record.fetched_at
    };
    lines.push(format!("  Fetched       {fetched}"));
    let app = if record.appid != 0 {
        record.appid.to_string()
    } else {
        "(none)".to_string()
    };
    lines.push(format!("  App id        {app}"));
    let branch = if record.branch.is_empty() {
        "(not recorded)"
    } else {
        &record.branch
    };
    lines.push(format!("  Branch        {branch}"));
    if record.buildid != 0 {
        lines.push(format!(
            "  Steam build   {}   <- what the store points at now, NOT this folder's identity; see below",
            record.buildid
        ));
    } else {
        lines.push("  Steam build   (not fetched; app info is not read on this route)".to_string());
    }
    lines.push(String::new());
    lines.push("  Build identity -- depot and manifest ids. These are what this".to_string());
    lines.push("  folder holds, and they are stable: asking for the same manifest".to_string());
    lines.push("  id again is how you get the same bytes. A Steam buildid is not,".to_string());
    lines.push("  because it moves whenever a new build ships.".to_string());
    lines.push(String::new());
    if record.depots.is_empty() {
        lines.push("    (no depots recorded)".to_string());
    } else {
        lines.push(format!(
            "    {}  {}  {}  size",
            rjust("depot", 10),
            rjust("manifest", 20),
            ljust("built", 21)
        ));
        for entry in &record.depots {
            let built = if truthy(&entry.built) {
                py_str(&entry.built)
            } else {
                "(unknown)".to_string()
            };
            lines.push(format!(
                "    {}  {}  {}  {}",
                rjust(&py_str(&entry.depot_id), 10),
                rjust(&py_str(&entry.manifest_id), 20),
                ljust(&built, 21),
                human_value(&entry.size_on_disk)
            ));
            if truthy(&entry.source) {
                lines.push(format!(
                    "    {}  {}  {}",
                    rjust("", 10),
                    rjust("", 20),
                    py_str(&entry.source)
                ));
            }
            if truthy(&entry.name) {
                lines.push(format!(
                    "    {}  {}  {}",
                    rjust("", 10),
                    rjust("", 20),
                    py_str(&entry.name)
                ));
            }
        }
    }
    lines.push(String::new());
    let mut on_disk = format!("  On disk       {}", human(record.size_on_disk));
    if record.size_on_disk != 0 {
        on_disk.push_str(&format!(" ({} bytes)", commas(record.size_on_disk)));
    }
    lines.push(on_disk);
    if record.transferred != 0 {
        lines.push(format!(
            "  Transferred   {} ({} bytes over the network)",
            human(record.transferred),
            commas(record.transferred)
        ));
    }
    if !record.key_origins.is_empty() {
        let mut sorted: BTreeMap<&str, &Value> = BTreeMap::new();
        for (origin, count) in &record.key_origins {
            sorted.insert(origin.as_str(), count);
        }
        let parts: Vec<String> = sorted
            .into_iter()
            .map(|(origin, count)| format!("{} from {origin}", py_str(count)))
            .collect();
        lines.push(format!("  Depot keys    {}", parts.join(", ")));
    }
    lines.push(String::new());
    if record.appid != 0 {
        lines.push("  Re-fetch or verify exactly this build with".to_string());
        lines.push(format!(
            "    zaku verify {} --folder \"{}\"",
            record.appid, record.dest
        ));
        lines.push("  which reads this file and checks the manifests recorded".to_string());
        lines.push("  here, rather than whatever the store ships today.".to_string());
    }
    lines.push(String::new());
    lines.join("\n")
}

/// Port of `render` (`buildinfo.py:191`).
pub fn render(record: Value) -> Result<String, String> {
    Ok(render_record(&record_from_marker(&record)?))
}

fn normalize_seps(raw: &str) -> String {
    raw.replace('/', "\\")
}

fn join_path(base: &str, child: &str) -> String {
    if child.is_empty() {
        return base.to_string();
    }
    if base.is_empty() || base == "." {
        return child.to_string();
    }
    let trimmed = base.trim_end_matches('\\');
    if trimmed.is_empty() {
        format!("\\{child}")
    } else {
        format!("{trimmed}\\{child}")
    }
}

fn path_text(value: &Value) -> Result<String, String> {
    match value {
        Value::String(text) => Ok(normalize_seps(text)),
        Value::Object(map) if map.len() == 1 => match map.get("$path") {
            Some(Value::String(text)) => Ok(normalize_seps(text)),
            Some(Value::Object(bytes)) => match bytes.get("$bytes").and_then(Value::as_array) {
                Some(items) => {
                    let raw: Vec<u8> = items
                        .iter()
                        .filter_map(Value::as_u64)
                        .map(|byte| byte as u8)
                        .collect();
                    String::from_utf8(raw)
                        .map(|text| normalize_seps(&text))
                        .map_err(|_| "UnicodeDecodeError: invalid path bytes".to_string())
                }
                None => Err("TypeError: expected str, bytes or os.PathLike object".to_string()),
            },
            _ => Err("TypeError: expected str, bytes or os.PathLike object".to_string()),
        },
        other => Err(format!(
            "TypeError: expected str, bytes or os.PathLike object, not {}",
            type_name(other)
        )),
    }
}

fn lexical_normalize(path: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for component in path.components() {
        match component {
            Component::CurDir => {}
            Component::ParentDir => {
                out.pop();
            }
            other => out.push(other.as_os_str()),
        }
    }
    out
}

fn strip_verbatim(path: PathBuf) -> PathBuf {
    let text = path.to_string_lossy();
    if let Some(rest) = text.strip_prefix(r"\\?\UNC\") {
        return PathBuf::from(format!(r"\\{rest}"));
    }
    if let Some(rest) = text.strip_prefix(r"\\?\") {
        return PathBuf::from(rest);
    }
    path
}

fn resolve_path(path: &Path) -> PathBuf {
    if let Ok(canonical) = fs::canonicalize(path) {
        return strip_verbatim(canonical);
    }
    let full = if path.is_absolute() {
        path.to_path_buf()
    } else {
        match std::env::current_dir() {
            Ok(cwd) => cwd.join(path),
            Err(_) => path.to_path_buf(),
        }
    };
    lexical_normalize(&full)
}

fn inside(root: &Path, candidate: &Path) -> bool {
    let base = resolve_path(root);
    let target = resolve_path(candidate);
    if cfg!(windows) {
        let base_text = base
            .to_string_lossy()
            .replace('/', "\\")
            .trim_end_matches('\\')
            .to_lowercase();
        let target_text = target.to_string_lossy().replace('/', "\\").to_lowercase();
        target_text == base_text || target_text.starts_with(&format!("{base_text}\\"))
    } else {
        target == base || target.starts_with(&base)
    }
}

fn require_path(root_text: &str, candidate: &str, what: &str) -> Result<PathBuf, String> {
    let root = PathBuf::from(root_text);
    let under = if Path::new(candidate).is_absolute() {
        PathBuf::from(candidate)
    } else {
        PathBuf::from(join_path(root_text, candidate))
    };
    if inside(&root, &under) {
        Ok(under)
    } else {
        Err(format!(
            "Outside: refusing to write {what}: {candidate} is not inside {root_text}, and resolves to {}. This tool writes only inside the game directory it was given, so it will not write there.",
            resolve_path(&under).display()
        ))
    }
}

/// Port of `path_for` (`buildinfo.py:257`).
pub fn path_for(game_dir: Value) -> Result<PathBuf, String> {
    let root = path_text(&game_dir)?;
    require_path(&root, INFO_NAME, "the build info file")
}

/// Port of `json_path_for` (`buildinfo.py:262`).
pub fn json_path_for(game_dir: Value) -> Result<PathBuf, String> {
    let root = path_text(&game_dir)?;
    let candidate = join_path(INFO_JSON_DIR, INFO_JSON_NAME);
    require_path(&root, &candidate, "the build info file")
}

fn write_py_string(text: &str, out: &mut String) {
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            ch if (ch as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", ch as u32)),
            ch => out.push(ch),
        }
    }
    out.push('"');
}

fn write_pretty(value: &Value, level: usize, out: &mut String) {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(value) => out.push_str(if *value { "true" } else { "false" }),
        Value::Number(number) => out.push_str(&number.to_string()),
        Value::String(text) => write_py_string(text, out),
        Value::Array(items) => {
            if items.is_empty() {
                out.push_str("[]");
                return;
            }
            out.push_str("[\n");
            for (index, item) in items.iter().enumerate() {
                out.push_str(&"  ".repeat(level + 1));
                write_pretty(item, level + 1, out);
                if index + 1 < items.len() {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&"  ".repeat(level));
            out.push(']');
        }
        Value::Object(map) => {
            if map.is_empty() {
                out.push_str("{}");
                return;
            }
            out.push_str("{\n");
            let length = map.len();
            for (index, (key, item)) in map.iter().enumerate() {
                out.push_str(&"  ".repeat(level + 1));
                write_py_string(key, out);
                out.push_str(": ");
                write_pretty(item, level + 1, out);
                if index + 1 < length {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&"  ".repeat(level));
            out.push('}');
        }
    }
}

fn pretty_json(value: &Value) -> String {
    let mut out = String::new();
    write_pretty(value, 0, &mut out);
    out
}

fn python_text_bytes(payload: &str) -> Vec<u8> {
    if cfg!(windows) {
        payload.replace('\n', "\r\n").into_bytes()
    } else {
        payload.as_bytes().to_vec()
    }
}

fn io_error_string(error: &std::io::Error) -> String {
    let kind = match error.kind() {
        std::io::ErrorKind::PermissionDenied => "PermissionError",
        std::io::ErrorKind::NotFound => "FileNotFoundError",
        std::io::ErrorKind::AlreadyExists => "FileExistsError",
        _ => "OSError",
    };
    format!("{kind}: {error}")
}

fn write_atomic(target: &Path, payload: &str) -> Result<(), String> {
    let file_name = target
        .file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_default();
    let scratch = target.with_file_name(format!("{file_name}.part"));
    let result = (|| -> std::io::Result<()> {
        fs::write(&scratch, python_text_bytes(payload))?;
        fs::rename(&scratch, target)?;
        Ok(())
    })();
    if let Err(error) = result {
        let _ = fs::remove_file(&scratch);
        return Err(io_error_string(&error));
    }
    Ok(())
}

/// Port of `write` (`buildinfo.py:267`).
pub fn write(game_dir: Value, record: Value) -> Result<PathBuf, String> {
    let target = path_for(game_dir.clone())?;
    let json_target = json_path_for(game_dir)?;
    for parent in [target.parent(), json_target.parent()] {
        if let Some(parent) = parent
            && !parent.as_os_str().is_empty()
        {
            fs::create_dir_all(parent).map_err(|error| io_error_string(&error))?;
        }
    }
    let data = record_from_marker(&record)?;
    let body = format!("{}\n", pretty_json(&data.to_dict_value()));
    let mut text = render_record(&data);
    if !text.ends_with('\n') {
        text.push('\n');
    }
    write_atomic(&json_target, &body)?;
    write_atomic(&target, &text)?;
    Ok(target)
}

fn split_lines(text: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut start = 0;
    let mut iter = text.char_indices().peekable();
    while let Some((index, ch)) = iter.next() {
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
            out.push(&text[start..index]);
            if ch == '\r' && matches!(iter.peek(), Some((_, '\n'))) {
                iter.next();
            }
            start = iter.peek().map(|(index, _)| *index).unwrap_or(text.len());
        }
    }
    if start < text.len() {
        out.push(&text[start..]);
    }
    out
}

fn digits(value: &str) -> bool {
    !value.is_empty() && value.chars().all(|ch| ch.is_ascii_digit())
}

fn parse_row(line: &str) -> Option<(i64, i64, String)> {
    let mut rest = line.trim_start();
    let end = rest
        .find(|ch: char| !ch.is_ascii_digit())
        .unwrap_or(rest.len());
    if end == 0 {
        return None;
    }
    let depot_id = rest[..end].parse::<i64>().ok()?;
    rest = &rest[end..];
    let trimmed = rest.trim_start();
    if trimmed.len() == rest.len() {
        return None;
    }
    rest = trimmed;
    let end = rest
        .find(|ch: char| !ch.is_ascii_digit())
        .unwrap_or(rest.len());
    if end < 6 {
        return None;
    }
    let manifest_id = rest[..end].parse::<i64>().ok()?;
    rest = rest[end..].trim();
    Some((depot_id, manifest_id, rest.to_string()))
}

fn from_text(text: &str) -> Option<RecordData> {
    let mut record = RecordData::default();
    let head = split_lines(text);
    if let Some(first) = head.first()
        && first.contains("-- fetched by zakuro-cli")
    {
        let name = first
            .split_once("-- fetched by")
            .map(|(before, _)| before)
            .unwrap_or(first);
        record.name = name.trim().to_string();
        let version = first
            .rsplit_once(' ')
            .map(|(_, last)| last)
            .unwrap_or(first);
        record.tool_version = version
            .trim_matches(|ch| ch == '(' || ch == ')')
            .to_string();
    }
    for line in &head {
        let stripped = line.trim();
        if let Some(rest) = stripped.strip_prefix("Fetched ") {
            record.fetched_at = rest.trim().to_string();
        } else if let Some(rest) = stripped.strip_prefix("App id ") {
            let value = rest.trim();
            record.appid = if digits(value) {
                value.parse::<i64>().unwrap_or(0)
            } else {
                0
            };
        } else if let Some(rest) = stripped.strip_prefix("Branch ") {
            record.branch = rest.trim().to_string();
        } else if let Some(rest) = stripped.strip_prefix("Steam build ") {
            let value = rest.split_whitespace().next().unwrap_or("");
            record.buildid = if digits(value) {
                value.parse::<i64>().unwrap_or(0)
            } else {
                0
            };
        }
    }
    for line in &head {
        let Some((depot_id, manifest_id, rest)) = parse_row(line) else {
            continue;
        };
        let built = if rest.is_empty() || rest == "(unknown)" {
            String::new()
        } else {
            rest
        };
        record.depots.push(Depot {
            depot_id: Value::from(depot_id),
            manifest_id: Value::from(manifest_id),
            size_on_disk: Value::from(0),
            built: Value::String(built),
            name: Value::String(String::new()),
            source: Value::String(String::new()),
        });
    }
    if record.depots.is_empty() && record.appid == 0 {
        return None;
    }
    Some(record)
}

/// Port of `read` (`buildinfo.py:308`).
pub fn read(game_dir: Value) -> Result<Option<Value>, String> {
    let mut raw: Option<Value> = None;
    if let Ok(source) = json_path_for(game_dir.clone())
        && source.is_file()
        && let Ok(text) = fs::read_to_string(&source)
    {
        raw = serde_json::from_str(&text).ok();
    }
    if let Some(Value::Object(map)) = raw
        && map.get("depots").is_some_and(|value| !value.is_null())
        && let Ok(record) = record_from_dict(&map)
    {
        return Ok(Some(record.to_marker()));
    }
    let text_path = match path_for(game_dir) {
        Ok(path) => path,
        Err(_) => return Ok(None),
    };
    if !text_path.is_file() {
        return Ok(None);
    }
    let text = match fs::read_to_string(&text_path) {
        Ok(text) => text,
        Err(_) => return Ok(None),
    };
    Ok(from_text(&text).map(|record| record.to_marker()))
}

/// Port of `find_depots` (`buildinfo.py:405`).
pub fn find_depots(record: Option<Value>) -> Result<Vec<Value>, String> {
    let Some(record) = record else {
        return Ok(Vec::new());
    };
    let data = record_from_marker(&record)?;
    let mut out = Vec::new();
    for entry in data.depots {
        if truthy(&entry.depot_id) && truthy(&entry.manifest_id) {
            out.push(Value::Object(Map::from_iter([(
                "$tuple".to_string(),
                Value::Array(vec![entry.depot_id, entry.manifest_id]),
            )])));
        }
    }
    Ok(out)
}
