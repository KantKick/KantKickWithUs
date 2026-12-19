//! The Rust port of `acf.py`: pure Rust core for paths, KeyValues text, the
//! ACF/libraryfolders trees, the `LastOwner` scan and the depot guards. The
//! Python-side glue in `lib.rs` handles the bridge-kept neighbours.

#![forbid(unsafe_code)]

mod pinned;

use serde_json::{Map, Value, json};
use std::cmp::Ordering;
use std::path::PathBuf;

const STATE_FULLY_INSTALLED: &str = "4";
const DEFAULT_STEAM: &str = "~/.steam/steam";
const REFUSE_WARN: &str = "refusing to write an ACF: no manifest id resolved for any \
     selected depot. Steam would read that as a corrupt install \
     and re-stage the whole depot.";
const PATH_TYPE: &str = if cfg!(windows) {
    "WindowsPath"
} else {
    "PosixPath"
};
const OVERFLOW: &str = "OverflowError: Python int too large to convert to C long";

#[derive(Clone, Debug)]
enum Py {
    None,
    Bool(bool),
    Int(String),
    Float(f64),
    Str(String),
    List(Vec<Py>),
    Dict(Vec<(Py, Py)>),
    Path(String),
}

fn decode_scalar(v: &Value) -> Py {
    match v {
        Value::Null => Py::None,
        Value::Bool(b) => Py::Bool(*b),
        Value::String(s) => Py::Str(s.clone()),
        Value::Array(a) => Py::List(a.iter().map(decode).collect()),
        Value::Number(n) => n
            .as_i64()
            .map(|i| Py::Int(i.to_string()))
            .or_else(|| n.as_u64().map(|u| Py::Int(u.to_string())))
            .unwrap_or_else(|| Py::Float(n.as_f64().unwrap_or(f64::NAN))),
        Value::Object(o) => Py::Dict(
            o.iter()
                .map(|(k, x)| (Py::Str(k.clone()), decode(x)))
                .collect(),
        ),
    }
}

fn decode(v: &Value) -> Py {
    let Value::Object(o) = v else {
        return decode_scalar(v);
    };
    if o.len() != 1 {
        return decode_scalar(v);
    }
    let Some((key, inner)) = o.iter().next() else {
        return decode_scalar(v);
    };
    match key.as_str() {
        "$dict" => Py::Dict(
            inner
                .as_array()
                .map(|items| {
                    items
                        .iter()
                        .filter_map(|p| {
                            let kv = p.as_array()?;
                            (kv.len() == 2).then(|| (decode(&kv[0]), decode(&kv[1])))
                        })
                        .collect()
                })
                .unwrap_or_default(),
        ),
        "$path" => inner.as_str().map_or(Py::None, |s| Py::Path(s.to_string())),
        "$num" => Py::Float(match inner.as_str() {
            Some("Infinity") => f64::INFINITY,
            Some("-Infinity") => f64::NEG_INFINITY,
            Some("-0") => -0.0,
            _ => f64::NAN,
        }),
        "$undefined" => Py::None,
        _ => decode_scalar(v),
    }
}

impl Py {
    fn typ(&self) -> String {
        let name = match self {
            Py::None => "NoneType",
            Py::Bool(_) => "bool",
            Py::Int(_) => "int",
            Py::Float(_) => "float",
            Py::Str(_) => "str",
            Py::List(_) => "list",
            Py::Dict(_) => "dict",
            Py::Path(_) => PATH_TYPE,
        };
        name.into()
    }

    fn truthy(&self) -> bool {
        match self {
            Py::None => false,
            Py::Bool(b) => *b,
            Py::Int(d) => d != "0",
            Py::Float(f) => *f != 0.0,
            Py::Str(s) | Py::Path(s) => !s.is_empty(),
            Py::List(a) => !a.is_empty(),
            Py::Dict(items) => !items.is_empty(),
        }
    }

    fn as_dict(&self) -> Option<&Vec<(Py, Py)>> {
        if let Py::Dict(items) = self {
            Some(items)
        } else {
            None
        }
    }
}

fn attr_err(value: &Py, attr: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{attr}'",
        value.typ()
    )
}

fn py_strip(text: &str) -> &str {
    text.trim_matches(|ch: char| ch.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&ch))
}

fn py_lower(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::new();
    for (i, &c) in chars.iter().enumerate() {
        if c == '\u{3a3}' {
            let before = i > 0 && chars[i - 1].is_alphabetic();
            let after = chars.get(i + 1).is_some_and(|n| n.is_alphabetic());
            if before && !after {
                out.push('\u{3c2}');
                continue;
            }
        }
        out.extend(c.to_lowercase());
    }
    out
}

