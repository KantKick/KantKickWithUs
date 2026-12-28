//! Glue for `zaku fixapply`: drops a fix archive into a game directory at an
//! absolute path. One-way, and recorded.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Number, Value, json};

use super::common::{banner, err_line, error, out_text, py_json, rule};
use super::fix::{parse_int_arg, show_help, unrecognized, usage_error};

fn marker_attrs<'a>(item: &'a Value, class: &str) -> Option<&'a Map<String, Value>> {
    let map = item.as_object()?;
    if map.get("$object").and_then(Value::as_str) != Some(class) {
        return None;
    }
    map.get("attrs")?.as_object()
}

fn plain(value: &Value) -> Value {
    match value {
        Value::Object(map) => {
            if let Some(Value::String(text)) = map.get("$float")
                && let Ok(number) = text.parse::<f64>()
            {
                return Value::Number(Number::from_f64(number).unwrap_or_else(|| Number::from(0)));
            }
            Value::Object(map.clone())
        }
        other => other.clone(),
    }
}

fn str_field(attrs: &Map<String, Value>, key: &str) -> String {
    attrs
        .get(key)
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string()
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut want_json = false;
    let mut quiet = false;
    let mut dry_run = false;
    let mut force = false;
    let mut game: Option<String> = None;
    let mut archive = String::new();
    let mut fix_id = String::new();
    let mut title = String::new();
    let mut for_lua = String::new();
    let mut appid: i64 = 0;
    let mut help = matches.get_count("help") > 0;
    let mut unknown: Vec<String> = Vec::new();

    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        let mut take = |name: &str| -> Option<String> {
            if let Some(rest) = text.strip_prefix(&format!("{name}=")) {
                return Some(rest.to_string());
            }
            iter.next().map(|v| v.to_string_lossy().to_string())
        };
        if text == "--json" {
            want_json = true;
        } else if text == "--quiet" {
            quiet = true;
        } else if text == "--dry-run" {
            dry_run = true;
        } else if text == "--force" {
            force = true;
        } else if text == "-h" || text == "--help" {
            help = true;
        } else if text == "--from" || text.starts_with("--from=") {
            match take("--from") {
                Some(value) => archive = value,
                None => {
                    return usage_error(
                        "fixapply",
                        "zaku fixapply",
                        "argument --from: expected one argument",
                    );
                }
            }
        } else if text == "--fix-id" || text.starts_with("--fix-id=") {
            match take("--fix-id") {
                Some(value) => fix_id = value,
                None => {
                    return usage_error(
                        "fixapply",
                        "zaku fixapply",
                        "argument --fix-id: expected one argument",
                    );
                }
            }
        } else if text == "--title" || text.starts_with("--title=") {
            match take("--title") {
                Some(value) => title = value,
                None => {
                    return usage_error(
                        "fixapply",
                        "zaku fixapply",
                        "argument --title: expected one argument",
                    );
                }
            }
        } else if text == "--for-lua" || text.starts_with("--for-lua=") {
            match take("--for-lua") {
                Some(value) => for_lua = value,
                None => {
                    return usage_error(
                        "fixapply",
                        "zaku fixapply",
                        "argument --for-lua: expected one argument",
                    );
                }
            }
        } else if text == "--appid" || text.starts_with("--appid=") {
            match take("--appid") {
                Some(value) => {
                    match parse_int_arg("fixapply", "zaku fixapply", "--appid", &value) {
                        Ok(parsed) => appid = parsed,
                        Err(code) => return code,
                    }
                }
                None => {
                    return usage_error(
                        "fixapply",
                        "zaku fixapply",
                        "argument --appid: expected one argument",
                    );
                }
            }
        } else if text.starts_with('-') {
            unknown.push(text);
        } else {
            if game.is_some() {
                unknown.push(text);
            } else {
                game = Some(text);
            }
        }
    }

    if help {
        return show_help("fixapply");
    }
    let Some(game) = game else {
        return usage_error(
            "fixapply",
            "zaku fixapply",
            "the following arguments are required: game",
        );
    };
    if !unknown.is_empty() {
        return unrecognized(&unknown.join(" "));
    }

    banner(quiet);

    let mut attrs = Map::new();
    attrs.insert("archive".to_string(), Value::String(archive));
    attrs.insert("fix_id".to_string(), Value::String(fix_id));
    attrs.insert("title".to_string(), Value::String(title));
    attrs.insert("appid".to_string(), json!(appid));
    attrs.insert("dry_run".to_string(), json!(dry_run));
    attrs.insert("force_record".to_string(), json!(false));
    attrs.insert("force".to_string(), json!(force));
    attrs.insert("for_lua".to_string(), Value::String(for_lua));
    let options = json!({"$object": "Options", "attrs": Value::Object(attrs)});

    let outcome = match fixapply_rs::port::apply(Value::String(game), options) {
        Ok(value) => value,
        Err(message) => {
            error(&message);
            return ExitCode::from(2);
        }
    };
    let Some(attrs) = marker_attrs(&outcome, "Outcome") else {
        error("TypeError: apply returned no Outcome");
        return ExitCode::from(2);
    };

    let state = str_field(attrs, "state");
    let ok = attrs.get("ok").and_then(Value::as_bool).unwrap_or(false);
    let detail = str_field(attrs, "detail");
    let reason = str_field(attrs, "reason");
    let written: Vec<String> = attrs
        .get("written")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default();

    if want_json {
        let mut doc = Map::new();
        for key in ["game", "state", "ok", "fix_id", "title", "appid", "record"] {
            doc.insert(
                key.to_string(),
                attrs.get(key).map(plain).unwrap_or(Value::Null),
            );
        }
        doc.insert(
            "written".to_string(),
            attrs.get("written").map(plain).unwrap_or_else(|| json!([])),
        );
        for key in ["added", "modified", "skipped"] {
            doc.insert(
                key.to_string(),
                attrs.get(key).map(plain).unwrap_or_else(|| json!(0)),
            );
        }
        doc.insert(
            "seconds".to_string(),
            attrs
                .get("seconds")
                .map(plain)
                .unwrap_or_else(|| json!(0.0)),
        );
        for key in ["detail", "reason", "log"] {
            doc.insert(
                key.to_string(),
                attrs.get(key).map(plain).unwrap_or(Value::Null),
            );
        }
        let mut text = String::new();
        py_json(&Value::Object(doc), 1, 0, &mut text);
        out_text(&text);
    } else if ok || state == "would" {
        if !quiet {
            rule(quiet, &detail);
            for rel in &written {
                err_line(&format!("  {rel}"));
            }
        }
    } else {
        let first = if reason.is_empty() { &detail } else { &reason };
        err_line(first);
        if !detail.is_empty() && !reason.is_empty() {
            err_line(&detail);
        }
    }

    if state == "would" || ok {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(2)
    }
}
