//! Glue for `zaku app` and `zaku licenses`: local argument refusals and the
//! anonymous licences path are native; SteamCMD calls fall back.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value};

use super::common::{
    banner, env_str, error, fallback, home_dir, join_path, note, out_text, py_json, rule, warn,
};

#[allow(dead_code)]
fn wired() {
    let _ = steamcmd_rs::port::dir_size;
}

fn anonymous_credentials(config_dir: &str, user: &str) -> bool {
    if !user.is_empty() {
        return false;
    }
    if !env_str("ZC_STEAM_USER").trim().is_empty() {
        return false;
    }
    let base = if config_dir.is_empty() {
        match home_dir() {
            Some(home) => join_path(&join_path(&home, ".steam"), "credentials"),
            None => return true,
        }
    } else {
        join_path(config_dir, "credentials")
    };
    let Ok(bytes) = std::fs::read(&base) else {
        return true;
    };
    let text = String::from_utf8_lossy(&bytes);
    for line in text.lines() {
        let trimmed = line.trim();
        let mut parts = trimmed.splitn(2, ' ');
        let key = parts.next().unwrap_or("").trim().to_ascii_lowercase();
        let value = parts.next().unwrap_or("").trim();
        if key == "username" && !value.is_empty() {
            return false;
        }
    }
    true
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
    let mut folder = String::new();
    let mut user = String::new();
    let mut config_dir = String::new();
    let mut quiet = false;
    let mut want_json = false;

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
                "--json" => want_json = true,
                "--validate" | "--dry-run" | "--include-shared" | "--allow-in-steam-library" => {}
                "--folder" => {
                    let Some(v) = take_value(&mut iter, inline.clone()) else {
                        return fallback();
                    };
                    folder = v;
                }
                "--steam-user" => {
                    let Some(v) = take_value(&mut iter, inline.clone()) else {
                        return fallback();
                    };
                    user = v;
                }
                "--config-dir" | "--config" => {
                    let Some(v) = take_value(&mut iter, inline.clone()) else {
                        return fallback();
                    };
                    config_dir = v;
                }
                _ => {
                    let value_flags = [
                        "--out",
                        "--branch",
                        "--steam-pass",
                        "--steamcmd",
                        "--depotdownloader",
                        "--steam-home",
                        "--max-running",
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
        if app.is_empty() {
            app = text;
        }
    }

    match command {
        "app" => {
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
        "licenses" => {
            if !anonymous_credentials(&config_dir, &user) {
                return fallback();
            }
            banner(quiet);
            rule(quiet, "reading licences");
            warn(
                "running anonymously, so there are no licences to read. Set ZC_STEAM_USER and ZC_STEAM_PASS to see them.",
            );
            if want_json {
                let mut doc = Map::new();
                doc.insert("anonymous".to_string(), Value::Bool(true));
                doc.insert("licenses".to_string(), Value::String(String::new()));
                let mut text = String::new();
                py_json(&Value::Object(doc), 2, 0, &mut text);
                out_text(&text);
            }
            note(false, "");
            ExitCode::from(1)
        }
        _ => fallback(),
    }
}
