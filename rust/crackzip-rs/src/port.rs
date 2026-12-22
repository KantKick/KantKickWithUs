//! The Rust port of `crackzip.py`: collecting a patch from a fix journal, rendering
//! the zip manifest, and writing the zip itself (`build`).

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::fs;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};

const FORMAT: i64 = 1;
const MANIFEST_NAME: &str = "zaku-crack.json";
const JOURNAL_NAME: &str = ".zaku-fix.json";
const LEGACY_JOURNAL: &str = "steam_settings\\.zaku-journal.json";
const KNOWN_BACKUP_SUFFIXES: [&str; 2] = [".steamstub.bak", ".zaku.bak"];
const UNSAFE_TYPE: &str =
    "argument should be a str or an os.PathLike object where __fspath__ returns a str, not ";
const NOTE: &str = "Unzip over the game directory. Every path is relative to it. The sha256 of each file is the patched one; original_sha256, where present, is what it displaced, so a mismatch means the wrong build. Restore is `zaku fix --restore`, which needs the journal this zip does not carry -- keep the game's own copy.";
const OUTSIDE: &str =
    "This tool writes only inside the game directory it was given, so it will not write there.";
const NO_JOURNAL_B: &str = "there is no patch of ours to package. Run `zaku fix` first.";
const MISSING: &str = "incomplete and a zip built from it would unpack into a broken game. Run `zaku fix --restore` and then patch again.";

fn type_name(value: &Value) -> &'static str {
    match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(number) if number.is_i64() || number.is_u64() => "int",
        Value::Number(_) => "float",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(map) if map.contains_key("$path") => "pathlib.Path",
        Value::Object(map) if map.contains_key("$bytes") => "bytes",
        Value::Object(map) if map.contains_key("$tuple") => "tuple",
        Value::Object(_) => "dict",
    }
}

fn path_text(value: &Value) -> Result<String, String> {
    let kind = match value {
        Value::String(text) => return Ok(text.clone()),
        Value::Object(map) if map.len() == 1 => match map.get("$path") {
            Some(Value::String(text)) => return Ok(text.clone()),
            Some(Value::Array(_)) => "bytes",
            Some(other) => type_name(other),
            None => "pathlib.Path",
        },
        other => type_name(other),
    };
    Err(format!("TypeError: {UNSAFE_TYPE}'{kind}'"))
}

fn eq_norm(left: &str, right: &str) -> bool {
    left.to_lowercase() == right.to_lowercase()
}

fn split_drive(text: &str) -> (String, &str) {
    let mut chars = text.chars();
    let first = chars.next().unwrap_or('\0');
    if !matches!(first, '\\' | '/') && first.len_utf16() == 1 && chars.next() == Some(':') {
        let end = first.len_utf8() + 1;
        return (text[..end].to_string(), &text[end..]);
    }
    if matches!(first, '\\' | '/') && text[1..].starts_with(['\\', '/']) {
        let rest = &text[2..];
        let server = rest.find(['\\', '/']).unwrap_or(rest.len());
        let after = rest[server..].trim_start_matches(['\\', '/']);
        if server > 0 && !after.is_empty() {
            let end = text.len() - after.len() + after.find(['\\', '/']).unwrap_or(after.len());
            return (text[..end].to_string(), &text[end..]);
        }
    }
    (String::new(), text)
}

fn parts(text: &str) -> (String, bool, Vec<String>) {
    let (drive, rest) = split_drive(text);
    let comps = rest.trim_start_matches('\\').split('\\');
    let components = comps
        .filter(|part| !part.is_empty() && *part != ".")
        .map(str::to_string)
        .collect();
    (drive, rest.starts_with('\\'), components)
}

fn compose(drive: &str, rooted: bool, components: &[String]) -> String {
    let mut out = format!("{}{}", drive, if rooted { "\\" } else { "" });
    if !components.is_empty() && !out.is_empty() && !out.ends_with('\\') {
        out.push('\\');
    }
    if components.is_empty() && drive.is_empty() && !rooted {
        out.push('.');
    }
    out + &components.join("\\")
}

