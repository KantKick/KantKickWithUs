//! Glue for `zaku csrin`: browse cs.rin.ru threads and queue their files.
//!
//! The argument validation and usage refusals answer natively; the network
//! actions (search, latest, topic, get) fall back to the original for now.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{banner, err_line, fallback};

#[allow(dead_code)]
fn wired() {
    let _ = csrin_rs::port::topic_id_of;
    let _ = csrin_rs::port::safe_name;
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut quiet = false;
    let mut action: Option<String> = None;
    let mut target: Option<String> = None;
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
        match text.as_str() {
            "--json" | "--links" | "--force" => {}
            "--quiet" => quiet = true,
            "--max-running" | "--forum" | "--engine" | "--connections" | "--limit" => {
                if take(text.as_str()).is_none() {
                    return fallback();
                }
            }
            other
                if other.starts_with("--max-running=")
                    || other.starts_with("--forum=")
                    || other.starts_with("--engine=")
                    || other.starts_with("--connections=")
                    || other.starts_with("--limit=") => {}
            "-h" | "--help" => return fallback(),
            other if other.starts_with('-') => return fallback(),
            other => {
                if action.is_none() {
                    if !matches!(other, "search" | "latest" | "topic" | "get") {
                        return fallback();
                    }
                    action = Some(other.to_string());
                } else if target.is_none() {
                    target = Some(other.to_string());
                } else {
                    return fallback();
                }
            }
        }
    }

    let action = action.unwrap_or_else(|| "search".to_string());
    let target = target.unwrap_or_default();
    let trimmed = target.trim();
    banner(quiet);

    match action.as_str() {
        "search" if trimmed.is_empty() => {
            err_line("a search term goes after the action: 'zaku csrin search \"hollow knight\"'");
            ExitCode::from(2)
        }
        "topic" if trimmed.is_empty() => {
            err_line("a topic id goes after `topic`: zaku csrin topic 123456");
            ExitCode::from(2)
        }
        "get" if trimmed.is_empty() => {
            err_line("a topic id goes after `get`: zaku csrin get 123456 --out DIR");
            ExitCode::from(2)
        }
        _ => fallback(),
    }
}
