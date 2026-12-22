//! Glue for `zaku plan`: the missing app-id refusal is answered here; valid
//! plans fall back to the ported build/plan route.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{banner, error, fallback};

const VALUE_FLAGS: [&str; 24] = [
    "--provider",
    "--out",
    "--os",
    "--osarch",
    "--branch",
    "--manifest-source",
    "--emit",
    "--only",
    "--exclude",
    "--depotkey",
    "--keys-file",
    "--entitlement",
    "--steam-root",
    "--library",
    "--connections",
    "--max-threads",
    "--max-downloads",
    "--depotdownloader",
    "--steamcmd",
    "--steam-home",
    "--steam-user",
    "--steam-pass",
    "--max-running",
    "--cellid",
];

const BOOL_FLAGS: [&str; 21] = [
    "--json",
    "--quiet",
    "--include-language",
    "--allow-suspect-key",
    "--no-config-vdf",
    "--no-keydb",
    "--no-manifesthub",
    "--app-info",
    "--allow-in-steam-library",
    "--no-validate",
    "--keep-going",
    "--dry-run",
    "--validate",
    "--include-shared",
    "--lancache",
    "--steamless",
    "--api-emulator",
    "--game-fixes",
    "--all-platforms",
    "--public",
    "--login",
];

pub fn parse_qualified(matches: &ArgMatches) -> bool {
    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy();
        if text == "-h" || text == "--help" {
            return false;
        }
        if text.starts_with('-') {
            let name = text.split('=').next().unwrap_or("");
            if BOOL_FLAGS.contains(&name) {
                continue;
            }
            if VALUE_FLAGS.contains(&name) {
                if !text.contains('=') && iter.next().is_none() {
                    return false;
                }
                continue;
            }
            return false;
        }
    }
    true
}

#[allow(dead_code)]
fn wired() {
    let _ = plan_rs::port::human_size;
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut app = String::new();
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
            if name == "--quiet" {
                quiet = true;
            }
            if VALUE_FLAGS.contains(&name) && !text.contains('=') && iter.next().is_none() {
                return fallback();
            }
            continue;
        }
        if app.is_empty() {
            app = text.to_string();
        }
    }

    let app = app.trim();
    if app.is_empty() || app == "-" || std::path::Path::new(app).is_file() {
        if app.is_empty() {
            banner(quiet);
            error("no app id given");
            return ExitCode::from(1);
        }
        return fallback();
    }
    if !parse_qualified(matches) {
        return fallback();
    }
    fallback()
}