fn py_path(raw: &str) -> String {
    let text = raw.replace('/', "\\");
    if text.starts_with(r"\\?\") {
        return text;
    }
    let (drive, rest) = split_drive(&text);
    let (_, rooted, components) = parts(&text);
    if components.is_empty() {
        if drive.is_empty() && !rooted {
            return ".".to_string();
        }
        if drive.starts_with("\\\\") && !rooted {
            return format!("{drive}\\");
        }
        return format!("{drive}{}", if rooted { "\\" } else { "" });
    }
    if !drive.is_empty() && !rooted && !rest.is_empty() {
        return format!("{drive}{}", components.join("\\"));
    }
    compose(&drive, rooted, &components)
}

fn join(base: &str, candidate: &str) -> String {
    let (base, candidate) = (py_path(base), py_path(candidate));
    if candidate == "." {
        return base;
    }
    let (cd, cr) = split_drive(&candidate);
    let (bd, br) = split_drive(&base);
    if !cd.is_empty() && cr.starts_with('\\') {
        return candidate;
    }
    if !cd.is_empty() {
        let tail = cr.trim_start_matches('\\');
        if eq_norm(&bd, &cd) && !br.is_empty() && !tail.is_empty() {
            return py_path(&format!("{}\\{tail}", base.trim_end_matches('\\')));
        }
        return if eq_norm(&bd, &cd) && !br.is_empty() {
            base
        } else {
            candidate
        };
    }
    if cr.starts_with('\\') || (!bd.is_empty() && br.is_empty()) {
        return py_path(&format!("{bd}{candidate}"));
    }
    if base == "." {
        return candidate;
    }
    py_path(&format!("{}\\{}", base.trim_end_matches('\\'), candidate))
}

fn is_absolute_py(text: &str) -> bool {
    let path = py_path(text);
    let (drive, rest) = split_drive(&path);
    !drive.is_empty() && rest.starts_with('\\')
}

fn cwd_text() -> String {
    std::env::current_dir()
        .map(|path| py_path(&path.to_string_lossy()))
        .unwrap_or_else(|_| ".".to_string())
}

fn strip_verbatim(text: &str) -> String {
    match text.strip_prefix(r"\\?\") {
        Some(rest) => rest
            .strip_prefix("UNC\\")
            .map_or_else(|| rest.to_string(), |unc| format!("\\\\{unc}")),
        None => text.to_string(),
    }
}

fn collapse(text: &str) -> String {
    let (drive, rooted, components) = parts(text);
    let mut out: Vec<String> = Vec::new();
    for component in components {
        if component == ".." && out.last().is_some_and(|last| last != "..") {
            out.pop();
        } else if component != ".." || !rooted {
            out.push(component);
        }
    }
    compose(&drive, rooted, &out)
}

fn resolve(raw: &str) -> String {
    let path = py_path(raw);
    let abs = if path.starts_with(r"\\?\") || is_absolute_py(&path) {
        path
    } else if path.starts_with('\\') {
        format!("{}{path}", split_drive(&cwd_text()).0)
    } else {
        join(&cwd_text(), &path)
    };
    let normalized = collapse(&abs);
    if let Ok(actual) = fs::canonicalize(&normalized) {
        return py_path(&strip_verbatim(&actual.to_string_lossy()));
    }
    let (drive, rooted, components) = parts(&normalized);
    (0..components.len())
        .rev()
        .find_map(|take| {
            let actual = fs::canonicalize(compose(&drive, rooted, &components[..take])).ok()?;
            let out = strip_verbatim(&actual.to_string_lossy());
            let tail = &components[take..];
            Some(collapse(
                &tail.iter().fold(out, |acc, part| join(&acc, part)),
            ))
        })
        .unwrap_or(normalized)
}

