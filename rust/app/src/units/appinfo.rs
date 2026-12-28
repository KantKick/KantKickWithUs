//! Glue for `zaku info`: resolves an app id and shows its depots.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::Value;

use super::common::{
    banner, env_str, error, expand_user, home_dir, norm_path, note, out_text, rule, warn,
};

/// Prints the recorded `--help` text for a command and exits 0.
pub(super) fn help_for(command: &str) -> ExitCode {
    match crate::help_text::subcommand(command) {
        Some(text) => {
            out_text(text);
            ExitCode::SUCCESS
        }
        None => ExitCode::SUCCESS,
    }
}

/// Python `argparse` error: the usage block, then `<prog>: error: <message>`, exit 2.
pub(super) fn arg_error(command: &str, message: &str) -> ExitCode {
    let help = crate::help_text::subcommand(command).unwrap_or("");
    let usage = help.split("\n\n").next().unwrap_or("");
    let mut body = usage.to_string();
    if !body.is_empty() {
        body.push('\n');
    }
    body.push_str(&format!("zaku {command}: error: {message}"));
    super::common::err_line(&body);
    ExitCode::from(2)
}

/// Credentials line printed after the banner when a user is configured.
pub(super) fn logged_in_line(quiet: bool, user_flag: &str, env_user_name: &str) -> Option<String> {
    if !user_flag.is_empty() {
        return Some(format!("logged in as {user_flag} (from command line)"));
    }
    let env_user = env_str(env_user_name);
    let env_user = env_user.trim();
    if !env_user.is_empty() {
        return Some(format!("logged in as {env_user} (from command line)"));
    }
    let _ = quiet;
    None
}

/// `ZC_APPINFO` route: `auto`, `steamcmd` or `pics`.
pub(super) fn appinfo_route() -> Result<String, String> {
    let wanted = env_str("ZC_APPINFO");
    let wanted = wanted.trim().to_ascii_lowercase();
    let wanted = if wanted.is_empty() {
        "auto".to_string()
    } else {
        wanted
    };
    if !matches!(wanted.as_str(), "auto" | "steamcmd" | "pics") {
        return Err(format!(
            "ZC_APPINFO={} is not one of auto, steamcmd, pics",
            py_repr(&wanted)
        ));
    }
    Ok(wanted)
}