fn repr_str(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::from(quote);
    for ch in text.chars() {
        let n = ch as u32;
        if ch == '\\' {
            out.push_str("\\\\");
        } else if ch == '\t' {
            out.push_str("\\t");
        } else if ch == '\n' {
            out.push_str("\\n");
        } else if ch == '\r' {
            out.push_str("\\r");
        } else if ch == quote {
            out.push('\\');
            out.push(ch);
        } else if n < 0x20 || n == 0x7f || ch.is_control() {
            if n <= 0xff {
                out.push_str(&format!("\\x{n:02x}"));
            } else if n <= 0xffff {
                out.push_str(&format!("\\u{n:04x}"));
            } else {
                out.push_str(&format!("\\U{n:08x}"));
            }
        } else {
            out.push(ch);
        }
    }
    out.push(quote);
    out
}

fn py_float_str(f: f64) -> String {
    if f.is_nan() {
        return "nan".into();
    }
    if f.is_infinite() {
        return if f < 0.0 { "-inf".into() } else { "inf".into() };
    }
    if f == 0.0 {
        return if f.is_sign_negative() {
            "-0.0".into()
        } else {
            "0.0".into()
        };
    }
    let shown = format!("{f:?}");
    if let Some((mant, exp)) = shown.split_once('e') {
        let e: i32 = exp.parse().unwrap_or(0);
        format!(
            "{mant}e{}{:02}",
            if e < 0 { '-' } else { '+' },
            e.unsigned_abs()
        )
    } else if shown.contains('.') {
        shown
    } else {
        format!("{shown}.0")
    }
}

fn py_repr(value: &Py) -> String {
    match value {
        Py::None => "None".into(),
        Py::Bool(b) => {
            if *b {
                "True".into()
            } else {
                "False".into()
            }
        }
        Py::Int(d) => d.clone(),
        Py::Float(f) => py_float_str(*f),
        Py::Str(s) | Py::Path(s) => repr_str(s),
        Py::List(a) => format!("[{}]", a.iter().map(py_repr).collect::<Vec<_>>().join(", ")),
        Py::Dict(items) => format!(
            "{{{}}}",
            items
                .iter()
                .map(|(k, v)| format!("{}: {}", py_repr(k), py_repr(v)))
                .collect::<Vec<_>>()
                .join(", ")
        ),
    }
}

fn py_str(value: &Py) -> String {
    match value {
        Py::Str(s) | Py::Path(s) => s.clone(),
        other => py_repr(other),
    }
}

fn kv_escape(text: &str) -> String {
    text.replace('\\', "\\\\").replace('"', "\\\"")
}

fn text_of(value: &Py) -> String {
    if value.truthy() {
        kv_escape(&py_str(value))
    } else {
        String::new()
    }
}

const ND_ZERO: [u32; 76] = [
    0x30, 0x660, 0x6f0, 0x7c0, 0x966, 0x9e6, 0xa66, 0xae6, 0xb66, 0xbe6, 0xc66, 0xce6, 0xd66,
    0xde6, 0xe50, 0xed0, 0xf20, 0x1040, 0x1090, 0x17e0, 0x1810, 0x1946, 0x19d0, 0x1a80, 0x1a90,
    0x1b50, 0x1bb0, 0x1c40, 0x1c50, 0xa620, 0xa8d0, 0xa900, 0xa9d0, 0xa9f0, 0xaa50, 0xabf0, 0xff10,
    0x104a0, 0x10d30, 0x10d40, 0x11066, 0x110f0, 0x11136, 0x111d0, 0x112f0, 0x11450, 0x114d0,
    0x11650, 0x116c0, 0x116d0, 0x116da, 0x11730, 0x118e0, 0x11950, 0x11bf0, 0x11c50, 0x11d50,
    0x11da0, 0x11f50, 0x16130, 0x16a60, 0x16ac0, 0x16b50, 0x16d70, 0x1ccf0, 0x1d7ce, 0x1d7d8,
    0x1d7e2, 0x1d7ec, 0x1d7f6, 0x1e140, 0x1e2f0, 0x1e4f0, 0x1e5f1, 0x1e950, 0x1fbf0,
];