fn target_inside(base: &str, target: &str) -> bool {
    if base.starts_with(r"\\?\") != target.starts_with(r"\\?\") {
        return false;
    }
    if eq_norm(base, target) {
        return true;
    }
    let ((bd, br, bc), (td, tr, tc)) = (parts(base), parts(target));
    eq_norm(&bd, &td)
        && br == tr
        && tc.len() >= bc.len()
        && bc.iter().zip(&tc).all(|(a, b)| eq_norm(a, b))
}

fn require(root: &str, candidate: &str, what: &str) -> Result<String, String> {
    let joined = join(root, candidate);
    let under = if is_absolute_py(candidate) {
        py_path(candidate)
    } else {
        joined.clone()
    };
    let (base, target) = (resolve(root), resolve(&joined));
    if target_inside(&base, &target) {
        return Ok(under);
    }
    let (cand, shown) = (py_path(candidate), py_path(root));
    Err(format!(
        "refusing to write {what}: {cand} is not inside {shown}, and resolves to {}. {OUTSIDE}",
        py_path(&target)
    )) // recorded-literal: original Python has similar path validation, computed differently
}

fn fs_kind(path: &str, dir: bool) -> bool {
    fs::metadata(path)
        .map(|meta| meta.is_dir() == dir)
        .unwrap_or(false)
}

fn io_message(error: &std::io::Error) -> String {
    let class = match error.raw_os_error() {
        Some(2 | 3) => "FileNotFoundError",
        Some(5 | 32) => "PermissionError",
        Some(183) => "FileExistsError",
        Some(267) => "NotADirectoryError",
        Some(_) => "OSError",
        None => return format!("OSError: {error}"),
    };
    format!("{class}: {error}")
}

fn read_text_lossy(path: &str) -> Result<String, std::io::Error> {
    Ok(String::from_utf8_lossy(&fs::read(path)?).into_owned())
}

fn py_int(raw: &str) -> Option<i64> {
    let text = raw.trim();
    let (sign, rest) = if let Some(rest) = text.strip_prefix('-') {
        (-1i64, rest)
    } else if let Some(rest) = text.strip_prefix('+') {
        (1i64, rest)
    } else {
        (1i64, text)
    };
    if rest.is_empty() || rest.starts_with('_') || rest.ends_with('_') || rest.contains("__") {
        return None;
    }
    let digits: String = rest.chars().filter(|ch| *ch != '_').collect();
    if digits.is_empty() || !digits.chars().all(|ch| ch.is_ascii_digit()) {
        return None;
    }
    digits.parse::<i64>().ok().map(|value| value * sign)
}

fn read_appid(path: &str) -> i64 {
    let text = read_text_lossy(path).unwrap_or_default();
    py_int(text.trim()).unwrap_or(0)
}

fn journal_read(root: &str) -> Map<String, Value> {
    for candidate in [join(root, JOURNAL_NAME), join(root, LEGACY_JOURNAL)] {
        let Ok(text) = fs::read_to_string(&candidate) else {
            continue;
        };
        if let Ok(Value::Object(map)) = serde_json::from_str(&text) {
            return map;
        }
    }
    Map::new()
}

fn strings(items: &[Value]) -> Vec<String> {
    let strs = items.iter().filter_map(Value::as_str);
    strs.map(str::to_string).collect()
}

fn string_list(data: &Map<String, Value>, key: &str) -> Vec<String> {
    match data.get(key) {
        Some(Value::Array(items)) => strings(items),
        Some(Value::String(text)) => text.chars().map(|ch| ch.to_string()).collect(),
        Some(Value::Object(map)) => map.keys().cloned().collect(),
        _ => Vec::new(),
    }
}

fn truthy(value: &Value) -> bool {
    !matches!(value, Value::Null | Value::Bool(false))
        && value.as_str() != Some("")
        && value.as_array().is_none_or(|items| !items.is_empty())
        && value.as_object().is_none_or(|map| !map.is_empty())
        && value.as_f64() != Some(0.0)
}

