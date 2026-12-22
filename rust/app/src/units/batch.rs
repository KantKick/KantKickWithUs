//! Glue for `zaku batch`: list reading and its refusals are native; running the
//! queue falls back to the original.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{banner, error, fallback, note, rule};

#[allow(dead_code)]
fn wired() {
    let _ = batch_rs::port::read_apps;
}

fn take_value<'a, I: Iterator<Item = &'a OsString>>(
    iter: &mut I,
    inline: Option<String>,
) -> Option<String> {
    if let Some(v) = inline {
        return Some(v);
    }
    iter.next().map(|v| v.to_string_lossy().to_string())
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut list = String::new();
    let mut via = "depots".to_string();
    let mut quiet = false;
    let mut dry_run = false;
    let mut cellid = String::new();

    let mut iter = matches.get_many::<OsString>("args").into_iter().flatten();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        if text == "-h" || text == "--help" {
            return fallback();
        }
        if text.starts_with('-') {
            let name = text.split('=').next().unwrap_or("");
            let inline = text.split_once('=').map(|(_, v)| v.to_string());
            match name {
                "--quiet" => quiet = true,
                "--dry-run" => dry_run = true,
                "--json"
                | "--include-shared"
                | "--validate"
                | "--api-emulator"
                | "--steamless"
                | "--game-fixes"
                | "--allow-in-steam-library" => {}
                "--via" => {
                    let Some(value) = take_value(&mut iter, inline.clone()) else {
                        return fallback();
                    };
                    via = value;
                }
                "--cellid" => {
                    let Some(value) = take_value(&mut iter, inline.clone()) else {
                        return fallback();
                    };
                    cellid = value;
                }
                _ => {
                    let value_flags = [
                        "--folder",
                        "--out",
                        "--branch",
                        "--manifest-source",
                        "--provider",
                        "--os",
                        "--osarch",
                        "--max-threads",
                        "--max-downloads",
                        "--connections",
                        "--depotdownloader",
                        "--steamcmd",
                        "--steam-home",
                        "--steam-user",
                        "--steam-pass",
                        "--max-running",
                        "--depotkey",
                        "--keys-file",
                        "--entitlement",
                        "--steam-root",
                        "--library",
                    ];
                    if value_flags.contains(&name) {
                        if take_value(&mut iter, inline.clone()).is_none() {
                            return fallback();
                        }
                    } else {
                        return fallback();
                    }
                }
            }
            continue;
        }
        if list.is_empty() {
            list = text;
        }
    }

    if list.is_empty() {
        return fallback();
    }

    banner(quiet);
    rule(quiet, "reading the list");
    let raw_cell = cellid.trim();
    if !raw_cell.is_empty() && !raw_cell.chars().all(|c| c.is_ascii_digit()) {
        error(&format!(
            "--cellid must be a CDN cell number, not '{raw_cell}'. Leave it out to use the cell Steam suggests, which is what a run reported in its log as 'Using Steam3 suggested CellID: N'."
        ));
        return ExitCode::from(1);
    }
    if list != "-" {
        let path = super::common::expand_user(&list);
        if !std::path::Path::new(&path).is_file() {
            error(&format!(
                "cannot read the app list {}: No such file or directory",
                super::common::norm_path(&path)
            ));
            return ExitCode::from(1);
        }
    }
    let apps = match batch_rs::port::read_apps(list.clone()) {
        Ok(apps) => apps,
        Err(message) => {
            let text = message.strip_prefix("SystemExit: ").unwrap_or(&message);
            error(text);
            return ExitCode::from(1);
        }
    };
    if apps.is_empty() {
        error(&format!(
            "{list} lists no apps. One app id or game name per line; `#` starts a comment."
        ));
        return ExitCode::from(1);
    }
    note(quiet, &format!("{} app(s) from {list}", apps.len()));
    if !matches!(via.as_str(), "depots" | "app") {
        error(&format!(
            "--via must be 'depots' or 'app', not '{}'",
            via.replace('\'', "\\'")
        ));
        return ExitCode::from(1);
    }
    if dry_run {
        note(quiet, "--dry-run: nothing will be downloaded");
    }
    fallback()
}
