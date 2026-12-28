//! Glue for `zaku library`: what this machine has fetched, one fetch per app
//! (`--app` for every fetch of one title, `--paths` to check the folders).

use std::ffi::OsString;
use std::path::Path;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value, json};

use super::common::{banner, error, note, out_line, out_text, py_json, warn};
use super::fix::{show_help, unrecognized, usage_error};

fn human(count: i64) -> String {
    let mut value = count.max(0) as f64;
    for unit in ["B", "KiB", "MiB", "GiB", "TiB"] {
        if value < 1024.0 || unit == "TiB" {
            return if unit == "B" {
                format!("{value:.0} {unit}")
            } else {
                format!("{value:.2} {unit}")
            };
        }
        value /= 1024.0;
    }
    format!("{value:.2} TiB")
}

fn entry_attrs(item: &Value) -> Option<&Map<String, Value>> {
    let map = item.as_object()?;
    if map.get("$object").and_then(Value::as_str) != Some("Entry") {
        return None;
    }
    map.get("attrs")?.as_object()
}

fn text(attrs: &Map<String, Value>, key: &str) -> String {
    attrs
        .get(key)
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string()
}

fn number(attrs: &Map<String, Value>, key: &str) -> i64 {
    attrs.get(key).and_then(Value::as_i64).unwrap_or(0)
}

/// `Entry.to_dict()` for a marker returned by the port.
fn to_dict(item: &Value) -> Option<Value> {
    let attrs = entry_attrs(item)?;
    let mut out = Map::new();
    out.insert("version".to_string(), json!(1));
    for key in [
        "appid",
        "name",
        "dest",
        "branch",
        "fetched_at",
        "tool_version",
        "size_on_disk",
        "transferred",
        "key_origins",
        "depots",
        "buildid",
        "build_source",
        "fix",
        "status",
    ] {
        out.insert(
            key.to_string(),
            attrs.get(key).cloned().unwrap_or(Value::Null),
        );
    }
    Some(Value::Object(out))
}

fn library_line(attrs: &Map<String, Value>) -> String {
    let appid = number(attrs, "appid");
    let name = text(attrs, "name");
    let name = if name.is_empty() {
        "(unnamed)".to_string()
    } else {
        name
    };
    let head = format!("{appid:>9}  {name}");
    let fetched = text(attrs, "fetched_at");
    let fetched = if fetched.is_empty() {
        "?".to_string()
    } else {
        fetched
    };
    let mut bits = vec![format!("fetched {fetched}")];
    let buildid = number(attrs, "buildid");
    if buildid != 0 {
        bits.push(format!("build {buildid} ({})", text(attrs, "build_source")));
    } else {
        bits.push("build id not recorded".to_string());
    }
    let size_on_disk = number(attrs, "size_on_disk");
    if size_on_disk != 0 {
        bits.push(human(size_on_disk));
    }
    format!("{head}  {}", bits.join(", "))
}

/// Largest tail of a directory tree, the same walk `steamcmd.dir_size` does for
/// the `--paths` view: regular files, a missing directory is 0.
fn dir_size(path: &str) -> i64 {
    fn walk(dir: &Path, total: &mut i64) {
        let Ok(entries) = std::fs::read_dir(dir) else {
            return;
        };
        for entry in entries.flatten() {
            let Ok(meta) = entry.metadata() else {
                continue;
            };
            if meta.is_dir() {
                walk(&entry.path(), total);
            } else if meta.is_file() {
                *total += meta.len() as i64;
            }
        }
    }
    let root = Path::new(path);
    if path.is_empty() || !root.is_dir() {
        return 0;
    }
    let mut total = 0i64;
    walk(root, &mut total);
    total
}

