//! Glue from the front door to `fixrecord-rs`: `zaku fixes <dir> --applied`
//! reads the fix records left in a game folder and says what the disk holds now.
//!
//! `--help` and the other `fixes` modes still fall back to the original for now,
//! so the recorded CLI cases stay byte-identical.

use std::ffi::OsString;
use std::io::Write;
use std::path::{Component, Path};
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value};

const LINE_END: &str = if cfg!(windows) { "\r\n" } else { "\n" };
const STATE_APPLIED: &str = "applied";
const STATE_DRIFTED: &str = "drifted";

fn err_line(text: &str) {
    let mut out = std::io::stderr().lock();
    let _ = out.write_all(text.as_bytes());
    let _ = out.write_all(LINE_END.as_bytes());
}

fn note(quiet: bool, text: &str) {
    if !quiet {
        err_line(&format!("  .. {text}"));
    }
}

fn error(text: &str) {
    err_line(&format!("  XX {text}"));
}

fn rule(quiet: bool, title: &str) {
    if !quiet {
        let dashes = 58usize.saturating_sub(title.chars().count());
        err_line(&format!("  .. -- {title} {}", "-".repeat(dashes)));
    }
}

fn out_text(text: &str) {
    let mut out = std::io::stdout().lock();
    let body = if cfg!(windows) {
        text.replace('\n', "\r\n")
    } else {
        text.to_string()
    };
    let _ = out.write_all(body.as_bytes());
    if !body.ends_with(LINE_END) {
        let _ = out.write_all(LINE_END.as_bytes());
    }
    let _ = out.flush();
}

fn fallback() -> ExitCode {
    let args: Vec<OsString> = std::env::args_os().skip(1).collect();
    crate::original::run(&args)
}

/// `str(pathlib.Path(raw))`: empty is `.`, trailing separators go, components
/// join with the host separator.
fn path_display(raw: &str) -> String {
    let mut out = String::new();
    for part in Path::new(raw).components() {
        match part {
            Component::Prefix(prefix) => {
                out.push_str(&prefix.as_os_str().to_string_lossy());
            }
            Component::RootDir => out.push(std::path::MAIN_SEPARATOR),
            Component::CurDir => {}
            Component::ParentDir => {
                if !out.is_empty() && !out.ends_with(std::path::MAIN_SEPARATOR) {
                    out.push(std::path::MAIN_SEPARATOR);
                }
                out.push_str("..");
            }
            Component::Normal(name) => {
                if !out.is_empty() && !out.ends_with(std::path::MAIN_SEPARATOR) {
                    out.push(std::path::MAIN_SEPARATOR);
                }
                out.push_str(&name.to_string_lossy());
            }
        }
    }
    if out.is_empty() { ".".to_string() } else { out }
}

/// Python `json.dumps(value, indent=1)`.
fn py_json(value: &Value, level: usize, out: &mut String) {
    match value {
        Value::Array(items) => {
            if items.is_empty() {
                out.push_str("[]");
                return;
            }
            out.push_str("[\n");
            for (i, item) in items.iter().enumerate() {
                out.push_str(&" ".repeat(level + 1));
                py_json(item, level + 1, out);
                if i + 1 < items.len() {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&" ".repeat(level));
            out.push(']');
        }
        Value::Object(map) => {
            if map.is_empty() {
                out.push_str("{}");
                return;
            }
            out.push_str("{\n");
            let len = map.len();
            for (i, (key, item)) in map.iter().enumerate() {
                out.push_str(&" ".repeat(level + 1));
                out.push_str(&serde_json::to_string(key).unwrap_or_else(|_| "\"\"".to_string()));
                out.push_str(": ");
                py_json(item, level + 1, out);
                if i + 1 < len {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&" ".repeat(level));
            out.push('}');
        }
        other => out.push_str(&serde_json::to_string(other).unwrap_or_default()),
    }
}

/// The `attrs` map of a `$object`/`attrs` marker, when `item` is one.
fn marker_attrs<'a>(item: &'a Value, class: &str) -> Option<&'a Map<String, Value>> {
    let map = item.as_object()?;
    if map.get("$object").and_then(Value::as_str) != Some(class) {
        return None;
    }
    match map.get("attrs") {
        Some(Value::Object(attrs)) => Some(attrs),
        _ => None,
    }
}