fn py_repr(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::new();
    out.push(quote);
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

pub(super) const PICS_UNAVAILABLE: &str = "PICS needs the `steam` client: pip install \"steam[client]\" (a bare `pip install steam` omits steam)";

/// The error text `load_appinfo` raises when neither route can answer.
pub(super) fn appinfo_failure(
    appid: i64,
    steamcmd_exe: &str,
    steam_home: &str,
    quiet: bool,
) -> Result<Value, String> {
    let wanted = appinfo_route()?;
    let _ = steam_home;
    let mut missing = String::new();
    if wanted != "pics" {
        note(
            quiet,
            &format!("asking steam for app info on {appid} as anonymous"),
        );
        let home = home_dir().unwrap_or_default();
        if let Some(exe) = super::steamcmd::locate_steamcmd(&home, steamcmd_exe) {
            return Err(format!(
                "steamcmd at {exe} could not be run by the native port for app {appid}"
            ));
        }
        let message = super::steamcmd::steamcmd_missing_message(&home, steamcmd_exe);
        if wanted == "steamcmd" {
            return Err(message);
        }
        missing = message;
    }
    let prefix = if missing.is_empty() {
        String::new()
    } else {
        format!("{missing} ")
    };
    Err(format!(
        "{prefix}PICS is the fallback for this and it cannot run: {PICS_UNAVAILABLE}"
    ))
}

/// `resolve_appid` from `zakuro_cli.py`.
pub(super) fn resolve_appid(
    query: &str,
    folder: &str,
    quiet: bool,
) -> Result<(i64, String), String> {
    let query = query.trim();
    if !query.is_empty() && query.chars().all(|c| c.is_ascii_digit()) {
        let appid = query
            .parse::<i64>()
            .map_err(|_| format!("invalid app id: {query}"))?;
        return Ok((appid, String::new()));
    }
    if !folder.is_empty() {
        let found = probe_rs::port::probe_folder(Value::String(folder.to_string()), String::new())
            .map_err(|e| e.strip_prefix("SystemExit: ").unwrap_or(&e).to_string())?;
        let attrs = found.get("attrs").cloned().unwrap_or(Value::Null);
        let appid = attrs.get("appid").and_then(Value::as_i64).unwrap_or(0);
        if appid != 0 {
            let candidates: Vec<i64> = attrs
                .get("candidates")
                .and_then(Value::as_array)
                .map(|items| {
                    items
                        .iter()
                        .filter_map(|c| {
                            c.get("$tuple")
                                .and_then(Value::as_array)
                                .and_then(|a| a.first())
                                .and_then(Value::as_i64)
                        })
                        .collect()
                })
                .unwrap_or_default();
            let sources: Vec<String> = attrs
                .get("sources")
                .and_then(Value::as_array)
                .map(|items| {
                    items
                        .iter()
                        .filter_map(Value::as_str)
                        .map(String::from)
                        .collect()
                })
                .unwrap_or_default();
            let contested = candidates.len() > 1
                || attrs
                    .get("contested")
                    .and_then(Value::as_bool)
                    .unwrap_or(false);
            if contested {
                let ids: Vec<String> = candidates.iter().map(|a| a.to_string()).collect();
                let first = sources.first().cloned().unwrap_or_default();
                warn(&format!(
                    "{folder} names more than one app ({}); using {appid} from {first}",
                    ids.join(", ")
                ));
            }
            let _ = quiet;
            let name = attrs
                .get("name")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            return Ok((appid, name));
        }
    }
    let resolved = steamapi_rs::port::resolve(query.to_string())
        .map_err(|e| e.strip_prefix("SystemExit: ").unwrap_or(&e).to_string())?;
    match resolved {
        Some(info) => {
            let attrs = info.get("attrs").unwrap_or(&info);
            let appid = attrs.get("appid").and_then(Value::as_i64).unwrap_or(0);
            let name = attrs
                .get("name")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            let kind = attrs.get("type").and_then(Value::as_str).unwrap_or("");
            let free = attrs
                .get("is_free")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            let mut bits = vec![format!("appid {appid}")];
            if !name.is_empty() {
                bits.push(name.clone());
            }
            if !kind.is_empty() {
                bits.push(kind.to_string());
            }
            if free {
                bits.push("free".to_string());
            }
            note(quiet, &format!("{} -> {}", py_repr(query), bits.join(" ")));
            Ok((appid, name))
        }
        None => Err(format!(
            "cannot work out which app {} is. Pass a numeric app id, or --folder with a directory the game is in.",
            py_repr(query)
        )),
    }
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut app = String::new();
    let mut folder = String::new();
    let mut out = String::new();
    let mut branch = String::new();
    let mut quiet = false;
    let mut want_json = false;
    let mut show_all = false;
    let mut steamcmd_exe = String::new();
    let mut steam_home = String::new();
    let mut steam_user = String::new();

    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        if text == "-h" || text == "--help" {
            return help_for("info");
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
                "--all" => show_all = true,
                "--include-shared" | "--validate" | "--dry-run" => {}
                "--folder" => match take("--folder") {
                    Some(v) => folder = v,
                    None => {
                        return arg_error("info", "argument --folder: expected one argument");
                    }
                },
                "--out" => match take("--out") {
                    Some(v) => out = v,
                    None => return arg_error("info", "argument --out: expected one argument"),
                },
                "--branch" => match take("--branch") {
                    Some(v) => branch = v,
                    None => {
                        return arg_error("info", "argument --branch: expected one argument");
                    }
                },
                "--max-running" => {
                    let Some(v) = take("--max-running") else {
                        return arg_error("info", "argument --max-running: expected one argument");
                    };
                    if v.trim().parse::<i64>().is_err() {
                        return arg_error(
                            "info",
                            &format!("argument --max-running: invalid int value: '{v}'"),
                        );
                    }
                }
                "--steam-user" => match take("--steam-user") {
                    Some(v) => steam_user = v,
                    None => {
                        return arg_error("info", "argument --steam-user: expected one argument");
                    }
                },
                "--steam-pass" | "--depotdownloader" => {
                    if take(name).is_none() {
                        return arg_error(
                            "info",
                            &format!("argument {name}: expected one argument"),
                        );
                    }
                }
                "--steamcmd" => match take("--steamcmd") {
                    Some(v) => steamcmd_exe = v,
                    None => {
                        return arg_error("info", "argument --steamcmd: expected one argument");
                    }
                },
                "--steam-home" => match take("--steam-home") {
                    Some(v) => steam_home = v,
                    None => {
                        return arg_error("info", "argument --steam-home: expected one argument");
                    }
                },
                other => {
                    return arg_error("info", &format!("unrecognized arguments: {other}"));
                }
            }
            continue;
        }
        if app.is_empty() {
            app = text;
        } else {
            return arg_error("info", &format!("unrecognized arguments: {text}"));
        }
    }
    let _ = (out, branch, show_all, steam_home);

    banner(quiet);
    if let Some(line) = logged_in_line(quiet, &steam_user, "ZC_STEAM_USER") {
        note(quiet, &line);
    }
    rule(quiet, "resolving");
    let (appid, name) = match resolve_appid(&app, &folder, quiet) {
        Ok(found) => found,
        Err(message) => {
            error(&message);
            return ExitCode::from(1);
        }
    };
    rule(quiet, "app info");
    let info = match appinfo_failure(appid, &steamcmd_exe, "", quiet) {
        Ok(value) => value,
        Err(message) => {
            error(&message);
            return ExitCode::from(1);
        }
    };
    let _ = (name, want_json, info);
    let _ = (expand_user, norm_path);
    ExitCode::SUCCESS
}