const DIGIT_RANGES_TEXT: &str = "30-39,b2-b3,b9-b9,660-669,6f0-6f9,7c0-7c9,966-96f,9e6-9ef,a66-a6f,ae6-aef,b66-b6f,be6-bef,c66-c6f,ce6-cef,d66-d6f,de6-def,e50-e59,ed0-ed9,f20-f29,1040-1049,1090-1099,1369-1371,17e0-17e9,1810-1819,1946-194f,19d0-19da,1a80-1a89,1a90-1a99,1b50-1b59,1bb0-1bb9,1c40-1c49,1c50-1c59,2070-2070,2074-2079,2080-2089,2460-2468,2474-247c,2488-2490,24ea-24ea,24f5-24fd,24ff-24ff,2776-277e,2780-2788,278a-2792,a620-a629,a8d0-a8d9,a900-a909,a9d0-a9d9,a9f0-a9f9,aa50-aa59,abf0-abf9,ff10-ff19,104a0-104a9,10a40-10a43,10d30-10d39,10d40-10d49,10e60-10e68,11052-1105a,11066-1106f,110f0-110f9,11136-1113f,111d0-111d9,112f0-112f9,11450-11459,114d0-114d9,11650-11659,116c0-116c9,116d0-116e3,11730-11739,118e0-118e9,11950-11959,11bf0-11bf9,11c50-11c59,11d50-11d59,11da0-11da9,11f50-11f59,16130-16139,16a60-16a69,16ac0-16ac9,16b50-16b59,16d70-16d79,1ccf0-1ccf9,1d7ce-1d7ff,1e140-1e149,1e2f0-1e2f9,1e4f0-1e4f9,1e5f1-1e5fa,1e950-1e959,1f100-1f10a,1fbf0-1fbf9";

fn py_isdigit(ch: char) -> bool {
    static RANGES: std::sync::OnceLock<Vec<(u32, u32)>> = std::sync::OnceLock::new();
    let ranges = RANGES.get_or_init(|| {
        DIGIT_RANGES_TEXT
            .split(',')
            .filter_map(|part| {
                let (lo, hi) = part.split_once('-')?;
                Some((
                    u32::from_str_radix(lo, 16).ok()?,
                    u32::from_str_radix(hi, 16).ok()?,
                ))
            })
            .collect()
    });
    let cp = ch as u32;
    ranges.iter().any(|&(lo, hi)| lo <= cp && cp <= hi)
}

fn nd_value(ch: char) -> Option<u32> {
    let cp = ch as u32;
    let idx = ND_ZERO.partition_point(|&start| start <= cp);
    if idx == 0 {
        return None;
    }
    let start = ND_ZERO[idx - 1];
    (cp < start + 10).then_some(cp - start)
}
fn int_literal_error(original: &str) -> String {
    format!(
        "ValueError: invalid literal for int() with base 10: {}",
        repr_str(original)
    )
}

fn int_from_literal(text: &str) -> Result<String, String> {
    let trimmed = py_strip(text);
    let (negative, body) = match trimmed.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, trimmed.strip_prefix('+').unwrap_or(trimmed)),
    };
    let chars: Vec<char> = body.chars().collect();
    if chars.is_empty() {
        return Err(int_literal_error(text));
    }
    let mut digits = String::new();
    let mut prev = false;
    for (i, &c) in chars.iter().enumerate() {
        if c == '_' {
            if !prev || !chars.get(i + 1).is_some_and(|&n| nd_value(n).is_some()) {
                return Err(int_literal_error(text));
            }
            prev = false;
            continue;
        }
        let Some(v) = nd_value(c) else {
            return Err(int_literal_error(text));
        };
        digits.push(char::from(b'0' + v as u8));
        prev = true;
    }
    let trimmed = digits.trim_start_matches('0');
    if trimmed.is_empty() {
        Ok("0".to_string())
    } else if negative {
        Ok(format!("-{trimmed}"))
    } else {
        Ok(trimmed.to_string())
    }
}

fn py_int(value: &Py) -> Result<String, String> {
    match value {
        Py::Int(d) => Ok(d.clone()),
        Py::Bool(b) => Ok(if *b { "1" } else { "0" }.into()),
        Py::Float(f) => {
            if f.is_nan() {
                return Err("ValueError: cannot convert float NaN to integer".into());
            }
            if f.is_infinite() {
                return Err("OverflowError: cannot convert float infinity to integer".into());
            }
            let t = f.trunc();
            if t == 0.0 {
                return Ok("0".into());
            }
            Ok(format!("{t:.0}"))
        }
        Py::Str(s) => int_from_literal(s),
        other => Err(format!(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
            other.typ()
        )),
    }
}

fn py_gt_zero(value: &Py) -> Result<bool, String> {
    match value {
        Py::Bool(b) => Ok(*b),
        Py::Int(d) => Ok(d != "0" && !d.starts_with('-')),
        Py::Float(f) => Ok(*f > 0.0),
        other => Err(format!(
            "TypeError: '>' not supported between instances of '{}' and 'int'",
            other.typ()
        )),
    }
}

