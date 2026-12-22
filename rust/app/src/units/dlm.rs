//! Glue for `zaku download`: fetch arbitrary URLs with aria2, Surge or the
//! built-in engine.
//!
//! Argument validation and the empty-queue refusals answer natively; a real
//! download run falls back to the original.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{banner, err_line, fallback};

#[allow(dead_code)]
fn wired() {
    let _ = dlm_rs::port::available;
    let _ = dlm_rs::port::summarise;
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut quiet = false;
    let mut name = String::new();
    let mut urls: Vec<String> = Vec::new();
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
            "--json" | "--force" => {}
            "--quiet" => quiet = true,
            "--max-running" | "--engine" | "--connections" => {
                if take(text.as_str()).is_none() {
                    return fallback();
                }
            }
            "--name" => match take("--name") {
                Some(value) => name = value,
                None => return fallback(),
            },
            other
                if other.starts_with("--max-running=")
                    || other.starts_with("--engine=")
                    || other.starts_with("--connections=") => {}
            other if other.starts_with("--name=") => {
                name = other["--name=".len()..].to_string();
            }
            "-h" | "--help" => return fallback(),
            other if other.starts_with('-') => return fallback(),
            other => urls.push(other.to_string()),
        }
    }

    let name = name.trim().to_string();
    let urls: Vec<String> = urls
        .into_iter()
        .map(|url| url.trim().to_string())
        .filter(|url| !url.is_empty())
        .collect();
    banner(quiet);
    if !name.is_empty() && urls.len() != 1 {
        err_line("--name names one file, so it only makes sense with one URL");
        return ExitCode::from(2);
    }
    if urls.is_empty() {
        err_line("nothing to download");
        return ExitCode::from(2);
    }
    fallback()
}
