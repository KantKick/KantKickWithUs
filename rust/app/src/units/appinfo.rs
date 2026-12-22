//! Glue for `zaku info`: resolves an app id and shows its depots. The argument
//! refusal is answered here; network/app-info routes fall back.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{banner, error, fallback, rule};

#[allow(dead_code)]
fn wired() {
    let _ = appinfo_rs::port::vdf_loads;
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut app = String::new();
    let mut folder = String::new();
    let mut quiet = false;

    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy();
        let mut take = |name: &str| -> Option<String> {
            if let Some(rest) = text.strip_prefix(&format!("{name}=")) {
                return Some(rest.to_string());
            }
            iter.next().map(|v| v.to_string_lossy().to_string())
        };
        match text.as_ref() {
            "--quiet" => quiet = true,
            "--json" | "--all" | "--validate" | "--dry-run" | "--include-shared" => {}
            "-h" | "--help" => return fallback(),
            "--folder" | "--out" | "--branch" | "--manifest-source" | "--provider" | "--os"
            | "--osarch" | "--max-running" | "--steam-user" | "--steam-pass" | "--steamcmd"
            | "--depotdownloader" | "--steam-home" | "--app-info-route" => {
                let Some(value) = take(text.as_ref()) else {
                    return fallback();
                };
                if text.starts_with("--folder") {
                    folder = value;
                }
            }
            other
                if other.starts_with("--folder=")
                    || other.starts_with("--out=")
                    || other.starts_with("--branch=")
                    || other.starts_with("--manifest-source=")
                    || other.starts_with("--provider=")
                    || other.starts_with("--os=")
                    || other.starts_with("--osarch=")
                    || other.starts_with("--max-running=")
                    || other.starts_with("--steam-user=")
                    || other.starts_with("--steam-pass=")
                    || other.starts_with("--steamcmd=")
                    || other.starts_with("--depotdownloader=")
                    || other.starts_with("--steam-home=")
                    || other.starts_with("--app-info-route=") =>
            {
                if let Some(rest) = other.strip_prefix("--folder=") {
                    folder = rest.to_string();
                }
            }
            other if other.starts_with('-') => return fallback(),
            other => {
                if !app.is_empty() {
                    return fallback();
                }
                app = other.to_string();
            }
        }
    }

    if !app.is_empty() || !folder.is_empty() {
        return fallback();
    }
    let query = app.trim();
    if query.chars().all(|c| c.is_ascii_digit()) && !query.is_empty() {
        return fallback();
    }
    if !folder.is_empty() {
        return fallback();
    }

    banner(quiet);
    rule(quiet, "resolving");
    error(
        "cannot work out which app '' is. Pass a numeric app id, or --folder with a directory the game is in.",
    );
    ExitCode::from(1)
}
