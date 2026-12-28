//! Glue for `zaku provider`: which manifest sources exist, and whether each is
//! usable right now.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value, json};

use super::common::{
    argument_error, banner, error, note, out_text, py_json, py_repr, unrecognized_args,
};

const PROG: &str = "provider";

fn help() -> ExitCode {
    super::appinfo::help_for(PROG)
}

fn missing_value(flag: &str) -> ExitCode {
    argument_error(PROG, &format!("argument {flag}: expected one argument"))
}

/// `argparse` treats a token that starts with `-` as an option, unless it is `-` or a negative
/// number and no option of this parser looks like one.
fn looks_like_option(token: &str) -> bool {
    token.starts_with('-') && token != "-" && super::common::py_int(token).is_none()
}

fn explicit_argument(flag: &str, value: Option<&str>) -> Option<ExitCode> {
    value.map(|value| {
        argument_error(
            PROG,
            &format!(
                "argument {flag}: ignored explicit argument {}",
                py_repr(value)
            ),
        )
    })
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut want_json = false;
    let mut quiet = false;
    let mut source: Option<String> = None;
    let mut have_action = false;
    let mut unrecognized: Vec<String> = Vec::new();

    let tokens: Vec<String> = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .map(|arg| arg.to_string_lossy().to_string())
        .collect();
    let mut iter = tokens.into_iter().peekable();
    let mut options_done = false;

    while let Some(token) = iter.next() {
        if !options_done && token == "--" {
            options_done = true;
            continue;
        }
        if !options_done && token.starts_with('-') && token != "-" {
            let (flag, inline) = match token.split_once('=') {
                Some((flag, value)) => (flag, Some(value)),
                None => (token.as_str(), None),
            };
            match flag {
                "-h" | "--help" => return help(),
                "--json" => {
                    if let Some(code) = explicit_argument(flag, inline) {
                        return code;
                    }
                    want_json = true;
                }
                "--quiet" => {
                    if let Some(code) = explicit_argument(flag, inline) {
                        return code;
                    }
                    quiet = true;
                }
                "--max-running" => {
                    let value = if let Some(value) = inline {
                        value.to_string()
                    } else {
                        match iter.peek() {
                            Some(next) if !looks_like_option(next) => {
                                iter.next().unwrap_or_default()
                            }
                            _ => return missing_value(flag),
                        }
                    };
                    if super::common::py_int(&value).is_none() {
                        return argument_error(
                            PROG,
                            &format!(
                                "argument --max-running: invalid int value: {}",
                                py_repr(&value)
                            ),
                        );
                    }
                }
                "--manifest-source" => {
                    let value = if let Some(value) = inline {
                        value.to_string()
                    } else {
                        match iter.peek() {
                            Some(next) if !looks_like_option(next) => {
                                iter.next().unwrap_or_default()
                            }
                            _ => return missing_value(flag),
                        }
                    };
                    if !matches!(value.as_str(), "mirror" | "archive" | "cdn" | "auto") {
                        return argument_error(
                            PROG,
                            &format!(
                                "argument --manifest-source: invalid choice: {} (choose from mirror, archive, cdn, auto)",
                                py_repr(&value)
                            ),
                        );
                    }
                    source = Some(value);
                }
                _ => unrecognized.push(token),
            }
            continue;
        }
        if !have_action {
            match token.as_str() {
                "list" | "status" => {
                    have_action = true;
                }
                other => {
                    return argument_error(
                        PROG,
                        &format!(
                            "argument action: invalid choice: {} (choose from list, status)",
                            py_repr(other)
                        ),
                    );
                }
            }
            continue;
        }
        unrecognized.push(token);
    }

    if !unrecognized.is_empty() {
        return unrecognized_args(&unrecognized);
    }
    let source = source.unwrap_or_else(|| "auto".to_string());

    banner(quiet);
    let rows = match provider_rs::port::list_providers() {
        Ok(rows) => rows,
        Err(e) => {
            error(&e);
            return ExitCode::from(1);
        }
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
