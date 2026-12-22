//! Glue from the front door to `upload-rs`: `zaku upload --hosts` lists the
//! supported hosts, `--status` adds the live watcher's view, and `zaku upload`
//! with no arguments prints the usage error. Sending files falls back until the
//! upload send path has a port.

use std::ffi::OsString;
use std::io::Write;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::Value;

const LINE_END: &str = if cfg!(windows) { "\r\n" } else { "\n" };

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

/// Python `json.dumps(value, indent=1)` for the host table.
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

fn text_field(row: &Value, key: &str) -> String {
    row.get(key)
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string()
}

fn age_text(seconds: i64) -> String {
    if seconds < 0 {
        return String::new();
    }
    if seconds < 90 {
        format!("{seconds}s")
    } else if seconds < 5400 {
        format!("{}m", seconds / 60)
    } else if seconds < 172800 {
        format!("{}h", seconds / 3600)
    } else {
        format!("{}d", seconds / 86400)
    }
}

/// `Liveness.describe()` from the port's `Liveness` marker attrs.
fn liveness_text(attrs: &Value) -> String {
    let state = text_field(attrs, "state");
    let reason = text_field(attrs, "reason");
    if state == "unknown" {
        return if reason.is_empty() {
            "unknown".to_string()
        } else {
            format!("unknown: {reason}")
        };
    }
    let age = attrs.get("age").and_then(Value::as_i64).unwrap_or(-1);
    let when = if age >= 0 {
        format!(", checked {} ago", age_text(age))
    } else {
        String::new()
    };
    if state == "up" {
        let response_ms = attrs
            .get("response_ms")
            .and_then(Value::as_i64)
            .unwrap_or(0);
        let took = if response_ms != 0 {
            format!("answered in {response_ms} ms")
        } else {
            "answered".to_string()
        };
        return format!("{took}{when}");
    }
    format!(
        "offline at the last check{when}: {}",
        if reason.is_empty() {
            "no reason given"
        } else {
            reason.as_str()
        }
    )
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut hosts = matches.get_count("hosts") > 0;
    let mut help = matches.get_count("help") > 0;
    let mut quiet = false;
    let mut json = false;
    let mut status = false;
    let mut files = 0usize;

    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        match text.as_str() {
            "--hosts" => hosts = true,
            "--quiet" => quiet = true,
            "--json" => json = true,
            "--status" => status = true,
            "--dry-run" => {}
            "-h" | "--help" => help = true,
            "--to" | "--token" | "--timeout" | "--parallel" => {
                let Some(value) = iter.next() else {
                    return fallback();
                };
                if matches!(text.as_str(), "--timeout" | "--parallel")
                    && value.to_string_lossy().trim().parse::<i64>().is_err()
                {
                    return fallback();
                }
            }
            other if other.starts_with("--to=") || other.starts_with("--token=") => {}
            other if other.starts_with("--timeout=") || other.starts_with("--parallel=") => {
                let value = other.split_once('=').map(|(_, v)| v).unwrap_or("");
                if value.trim().parse::<i64>().is_err() {
                    return fallback();
                }
            }
            other if other.starts_with('-') => return fallback(),
            _ => files += 1,
        }
    }

    if help {
        return fallback();
    }

    note(quiet, "zaku 0.1.0 -- 0s");

    if !hosts && !status {
        if files == 0 {
            error("nothing to upload. `zaku upload <file>`, or `--hosts` to see where it can go.");
            return ExitCode::from(1);
        }
        // Sending files drives the full host upload path, which has no port yet.
        return fallback();
    }

    let rows = match upload_rs::port::available() {
        Ok(rows) => rows,
        Err(_) => return fallback(),
    };

    let mut live: Vec<(String, Value)> = Vec::new();
    if status {
        rule(quiet, "upload hosts");
        note(
            quiet,
            "asking matchaup.my whether they are up; its own page says the feed takes a while",
        );
        let seen = match upload_rs::port::liveness(None, None) {
            Ok(seen) => seen,
            Err(_) => return fallback(),
        };
        for item in seen {
            let attrs = item
                .get("attrs")
                .cloned()
                .unwrap_or_else(|| Value::Object(Default::default()));
            live.push((text_field(&attrs, "key"), attrs));
        }
        let feed_failed = live.iter().any(|(_, attrs)| {
            !attrs
                .get("feed")
                .and_then(Value::as_str)
                .unwrap_or("")
                .is_empty()
        });
        if !live.is_empty() && feed_failed {
            return ExitCode::from(2);
        }
    } else {
        rule(quiet, "upload hosts");
    }

    if json {
        let mut payload: Vec<Value> = Vec::new();
        for row in &rows {
            let mut entry = row.clone();
            if !live.is_empty() {
                let key = text_field(row, "key");
                if let Some((_, attrs)) = live.iter().find(|(k, _)| *k == key)
                    && let Some(map) = entry.as_object_mut()
                {
                    let mut state = serde_json::Map::new();
                    for field in [
                        "key",
                        "name",
                        "state",
                        "response_ms",
                        "checked",
                        "age",
                        "reason",
                        "feed",
                    ] {
                        state.insert(
                            field.to_string(),
                            attrs.get(field).cloned().unwrap_or(Value::Null),
                        );
                    }
                    map.insert("state".to_string(), Value::Object(state));
                }
            }
            payload.push(entry);
        }
        let mut text = String::new();
        py_json(&Value::Array(payload), 0, &mut text);
        out_text(&text);
    }

    for row in &rows {
        let key = text_field(row, "key");
        let url = text_field(row, "url");
        let why = text_field(row, "why");
        let implemented = row
            .get("implemented")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let mark = if implemented { "ok" } else { "--" };
        let seen = live.iter().find(|(k, _)| *k == key);
        let mut head = format!("{mark}  {key:<10}");
        if let Some((_, attrs)) = seen {
            let state = text_field(attrs, "state");
            head.push_str(&format!(" {state:<8}"));
        }
        note(quiet, &format!("{head} {url}"));
        if let Some((_, attrs)) = seen {
            note(quiet, &format!("    {}", liveness_text(attrs)));
        }
        if !why.is_empty() {
            note(quiet, &format!("    {why}"));
        }
    }
    ExitCode::SUCCESS
}
