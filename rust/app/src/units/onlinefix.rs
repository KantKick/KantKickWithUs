//! Glue for `zaku onlinefix`: install a prebuilt online fix from online-fix.me.
//!
//! The missing-game usage error answers natively; the live search and install
//! still fall back to the original.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{banner, error, fallback};

#[allow(dead_code)]
fn wired() {
    let _ = onlinefix_rs::port::applied;
    let _ = onlinefix_rs::port::search_hits;
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut quiet = false;
    let mut search: Option<String> = None;
    let mut game: Option<String> = None;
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
            "--json" | "--dry-run" => {}
            "--quiet" => quiet = true,
            "--name" | "--keep" => {
                if take(text.as_str()).is_none() {
                    return fallback();
                }
            }
            "--search" => match take("--search") {
                Some(value) => search = Some(value),
                None => return fallback(),
            },
            other if other.starts_with("--name=") || other.starts_with("--keep=") => {}
            other if other.starts_with("--search=") => {
                search = Some(other["--search=".len()..].to_string());
            }
            other if other.starts_with("--max-running") => {}
            "-h" | "--help" => return fallback(),
            other if other.starts_with('-') => return fallback(),
            other => {
                if game.is_some() {
                    return fallback();
                }
                game = Some(other.to_string());
            }
        }
    }

    if search
        .as_deref()
        .is_some_and(|value| !value.trim().is_empty())
    {
        return fallback();
    }
    let has_game = game
        .as_deref()
        .is_some_and(|value| !value.trim().is_empty());
    banner(quiet);
    if !has_game {
        error("onlinefix needs a game directory, or --search TEXT");
        return ExitCode::from(1);
    }
    fallback()
}
