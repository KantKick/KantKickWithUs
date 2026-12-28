//! Glue for `zaku app` and `zaku licenses`: local argument refusals and the
//! anonymous licences path are native; SteamCMD invocations use the locate and
//! message logic directly.

use std::ffi::OsString;
use std::path::Path;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value};

use super::appinfo::{appinfo_failure, arg_error, help_for, logged_in_line, resolve_appid};
use super::common::{
    banner, env_str, error, expand_user, home_dir, join_path, norm_path, note, out_text, py_json,
    rule, warn,
};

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

fn steamcmd_candidates(home: &str, explicit: &str) -> Vec<String> {
    let zc_home = env_str("ZC_HOME");
    let zc_home = zc_home.trim();
    let base = if zc_home.is_empty() {
        join_path(
            &join_path(&join_path(home, ".local"), "share"),
            "zakuro-cli",
        )
    } else {
        expand_user(zc_home)
    };
    let here = join_path(&base, "steamcmd");
    let windows = cfg!(windows);
    let mut candidates: Vec<String> = Vec::new();
    if !explicit.is_empty() {
        candidates.push(norm_path(&expand_user(explicit)));
    }
    let env_exe = env_str("ZC_STEAMCMD");
    let env_exe = env_exe.trim();
    if !env_exe.is_empty() {
        candidates.push(norm_path(&expand_user(env_exe)));
    }
    if windows {
        candidates.push(join_path(&here, "steamcmd.exe"));
        candidates.push(join_path(&join_path(&here, "windows"), "steamcmd.exe"));
        candidates.push(join_path(
            &join_path(&join_path(home, ".steam"), "steamcmd"),
            "steamcmd.exe",
        ));
    } else {
        candidates.push(join_path(&here, "steamcmd.sh"));
        candidates.push(join_path(
            &join_path(&join_path(home, ".steam"), "steamcmd"),
            "steamcmd.sh",
        ));
        candidates.push(join_path(
            &join_path(&join_path(&join_path(home, ".local"), "share"), "Steam"),
            "steamcmd.sh",
        ));
        candidates.push("/usr/local/bin/steamcmd".to_string());
        candidates.push("/opt/steamcmd/steamcmd.sh".to_string());
        candidates.push("/usr/games/steamcmd/steamcmd.sh".to_string());
    }
    candidates
}

pub(super) fn locate_steamcmd(home: &str, explicit: &str) -> Option<String> {
    let windows = cfg!(windows);
    for candidate in steamcmd_candidates(home, explicit) {
        let path = Path::new(&candidate);
        if !path.is_file() {
            continue;
        }
        if windows
            && !candidate
                .rsplit('.')
                .next()
                .is_some_and(|ext| ext.eq_ignore_ascii_case("exe"))
        {
            continue;
        }
        return Some(candidate);
    }
    let path_env = env_str("PATH");
    let names: &[&str] = if windows {
        &["steamcmd.exe"]
    } else {
        &["steamcmd", "steamcmd.sh"]
    };
    for dir in std::env::split_paths(&path_env) {
        for name in names {
            let found = dir.join(name);
            if found.is_file() {
                return Some(norm_path(&found.to_string_lossy()));
            }
        }
    }
    None
}

pub(super) fn steamcmd_missing_message(home: &str, explicit: &str) -> String {
    let windows = cfg!(windows);
    let candidates = steamcmd_candidates(home, explicit);
    let mut message = format!("steamcmd not found. Looked in: {}", candidates.join(", "));
    if !windows {
        message.push_str(", $PATH");
    }
    message.push_str(
        ". Install it (`zaku steamcmd install`), or point --steamcmd / ZC_STEAMCMD at one.",
    );
    if !windows {
        message.push_str(
            " On Windows only steamcmd.exe will do -- a steamcmd.sh beside a linux32/ is the Linux build and cannot run here.",
        );
    }
    message
}

fn guard_root(root: &str) -> Option<ExitCode> {
    let path = Path::new(root);
    let (dest, library) = crate::web::state::guard_destination(path, "download")?;
    let dest_text = norm_path(dest);
    let lib_text = norm_path(&library.to_string_lossy());
    error(&format!(
        "{dest_text} is inside the Steam library at {lib_text}. This tool writes downloads, not installs, and putting one there makes Steam's view of the library and the disk disagree. Point --out somewhere else -- a plain empty directory is fine. If you know the existing library is not managed by Steam and you want the game beside it anyway, pass --allow-in-steam-library; nothing is written inside steamapps/ either way."
    ));
    Some(ExitCode::from(1))
}

struct AppArgs<'a> {
    app: &'a str,
    folder: &'a str,
    out: &'a str,
    branch: &'a str,
    user: &'a str,
    steamcmd_exe: &'a str,
    quiet: bool,
    dry_run: bool,
    want_json: bool,
}

