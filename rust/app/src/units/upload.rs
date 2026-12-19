//! Glue from the front door to `upload-rs`: `zaku upload --hosts` lists the
//! supported hosts and `zaku upload` with no arguments prints the usage error.
//!
//! Upload sending and `--status` still fall back to the original for now, so
//! the recorded CLI cases stay byte-identical.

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

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut hosts = matches.get_count("hosts") > 0;
    let mut help = matches.get_count("help") > 0;
    let mut quiet = false;
    let mut json = false;
    let mut status = false;
    let mut files = 0usize;

    for arg in matches.get_many::<OsString>("args").into_iter().flatten() {
        let text = arg.to_string_lossy();
        match text.as_ref() {
            "--hosts" => hosts = true,
            "--quiet" => quiet = true,
            "--json" => json = true,
            "--status" => status = true,
            "-h" | "--help" => help = true,
            other if other.starts_with('-') => return fallback(),
            _ => files += 1,
        }
    }

    if help {
        return fallback();
    }

    note(quiet, "zaku 0.1.0 -- 0s");

    if status {
        // `--status` asks the live matchaup.my feed; keep the original path.
        return fallback();
    }

    if !hosts {
        if files == 0 {
            error("nothing to upload. `zaku upload <file>`, or `--hosts` to see where it can go.");
            return ExitCode::from(1);
        }
        return fallback();
    }

    rule(quiet, "upload hosts");
    let rows = match upload_rs::port::available() {
        Ok(rows) => rows,
        Err(_) => return fallback(),
    };

    if json {
        let mut text = String::new();
        py_json(&Value::Array(rows.clone()), 0, &mut text);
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
        let head = format!("{mark}  {key:<10}");
        note(quiet, &format!("{head} {url}"));
        if !why.is_empty() {
            note(quiet, &format!("    {why}"));
        }
    }
    ExitCode::SUCCESS
}