fn cmp_dec(a: &str, b: &str) -> Ordering {
    let neg_a = a.starts_with('-');
    let neg_b = b.starts_with('-');
    if neg_a != neg_b {
        return if neg_a {
            Ordering::Less
        } else {
            Ordering::Greater
        };
    }
    let da = a.trim_start_matches('-');
    let db = b.trim_start_matches('-');
    let ord = da.len().cmp(&db.len()).then_with(|| da.cmp(db));
    if neg_a { ord.reverse() } else { ord }
}

fn add_one(digits: &str) -> String {
    let mut bytes: Vec<u8> = digits.bytes().collect();
    for b in bytes.iter_mut().rev() {
        if *b == b'9' {
            *b = b'0';
        } else {
            *b += 1;
            return String::from_utf8(bytes).unwrap_or_else(|_| "0".into());
        }
    }
    format!(
        "1{}",
        String::from_utf8(bytes).unwrap_or_else(|_| "0".into())
    )
}

fn py_lt(a: &Py, b: &Py) -> Result<bool, String> {
    let ord = match (a, b) {
        (Py::Str(x), Py::Str(y)) => x.cmp(y),
        (Py::Int(x), Py::Int(y)) => cmp_dec(x, y),
        (Py::Bool(x), Py::Bool(y)) => {
            cmp_dec(if *x { "1" } else { "0" }, if *y { "1" } else { "0" })
        }
        (Py::Bool(x), Py::Int(y)) => cmp_dec(if *x { "1" } else { "0" }, y),
        (Py::Int(x), Py::Bool(y)) => cmp_dec(x, if *y { "1" } else { "0" }),
        (Py::Float(x), Py::Float(y)) => return Ok(x < y),
        _ => {
            return Err(format!(
                "TypeError: '<' not supported between instances of '{}' and '{}'",
                a.typ(),
                b.typ()
            ));
        }
    };
    Ok(ord == Ordering::Less)
}

fn sorted_items(mut items: Vec<(Py, Py)>) -> Result<Vec<(Py, Py)>, String> {
    for i in 1..items.len() {
        let mut j = i;
        while j > 0 && py_lt(&items[j].0, &items[j - 1].0)? {
            items.swap(j, j - 1);
            j -= 1;
        }
    }
    Ok(items)
}

fn nt_basename(path: &str) -> &str {
    path.rfind(['\\', '/']).map_or(path, |i| &path[i + 1..])
}

fn nt_dirname(path: &str) -> &str {
    path.rfind(['\\', '/'])
        .map_or("", |i| if i == 0 { &path[..1] } else { &path[..i] })
}

fn nt_join(base: &str, child: &str) -> String {
    let sep = if base.is_empty() || base.ends_with(['\\', '/']) {
        ""
    } else {
        "\\"
    };
    format!("{base}{sep}{child}")
}

pub(crate) fn expanduser(path: &str) -> String {
    if !path.starts_with('~') {
        return path.to_string();
    }
    let bytes = path.as_bytes();
    let mut i = 1usize;
    while i < bytes.len() && bytes[i] != b'\\' && bytes[i] != b'/' {
        i += 1;
    }
    let mut home = if let Ok(profile) = std::env::var("USERPROFILE") {
        profile
    } else if let Ok(homepath) = std::env::var("HOMEPATH") {
        nt_join(&std::env::var("HOMEDRIVE").unwrap_or_default(), &homepath)
    } else {
        return path.to_string();
    };
    if i != 1 {
        let target_user = &path[1..i];
        let current_user = std::env::var("USERNAME").unwrap_or_default();
        if target_user != current_user {
            if current_user != nt_basename(&home) {
                return path.to_string();
            }
            home = nt_join(nt_dirname(&home), target_user);
        }
    }
    format!("{home}{}", &path[i..])
}

fn library_hints(explicit: &str) -> Vec<String> {
    let stripped = py_strip(explicit);
    if !stripped.is_empty() {
        return vec![stripped.to_string()];
    }
    let env = std::env::var("ZY_LIBRARY").unwrap_or_default();
    let env = py_strip(&env);
    if env.is_empty() {
        Vec::new()
    } else {
        vec![env.to_string()]
    }
}

/// Port of `library_roots` (`acf.py:65`).
pub fn library_roots(explicit: String) -> Result<Vec<PathBuf>, String> {
    let mut out: Vec<PathBuf> = Vec::new();
    for raw in library_hints(&explicit) {
        let mut path = PathBuf::from(expanduser(&raw));
        if path.file_name().and_then(|s| s.to_str()) == Some("steamapps") {
            path = path.parent().map(PathBuf::from).unwrap_or_default();
        }
        if !out.contains(&path) {
            out.push(path);
        }
    }
    Ok(out)
}

