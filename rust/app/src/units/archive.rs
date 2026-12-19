//! Glue for `zaku archive`: packs a patched game folder with 7-Zip or WinRAR,
//! lists the archivers (`--tools`), or says what a dry run would do.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value, json};

use super::common::{banner, error, fallback, note, out_text, py_json, rule};

const CANDIDATES_7Z: [&str; 2] = [
    r"C:\Program Files\7-Zip\7z.exe",
    r"C:\Program Files (x86)\7-Zip\7z.exe",
];
const CANDIDATES_RAR: [&str; 2] = [
    r"C:\Program Files\WinRAR\Rar.exe",
    r"C:\Program Files (x86)\WinRAR\Rar.exe",
];

fn marker_attrs<'a>(item: &'a Value, class: &str) -> Option<&'a Map<String, Value>> {
    let map = item.as_object()?;
    if map.get("$object").and_then(Value::as_str) != Some(class) {
        return None;
    }
    map.get("attrs")?.as_object()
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
    if value < 0 {
        format!("-{out}")
    } else {
        out
    }
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut want_json = false;
    let mut quiet = false;
    let mut tools_list = false;
    let mut dry_run = false;
    let mut zip = String::new();
    let mut format = String::new();
    let mut tag = String::new();
    let mut extras: Vec<String> = Vec::new();
    let mut games: Vec<String> = Vec::new();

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
        } else if text == "--tools" {
            tools_list = true;
        } else if text == "--dry-run" {
            dry_run = true;
        } else if text == "-h" || text == "--help" {
            return fallback();
        } else if text == "--zip" || text.starts_with("--zip=") {
            match take("--zip") {
                Some(value) => zip = value,
                None => return fallback(),
            }
        } else if text == "--format" || text.starts_with("--format=") {
            match take("--format") {
                Some(value) => format = value,
                None => return fallback(),
            }
        } else if text == "--tag" || text.starts_with("--tag=") {
            match take("--tag") {
                Some(value) => tag = value,
                None => return fallback(),
            }
        } else if text == "--add" || text.starts_with("--add=") {
            match take("--add") {
                Some(value) => extras.push(value),
                None => return fallback(),
            }
        } else if text == "--upload" || text.starts_with("--upload=") {
            return fallback();
        } else if text == "--upload-token" || text.starts_with("--upload-token=") {
            if take("--upload-token").is_none() {
                return fallback();
            }
        } else if text == "--max-running" || text.starts_with("--max-running=") {
            if take("--max-running").is_none() {
                return fallback();
            }
        } else if text.starts_with('-') {
            return fallback();
        } else {
            games.push(text);
        }
    }

    if !matches!(format.as_str(), "" | "7z" | "rar") {
        return fallback();
    }
    let games: Vec<String> = games.into_iter().filter(|g| !g.is_empty()).collect();

    banner(quiet);

    if tools_list {
        let rows = match archive_rs::port::available() {
            Ok(rows) => rows,
            Err(_) => return fallback(),
        };
        rule(quiet, "archivers");
        for row in &rows {
            let tool = row.get("tool").and_then(Value::as_str).unwrap_or_default();
            let path = row
                .get("path")
                .and_then(Value::as_str)
                .unwrap_or_default();
            let installed = row
                .get("installed")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            let mark = if installed { "ok" } else { "--" };
            let where_text = if !path.is_empty() {
                path.to_string()
            } else {
                match tool {
                    "7z" => CANDIDATES_7Z.join(", "),
                    _ => CANDIDATES_RAR.join(", "),
                }
            };
            note(quiet, &format!("{mark}  {tool:<4} {where_text}"));
        }
        return ExitCode::SUCCESS;
    }

    if games.is_empty() {
        error("nothing to pack. `zaku archive \"<game dir>\"`, or `--tools` to see which archivers are installed.");
        return ExitCode::from(1);
    }

    // `archive-rs` writes its dry-run and pack notes straight to stderr and knows
    // nothing about `--quiet`; let the original silence them.
    if quiet {
        return fallback();
    }

    let mut code = 0u8;
    for target in &games {
        let extras_value = if extras.is_empty() {
            None
        } else {
            Some(Value::Array(
                extras.iter().cloned().map(Value::String).collect(),
            ))
        };
        let made = match archive_rs::port::build(
            Value::String(target.clone()),
            Value::String(zip.clone()),
            format.clone(),
            dry_run,
            tag.clone(),
            extras_value,
        ) {
            Ok(value) => value,
            Err(message) => {
                if let Some(rest) = message.strip_prefix("SystemExit: ") {
                    error(rest);
                    return ExitCode::from(1);
                }
                let text = message
                    .strip_prefix("archive.ArchiverMissing: ")
                    .or_else(|| message.strip_prefix("archive.ExtrasError: "))
                    .or_else(|| message.strip_prefix("FileNotFoundError: "))
                    .unwrap_or(&message);
                error(text);
                code = 2;
                continue;
            }
        };
        let Some(attrs) = marker_attrs(&made, "Archive") else {
            return fallback();
        };
        let archive = attrs
            .get("archive")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        let tool = attrs
            .get("tool")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        let files = attrs.get("files").and_then(Value::as_i64).unwrap_or(0);
        let bytes_in = attrs
            .get("bytes_in")
            .and_then(Value::as_i64)
            .unwrap_or(0);
        let notes = attrs
            .get("notes")
            .cloned()
            .unwrap_or_else(|| json!([]));

        if want_json {
            let mut doc = Map::new();
            doc.insert("archive".to_string(), Value::String(archive));
            doc.insert("tool".to_string(), Value::String(tool));
            doc.insert("files".to_string(), json!(files));
            doc.insert("bytes_in".to_string(), json!(bytes_in));
            doc.insert("notes".to_string(), notes);
            let mut text = String::new();
            py_json(&Value::Object(doc), 1, 0, &mut text);
            out_text(&text);
        } else {
            note(
                quiet,
                &format!(
                    "{archive} - {files} files, {} bytes in, packed by {tool}",
                    commas(bytes_in)
                ),
            );
        }
    }

    if code == 0 {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(code)
    }
}
