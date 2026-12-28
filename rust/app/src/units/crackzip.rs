//! Glue for `zaku crack`: package a patched game as a zip, reading the journal
//! that `zaku fix` wrote. Everything here is local: collect, list and build.

use std::ffi::OsString;
use std::path::Path;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value, json};

use super::common::{banner, err_line, error, norm_path, note, out_text, py_json, rule};
use super::fix::{show_help, unrecognized, usage_error};

fn marker_attrs<'a>(item: &'a Value, class: &str) -> Option<&'a Map<String, Value>> {
    let map = item.as_object()?;
    if map.get("$object").and_then(Value::as_str) != Some(class) {
        return None;
    }
    map.get("attrs")?.as_object()
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().unwrap_or(0.0) != 0.0,
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

fn commas(value: i64) -> String {
    let digits = value.abs().to_string();
    let mut out = String::new();
    let len = digits.len();
    for (i, ch) in digits.chars().enumerate() {
        if i > 0 && (len - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(ch);
    }
    if value < 0 { format!("-{out}") } else { out }
}

fn describe(attrs: &Map<String, Value>) -> String {
    let problems: Vec<String> = attrs
        .get("problems")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default();
    if !problems.is_empty() {
        return problems.join("; ");
    }
    let entries = attrs
        .get("entries")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    let total: i64 = entries
        .iter()
        .filter_map(|item| marker_attrs(item, "Entry").and_then(|e| e.get("size")?.as_i64()))
        .sum();
    let replaced = entries
        .iter()
        .filter(|item| {
            marker_attrs(item, "Entry")
                .and_then(|e| e.get("replaces"))
                .is_some_and(truthy)
        })
        .count();
    let mut out = format!("{} file(s), {} bytes", entries.len(), commas(total));
    if replaced > 0 {
        out.push_str(&format!(", replaced {replaced} file(s) the game shipped"));
    }
    out
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut want_json = false;
    let mut quiet = false;
    let mut dry_run = false;
    let mut zip_path = String::new();
    let mut game: Option<String> = None;
    let mut help = matches.get_count("help") > 0;
    let mut unknown: Vec<String> = Vec::new();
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
            "--json" => want_json = true,
            "--quiet" => quiet = true,
            "--dry-run" => dry_run = true,
            "--zip" => match take("--zip") {
                Some(value) => zip_path = value,
                None => {
                    return usage_error(
                        "crack",
                        "zaku crack",
                        "argument --zip: expected one argument",
                    );
                }
            },
            other if other.starts_with("--zip=") => {
                zip_path = other["--zip=".len()..].to_string();
            }
            "-h" | "--help" => help = true,
            other if other.starts_with('-') => unknown.push(other.to_string()),
            other => {
                if game.is_some() {
                    unknown.push(other.to_string());
                } else {
                    game = Some(other.to_string());
                }
            }
        }
    }
    if help {
        return show_help("crack");
    }
    let Some(raw_game) = game else {
        return usage_error(
            "crack",
            "zaku crack",
            "the following arguments are required: game",
        );
    };
    if !unknown.is_empty() {
        return unrecognized(&unknown.join(" "));
    }
    let directory = norm_path(&raw_game);

    banner(quiet);
    let collected = match crackzip_rs::port::collect(Value::String(directory.clone())) {
        Ok(value) => value,
        Err(message) => {
            error(&message);
            return ExitCode::from(1);
        }
    };
    let Some(attrs) = marker_attrs(&collected, "Crack") else {
        error("TypeError: collect returned no Crack");
        return ExitCode::from(1);
    };
    let entries = attrs
        .get("entries")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    let problems: Vec<String> = attrs
        .get("problems")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default();
    let ok = !entries.is_empty() && problems.is_empty();
    let appid = attrs.get("appid").and_then(Value::as_i64).unwrap_or(0);

    if !ok {
        let message = describe(attrs);
        if want_json {
            let doc = json!({
                "ok": false,
                "game": directory,
                "problems": problems,
            });
            let mut text = String::new();
            py_json(&doc, 2, 0, &mut text);
            out_text(&text);
        } else {
            err_line(&message);
        }
        return ExitCode::from(1);
    }

    if dry_run {
        if want_json {
            let manifest = match crackzip_rs::port::manifest(collected.clone()) {
                Ok(value) => value,
                Err(message) => {
                    error(&message);
                    return ExitCode::from(1);
                }
            };
            let files = manifest.get("files").cloned().unwrap_or_else(|| json!([]));
            let doc = json!({
                "ok": true,
                "game": directory,
                "appid": appid,
                "summary": describe(attrs),
                "files": files,
            });
            let mut text = String::new();
            py_json(&doc, 2, 0, &mut text);
            out_text(&text);
        } else {
            let app_text = if appid == 0 {
                "unknown".to_string()
            } else {
                appid.to_string()
            };
            note(quiet, &format!("{} for appid {app_text}", describe(attrs)));
            for item in &entries {
                let Some(entry) = marker_attrs(item, "Entry") else {
                    continue;
                };
                let arcname = entry
                    .get("arcname")
                    .and_then(Value::as_str)
                    .unwrap_or_default();
                let size = entry.get("size").and_then(Value::as_i64).unwrap_or(0);
                let replaces = entry.get("replaces").is_some_and(truthy);
                let mut line = format!("  {arcname}  {} bytes", commas(size));
                if replaces {
                    line.push_str("  (replaces the game's own)");
                }
                super::common::out_line(&line);
            }
            note(quiet, "dry run: no zip was written");
        }
        return ExitCode::SUCCESS;
    }

    let destination = if zip_path.is_empty() {
        let name = format!(
            "crack-{}.zip",
            if appid == 0 {
                "unknown".into()
            } else {
                appid.to_string()
            }
        );
        let parent = Path::new(&directory).parent();
        match parent {
            Some(p) if !p.as_os_str().is_empty() => norm_path(&p.join(&name).to_string_lossy()),
            _ => norm_path(&name),
        }
    } else {
        norm_path(&zip_path)
    };
    let emit = !(quiet || want_json);
    let mut log: Vec<String> = Vec::new();
    let (built, message) = crackzip_rs::port::build_native(&directory, &destination, &mut log);
    if emit {
        for line in &log {
            note(false, line);
        }
    }
    if want_json {
        let doc = json!({
            "ok": built,
            "game": directory,
            "zip": destination,
            "appid": appid,
            "message": message,
        });
        let mut text = String::new();
        py_json(&doc, 2, 0, &mut text);
        out_text(&text);
    } else if !built {
        err_line(&message);
    } else if !quiet {
        note(false, &message);
    }
    let _ = (rule, error);
    if built {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}
