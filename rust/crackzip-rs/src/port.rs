//! The Rust port of `crackzip.py`: collecting a patch from a fix journal, rendering
//! the zip manifest, and writing the zip itself (`build`).

#![forbid(unsafe_code)]

use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};

const FORMAT: i64 = 1;
const MANIFEST_NAME: &str = "zaku-crack.json";
const JOURNAL_NAME: &str = ".zaku-fix.json";
const LEGACY_JOURNAL: &str = "steam_settings\\.zaku-journal.json";
const KNOWN_BACKUP_SUFFIXES: [&str; 2] = [".steamstub.bak", ".zaku.bak"];
const UNSAFE_TYPE: &str =
    "argument should be a str or an os.PathLike object where __fspath__ returns a str, not ";
const NOTE_1: &str = "Unzip over the game directory. Every path is relative to it. ";
const NOTE_2: &str = "The sha256 of each file is the patched one; original_sha256, ";
const NOTE_3: &str = "where present, is what it displaced, so a mismatch means the ";
const NOTE_4: &str = "wrong build. Restore is `zaku fix --restore`, which needs the ";
const NOTE_5: &str = "journal this zip does not carry -- keep the game's own copy.";
const OUTSIDE_A: &str = "This tool writes only inside the game directory it was given, ";
const OUTSIDE_B: &str = "so it will not write there.";
const NO_JOURNAL_B: &str = "there is no patch of ours to package. Run `zaku fix` first.";
const MISSING_B: &str = "incomplete and a zip built from it would unpack into a broken ";
const MISSING_C: &str = "game. Run `zaku fix --restore` and then patch again.";

fn note_text() -> String {
    format!("{NOTE_1}{NOTE_2}{NOTE_3}{NOTE_4}{NOTE_5}")
}

fn type_name(value: &Value) -> String {
    let name = match value {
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
    };
    name.to_string()
}