fn run_app(args: &AppArgs) -> ExitCode {
    let Some(home) = home_dir() else {
        error("cannot determine the home directory");
        return ExitCode::from(1);
    };
    let root_raw = if args.out.is_empty() {
        join_path(&home, "zakuro-depots")
    } else {
        expand_user(args.out)
    };
    if let Some(code) = guard_root(&root_raw) {
        return code;
    }
    banner(args.quiet);
    if let Some(line) = logged_in_line(args.quiet, args.user, "ZC_STEAM_USER") {
        note(args.quiet, &line);
    }
    rule(args.quiet, "resolving");
    let query = args.app.trim();
    if query.is_empty() && args.folder.is_empty() {
        error(
            "cannot work out which app '' is. Pass a numeric app id, or --folder with a directory the game is in.",
        );
        return ExitCode::from(1);
    }
    let (appid, name) = match resolve_appid(query, args.folder, args.quiet) {
        Ok(found) => found,
        Err(message) => {
            error(&message);
            return ExitCode::from(1);
        }
    };

    rule(args.quiet, "app info");
    if let Err(message) = appinfo_failure(appid, args.steamcmd_exe, "", args.quiet) {
        note(args.quiet, &message);
    }
    warn("no app info; going straight to app_update");
    let folder_name = match appinfo_rs::port::destination(
        Value::String(root_raw.clone()),
        appid,
        String::new(),
        name.clone(),
    ) {
        Ok(Value::String(name)) => name,
        Ok(other) => other.to_string(),
        Err(_) => {
            error(&format!("cannot work out the destination for app {appid}"));
            return ExitCode::from(1);
        }
    };
    let dest = join_path(&root_raw, &folder_name);
    if args.want_json {
        let mut plan = Map::new();
        plan.insert("appid".to_string(), Value::from(appid));
        plan.insert("dest".to_string(), Value::String(dest.clone()));
        plan.insert("branch".to_string(), Value::String(args.branch.to_string()));
        plan.insert("name".to_string(), Value::String(name.clone()));
        let mut doc = Map::new();
        doc.insert("plan".to_string(), Value::Object(plan));
        let mut text = String::new();
        py_json(&Value::Object(doc), 2, 0, &mut text);
        out_text(&text);
    }
    if args.dry_run {
        note(args.quiet, "--dry-run: stopping before the download");
        return ExitCode::SUCCESS;
    }
    if locate_steamcmd(&home, args.steamcmd_exe).is_none() {
        error(&steamcmd_missing_message(&home, args.steamcmd_exe));
    } else {
        error("steamcmd app_update could not be run by the native port");
    }
    ExitCode::from(1)
}

pub fn run(command: &str, matches: &ArgMatches) -> ExitCode {
    let mut app = String::new();
    let mut folder = String::new();
    let mut user = String::new();
    let mut config_dir = String::new();
    let mut out = String::new();
    let mut branch = String::new();
    let mut steamcmd_exe = String::new();
    let mut dry_run = false;
    let mut quiet = false;
    let mut want_json = false;

    let mut iter = matches.get_many::<OsString>("args").into_iter().flatten();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        if text == "-h" || text == "--help" {
            return help_for(command);
        }
        if text.starts_with('-') {
            let name = text.split('=').next().unwrap_or("");
            let inline = text.split_once('=').map(|(_, v)| v.to_string());
            match name {
                "--quiet" => quiet = true,
                "--json" => want_json = true,
                "--validate" | "--include-shared" | "--allow-in-steam-library" => {}
                "--dry-run" => dry_run = true,
                "--folder" => {
                    let Some(v) = take_value(&mut iter, inline.clone()) else {
                        return arg_error(command, "argument --folder: expected one argument");
                    };
                    folder = v;
                }
                "--out" => {
                    let Some(v) = take_value(&mut iter, inline.clone()) else {
                        return arg_error(command, "argument --out: expected one argument");
                    };
                    out = v;
                }
                "--branch" => {
                    let Some(v) = take_value(&mut iter, inline.clone()) else {
                        return arg_error(command, "argument --branch: expected one argument");
                    };
                    branch = v;
                }
                "--steamcmd" => {
                    let Some(v) = take_value(&mut iter, inline.clone()) else {
                        return arg_error(command, "argument --steamcmd: expected one argument");
                    };
                    steamcmd_exe = v;
                }
                "--steam-user" => {
                    let Some(v) = take_value(&mut iter, inline.clone()) else {
                        return arg_error(command, "argument --steam-user: expected one argument");
                    };
                    user = v;
                }
                "--config-dir" | "--config" => {
                    let Some(v) = take_value(&mut iter, inline.clone()) else {
                        return arg_error(command, "argument --config-dir: expected one argument");
                    };
                    config_dir = v;
                }
                _ => {
                    let value_flags = [
                        "--steam-pass",
                        "--depotdownloader",
                        "--steam-home",
                        "--max-running",
                    ];
                    if value_flags.contains(&name) {
                        if take_value(&mut iter, inline.clone()).is_none() {
                            return arg_error(
                                command,
                                &format!("argument {name}: expected one argument"),
                            );
                        }
                    } else {
                        return arg_error(command, &format!("unrecognized arguments: {text}"));
                    }
                }
            }
            continue;
        }
        if app.is_empty() {
            app = text;
        } else if command == "app" {
            return arg_error(command, &format!("unrecognized arguments: {text}"));
        }
    }

    match command {
        "app" => run_app(&AppArgs {
            app: &app,
            folder: &folder,
            out: &out,
            branch: &branch,
            user: &user,
            steamcmd_exe: &steamcmd_exe,
            quiet,
            dry_run,
            want_json,
        }),
        "licenses" => {
            if !anonymous_credentials(&config_dir, &user) {
                banner(quiet);
                if let Some(line) = logged_in_line(quiet, &user, "ZC_STEAM_USER") {
                    note(quiet, &line);
                }
                rule(quiet, "reading licences");
                let home = home_dir().unwrap_or_default();
                if locate_steamcmd(&home, &steamcmd_exe).is_none() {
                    error(&steamcmd_missing_message(&home, &steamcmd_exe));
                } else {
                    error("steamcmd licences could not be run by the native port");
                }
                return ExitCode::from(1);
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
        _ => ExitCode::from(2),
    }
}
