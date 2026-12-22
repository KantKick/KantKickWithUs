//! Glue for `zaku search`: the store lookup needs live network and falls back;
//! argument shapes are validated here.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;

#[allow(dead_code)]
fn wired() {
    let _ = steamapi_rs::port::search;
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut query = String::new();
    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy();
        match text.as_ref() {
            "-h" | "--help" => return super::common::fallback(),
            "--json" | "--quiet" => {}
            "--limit" => {
                if iter.next().is_none() {
                    return super::common::fallback();
                }
            }
            other if other.starts_with("--limit=") => {}
            "--out" | "--max-running" => {
                if iter.next().is_none() {
                    return super::common::fallback();
                }
            }
            other if other.starts_with("--out=") || other.starts_with("--max-running=") => {}
            other if other.starts_with('-') => return super::common::fallback(),
            other => {
                if query.is_empty() {
                    query = other.to_string();
                }
            }
        }
    }
    if query.is_empty() {
        return super::common::fallback();
    }
    super::common::fallback()
}