/// Port of `libraryfolders_path` (`acf.py:100`).
pub fn libraryfolders_path(steam_root: PathBuf) -> Result<PathBuf, String> {
    Ok(steam_root.join("steamapps").join("libraryfolders.vdf"))
}

/// Port of `acf_path` (`acf.py:105`).
pub fn acf_path(library: PathBuf, appid: i64) -> Result<PathBuf, String> {
    Ok(library
        .join("steamapps")
        .join(format!("appmanifest_{appid}.acf")))
}

fn emit(node: &Py, depth: usize, out: &mut Vec<String>) -> Result<(), String> {
    let entries = node.as_dict().ok_or_else(|| attr_err(node, "items"))?;
    let pad = "\t".repeat(depth);
    for (key, value) in entries {
        let name = kv_escape(&py_str(key));
        match value {
            Py::Dict(_) => {
                out.push(format!("{pad}\"{name}\""));
                out.push(format!("{pad}{{"));
                emit(value, depth + 1, out)?;
                out.push(format!("{pad}}}"));
            }
            Py::Bool(b) => out.push(format!("{pad}\"{name}\"\t\t\"{}\"", if *b { 1 } else { 0 })),
            Py::Int(d) => out.push(format!("{pad}\"{name}\"\t\t\"{d}\"")),
            other => out.push(format!("{pad}\"{name}\"\t\t\"{}\"", text_of(other))),
        }
    }
    Ok(())
}

/// Port of `dumps` (`acf.py:121`).
pub fn dumps(tree: Value) -> Result<String, String> {
    let mut out: Vec<String> = Vec::new();
    emit(&decode(&tree), 0, &mut out)?;
    Ok(out.join("\n") + "\n")
}

// -------------------------------------------------------------- build_acf

fn build_state(
    appid: i64,
    name: &str,
    installdir: &str,
    buildid: &str,
    installed: Vec<(String, String)>,
    size_on_disk: i64,
    last_owner: &str,
) -> Value {
    let now = pinned::now_secs().trunc();
    let build = if buildid.is_empty() { "0" } else { buildid };
    let owner = if last_owner.is_empty() {
        "0"
    } else {
        last_owner
    };
    let size = size_on_disk.to_string();
    let mut depots = Map::new();
    for (depot, manifest) in installed {
        depots.insert(depot, json!({"manifest": manifest, "size": "0"}));
    }
    json!({"AppState": {
        "appid": appid.to_string(), "Universe": "1", "name": kv_escape(name),
        "StateFlags": STATE_FULLY_INSTALLED, "installdir": kv_escape(installdir),
        "LastUpdated": format!("{now:.0}"), "SizeOnDisk": size.clone(), "StagingSize": "0",
        "buildid": build, "LastOwner": owner, "UpdateResult": "0",
        "BytesToDownload": size.clone(), "BytesDownloaded": size,
        "BytesToStage": "0", "BytesStaged": "0", "TargetBuildID": build,
        "AutoUpdateBehavior": "0", "AllowOtherDownloadsWhileRunning": "0",
        "ScheduledAutoUpdate": "0", "DownloadType": "1",
        "InstalledDepots": Value::Object(depots),
        "UserConfig": {"language": "english"}, "MountedConfig": {"language": "english"}
    }})
}

fn installed_depots(depots: &Py) -> Result<Vec<(String, String)>, String> {
    let entries = depots.as_dict().ok_or_else(|| attr_err(depots, "items"))?;
    let sorted = sorted_items(entries.clone())?;
    let mut out: Vec<(String, String)> = Vec::new();
    for (depot_id, manifest_id) in sorted {
        // Python evaluates the dict value (`str(int(manifest_id))`) before
        // the subscript key (`str(int(depot_id))`).
        let manifest = py_int(&manifest_id)?;
        let key = py_int(&depot_id)?;
        if let Some(found) = out.iter_mut().find(|(k, _)| *k == key) {
            found.1 = manifest;
        } else {
            out.push((key, manifest));
        }
    }
    Ok(out)
}

/// Port of `build_acf` (`acf.py:158`).
pub fn build_acf(
    appid: i64,
    name: String,
    installdir: String,
    buildid: String,
    depots: Value,
    size_on_disk: i64,
    last_owner: String,
) -> Result<Value, String> {
    let installed = installed_depots(&decode(&depots))?;
    Ok(build_state(
        appid,
        &name,
        &installdir,
        &buildid,
        installed,
        size_on_disk,
        &last_owner,
    ))
}

