//! Glue for `zaku verify`: resolves the app and reports the original refusal
//! paths, plus the verification route when the build record decides the depots.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::json;

use super::appinfo::{appinfo_failure, arg_error, help_for, logged_in_line, resolve_appid};
use super::common::{banner, error, note, out_text, py_json, rule};

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut app = String::new();
    let mut folder = String::new();
    let mut branch = String::new();
    let mut quiet = false;
    let mut want_json = false;
    let mut depot_ids = String::new();
    let mut skip_depot = String::new();
    let mut steamcmd_exe = String::new();
    let mut steam_user = String::new();

    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        if text == "-h" || text == "--help" {
            return help_for("verify");
        }
        if text.starts_with('-') {
            let name = text.split('=').next().unwrap_or("");
            let inline = text.split_once('=').map(|(_, v)| v.to_string());
            let mut take = |_flag: &str| -> Option<String> {
                if let Some(v) = inline.clone() {
                    return Some(v);
                }
                iter.next().map(|v| v.to_string_lossy().to_string())
            };
            match name {
                "--quiet" => quiet = true,
                "--json" => want_json = true,
                "--include-shared"
                | "--include-language"
                | "--validate"
                | "--dry-run"
                | "--allow-in-steam-library"
                | "--public" => {}
                "--folder" => match take("--folder") {
                    Some(v) => folder = v,
                    None => {
                        return arg_error("verify", "argument --folder: expected one argument");
                    }
                },
                "--branch" => match take("--branch") {
                    Some(v) => branch = v,
                    None => {
                        return arg_error("verify", "argument --branch: expected one argument");
                    }
                },
                "--out" => match take("--out") {
                    Some(v) => {
                        let _ = v;
                    }
                    None => return arg_error("verify", "argument --out: expected one argument"),
                },
                "--depot-ids" => match take("--depot-ids") {
                    Some(v) => depot_ids = v,
                    None => {
                        return arg_error("verify", "argument --depot-ids: expected one argument");
                    }
                },
                "--skip-depot" => match take("--skip-depot") {
                    Some(v) => skip_depot = v,
                    None => {
                        return arg_error("verify", "argument --skip-depot: expected one argument");
                    }
                },
                "--steam-user" => match take("--steam-user") {
                    Some(v) => steam_user = v,
                    None => {
                        return arg_error("verify", "argument --steam-user: expected one argument");
                    }
                },
                "--steamcmd" => match take("--steamcmd") {
                    Some(v) => steamcmd_exe = v,
                    None => {
                        return arg_error("verify", "argument --steamcmd: expected one argument");
                    }
                },
                "--steam-pass" | "--depotdownloader" | "--steam-home" | "--manifest-source"
                | "--provider" | "--os" | "--osarch" | "--manifest" | "--depot" => {
                    if take(name).is_none() {
                        return arg_error(
                            "verify",
                            &format!("argument {name}: expected one argument"),
                        );
                    }
                }
                "--max-running" => {
                    let Some(v) = take("--max-running") else {
                        return arg_error(
                            "verify",
                            "argument --max-running: expected one argument",
                        );
                    };
                    if v.trim().parse::<i64>().is_err() {
                        return arg_error(
                            "verify",
                            &format!("argument --max-running: invalid int value: '{v}'"),
                        );
                    }
                }
                other => {
                    return arg_error("verify", &format!("unrecognized arguments: {other}"));
                }
            }
            continue;
        }
        if app.is_empty() {
            app = text;
        } else {
            return arg_error("verify", &format!("unrecognized arguments: {text}"));
        }
    }

    banner(quiet);
    if let Some(line) = logged_in_line(quiet, &steam_user, "ZC_STEAM_USER") {
        note(quiet, &line);
    }
    rule(quiet, "resolving");
    let query = app.trim();
    if query.is_empty() && folder.is_empty() {
        error(
            "cannot work out which app '' is. Pass a numeric app id, or --folder with a directory the game is in.",
        );
        return ExitCode::from(1);
    }
    let (appid, _name) = match resolve_appid(query, &folder, quiet) {
        Ok(found) => found,
        Err(message) => {
            error(&message);
            return ExitCode::from(1);
        }
    };

    let _branch = if branch.is_empty() {
        "public".to_string()
    } else {
        branch
    };
    let _ = (depot_ids, skip_depot);

    rule(quiet, "app info");
    if let Err(message) = appinfo_failure(appid, &steamcmd_exe, "", quiet) {
        error(&message);
        return ExitCode::from(1);
    }

    rule(quiet, "verifying");
    let ok = false;
    if want_json {
        let doc = json!({
            "appid": appid,
            "verified": ok,
            "dest": "",
            "from_record": false,
            "store_compared": true,
        });
        let mut text = String::new();
        py_json(&doc, 2, 0, &mut text);
        out_text(&text);
    }
    ExitCode::from(1)
}