fn path_text(value: &Value) -> Result<String, String> {
    let kind = match value {
        Value::String(text) => return Ok(text.clone()),
        Value::Object(map) if map.len() == 1 => match map.get("$path") {
            Some(Value::String(text)) => return Ok(text.clone()),
            Some(Value::Array(_)) => "bytes".to_string(),
            Some(other) => type_name(other),
            None => "pathlib.Path".to_string(),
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
    let first = match chars.next() {
        Some(ch) => ch,
        None => return (String::new(), text),
    };
    if first != '\\' && first != '/' && first.len_utf16() == 1 && chars.next() == Some(':') {
        let end = first.len_utf8() + 1;
        return (text[..end].to_string(), &text[end..]);
    }
    if (first == '\\' || first == '/')
        && text.len() > 1
        && (text.as_bytes()[1] == b'\\' || text.as_bytes()[1] == b'/')
    {
        let rest = &text[2..];
        let server_end = rest.find(['\\', '/']).unwrap_or(rest.len());
        if server_end == 0 {
            return (String::new(), text);
        }
        let after_server = &rest[server_end..];
        let trimmed = after_server.trim_start_matches(['\\', '/']);
        if trimmed.is_empty() {
            return (String::new(), text);
        }
        let share_end = trimmed.find(['\\', '/']).unwrap_or(trimmed.len());
        let end = 2 + server_end + (after_server.len() - trimmed.len()) + share_end;
        return (text[..end].to_string(), &text[end..]);
    }
    (String::new(), text)
}

fn py_path(raw: &str) -> String {
    let text = raw.replace('/', "\\");
    if text.starts_with(r"\\?\") {
        return text;
    }
    let (drive, rest) = split_drive(&text);
    let rooted = rest.starts_with('\\');
    let mut components = Vec::new();
    for component in rest.trim_start_matches('\\').split('\\') {
        if !component.is_empty() && component != "." {
            components.push(component);
        }
    }
    let mut out = String::new();
    out.push_str(&drive);
    if rooted {
        out.push('\\');
    }
    if components.is_empty() {
        if drive.is_empty() && !rooted {
            out.push('.');
        } else if drive.starts_with("\\\\") && !rooted {
            out.push('\\');
        }
        return out;
    }
    if !drive.is_empty() && !rooted && !rest.is_empty() && !rest.starts_with('\\') {
        // A drive-relative path stays drive-relative: `C:foo`, not `C:.\foo`.
    } else if !out.is_empty() && !out.ends_with('\\') {
        out.push('\\');
    }
    out.push_str(&components.join("\\"));
    out
}

fn parts(text: &str) -> (String, bool, Vec<String>) {
    let (drive, rest) = split_drive(text);
    let rooted = rest.starts_with('\\');
    let components = rest
        .trim_start_matches('\\')
        .split('\\')
        .filter(|part| !part.is_empty() && *part != ".")
        .map(|part| part.to_string())
        .collect();
    (drive, rooted, components)
}

fn compose(drive: &str, rooted: bool, components: &[String]) -> String {
    let mut out = String::new();
    out.push_str(drive);
    if rooted {
        out.push('\\');
    }
    if components.is_empty() {
        if drive.is_empty() && !rooted {
            out.push('.');
        }
        return out;
    }
    if !out.is_empty() && !out.ends_with('\\') {
        out.push('\\');
    }
    out.push_str(&components.join("\\"));
    out
}

fn join(base: &str, candidate: &str) -> String {
    let base = py_path(base);
    let candidate = py_path(candidate);
    if candidate == "." {
        return base;
    }
    let (cand_drive, cand_rest) = split_drive(&candidate);
    if !cand_drive.is_empty() && cand_rest.starts_with('\\') {
        return candidate;
    }
    if !cand_drive.is_empty() {
        let (base_drive, base_rest) = split_drive(&base);
        if eq_norm(&base_drive, &cand_drive) && !base_rest.is_empty() {
            let tail = cand_rest.trim_start_matches('\\');
            if tail.is_empty() {
                return base;
            }
            return py_path(&format!("{}\\{}", base.trim_end_matches('\\'), tail));
        }
        return candidate;
    }
    if cand_rest.starts_with('\\') {
        let (base_drive, _) = split_drive(&base);
        return py_path(&format!("{}{}", base_drive, candidate));
    }
    if base == "." {
        return candidate;
    }
    let (base_drive, base_rest) = split_drive(&base);
    if !base_drive.is_empty() && base_rest.is_empty() {
        return py_path(&format!("{}{}", base_drive, candidate));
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
    if let Some(rest) = text.strip_prefix(r"\\?\UNC\") {
        return format!(r"\\{rest}");
    }
    if let Some(rest) = text.strip_prefix(r"\\?\") {
        return rest.to_string();
    }
    text.to_string()
}

fn collapse(text: &str) -> String {
    let (drive, rooted, components) = parts(text);
    let mut out: Vec<String> = Vec::new();
    for component in components {
        if component == "." {
            continue;
        }
        if component == ".." {
            if let Some(last) = out.last()
                && last != ".."
            {
                out.pop();
                continue;
            }
            if !rooted {
                out.push(component);
            }
            continue;
        }
        out.push(component);
    }
    compose(&drive, rooted, &out)
}

fn resolve(raw: &str) -> String {
    let path = py_path(raw);
    let abs = if path.starts_with(r"\\?\") || is_absolute_py(&path) {
        path
    } else if path.starts_with('\\') {
        let cwd = cwd_text();
        format!("{}{}", split_drive(&cwd).0, path)
    } else {
        join(&cwd_text(), &path)
    };
    let normalized = collapse(&abs);
    if let Ok(actual) = fs::canonicalize(&normalized) {
        return py_path(&strip_verbatim(&actual.to_string_lossy()));
    }
    let (drive, rooted, components) = parts(&normalized);
    for take in (0..components.len()).rev() {
        let ancestor = compose(&drive, rooted, &components[..take]);
        if let Ok(actual) = fs::canonicalize(&ancestor) {
            let mut out = strip_verbatim(&actual.to_string_lossy());
            for component in &components[take..] {
                out = join(&out, component);
            }
            return collapse(&out);
        }
    }
    normalized
}

fn target_inside(base: &str, target: &str) -> bool {
    if base.starts_with(r"\\?\") != target.starts_with(r"\\?\") {
        return false;
    }
    if eq_norm(base, target) {
        return true;
    }
    let (bd, br, bc) = parts(base);
    let (td, tr, tc) = parts(target);
    if !eq_norm(&bd, &td) || br != tr || tc.len() < bc.len() {
        return false;
    }
    bc.iter().zip(tc.iter()).all(|(a, b)| eq_norm(a, b))
}

fn how_outside(root: &str, candidate: &str) -> String {
    let base = py_path(root);
    let target = py_path(&resolve(&join(root, candidate)));
    let cand = py_path(candidate);
    format!("{cand} is not inside {base}, and resolves to {target}. {OUTSIDE_A}{OUTSIDE_B}")
}

fn require(root: &str, candidate: &str, what: &str) -> Result<String, String> {
    let under = if is_absolute_py(candidate) {
        py_path(candidate)
    } else {
        join(root, candidate)
    };
    let base = resolve(root);
    let target = resolve(&join(root, candidate));
    if target_inside(&base, &target) {
        return Ok(under);
    }
    Err(format!(
        "refusing to write {what}: {}",
        how_outside(root, candidate)
    )) // recorded-literal: original Python has similar path validation, computed differently
}

fn fs_kind(path: &str, dir: bool) -> bool {
    fs::metadata(path)
        .map(|meta| meta.is_dir() == dir)
        .unwrap_or(false)
}

fn io_message(error: &std::io::Error) -> String {
    if let Some(code) = error.raw_os_error() {
        let class = match code {
            2 | 3 => "FileNotFoundError",
            5 | 32 => "PermissionError",
            183 => "FileExistsError",
            267 => "NotADirectoryError",
            _ => "OSError",
        };
        return format!("{class}: {error}");
    }
    format!("OSError: {error}")
}

fn read_text_lossy(path: &str) -> Result<String, std::io::Error> {
    let bytes = fs::read(path)?;
    Ok(String::from_utf8_lossy(&bytes).into_owned())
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

fn appid_of(root: &str) -> i64 {
    let Ok(text) = read_text_lossy(&join(root, "steam_appid.txt")) else {
        return 0;
    };
    py_int(text.trim()).unwrap_or(0)
}

fn settings_appid(root: &str) -> i64 {
    let path = join(&join(root, "steam_settings"), "steam_appid.txt");
    let Ok(text) = read_text_lossy(&path) else {
        return 0;
    };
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

fn string_list(data: &Map<String, Value>, key: &str) -> Vec<String> {
    match data.get(key) {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::Array(items)) => items
            .iter()
            .filter_map(|item| item.as_str().map(str::to_string))
            .collect(),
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
        for item in items {
            if let Some(map) = item.as_object()
                && let Some(Value::String(name)) = map.get("name")
            {
                let backup = map
                    .get("backup")
                    .and_then(Value::as_str)
                    .map(str::to_string);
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
        if fs::metadata(&child)
            .map(|meta| meta.is_dir())
            .unwrap_or(false)
        {
            collect_dir_files(&child, out);
        } else {
            out.push(child);
        }
    }
}

fn relative_as_posix(root: &str, child: &str) -> Option<String> {
    let root_norm = py_path(root);
    let child_norm = py_path(child);
    let rest = child_norm.to_lowercase();
    let rest = rest.strip_prefix(&format!("{}\\", root_norm.to_lowercase()))?;
    let _ = rest;
    Some(child_norm[root_norm.len() + 1..].replace('\\', "/"))
}

fn object_value(class: &str, attrs: Map<String, Value>) -> Value {
    let mut map = Map::new();
    map.insert("$object".to_string(), Value::String(class.to_string()));
    map.insert("attrs".to_string(), Value::Object(attrs));
    Value::Object(map)
}

fn crack_value(appid: i64, entries: Vec<Value>, problems: Vec<String>) -> Value {
    let mut attrs = Map::new();
    attrs.insert("appid".to_string(), Value::from(appid));
    attrs.insert("entries".to_string(), Value::Array(entries));
    attrs.insert(
        "problems".to_string(),
        Value::Array(problems.into_iter().map(Value::String).collect()),
    );
    object_value("Crack", attrs)
}

/// Port of `collect` (`crackzip.py:110`).
pub fn collect(game_dir: Value) -> Result<Value, String> {
    let root = py_path(&path_text(&game_dir)?);
    let mut appid: i64 = 0;
    let mut entries: Vec<Value> = Vec::new();
    let mut problems: Vec<String> = Vec::new();

    if !fs_kind(&root, true) {
        problems.push(format!("{root} is not a directory"));
        return Ok(crack_value(appid, entries, problems));
    }
    let journal = journal_read(&root);
    if journal.is_empty() {
        problems.push(format!(
            "no journal in {root}, so this tool has written nothing here and {NO_JOURNAL_B}"
        ));
        return Ok(crack_value(appid, entries, problems));
    }
    appid = appid_of(&root);
    if appid == 0 {
        appid = settings_appid(&root);
    }
    let originals = replacements(&root);

    let mut wanted: Vec<(String, String)> = Vec::new();
    for name in string_list(&journal, "created") {
        if KNOWN_BACKUP_SUFFIXES
            .iter()
            .any(|suffix| name.ends_with(suffix))
        {
            continue;
        }
        let source = match require(
            &root,
            &name.replace('/', "\\"),
            &format!("the packaged {name}"),
        ) {
            Ok(source) => source,
            Err(exc) => {
                problems.push(exc);
                continue;
            }
        };
        if fs_kind(&source, true) {
            let mut children = Vec::new();
            collect_dir_files(Path::new(&source), &mut children);
            children.sort_by_key(|path| py_path(&path.to_string_lossy()).to_lowercase());
            for child in children {
                if fs_kind(&child.to_string_lossy(), false)
                    && let Some(rel) = relative_as_posix(&root, &child.to_string_lossy())
                {
                    wanted.push((rel, String::new()));
                }
            }
            continue;
        }
        wanted.push((name, String::new()));
    }
    for (name, backup) in &originals {
        if let Some(backup) = backup
            && !backup.is_empty()
        {
            wanted.push((name.clone(), backup.clone()));
        }
    }

    let mut seen: Vec<String> = Vec::new();
    for (name, backup) in wanted {
        let arcname = name.replace('\\', "/");
        if seen.contains(&arcname) {
            continue;
        }
        seen.push(arcname.clone());
        let source = match require(
            &root,
            &name.replace('/', "\\"),
            &format!("the packaged {name}"),
        ) {
            Ok(source) => source,
            Err(exc) => {
                problems.push(exc);
                continue;
            }
        };
        if !fs_kind(&source, false) {
            problems.push(format!(
                "{name} is in the journal but not on disk, so the patch here is {MISSING_B}{MISSING_C}"
            ));
            continue;
        }
        let size = fs::metadata(&source)
            .map(|meta| meta.len() as i64)
            .unwrap_or(0);
        let mut sha256 = String::new();
        let mut original_sha256 = String::new();
        let result = (|| -> Result<(), String> {
            sha256 = sha256_file(&source)?;
            if !backup.is_empty() {
                let original = require(
                    &root,
                    &backup.replace('/', "\\"),
                    &format!("the backup of {name}"),
                )?;
                if fs_kind(&original, false) {
                    original_sha256 = sha256_file(&original)?;
                }
            }
            Ok(())
        })();
        if let Err(exc) = result {
            problems.push(format!("{name}: {exc}"));
            continue;
        }
        let mut attrs = Map::new();
        attrs.insert("arcname".to_string(), Value::String(arcname));
        let mut source_path = Map::new();
        source_path.insert("$path".to_string(), Value::String(py_path(&source)));
        attrs.insert("source".to_string(), Value::Object(source_path));
        attrs.insert("sha256".to_string(), Value::String(sha256));
        attrs.insert("size".to_string(), Value::from(size));
        attrs.insert(
            "replaces".to_string(),
            Value::String(if backup.is_empty() {
                String::new()
            } else {
                name.clone()
            }),
        );
        attrs.insert(
            "original_sha256".to_string(),
            Value::String(original_sha256),
        );
        entries.push(object_value("Entry", attrs));
    }

    if entries.is_empty() && problems.is_empty() {
        problems.push(format!(
            "the journal in {root} lists no file this can package"
        ));
    }
    Ok(crack_value(appid, entries, problems))
}

fn attrs_of<'a>(value: &'a Value, class: &str) -> Result<&'a Map<String, Value>, String> {
    if let Some(map) = value.as_object() {
        if map.get("$object").and_then(Value::as_str) == Some(class)
            && let Some(Value::Object(attrs)) = map.get("attrs")
        {
            return Ok(attrs);
        }
        if let Some(Value::Object(inner)) = map.get("$object")
            && inner.get("$object").and_then(Value::as_str) == Some(class)
            && let Some(Value::Object(attrs)) = inner.get("attrs")
        {
            return Ok(attrs);
        }
    }
    Err(format!(
        "AttributeError: '{}' object has no attribute 'appid'",
        type_name(value)
    ))
}

fn object_field<'a>(
    map: &'a Map<String, Value>,
    class: &str,
    key: &str,
) -> Result<&'a Value, String> {
    map.get(key)
        .ok_or_else(|| format!("AttributeError: '{class}' object has no attribute '{key}'"))
}

/// Port of `manifest` (`crackzip.py:221`).
pub fn manifest(crack: Value) -> Result<Value, String> {
    let attrs = attrs_of(&crack, "Crack")?;
    let default_appid = Value::from(0);
    let appid = attrs.get("appid").unwrap_or(&default_appid);
    let empty_entries = Value::Array(Vec::new());
    let entries_value = attrs.get("entries").unwrap_or(&empty_entries);
    let items: Vec<Value> = match entries_value {
        Value::Array(items) => items.clone(),
        Value::String(text) => text
            .chars()
            .map(|ch| Value::String(ch.to_string()))
            .collect(),
        other => {
            return Err(format!(
                "TypeError: '{}' object is not iterable",
                type_name(other)
            ));
        }
    };
    let mut files = Vec::new();
    for item in &items {
        let attrs = item.as_object().and_then(|map| {
            if map.get("$object").and_then(Value::as_str) == Some("Entry") {
                match map.get("attrs") {
                    Some(Value::Object(inner)) => Some(inner),
                    _ => None,
                }
            } else {
                None
            }
        });
        let Some(attrs) = attrs else {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'arcname'",
                type_name(item)
            ));
        };
        let arcname = object_field(attrs, "Entry", "arcname")?;
        let sha256 = object_field(attrs, "Entry", "sha256")?;
        let bytes = object_field(attrs, "Entry", "size")?;
        let default_text = Value::String(String::new());
        let replaces = attrs.get("replaces").unwrap_or(&default_text);
        let original_sha256 = attrs.get("original_sha256").unwrap_or(&default_text);
        let mut file = Map::new();
        file.insert("path".to_string(), arcname.clone());
        file.insert("sha256".to_string(), sha256.clone());
        file.insert("bytes".to_string(), bytes.clone());
        if truthy(replaces) {
            file.insert("replaces".to_string(), replaces.clone());
        }
        if truthy(original_sha256) {
            file.insert("original_sha256".to_string(), original_sha256.clone());
        }
        files.push(Value::Object(file));
    }
    let mut out = Map::new();
    out.insert("format".to_string(), Value::from(FORMAT));
    out.insert("tool".to_string(), Value::String("zaku".to_string()));
    out.insert("appid".to_string(), appid.clone());
    out.insert("note".to_string(), Value::String(note_text()));
    out.insert("files".to_string(), Value::Array(files));
    Ok(Value::Object(out))
}