fn port_error(message: &str) -> ExitCode {
    error(message);
    ExitCode::from(1)
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut want_json = false;
    let mut paths = false;
    let mut app: Option<String> = None;
    let mut help = matches.get_count("help") > 0;
    let mut unknown: Vec<String> = Vec::new();

    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy();
        match text.as_ref() {
            "--json" => want_json = true,
            "--paths" => paths = true,
            "-h" | "--help" => help = true,
            "--app" => {
                let Some(value) = iter.next() else {
                    return usage_error(
                        "library",
                        "zaku library",
                        "argument --app: expected one argument",
                    );
                };
                app = Some(value.to_string_lossy().to_string());
            }
            other if other.starts_with("--app=") => {
                app = Some(other["--app=".len()..].to_string());
            }
            other => unknown.push(other.to_string()),
        }
    }

    if help {
        return show_help("library");
    }
    if !unknown.is_empty() {
        return unrecognized(&unknown.join(" "));
    }

    banner(false);

    if let Some(ref raw) = app
        && raw.trim().parse::<i64>().is_err()
    {
        error(&format!(
            "ValueError: invalid literal for int() with base 10: '{}'",
            raw.trim()
        ));
        return ExitCode::from(1);
    }

    if let Some(raw) = app {
        let wanted: i64 = raw.trim().parse().unwrap_or(0);
        let rows = match library_rs::port::history(wanted) {
            Ok(rows) => rows,
            Err(message) => return port_error(&message),
        };
        if rows.is_empty() {
            warn(&format!("nothing recorded for app {wanted}"));
            return ExitCode::from(1);
        }
        if want_json {
            let mut payload = Vec::new();
            for item in &rows {
                match to_dict(item) {
                    Some(row) => payload.push(row),
                    None => return port_error("TypeError: bad Entry marker"),
                }
            }
            let mut out = String::new();
            py_json(&Value::Array(payload), 2, 0, &mut out);
            out_text(&out);
            return ExitCode::SUCCESS;
        }
        for item in &rows {
            let Some(attrs) = entry_attrs(item) else {
                return port_error("TypeError: bad Entry marker");
            };
            out_line(&library_line(attrs));
            if let Some(depots) = attrs.get("depots").and_then(Value::as_array) {
                for depot in depots {
                    let Some(depot) = depot.as_object() else {
                        continue;
                    };
                    let size = depot
                        .get("size_on_disk")
                        .and_then(Value::as_i64)
                        .unwrap_or(0);
                    let repo_depot = depot.get("depot").cloned().unwrap_or(Value::Null);
                    let manifest = depot.get("manifest").cloned().unwrap_or(Value::Null);
                    out_line(&format!(
                        "        depot {} manifest {} {}",
                        value_text(&repo_depot),
                        value_text(&manifest),
                        human(size)
                    ));
                }
            }
            let fix = attrs.get("fix").and_then(Value::as_object);
            if let Some(fix) = fix
                && !fix.is_empty()
            {
                let state = fix.get("state").map(value_text).unwrap_or_default();
                let detail = fix.get("detail").map(value_text).unwrap_or_default();
                let line = format!("        fix: {state} {detail}")
                    .trim_end()
                    .to_string();
                out_line(&line);
            }
        }
        return ExitCode::SUCCESS;
    }

    let latest = match library_rs::port::latest() {
        Ok(value) => value,
        Err(message) => return port_error(&message),
    };
    let pairs: Vec<(i64, Value)> = match latest.get("$dict").and_then(Value::as_array) {
        Some(items) => items
            .iter()
            .filter_map(|item| {
                let pair = item.as_array()?;
                if pair.len() != 2 {
                    return None;
                }
                Some((pair[0].as_i64()?, pair[1].clone()))
            })
            .collect(),
        None => Vec::new(),
    };

    if paths {
        let mut payload = Vec::new();
        for (_, item) in &pairs {
            let Some(attrs) = entry_attrs(item) else {
                return port_error("TypeError: bad Entry marker");
            };
            let mut row = match to_dict(item) {
                Some(Value::Object(map)) => map,
                _ => return port_error("TypeError: bad Entry marker"),
            };
            let dest = text(attrs, "dest");
            let exists = !dest.is_empty() && Path::new(&dest).is_dir();
            let on_disk = if exists { dir_size(&dest) } else { 0 };
            row.insert("exists".to_string(), json!(exists));
            row.insert("on_disk".to_string(), json!(on_disk));
            if !want_json {
                let mark = if exists { "ok  " } else { "gone" };
                out_line(&format!("{mark}  {}", library_line(attrs)));
            }
            payload.push(Value::Object(row));
        }
        if want_json {
            let mut out = String::new();
            py_json(&Value::Array(payload), 2, 0, &mut out);
            out_text(&out);
        }
        return ExitCode::SUCCESS;
    }

    if want_json {
        let mut payload = Vec::new();
        for (_, item) in &pairs {
            match to_dict(item) {
                Some(row) => payload.push(row),
                None => return port_error("TypeError: bad Entry marker"),
            }
        }
        let mut out = String::new();
        py_json(&Value::Array(payload), 2, 0, &mut out);
        out_text(&out);
        return ExitCode::SUCCESS;
    }

    if pairs.is_empty() {
        let history = match library_rs::port::path() {
            Ok(path) => path,
            Err(message) => return port_error(&message),
        };
        note(
            false,
            &format!(
                "nothing recorded yet; the history is {}",
                history.to_string_lossy()
            ),
        );
        return ExitCode::SUCCESS;
    }

    let mut sorted: Vec<(i64, &Map<String, Value>)> = Vec::new();
    for (appid, item) in &pairs {
        let Some(attrs) = entry_attrs(item) else {
            return port_error("TypeError: bad Entry marker");
        };
        sorted.push((*appid, attrs));
    }
    sorted.sort_by_key(|(appid, _)| *appid);
    for (_, attrs) in sorted {
        out_line(&library_line(attrs));
    }
    ExitCode::SUCCESS
}

/// `str(value)` for the plain values a depot record holds.
fn value_text(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Null => "None".to_string(),
        Value::Bool(b) => if *b { "True" } else { "False" }.to_string(),
        Value::Number(n) => n.to_string(),
        other => other.to_string(),
    }
}