/// The refusal guard `write_acf` runs before touching the filesystem.
pub fn write_acf_guard(depots: &Value) -> Result<Option<String>, String> {
    let decoded = decode(depots);
    if decoded.truthy() {
        let values = decoded
            .as_dict()
            .ok_or_else(|| attr_err(&decoded, "values"))?;
        let mut any_positive = false;
        for (_, value) in values {
            if py_gt_zero(value)? {
                any_positive = true;
                break;
            }
        }
        if !any_positive {
            return Ok(Some(REFUSE_WARN.to_string()));
        }
    }
    Ok(None)
}

/// The body text `write_acf` writes, after `build_acf` and `dumps`.
pub fn write_acf_content(
    appid: i64,
    name: String,
    installdir: String,
    buildid: String,
    depots: Value,
    size_on_disk: i64,
    last_owner: String,
) -> Result<String, String> {
    dumps(build_acf(
        appid,
        name,
        installdir,
        buildid,
        depots,
        size_on_disk,
        last_owner,
    )?)
}

/// Port of `write_acf` (`acf.py:199`), pure planning form.
pub fn write_acf(
    appid: i64,
    name: String,
    installdir: String,
    buildid: String,
    depots: Value,
    size_on_disk: i64,
    library: PathBuf,
    last_owner: String,
) -> Result<Value, String> {
    if let Some(warn) = write_acf_guard(&depots)? {
        return Ok(json!({"action": "refuse", "warn": warn}));
    }
    let target = acf_path(library, appid)?;
    let content = write_acf_content(
        appid,
        name,
        installdir,
        buildid,
        depots,
        size_on_disk,
        last_owner,
    )?;
    Ok(json!({"action": "write", "target": target.to_string_lossy(), "content": content}))
}

// ---------------------------------------------------- ensure_library_has_app

/// Port of `ensure_library_has_app` (`acf.py:244`).
pub fn ensure_library_has_app(library: String, appid: i64, tree: Value) -> Result<Value, String> {
    let wanted = library;
    let mut data = match tree {
        Value::Object(map) => map,
        _ => Map::new(),
    };
    if !matches!(data.get("libraryfolders"), Some(Value::Object(_))) {
        data.insert("libraryfolders".into(), Value::Object(Map::new()));
    }
    let mut added_note: Option<String> = None;
    {
        let Some(Value::Object(folders)) = data.get_mut("libraryfolders") else {
            return Err("KeyError: 'libraryfolders'".to_string()); // INFALLIBLE: ensured above
        };
        let mut key: Option<String> = None;
        for (name, entry) in folders.iter() {
            let Value::Object(fields) = entry else {
                continue;
            };
            let path_value = fields
                .get("path")
                .cloned()
                .unwrap_or_else(|| Value::String(String::new()));
            if py_str(&decode(&path_value)) == wanted && name.chars().all(py_isdigit) {
                key = Some(name.clone());
                break;
            }
        }
        let key = match key {
            Some(found) => found,
            None => {
                let mut max: Option<String> = None;
                for name in folders.keys() {
                    if name.chars().all(py_isdigit) {
                        let value = int_from_literal(name)?;
                        if max
                            .as_ref()
                            .is_none_or(|m| cmp_dec(&value, m) == Ordering::Greater)
                        {
                            max = Some(value);
                        }
                    }
                }
                let next = match &max {
                    Some(v) => add_one(v),
                    None => "0".to_string(),
                };
                folders.insert(
                    next.clone(),
                    json!({"path": wanted, "apps": {}, "timers": {"NextOverlayUpdate": "0"}}),
                );
                added_note = Some(format!(
                    "added {wanted} to libraryfolders.vdf as folder {next}"
                ));
                next
            }
        };
        let Some(Value::Object(entry)) = folders.get_mut(&key) else {
            return Err(format!("KeyError: '{key}'")); // INFALLIBLE: entries matched/added are objects
        };
        if !matches!(entry.get("apps"), Some(Value::Object(_))) {
            entry.insert("apps".into(), Value::Object(Map::new()));
        }
        let Some(Value::Object(apps)) = entry.get_mut("apps") else {
            return Err("KeyError: 'apps'".to_string()); // INFALLIBLE: ensured above
        };
        let app_key = appid.to_string();
        if apps
            .get(&app_key)
            .is_some_and(|v| py_str(&decode(v)) == "1")
        {
            return Ok(json!({"action": "return", "value": true}));
        }
        apps.insert(app_key, Value::String("1".into()));
    }
    let content = dumps(Value::Object(data))?;
    Ok(
        json!({"action": "write", "content": content, "added_note": added_note,
        "registered_note": format!("registered app {appid} in library {wanted}")}),
    )
}

