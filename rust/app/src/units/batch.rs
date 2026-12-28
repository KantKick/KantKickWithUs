//! Glue for `zaku batch`: list reading and its refusals are native; the queue
//! runs through the ported `batch-rs` helpers where available.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;

use super::appinfo::{arg_error, help_for};
use super::common::{banner, error, expand_user, note, rule};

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
    let mut branch = String::new();
    let mut max_threads: i64 = 0;
    let mut max_downloads: i64 = 0;

    let mut iter = matches.get_many::<OsString>("args").into_iter().flatten();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        if text == "-h" || text == "--help" {
            return help_for("batch");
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
                | "--allow-in-steam-library"
                | "--lancache"
                | "--all-platforms"
                | "--all-languages"
                | "--all-archs"
                | "--manifest-only"
                | "--verify-all"
                | "--fix" => {}
                "--via" => {
                    let Some(value) = take_value(&mut iter, inline.clone()) else {
                        return arg_error("batch", "argument --via: expected one argument");
                    };
                    via = value;
                }
                "--cellid" => {
                    let Some(value) = take_value(&mut iter, inline.clone()) else {
                        return arg_error("batch", "argument --cellid: expected one argument");
                    };
                    cellid = value;
                }
                "--branch" => {
                    let Some(value) = take_value(&mut iter, inline.clone()) else {
                        return arg_error("batch", "argument --branch: expected one argument");
                    };
                    branch = value;
                }
                "--max-threads" => {
                    let Some(value) = take_value(&mut iter, inline.clone()) else {
                        return arg_error("batch", "argument --max-threads: expected one argument");
                    };
                    match value.trim().parse::<i64>() {
                        Ok(number) => max_threads = number,
                        Err(_) => {
                            return arg_error(
                                "batch",
                                &format!("argument --max-threads: invalid int value: '{value}'"),
                            );
                        }
                    }
                }
                "--max-downloads" => {
                    let Some(value) = take_value(&mut iter, inline.clone()) else {
                        return arg_error(
                            "batch",
                            "argument --max-downloads: expected one argument",
                        );
                    };
                    match value.trim().parse::<i64>() {
                        Ok(number) => max_downloads = number,
                        Err(_) => {
                            return arg_error(
                                "batch",
                                &format!("argument --max-downloads: invalid int value: '{value}'"),
                            );
                        }
                    }
                }
                "--max-running" => {
                    let Some(value) = take_value(&mut iter, inline.clone()) else {
                        return arg_error("batch", "argument --max-running: expected one argument");
                    };
                    if value.trim().parse::<i64>().is_err() {
                        return arg_error(
                            "batch",
                            &format!("argument --max-running: invalid int value: '{value}'"),
                        );
                    }
                }
                _ => {
                    let value_flags = [
                        "--folder",
                        "--out",
                        "--manifest-source",
                        "--provider",
                        "--os",
                        "--osarch",
                        "--connections",
                        "--depotdownloader",
                        "--steamcmd",
                        "--steam-home",
                        "--steam-user",
                        "--steam-pass",
                        "--depotkey",
                        "--keys-file",
                        "--entitlement",
                        "--steam-root",
                        "--library",
                        "--branch-password",
                        "--beta-password",
                        "--package-token",
                    ];
                    if value_flags.contains(&name) {
                        if take_value(&mut iter, inline.clone()).is_none() {
                            return arg_error(
                                "batch",
                                &format!("argument {name}: expected one argument"),
                            );
                        }
                    } else {
                        return arg_error("batch", &format!("unrecognized arguments: {text}"));
                    }
                }
            }
            continue;
        }
        if list.is_empty() {
            list = text;
        } else {
            return arg_error("batch", &format!("unrecognized arguments: {text}"));
        }
    }
    let _ = (branch, max_threads, max_downloads);

    if list.is_empty() {
        return arg_error("batch", "the following arguments are required: list");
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
        let path = expand_user(&list);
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
    error("batch execution is not available in the native port");
    ExitCode::from(1)
}