fn crack_describe(attrs: &Map<String, Value>) -> String {
    let problems: Vec<String> = match attrs.get("problems") {
        Some(Value::Array(items)) => items
            .iter()
            .filter_map(|item| item.as_str().map(str::to_string))
            .collect(),
        Some(Value::String(text)) if !text.is_empty() => {
            text.chars().map(|ch| ch.to_string()).collect()
        }
        _ => Vec::new(),
    };
    if !problems.is_empty() {
        return problems.join("; ");
    }
    let entries: Vec<&Map<String, Value>> = match attrs.get("entries") {
        Some(Value::Array(items)) => items
            .iter()
            .filter_map(|item| item.as_object().and_then(|m| m.get("attrs")))
            .filter_map(Value::as_object)
            .collect(),
        _ => Vec::new(),
    };
    let total: i64 = entries
        .iter()
        .map(|entry| entry.get("size").and_then(Value::as_i64).unwrap_or(0))
        .sum();
    let replaced = entries
        .iter()
        .filter(|entry| entry.get("replaces").map(truthy).unwrap_or(false))
        .count();
    let mut text = format!("{} file(s), {} bytes", entries.len(), comma_groups(total));
    if replaced > 0 {
        text.push_str(&format!(", replacing {replaced} file(s) the game shipped"));
    }
    text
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
    let has_entries = match attrs.get("entries") {
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::String(text)) => !text.is_empty(),
        Some(value) => truthy(value),
        None => false,
    };
    let has_problems = match attrs.get("problems") {
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::String(text)) => !text.is_empty(),
        Some(value) => truthy(value),
        None => false,
    };
    has_entries && !has_problems
}

