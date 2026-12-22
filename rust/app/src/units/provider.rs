//! Glue for `zaku provider`: which manifest sources exist, and whether each is
//! usable right now.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value, json};

use super::common::{banner, fallback, note, out_text, py_json};

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut want_json = false;
    let mut quiet = false;
    let mut source = "auto".to_string();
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
            "--max-running" | "--out" => {
                if take(text.as_str()).is_none() {
                    return fallback();
                }
            }
            "--manifest-source" => match take("--manifest-source") {
                Some(value) => source = value,
                None => return fallback(),
            },
            other if other.starts_with("--max-running=") || other.starts_with("--out=") => {}
            other if other.starts_with("--manifest-source=") => {
                source = other["--manifest-source=".len()..].to_string();
            }
            "-h" | "--help" => return fallback(),
            other if other.starts_with('-') => return fallback(),
            "list" | "status" => {}
            _ => return fallback(),
        }
    }
    if !matches!(source.as_str(), "" | "mirror" | "archive" | "cdn" | "auto") {
        return fallback();
    }
    let source = if source.is_empty() {
        "auto".to_string()
    } else {
        source
    };

    banner(quiet);
    let rows = match provider_rs::port::list_providers() {
        Ok(rows) => rows,
        Err(_) => return fallback(),
    };

    if want_json {
        let mut root = Map::new();
        root.insert("providers".to_string(), Value::Array(rows.clone()));
        let mut text = String::new();
        py_json(&Value::Object(root), 2, 0, &mut text);
        out_text(&text);
    } else {
        for row in &rows {
            let name = row.get("name").and_then(Value::as_str).unwrap_or("");
            let configured = row
                .get("configured")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            let quota = row.get("quota").and_then(Value::as_str).unwrap_or("");
            let state = if configured { "ready" } else { "no key" };
            let extra = if quota.is_empty() {
                String::new()
            } else {
                format!("  {quota}")
            };
            note(quiet, &format!("{name:<8} {state}{extra}"));
        }
        note(quiet, "");
        note(
            quiet,
            "a local directory works with no key at all: --provider ./path/to/package",
        );
        note(quiet, "");
        note(quiet, &format!("manifest source: {source}"));
        match source.as_str() {
            "mirror" => note(
                quiet,
                "  the mirror, and nothing else. One HTTPS GET, no third party in the path",
            ),
            "archive" => note(
                quiet,
                "  the Internet Archive's snapshot of ManifestHub -- a second host with no key, keyed by app id, and uneven per-depot coverage",
            ),
            "cdn" => note(
                quiet,
                "  a request code from a third-party service, then the manifest from Valve's own content host. The service learns which manifests you ask for",
            ),
            _ => note(
                quiet,
                "  the default, and the mirror, then the archive, then the content host -- each later one only when the one before it said it did not have the build. The archive is skipped when the app id is not known, and a route that could not answer is reported rather than worked around",
            ),
        }
    }
    let _ = json!(null);
    ExitCode::SUCCESS
}
