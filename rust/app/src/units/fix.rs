//! Glue for `zaku fix`: act on what `zaku scan` detected, or undo it.
//!
//! The missing-game usage error answers natively; the patch pipeline still
//! falls back to the original.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{banner, error, fallback};

const VALUE_FLAGS: [&str; 9] = [
    "--list",
    "--all-under",
    "--max-running",
    "--drm",
    "--gbe-dir",
    "--engine-dir",
    "--appid",
    "--zakuro-dir",
    "--to-zip",
];

const BOOL_FLAGS: [&str; 11] = [
    "--no-emulator",
    "--no-api-emulator",
    "--no-steamless",
    "--force-interfaces",
    "--restore",
    "--dry-run",
    "--allow-in-steam-library",
    "--force",
    "--quiet",
    "--json",
    "--log-run",
];

#[allow(dead_code)]
fn wired() {
    let _ = fix_rs::port::plan_for;
    let _ = fix_rs::port::suggested_command;
    let _ = fix_rs::port::many;
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut quiet = false;
    let mut games = 0usize;
    let mut has_list = false;
    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        if text == "--quiet" {
            quiet = true;
        } else if text == "--list" || text.starts_with("--list=") {
            has_list = true;
            if text == "--list" && iter.next().is_none() {
                return fallback();
            }
        } else if text == "--all-under" || text.starts_with("--all-under=") {
            has_list = true;
            if text == "--all-under" && iter.next().is_none() {
                return fallback();
            }
        } else if VALUE_FLAGS.contains(&text.as_str()) {
            if iter.next().is_none() {
                return fallback();
            }
        } else if BOOL_FLAGS.contains(&text.as_str())
            || VALUE_FLAGS
                .iter()
                .any(|flag| text.starts_with(&format!("{flag}=")))
        {
        } else if text == "-h" || text == "--help" || text.starts_with('-') {
            return fallback();
        } else {
            games += 1;
        }
    }
    if games == 0 && !has_list {
        banner(quiet);
        error(
            "no game directory given: pass one as an argument, or --list FILE, or --all-under DIR",
        );
        return ExitCode::from(1);
    }
    fallback()
}
