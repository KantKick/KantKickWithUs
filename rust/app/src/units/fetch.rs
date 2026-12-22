//! Glue for `zaku get`, `getraw` and `auto`: argument refusals and destination
//! guards are answered natively; downloads fall back.

use std::ffi::OsString;
use std::path::Path;
use std::process::ExitCode;

use clap::ArgMatches;

use super::common::{banner, error, expand_user, fallback, norm_path};

#[allow(dead_code)]
fn wired() {
    let _ = fetch_rs::port::summarise;
}

const VALUE_FLAGS: [&str; 25] = [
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
    "--app-id",
];

const BOOL_FLAGS: [&str; 18] = [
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
    "--lancache",
    "--steamless",
    "--api-emulator",
    "--game-fixes",
    "--login",
];

fn guard_out(out: &str, allow: bool) -> Option<ExitCode> {
    if allow || out.is_empty() {
        return None;
    }
    let dest = norm_path(&expand_user(out));
    let (_, library) = crate::web::state::guard_destination(Path::new(&dest), "download")?;
    let lib = norm_path(&library.to_string_lossy());
    error(&format!(
        "{dest} is inside the Steam library at {lib}. This tool writes downloads, not installs, and putting one there makes Steam's view of the library and the disk disagree. Point --out somewhere else -- a plain empty directory is fine. If you know the existing library is not managed by Steam and you want the game beside it anyway, pass --allow-in-steam-library; nothing is written inside steamapps/ either way."
    ));
    Some(ExitCode::from(1))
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

pub fn run(command: &str, matches: &ArgMatches) -> ExitCode {
    let mut app = String::new();
    let mut out = String::new();
    let mut allow = false;
    let mut quiet = false;
    let mut app_id: i64 = 0;
    let mut depots = 0usize;
    let mut depot_file = String::new();
    let mut cellid = String::new();
    let mut unknown = false;

    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        if text == "-h" || text == "--help" {
            return fallback();
        }
        if text.starts_with('-') {
            let name = text.split('=').next().unwrap_or("");
            let inline = text.split_once('=').map(|(_, v)| v.to_string());

            if BOOL_FLAGS.contains(&name) {
                match name {
                    "--quiet" => quiet = true,
                    "--allow-in-steam-library" => allow = true,
                    _ => {}
                }
                continue;
            }
            if name == "--depot" {
                if take_value(&mut iter, inline.clone()).is_none() {
                    return fallback();
                }
                depots += 1;
                continue;
            }
            if VALUE_FLAGS.contains(&name) {
                let Some(v) = take_value(&mut iter, inline.clone()) else {
                    return fallback();
                };
                match name {
                    "--out" => out = v,
                    "--app-id" => app_id = v.trim().parse::<i64>().unwrap_or(-1),
                    "--depot-file" => depot_file = v,
                    "--cellid" => cellid = v,
                    _ => {}
                }
                continue;
            }
            unknown = true;
            break;
        }
        if app.is_empty() {
            app = text;
        }
    }

    if unknown {
        return fallback();
    }
    let raw_cell = cellid.trim();
    if !raw_cell.is_empty() && !raw_cell.chars().all(|c| c.is_ascii_digit()) {
        banner(quiet);
        error(&format!(
            "--cellid must be a CDN cell number, not '{raw_cell}'. Leave it out to use the cell Steam suggests, which is what a run reported in its log as 'Using Steam3 suggested CellID: N'."
        ));
        return ExitCode::from(1);
    }

    match command {
        "get" => {
            if app.trim().is_empty() {
                banner(quiet);
                error(
                    "no app id given; try `zaku get 658620`, or pass a file of ids, or `-` to read stdin",
                );
                return ExitCode::from(1);
            }
            if let Some(code) = guard_out(&out, allow) {
                return code;
            }
            fallback()
        }
        "auto" => {
            if app.trim().is_empty() {
                banner(quiet);
                error(
                    "no app given. `zaku auto 658620`, or `zaku auto \"Hollow Knight\"`, or a file of them, or `-` to read stdin.",
                );
                return ExitCode::from(1);
            }
            if let Some(code) = guard_out(&out, allow) {
                return code;
            }
            fallback()
        }
        "getraw" => {
            if app_id <= 0 {
                banner(quiet);
                error(
                    "--app-id is required; a depot id does not imply its app. `zaku getraw --app-id 4783782 --depot 4783782:2652132447606849432`",
                );
                return ExitCode::from(1);
            }
            let has_pairs = depots > 0 || !depot_file.is_empty();
            if !has_pairs {
                banner(quiet);
                error(
                    "no depot:manifest pairs given; `--depot 4783782:2652132447606849432` (repeatable, or one `depot:manifest` per line in a file with --depot-file)",
                );
                return ExitCode::from(1);
            }
            if let Some(code) = guard_out(&out, allow) {
                return code;
            }
            fallback()
        }
        _ => fallback(),
    }
}