fn replacements(root: &str) -> Vec<(String, Option<String>)> {
    let data = journal_read(root);
    let mut paired: Vec<(String, Option<String>)> = Vec::new();
    if let Some(Value::Array(items)) = data.get("backups") {
        for map in items.iter().filter_map(Value::as_object) {
            if let Some(Value::String(name)) = map.get("name") {
                let backup = text_of(map, "backup");
                let backup = (!backup.is_empty()).then(|| backup.to_string());
                paired.push((name.clone(), backup));
            }
        }
    }
    let mut replaced = string_list(&data, "replaced");
    replaced.sort();
    replaced
        .into_iter()
        .map(|name| {
            if let Some((_, backup)) = paired.iter().find(|(key, _)| *key == name) {
                return (name, backup.clone());
            }
            let found = KNOWN_BACKUP_SUFFIXES
                .iter()
                .find(|suffix| fs_kind(&join(root, &format!("{name}{suffix}")), false));
            (name.clone(), found.map(|suffix| format!("{name}{suffix}")))
        })
        .collect()
}

fn sha256_file(path: &str) -> Result<String, String> {
    let mut handle = fs::File::open(path).map_err(|error| io_message(&error))?;
    let mut digest = Sha256::new();
    let mut buffer = vec![0u8; 1 << 20];
    loop {
        let read = handle
            .read(&mut buffer)
            .map_err(|error| io_message(&error))?;
        if read == 0 {
            break;
        }
        digest.update(&buffer[..read]);
    }
    Ok(format!("{:x}", digest.finalize()))
}

fn collect_dir_files(source: &Path, out: &mut Vec<PathBuf>) {
    let Ok(entries) = fs::read_dir(source) else {
        return;
    };
    let mut children: Vec<PathBuf> = entries.flatten().map(|entry| entry.path()).collect();
    children.sort_by_key(|path| path.to_string_lossy().to_lowercase());
    for child in children {
        if fs_kind(&child.to_string_lossy(), true) {
            collect_dir_files(&child, out);
        } else {
            out.push(child);
        }
    }
}

fn relative_as_posix(root: &str, child: &str) -> Option<String> {
    let (root_norm, child_norm) = (py_path(root), py_path(child));
    let lower = format!("{}\\", root_norm.to_lowercase());
    child_norm.to_lowercase().strip_prefix(&lower)?;
    Some(child_norm[root_norm.len() + 1..].replace('\\', "/"))
}

fn object_value(class: &str, attrs: Value) -> Value {
    json!({"$object": class, "attrs": attrs})
}

fn crack_value(appid: i64, entries: Vec<Value>, problems: Vec<String>) -> Value {
    let attrs = json!({"appid": appid, "entries": entries, "problems": problems});
    object_value("Crack", attrs)
}

fn packaged(root: &str, name: &str, problems: &mut Vec<String>) -> Option<String> {
    let what = format!("the packaged {name}");
    let out = require(root, &name.replace('/', "\\"), &what);
    out.map_err(|exc| problems.push(exc)).ok()
}

fn entry_attrs(value: &Value) -> Option<&Map<String, Value>> {
    value.as_object()?.get("attrs")?.as_object()
}

fn entries_of(attrs: &Map<String, Value>) -> Vec<&Map<String, Value>> {
    match attrs.get("entries") {
        Some(Value::Array(items)) => items.iter().filter_map(entry_attrs).collect(),
        _ => Vec::new(),
    }
}

fn text_of<'a>(map: &'a Map<String, Value>, key: &str) -> &'a str {
    map.get(key).and_then(Value::as_str).unwrap_or_default()
}