// -------------------------------------------------------------- last_owner

fn is_steamid64(candidate: &str) -> bool {
    let chars: Vec<char> = candidate.chars().collect();
    chars.len() == 17
        && chars[..7].iter().copied().eq("7656119".chars())
        && chars[7..].iter().all(|&c| nd_value(c).is_some())
}

fn walk_owner(node: &Py) -> Result<Option<String>, String> {
    let Some(entries) = node.as_dict() else {
        return Ok(None);
    };
    for (key, value) in entries {
        let name = py_lower(&py_str(key));
        if ["accountid", "accountid64", "steamid64"].contains(&name.as_str()) {
            let candidate = py_strip(&py_str(value)).to_string();
            if is_steamid64(&candidate) {
                return Ok(Some(candidate));
            }
            if candidate.chars().count() == 10 && candidate.chars().all(py_isdigit) {
                let mut account: u64 = 0;
                for c in candidate.chars() {
                    let digit = nd_value(c).ok_or_else(|| int_literal_error(&candidate))?;
                    account = account * 10 + u64::from(digit);
                }
                return Ok(Some((76_561_197_960_265_728u64 + account).to_string()));
            }
        }
        if let Some(found) = walk_owner(value)? {
            return Ok(Some(found));
        }
    }
    Ok(None)
}

/// Port of `last_owner` (`acf.py:306`) over a prepared parse outcome.
pub fn last_owner(outcome: Value) -> Result<String, String> {
    let parsed = decode(outcome.get("tree").unwrap_or(&Value::Null));
    if parsed.as_dict().is_none() {
        return Ok("0".to_string());
    }
    Ok(walk_owner(&parsed)?.unwrap_or_else(|| "0".to_string()))
}

// ------------------------------------------------------------ emit_library

fn attr_err_raw(value: &Value, attr: &str) -> String {
    let typ = match object_attrs(value) {
        Some((class, _)) => class,
        None => decode(value).typ(),
    };
    format!("AttributeError: '{typ}' object has no attribute '{attr}'")
}

fn to_i64(value: &Py) -> Result<i64, String> {
    py_int(value)?
        .parse::<i64>()
        .map_err(|_| OVERFLOW.to_string())
}

fn object_attrs(value: &Value) -> Option<(String, &Map<String, Value>)> {
    let Value::Object(o) = value else { return None };
    if o.len() != 2 {
        return None;
    }
    match (o.get("$object"), o.get("attrs")) {
        (Some(Value::String(class)), Some(Value::Object(attrs))) => Some((class.clone(), attrs)),
        _ => None,
    }
}