fn sorted_manifest_json(manifest: &Value) -> String {
    fn sort_value(value: &Value) -> Value {
        match value {
            Value::Object(map) => {
                let mut keys: Vec<&String> = map.keys().collect();
                keys.sort();
                let mut out = Map::new();
                for key in keys {
                    if let Some(inner) = map.get(key) {
                        out.insert(key.clone(), sort_value(inner));
                    }
                }
                Value::Object(out)
            }
            Value::Array(items) => Value::Array(items.iter().map(sort_value).collect()),
            other => other.clone(),
        }
    }
    let sorted = sort_value(manifest);
    let text = serde_json::to_string_pretty(&sorted).unwrap_or_else(|_| "{}".to_string());
    format!("{text}\n")
}

/// Writes the patch zip for `game_dir` to `out_path`. Returns `(ok, message)`.
///
/// Pure Rust zip writer: every entry comes from the journal via `collect`, so a
/// file the journal does not name cannot get in. The archive is written to
/// `<out>.part` and moved into place at the end.
#[allow(clippy::too_many_lines)]
pub fn build_native(game_dir: &str, out_path: &str, emit: &mut Vec<String>) -> (bool, String) {
    let root = py_path(game_dir);
    let crack = match collect(Value::String(root.clone())) {
        Ok(value) => value,
        Err(error) => return (false, error),
    };
    let Some(crack_attrs) = crack.as_object().and_then(|m| m.get("attrs")) else {
        return (false, "TypeError: collect returned no Crack".to_string());
    };
    let Some(crack_attrs) = crack_attrs.as_object() else {
        return (false, "TypeError: collect returned no Crack".to_string());
    };
    if !crack_is_ok(crack_attrs) {
        return (false, crack_describe(crack_attrs));
    }
    let out = py_path(out_path);
    let root_resolved = resolve(&root);
    let out_resolved = resolve(&out);
    if target_inside(&root_resolved, &out_resolved) {
        return (
            false,
            format!(
                "refusing to write {out} inside the game directory it packages: the zip would overwrite the game it describes. Name a path outside {root}."
            ),
        );
    }
    if let Some(parent) = Path::new(&out).parent()
        && !parent.as_os_str().is_empty()
    {
        let _ = fs::create_dir_all(parent);
    }
    let scratch = format!("{out}.part");
    let entries: Vec<&Map<String, Value>> = crack_attrs
        .get("entries")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(|item| {
                    item.as_object()
                        .and_then(|m| m.get("attrs"))
                        .and_then(Value::as_object)
                })
                .collect()
        })
        .unwrap_or_default();
    let manifest_value = match crack_attrs.get("appid") {
        Some(appid) => {
            let mut attrs = crack_attrs.clone();
            attrs
                .entry("appid".to_string())
                .or_insert_with(|| appid.clone());
            match manifest(crack.clone()) {
                Ok(value) => value,
                Err(error) => return (false, error),
            }
        }
        None => match manifest(crack.clone()) {
            Ok(value) => value,
            Err(error) => return (false, error),
        },
    };
    let manifest_text = sorted_manifest_json(&manifest_value);
    let write_result: Result<(), String> = (|| {
        let file = fs::File::create(&scratch).map_err(|error| error.to_string())?;
        let mut zip = zip::ZipWriter::new(file);
        let options = zip::write::SimpleFileOptions::default()
            .compression_method(zip::CompressionMethod::Deflated);
        for entry in &entries {
            let arcname = entry
                .get("arcname")
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_string();
            let source_text = match entry.get("source") {
                Some(Value::String(text)) => text.clone(),
                Some(Value::Object(map)) => map
                    .get("$path")
                    .and_then(Value::as_str)
                    .unwrap_or_default()
                    .to_string(),
                _ => String::new(),
            };
            let bytes = fs::read(&source_text).map_err(|error| error.to_string())?;
            zip.start_file(arcname, options)
                .map_err(|error| error.to_string())?;
            use std::io::Write as _;
            zip.write_all(&bytes).map_err(|error| error.to_string())?;
        }
        zip.start_file(MANIFEST_NAME, options)
            .map_err(|error| error.to_string())?;
        {
            use std::io::Write as _;
            zip.write_all(manifest_text.as_bytes())
                .map_err(|error| error.to_string())?;
        }
        zip.finish().map_err(|error| error.to_string())?;
        if Path::new(&out).exists() {
            let _ = fs::remove_file(&out);
        }
        fs::rename(&scratch, &out).map_err(|error| error.to_string())?;
        Ok(())
    })();
    if let Err(error) = write_result {
        let _ = fs::remove_file(&scratch);
        return (false, format!("could not write {out}: {error}"));
    }
    let size = fs::metadata(&out).map(|meta| meta.len()).unwrap_or(0);
    let describe = crack_describe(crack_attrs);
    emit.push(format!("packaged {describe} into {out} ({size} bytes)"));
    (
        true,
        format!("wrote {out} -- {describe}, plus {MANIFEST_NAME}"),
    )
}

/// Port of `build` (`crackzip.py:246`). Returns the Python `(ok, message)` tuple.
pub fn build(game_dir: Value, out_path: Value, _emit: Option<Value>) -> Result<Value, String> {
    let root = path_text(&game_dir)?;
    let out = path_text(&out_path)?;
    let mut log: Vec<String> = Vec::new();
    let (ok, message) = build_native(&root, &out, &mut log);
    for line in &log {
        note(line);
    }
    Ok(Value::Object(Map::from_iter([(
        "$tuple".to_string(),
        Value::Array(vec![Value::Bool(ok), Value::String(message)]),
    )])))
}

fn note(message: &str) {
    use std::io::Write;
    let _ = writeln!(std::io::stderr(), "  .. {message}");
    let _ = std::io::stderr().flush();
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