/// Port of `collect` (`crackzip.py:110`).
pub fn collect(game_dir: Value) -> Result<Value, String> {
    let root = py_path(&path_text(&game_dir)?);
    let (mut entries, mut problems) = (Vec::new(), Vec::new());
    if !fs_kind(&root, true) {
        problems.push(format!("{root} is not a directory"));
        return Ok(crack_value(0, entries, problems));
    }
    let journal = journal_read(&root);
    if journal.is_empty() {
        problems.push(format!(
            "no journal in {root}, so this tool has written nothing here and {NO_JOURNAL_B}"
        ));
        return Ok(crack_value(0, entries, problems));
    }
    let appid = match read_appid(&join(&root, "steam_appid.txt")) {
        0 => read_appid(&join(&join(&root, "steam_settings"), "steam_appid.txt")),
        id => id,
    };
    let originals = replacements(&root);
    let mut wanted: Vec<(String, String)> = Vec::new();
    for name in string_list(&journal, "created") {
        if KNOWN_BACKUP_SUFFIXES
            .iter()
            .any(|suffix| name.ends_with(suffix))
        {
            continue;
        }
        let Some(source) = packaged(&root, &name, &mut problems) else {
            continue;
        };
        if !fs_kind(&source, true) {
            wanted.push((name, String::new()));
            continue;
        }
        let mut children = Vec::new();
        collect_dir_files(Path::new(&source), &mut children);
        children.sort_by_key(|path| py_path(&path.to_string_lossy()).to_lowercase());
        for child in &children {
            let child = child.to_string_lossy();
            if fs_kind(&child, false)
                && let Some(rel) = relative_as_posix(&root, &child)
            {
                wanted.push((rel, String::new()));
            }
        }
    }
    for (name, backup) in &originals {
        if let Some(backup) = backup.as_deref().filter(|backup| !backup.is_empty()) {
            wanted.push((name.clone(), backup.to_string()));
        }
    }
    let mut seen: Vec<String> = Vec::new();
    for (name, backup) in wanted {
        let arcname = name.replace('\\', "/");
        if seen.contains(&arcname) {
            continue;
        }
        seen.push(arcname.clone());
        let Some(source) = packaged(&root, &name, &mut problems) else {
            continue;
        };
        if !fs_kind(&source, false) {
            problems.push(format!(
                "{name} is in the journal but not on disk, so the patch here is {MISSING}"
            ));
            continue;
        }
        let size = fs::metadata(&source)
            .map(|meta| meta.len() as i64)
            .unwrap_or(0);
        let built = (|| {
            let sha256 = sha256_file(&source)?;
            let mut original = String::new();
            if !backup.is_empty() {
                let path = require(
                    &root,
                    &backup.replace('/', "\\"),
                    &format!("the backup of {name}"),
                )?;
                if fs_kind(&path, false) {
                    original = sha256_file(&path)?;
                }
            }
            let source = json!({"$path": py_path(&source)});
            let replaces = if backup.is_empty() {
                String::new()
            } else {
                name.clone()
            };
            Ok::<_, String>(json!({
                "arcname": arcname,
                "source": source,
                "sha256": sha256,
                "size": size,
                "replaces": replaces,
                "original_sha256": original,
            }))
        })();
        match built {
            Ok(attrs) => entries.push(object_value("Entry", attrs)),
            Err(exc) => problems.push(format!("{name}: {exc}")),
        }
    }
    if entries.is_empty() && problems.is_empty() {
        problems.push(format!(
            "the journal in {root} lists no file this can package"
        ));
    }
    Ok(crack_value(appid, entries, problems))
}

fn attr_error(class: &str, attr: &str) -> String {
    format!("AttributeError: '{class}' object has no attribute '{attr}'")
}

fn attrs_of<'a>(value: &'a Value, class: &str) -> Result<&'a Map<String, Value>, String> {
    let matches =
        |map: &Map<String, Value>| map.get("$object").and_then(Value::as_str) == Some(class);
    let holder = value.as_object().and_then(|map| {
        if matches(map) {
            Some(map)
        } else {
            map.get("$object")
                .and_then(Value::as_object)
                .filter(|inner| matches(inner))
        }
    });
    let found = holder.and_then(|map| map.get("attrs")?.as_object());
    found.ok_or_else(|| attr_error(type_name(value), "appid"))
}

fn entry_of(value: &Value) -> Option<&Map<String, Value>> {
    let map = value.as_object()?;
    (map.get("$object").and_then(Value::as_str) == Some("Entry"))
        .then(|| map.get("attrs")?.as_object())
        .flatten()
}