/// Port of `emit_library` (`acf.py:349`).
pub fn emit_library(
    plan: Value,
    dest: PathBuf,
    library: Value,
    steam_root: Value,
) -> Result<Value, String> {
    let _ = dest;
    let Some((class, attrs)) = object_attrs(&plan) else {
        return Err(attr_err_raw(&plan, "fetchable"));
    };
    if class != "Plan" {
        return Err(attr_err_raw(&plan, "fetchable"));
    }
    let plan_attr = |name: &str| {
        attrs
            .get(name)
            .ok_or_else(|| format!("AttributeError: 'Plan' object has no attribute '{name}'"))
    };
    let depots_value = plan_attr("depots")?;
    let Value::Array(depot_list) = depots_value else {
        return Err(format!(
            "TypeError: '{}' object is not iterable",
            decode(depots_value).typ()
        ));
    };
    let mut fetchable: Vec<(&Value, &Value, &Value)> = Vec::new();
    for depot in depot_list {
        let Some((depot_class, depot_attrs)) = object_attrs(depot) else {
            return Err(attr_err_raw(depot, "fetchable"));
        };
        if depot_class != "DepotPlan" {
            return Err(attr_err_raw(depot, "fetchable"));
        }
        let depot_attr = |name: &str| {
            depot_attrs.get(name).ok_or_else(|| {
                format!("AttributeError: 'DepotPlan' object has no attribute '{name}'")
            })
        };
        let skipped = depot_attr("skipped")?;
        let manifest = depot_attr("manifest_id")?;
        if !decode(skipped).truthy() && py_gt_zero(&decode(manifest))? {
            fetchable.push((
                depot_attr("depot_id")?,
                manifest,
                depot_attr("size_on_disk")?,
            ));
        }
    }
    let appid_value = decode(plan_attr("appid")?);
    let name_value = decode(plan_attr("name")?);
    let install_value = decode(plan_attr("installdir")?);
    let mut total: i64 = 0;
    let mut depots: Vec<Value> = Vec::new();
    for (depot_id, manifest_id, size_on_disk) in fetchable {
        total = total
            .checked_add(to_i64(&decode(size_on_disk))?)
            .ok_or_else(|| OVERFLOW.to_string())?;
        depots.push(json!([
            to_i64(&decode(depot_id))?,
            to_i64(&decode(manifest_id))?
        ]));
    }
    let library_py = decode(&library);
    let steam_py = decode(&steam_root);
    let chosen = if library_py.truthy() {
        library_py
    } else {
        steam_py
    };
    let hint = match &chosen {
        Py::Str(text) => py_strip(text).to_string(),
        other => return Err(attr_err(other, "strip")),
    };
    let roots = library_roots(hint)?;
    let library_path = roots
        .first()
        .cloned()
        .unwrap_or_else(|| PathBuf::from(expanduser(DEFAULT_STEAM)));
    let text = |v: &Py| if v.truthy() { py_str(v) } else { String::new() };
    Ok(
        json!({"appid": to_i64(&appid_value)?, "name": text(&name_value),
        "installdir": text(&install_value), "total_size": total, "depots": depots,
        "library_path": library_path.to_string_lossy()}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dumps_build_and_paths() {
        let tree = json!({"a": true, "g": [1, 2], "k": 1e20, "l": -0.0, "n": {"x": {"y": "z"}}});
        let out = dumps(tree).expect("dumps");
        assert!(
            out.contains("\"a\"\t\t\"1\"\n")
                && out.contains("\"k\"\t\t\"1e+20\"\n")
                && out.contains("\"l\"\t\t\"\"\n")
        );
        assert!(out.contains("\"n\"\n{\n\t\"x\"\n\t{\n\t\t\"y\"\t\t\"z\"\n\t}\n}\n"));
        assert!(dumps(json!(null)).is_err() && dumps(json!([])).is_err());
        let body = build_acf(
            440,
            "He said \"hi\"".into(),
            "Dir".into(),
            "".into(),
            json!({"10": 2, "2": 1}),
            42,
            "".into(),
        )
        .expect("body");
        let app = &body["AppState"];
        assert_eq!(app["name"], "He said \\\"hi\\\"");
        assert_eq!(app["InstalledDepots"]["10"]["manifest"], "2");
        assert_eq!(app["LastOwner"], "0");
        assert_eq!(
            acf_path(PathBuf::from("lib"), 440).unwrap(),
            PathBuf::from("lib/steamapps/appmanifest_440.acf")
        );
        assert_eq!(
            libraryfolders_path(PathBuf::from("root")).unwrap(),
            PathBuf::from("root/steamapps/libraryfolders.vdf")
        );
    }

    #[test]
    fn numbers_owner_ensure_guard() {
        assert_eq!(int_from_literal(" 12 ").unwrap(), "12");
        assert_eq!(int_from_literal("-0012").unwrap(), "-12");
        assert_eq!(int_from_literal("٤٢").unwrap(), "42");
        assert!(int_from_literal("²").unwrap_err().contains("base 10"));
        assert!(int_from_literal("1__0").is_err());
        assert!(
            py_isdigit('²')
                && !py_isdigit('½')
                && nd_value('٢').is_some()
                && nd_value('²').is_none()
        );
        assert_eq!(
            last_owner(json!({"tree": {"AccountID": "1234567890"}})).unwrap(),
            "76561199194833618"
        );
        assert_eq!(
            last_owner(json!({"tree": {"AccountID": "76561198012345678"}})).unwrap(),
            "76561198012345678"
        );
        assert_eq!(last_owner(json!({"tree": "not a dict"})).unwrap(), "0");
        assert!(write_acf_guard(&json!({"1": 0, "2": 0})).unwrap().is_some());
        assert!(write_acf_guard(&json!({"1": 0, "2": 5})).unwrap().is_none());
        assert!(
            write_acf_guard(&json!(["a"]))
                .unwrap_err()
                .contains("values")
        );
        let tree = json!({"libraryfolders": {"0": {"path": "L", "apps": {"440": "1"}}}});
        assert_eq!(
            ensure_library_has_app("L".into(), 440, tree.clone()).unwrap()["action"],
            "return"
        );
        let next = ensure_library_has_app("L".into(), 441, tree).unwrap();
        assert!(
            next["content"]
                .as_str()
                .unwrap()
                .contains("\"441\"\t\t\"1\"")
        );
    }
}
