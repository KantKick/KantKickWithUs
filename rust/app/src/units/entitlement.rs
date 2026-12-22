//! Glue for `zaku entitlement`: install, report, or remove the entitlement component.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::Value;

use super::common::{banner, note, out_text, py_json, rule, warn};

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut action = "status".to_string();
    let mut force = false;
    let mut want_json = false;
    let mut quiet = false;

    let iter = matches.get_many::<OsString>("args").into_iter().flatten();
    for arg in iter {
        let text = arg.to_string_lossy();
        match text.as_ref() {
            "status" | "install" | "remove" => action = text.to_string(),
            "--force" => force = true,
            "--json" => want_json = true,
            "--quiet" => quiet = true,
            "-h" | "--help" => return super::common::fallback(),
            other if other.starts_with("--steam-root") => {}
            other if other.starts_with('-') => return super::common::fallback(),
            _ => return super::common::fallback(),
        }
    }

    banner(quiet);
    rule(quiet, "entitlement");

    let status = match action.as_str() {
        "install" => match entitlement_rs::port::install(force) {
            Ok(v) => v,
            Err(_) => return super::common::fallback(),
        },
        "remove" => match entitlement_rs::port::remove() {
            Ok(v) => v,
            Err(_) => return super::common::fallback(),
        },
        _ => match entitlement_rs::port::status() {
            Ok(v) => v,
            Err(_) => return super::common::fallback(),
        },
    };

    let attrs = status
        .get("attrs")
        .cloned()
        .unwrap_or(Value::Object(serde_json::Map::new()));
    let kind = attrs
        .get("kind")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let steam_root = attrs
        .get("steam_root")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let installed = attrs
        .get("installed")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let files: Vec<String> = attrs
        .get("files")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(String::from)
                .collect()
        })
        .unwrap_or_default();
    let problems: Vec<String> = attrs
        .get("problems")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(String::from)
                .collect()
        })
        .unwrap_or_default();
    let note_text = attrs
        .get("note")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let ready = installed && problems.is_empty();

    // describe()
    let mut parts: Vec<String> = vec![format!("platform {kind}")];
    if !steam_root.is_empty() {
        parts.push(format!("steam at {steam_root}"));
    }
    parts.push(if installed {
        "installed".to_string()
    } else {
        "not installed".to_string()
    });
    if !files.is_empty() {
        parts.push(format!("files: {}", files.join(", ")));
    }
    if !note_text.is_empty() {
        parts.push(note_text.clone());
    }
    for p in &problems {
        parts.push(format!("! {p}"));
    }
    let description = parts.join("; ");

    if !want_json {
        note(quiet, &description);
        if action == "install" && installed {
            warn(
                "restart Steam before expecting a key to appear in config.vdf -- the component reads the lua at process start",
            );
        }
    } else {
        let mut doc_attrs = serde_json::Map::new();
        doc_attrs.insert("kind".into(), Value::String(kind));
        doc_attrs.insert("steam_root".into(), Value::String(steam_root));
        doc_attrs.insert("installed".into(), Value::Bool(installed));
        doc_attrs.insert("ready".into(), Value::Bool(ready));
        doc_attrs.insert(
            "files".into(),
            Value::Array(files.into_iter().map(Value::String).collect()),
        );
        doc_attrs.insert(
            "problems".into(),
            Value::Array(problems.into_iter().map(Value::String).collect()),
        );
        doc_attrs.insert("note".into(), Value::String(note_text));
        let doc = Value::Object(doc_attrs);
        let mut text = String::new();
        py_json(&doc, 2, 0, &mut text);
        out_text(&text);
    }

    if ready {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(2)
    }
}