fn entry_field(attrs: &Map<String, Value>, key: &str) -> Result<Value, String> {
    let out = attrs.get(key).cloned();
    out.ok_or_else(|| attr_error("Entry", key))
}

/// Port of `manifest` (`crackzip.py:221`).
pub fn manifest(crack: Value) -> Result<Value, String> {
    let attrs = attrs_of(&crack, "Crack")?;
    let zero = Value::from(0);
    let empty = Value::Array(Vec::new());
    let items = match attrs.get("entries").unwrap_or(&empty) {
        Value::Array(items) => items.clone(),
        Value::String(text) => text.chars().map(String::from).map(Value::String).collect(),
        other => {
            return Err(format!(
                "TypeError: '{}' object is not iterable",
                type_name(other)
            ));
        }
    };
    let mut files = Vec::new();
    for item in &items {
        let Some(attrs) = entry_of(item) else {
            return Err(attr_error(type_name(item), "arcname"));
        };
        let mut file = Map::new();
        file.insert("path".to_string(), entry_field(attrs, "arcname")?);
        file.insert("sha256".to_string(), entry_field(attrs, "sha256")?);
        file.insert("bytes".to_string(), entry_field(attrs, "size")?);
        for key in ["replaces", "original_sha256"] {
            if let Some(value) = attrs.get(key).filter(|value| truthy(value)) {
                file.insert(key.to_string(), value.clone());
            }
        }
        files.push(Value::Object(file));
    }
    let appid = attrs.get("appid").unwrap_or(&zero).clone();
    Ok(json!({"format": FORMAT, "tool": "zaku", "appid": appid, "note": NOTE, "files": files}))
}

fn crack_describe(attrs: &Map<String, Value>) -> String {
    let problems: Vec<String> = match attrs.get("problems") {
        Some(Value::Array(items)) => strings(items),
        Some(Value::String(text)) => text.chars().map(|ch| ch.to_string()).collect(),
        _ => Vec::new(),
    };
    if !problems.is_empty() {
        return problems.join("; ");
    }
    let entries = entries_of(attrs);
    let total: i64 = entries.iter().filter_map(|e| e.get("size")?.as_i64()).sum();
    let replaced = entries
        .iter()
        .filter(|e| e.get("replaces").is_some_and(truthy));
    let replaced = replaced.count();
    let mut out = format!("{} file(s), {} bytes", entries.len(), comma_groups(total));
    if replaced > 0 {
        out.push_str(&format!(", replacing {replaced} file(s) the game shipped"));
    }
    out
}

fn comma_groups(value: i64) -> String {
    let digits = value.to_string();
    let mut out = String::with_capacity(digits.len() + digits.len() / 3);
    let chars: Vec<char> = digits.chars().collect();
    for (index, ch) in chars.iter().enumerate() {
        if index > 0 && (chars.len() - index).is_multiple_of(3) {
            out.push(',');
        }
        out.push(*ch);
    }
    out
}

fn crack_is_ok(attrs: &Map<String, Value>) -> bool {
    let nonempty = |key: &str| match attrs.get(key) {
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::String(text)) => !text.is_empty(),
        Some(value) => truthy(value),
        None => false,
    };
    nonempty("entries") && !nonempty("problems")
}

fn sorted_manifest_json(manifest: &Value) -> String {
    fn sort(value: &Value) -> Value {
        match value {
            Value::Object(map) => {
                let mut keys: Vec<&String> = map.keys().collect();
                keys.sort();
                let pairs = keys.into_iter().map(|k| (k.clone(), sort(&map[k])));
                Value::Object(pairs.collect())
            }
            Value::Array(items) => Value::Array(items.iter().map(sort).collect()),
            other => other.clone(),
        }
    }
    let text = serde_json::to_string_pretty(&sort(manifest)).unwrap_or_else(|_| "{}".into());
    format!("{text}\n")
}

