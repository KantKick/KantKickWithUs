//! Glue for `zaku verify`: the missing app/folder refusal is native; checks
//! fall back to the ported verify route.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{banner, error, fallback, rule};

#[allow(dead_code)]
fn wired() {
    let _ = verify_depot_rs::port::report;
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
        if text == "-h" || text == "--help" {
            return fallback();
        }
        if text.starts_with('-') {
            let name = text.split('=').next().unwrap_or("");
            let val_flags = [
                "--folder",
                "--out",
                "--branch",
                "--manifest-source",
                "--provider",
                "--depot-ids",
                "--skip-depot",
                "--os",
                "--osarch",
                "--manifest",
                "--depot",
                "--max-running",
                "--steam-user",
                "--steam-pass",
                "--steamcmd",
                "--depotdownloader",
                "--steam-home",
            ];
            if name == "--quiet" {
                quiet = true;
            }
            if val_flags.contains(&name) && !text.contains('=') {
                let Some(value) = iter.next() else {
                    return fallback();
                };
                if name == "--folder" {
                    folder = value.to_string_lossy().to_string();
                }
            } else if name == "--folder"
                && let Some(rest) = text.strip_prefix("--folder=")
            {
                folder = rest.to_string();
            }
            continue;
        }
        if app.is_empty() {
            app = text.to_string();
        }
    }

    if !app.trim().is_empty() || !folder.is_empty() {
        return fallback();
    }
    banner(quiet);
    rule(quiet, "resolving");
    error(
        "cannot work out which app '' is. Pass a numeric app id, or --folder with a directory the game is in.",
    );
    ExitCode::from(1)
}