/// `Applied.to_dict()` from the port's `Applied` marker.
fn applied_dict(item: &Value) -> Option<Value> {
    let attrs = marker_attrs(item, "Applied")?;
    let record = attrs.get("record")?;
    let rec = marker_attrs(record, "Record")?;
    let files_len = rec
        .get("files")
        .and_then(Value::as_array)
        .map(|files| files.len())
        .unwrap_or(0);
    let fix_id = rec.get("fix_id").cloned().unwrap_or(Value::Null);
    let title = rec.get("title").cloned().unwrap_or(Value::Null);
    let appid = rec.get("appid").cloned().unwrap_or(Value::Null);
    let applied_at = rec.get("applied_at").cloned().unwrap_or(Value::Null);
    let state = attrs.get("state").cloned().unwrap_or(Value::Null);
    let present = attrs.get("present").cloned().unwrap_or(Value::Null);
    let drifted = attrs.get("drifted").cloned().unwrap_or(Value::Null);
    let missing = attrs.get("missing").cloned().unwrap_or(Value::Null);

    let mut manifests: Vec<i64> = rec
        .get("manifests")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .map(|v| {
                    v.as_i64()
                        .or_else(|| v.as_str().and_then(|s| s.parse().ok()))
                        .unwrap_or(0)
                })
                .collect()
        })
        .unwrap_or_default();
    manifests.sort_unstable();
    manifests.dedup();

    let mut out = Map::new();
    out.insert("fix_id".to_string(), fix_id);
    out.insert("title".to_string(), title);
    out.insert("appid".to_string(), appid);
    out.insert("applied_at".to_string(), applied_at);
    out.insert("state".to_string(), state);
    out.insert("files".to_string(), Value::from(files_len));
    out.insert("present".to_string(), present);
    out.insert("drifted".to_string(), drifted);
    out.insert("missing".to_string(), missing);
    out.insert(
        "manifests".to_string(),
        Value::Array(manifests.into_iter().map(Value::from).collect()),
    );
    Some(Value::Object(out))
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut applied = matches.get_count("applied") > 0;
    let mut want_json = matches.get_count("json") > 0;
    let mut quiet = false;
    let mut help = matches.get_count("help") > 0;
    let mut game: Option<OsString> = None;
    let mut sources: Vec<&'static str> = Vec::new();
    let mut ryuu_request = String::new();
    let mut ryuu_branch = String::new();
    let value_flags = [
        "--tag",
        "--search",
        "--out",
        "--slot",
        "--for-lua",
        "--from",
        "--os",
        "--steam-root",
        "--steam-user",
        "--steam-pass",
        "--steamcmd",
        "--depotdownloader",
        "--steam-home",
        "--ryuu-key",
    ];
    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        let mut take = |flag: &str| -> Option<String> {
            if let Some(rest) = text.strip_prefix(&format!("{flag}=")) {
                return Some(rest.to_string());
            }
            iter.next().map(|v| v.to_string_lossy().to_string())
        };
        match text.as_str() {
            "--applied" => applied = true,
            "--json" => want_json = true,
            "--quiet" => quiet = true,
            "--ryuu" => sources.push("ryuu"),
            "--hvauto" => sources.push("hvauto"),
            "--crakfiles" => sources.push("crakfiles"),
            "--ryuu-request" => match take("--ryuu-request") {
                Some(value) => ryuu_request = value,
                None => return fallback(),
            },
            "--ryuu-branch" => match take("--ryuu-branch") {
                Some(value) => ryuu_branch = value,
                None => return fallback(),
            },
            "--dry-run" | "--fetch" | "--all-platforms" | "--login" => {}
            "-h" | "--help" => help = true,
            other if other.starts_with("--ryuu-request=") => {
                ryuu_request = other["--ryuu-request=".len()..].to_string();
            }
            other if other.starts_with("--ryuu-branch=") => {
                ryuu_branch = other["--ryuu-branch=".len()..].to_string();
            }
            other if value_flags.contains(&other) => {
                if take(other).is_none() {
                    return fallback();
                }
            }
            other
                if value_flags
                    .iter()
                    .any(|flag| other.starts_with(&format!("{flag}="))) => {}
            other if other.starts_with('-') => return fallback(),
            _ => {
                if game.is_some() {
                    return fallback();
                }
                game = Some(arg.clone());
            }
        }
    }

    if !help {
        let mut picked: Vec<&str> = Vec::new();
        for flag in ["ryuu", "hvauto", "crakfiles"] {
            if sources.contains(&flag) {
                picked.push(flag);
            }
        }
        let asked = ryuu_request.trim().to_string();
        let query = game
            .as_ref()
            .map(|g| g.to_string_lossy().trim().to_string())
            .unwrap_or_default();
        let refusal = if picked.len() > 1 {
            let names: Vec<String> = picked.iter().map(|p| format!("--{p}")).collect();
            Some(format!(
                "{} ask two different catalogues. Pick one: --ryuu, --hvauto, --crakfiles.",
                names.join(" and ")
            ))
        } else if !asked.is_empty() && !picked.contains(&"ryuu") {
            Some(format!(
                "--ryuu-request asks Ryuu, so it needs --ryuu with it: zaku fixes <appid> --ryuu --ryuu-request {asked}."
            ))
        } else if !ryuu_branch.trim().is_empty() && asked.is_empty() {
            Some(
                "--ryuu-branch names the branch `--ryuu-request branch` asks for and means nothing without it. Nothing was sent."
                    .to_string(),
            )
        } else if !picked.is_empty() && query.is_empty() {
            Some(format!(
                "`--{}` needs a game: zaku fixes <appid> --{}",
                picked[0], picked[0]
            ))
        } else {
            None
        };
        if let Some(message) = refusal {
            note(quiet, "zaku 0.1.0 -- 0s");
            error(&message);
            return ExitCode::from(1);
        }
    }

    if help || !applied {
        return fallback();
    }

    let query = game
        .map(|g| g.to_string_lossy().trim().to_string())
        .unwrap_or_default();
    let lookup = if query.is_empty() {
        "."
    } else {
        query.as_str()
    };
    let display = if query.is_empty() {
        ".".to_string()
    } else {
        path_display(lookup)
    };

    note(quiet, "zaku 0.1.0 -- 0s");

    if !Path::new(lookup).is_dir() {
        err_line(&format!("{display} is not a directory"));
        return ExitCode::from(2);
    }

    let found = match fixrecord_rs::port::applied(Value::String(display.clone())) {
        Ok(found) => found,
        Err(_) => return fallback(),
    };

    let lines: Vec<String> = if want_json {
        Vec::new()
    } else {
        let mut lines = Vec::new();
        for item in &found {
            match fixrecord_rs::port::describe_one(item.clone()) {
                Ok(line) => lines.push(line),
                Err(_) => return fallback(),
            }
        }
        lines
    };

    let mut stop = false;
    for item in &found {
        if marker_attrs(item, "Applied")
            .and_then(|attrs| attrs.get("state"))
            .and_then(Value::as_str)
            .is_some_and(|state| state == STATE_APPLIED || state == STATE_DRIFTED)
        {
            stop = true;
        }
    }

    if want_json {
        let mut applied_rows = Vec::with_capacity(found.len());
        for item in &found {
            match applied_dict(item) {
                Some(row) => applied_rows.push(row),
                None => return fallback(),
            }
        }
        let mut root = Map::new();
        root.insert("game".to_string(), Value::String(display.clone()));
        root.insert("applied".to_string(), Value::Array(applied_rows));
        let mut text = String::new();
        py_json(&Value::Object(root), 0, &mut text);
        out_text(&text);
    } else if found.is_empty() {
        rule(
            quiet,
            &format!("no fix has been applied to {display} by this tool"),
        );
    } else {
        rule(
            quiet,
            &format!("{} fix record(s) in {display}", found.len()),
        );
        for line in &lines {
            err_line(line);
        }
    }

    if stop {
        ExitCode::from(1)
    } else {
        ExitCode::SUCCESS
    }
}