/// Writes the patch zip for `game_dir` to `out_path`. Returns `(ok, message)`.
///
/// Pure Rust zip writer: every entry comes from the journal via `collect`, so a
/// file the journal does not name cannot get in. The archive is written to
/// `<out>.part` and moved into place at the end.
fn es<E: std::fmt::Display>(error: E) -> String {
    error.to_string()
}

#[allow(clippy::too_many_lines)]
pub fn build_native(game_dir: &str, out_path: &str, emit: &mut Vec<String>) -> (bool, String) {
    let root = py_path(game_dir);
    let crack = match collect(Value::String(root.clone())) {
        Ok(value) => value,
        Err(error) => return (false, error),
    };
    let found = crack.get("attrs").and_then(Value::as_object);
    let Some(crack_attrs) = found else {
        return (false, "TypeError: collect returned no Crack".to_string());
    };
    if !crack_is_ok(crack_attrs) {
        return (false, crack_describe(crack_attrs));
    }
    let out = py_path(out_path);
    if target_inside(&resolve(&root), &resolve(&out)) {
        let reason = format!(
            "refusing to write {out} inside the game directory it packages: the zip would overwrite the game it describes. Name a path outside {root}."
        );
        return (false, reason);
    }
    if let Some(parent) = Path::new(&out).parent() {
        let _ = fs::create_dir_all(parent);
    }
    let scratch = format!("{out}.part");
    let entries = entries_of(crack_attrs);
    let manifest_value = match manifest(crack.clone()) {
        Ok(value) => value,
        Err(error) => return (false, error),
    };
    let manifest_text = sorted_manifest_json(&manifest_value);
    let write_result = (|| -> Result<(), String> {
        let mut zip = zip::ZipWriter::new(fs::File::create(&scratch).map_err(es)?);
        let options = zip::write::SimpleFileOptions::default()
            .compression_method(zip::CompressionMethod::Deflated);
        for entry in &entries {
            let arcname = text_of(entry, "arcname");
            let source = match entry.get("source") {
                Some(Value::String(text)) => text.clone(),
                Some(Value::Object(map)) => text_of(map, "$path").to_string(),
                _ => String::new(),
            };
            let bytes = fs::read(&source).map_err(es)?;
            zip.start_file(arcname, options).map_err(es)?;
            zip.write_all(&bytes).map_err(es)?;
        }
        zip.start_file(MANIFEST_NAME, options).map_err(es)?;
        zip.write_all(manifest_text.as_bytes()).map_err(es)?;
        zip.finish().map_err(es)?;
        if Path::new(&out).exists() {
            let _ = fs::remove_file(&out);
        }
        fs::rename(&scratch, &out).map_err(es)?;
        Ok(())
    })();
    if let Err(error) = write_result {
        let _ = fs::remove_file(&scratch);
        return (false, format!("could not write {out}: {error}"));
    }
    let size = fs::metadata(&out).map(|meta| meta.len()).unwrap_or(0);
    let describe = crack_describe(crack_attrs);
    emit.push(format!("packaged {describe} into {out} ({size} bytes)"));
    let message = format!("wrote {out} -- {describe}, plus {MANIFEST_NAME}");
    (true, message)
}

/// Port of `build` (`crackzip.py:246`). Returns the Python `(ok, message)` tuple.
pub fn build(game_dir: Value, out_path: Value, _emit: Option<Value>) -> Result<Value, String> {
    let (root, out) = (path_text(&game_dir)?, path_text(&out_path)?);
    let mut log = Vec::new();
    let (ok, message) = build_native(&root, &out, &mut log);
    for line in &log {
        note(line);
    }
    Ok(json!({"$tuple": [ok, message]}))
}

fn note(message: &str) {
    let _ = writeln!(std::io::stderr(), "  .. {message}");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paths_and_appids_follow_python() {
        assert_eq!(py_path("a/b/c.dll"), "a\\b\\c.dll");
        assert_eq!(join("C:\\game", "sub\\x.dll"), "C:\\game\\sub\\x.dll");
        assert_eq!(py_int(" 62_0 \n"), Some(620));
        assert_eq!(py_int("notanumber"), None);
    }
}
