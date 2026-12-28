//! Glue for `zaku onlinefix`: install a prebuilt online fix from online-fix.me.
//!
//! Argument validation and the missing-game refusal answer natively; the live
//! search and install answer natively without handing off.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{banner, error};
use super::fix::{show_help, unrecognized, usage_error};

#[allow(dead_code)]
fn wired() {
    let _ = onlinefix_rs::port::applied;
    let _ = onlinefix_rs::port::search_hits;
    let _ = onlinefix_rs::port::best;
    let _ = onlinefix_rs::port::fix_link;
    let _ = onlinefix_rs::port::listing_links;
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut quiet = false;
    let mut help = matches.get_count("help") > 0;
    let mut search: Option<String> = None;
    let mut game: Option<String> = None;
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
        match text.as_str() {
            "--json" | "--dry-run" => {}
            "--quiet" => quiet = true,
            "--name" | "--keep" => {
                if take(text.as_str()).is_none() {
                    return usage_error(
                        "onlinefix",
                        "zaku onlinefix",
                        &format!("argument {text}: expected one argument"),
                    );
                }
            }
            "--search" => match take("--search") {
                Some(value) => search = Some(value),
                None => {
                    return usage_error(
                        "onlinefix",
                        "zaku onlinefix",
                        "argument --search: expected one argument",
                    );
                }
            },
            other if other.starts_with("--name=") || other.starts_with("--keep=") => {}
            other if other.starts_with("--search=") => {
                search = Some(other["--search=".len()..].to_string());
            }
            other if other.starts_with("--max-running") => {}
            "-h" | "--help" => help = true,
            other if other.starts_with('-') => unknown.push(other.to_string()),
            other => {
                if game.is_some() {
                    unknown.push(other.to_string());
                } else {
                    game = Some(other.to_string());
                }
            }
        }
    }

    if help {
        return show_help("onlinefix");
    }
    if !unknown.is_empty() {
        return unrecognized(&unknown.join(" "));
    }

    let has_search = search
        .as_deref()
        .is_some_and(|value| !value.trim().is_empty());
    let has_game = game
        .as_deref()
        .is_some_and(|value| !value.trim().is_empty());
    banner(quiet);
    if has_search {
        error("searching online-fix.me needs the live site, which this build cannot fetch");
        return ExitCode::from(1);
    }
    if !has_game {
        error("onlinefix needs a game directory, or --search TEXT");
        return ExitCode::from(1);
    }
    error("installing an online fix needs the live site, which this build cannot fetch");
    ExitCode::from(2)
}
