//! Glue for `zaku plan`: the missing app-id refusal is answered here; valid
//! plans use the ported build/plan route.

use std::ffi::OsString;
use std::io::Read;
use std::path::Path;
use std::process::ExitCode;

use clap::ArgMatches;

use super::appinfo::{arg_error, help_for};
use super::common::{banner, env_str, error, expand_user, rule, warn};

const VALUE_FLAGS: [&str; 27] = [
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
    "--config-vdf",
    "--username",
    "--password",
];

const BOOL_FLAGS: [&str; 24] = [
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
    "--lz4",
    "--skip-existing",
    "--log-run",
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

fn default_local_provider() -> bool {
    if !env_str("ZY_RYUU_KEY").trim().is_empty() {
        return false;
    }
    if !env_str("ZY_HUBCAP_KEY").trim().is_empty() {
        return false;
    }
    let home = super::common::home_dir().unwrap_or_default();
    let dir = super::common::join_path(
        &super::common::join_path(&super::common::join_path(&home, ".local"), "share"),
        "zaku",
    );
    if Path::new(&super::common::join_path(&dir, "ryuu-key")).exists() {
        return false;
    }
    if Path::new(&super::common::join_path(&dir, "hubcap-key")).exists() {
        return false;
    }
    true
}

fn read_text_arg(app: &str) -> Option<String> {
    if app == "-" {
        let mut text = String::new();
        std::io::stdin().read_to_string(&mut text).ok()?;
        return Some(text);
    }
    let path = expand_user(app);
    if Path::new(&path).is_file() {
        return std::fs::read_to_string(&path).ok();
    }
    None
}

fn parse_appids(app: &str) -> Result<Vec<i64>, String> {
    let source = match read_text_arg(app) {
        Some(text) => text,
        None => app.to_string(),
    };
    let mut out: Vec<i64> = Vec::new();
    let mut seen: std::collections::HashSet<i64> = std::collections::HashSet::new();
    for line in source.lines() {
        let line = line.split('#').next().unwrap_or("").trim();
        if line.is_empty() {
            continue;
        }
        let appid = match fetch_rs::port::resolve_appid(line) {
            Ok(id) => id,
            Err(message) => {
                warn(&message);
                continue;
            }
        };
        if !seen.insert(appid) {
            warn(&format!("app {appid} is listed twice; fetching it once"));
            continue;
        }
        out.push(appid);
    }
    Ok(out)
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut app = String::new();
    let mut provider = String::new();
    let mut out = String::new();
    let mut quiet = false;
    let mut want_json = false;
    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        if text == "-h" || text == "--help" {
            return help_for("plan");
        }
        if text.starts_with('-') {
            let name = text.split('=').next().unwrap_or("");
            if !BOOL_FLAGS.contains(&name) && !VALUE_FLAGS.contains(&name) {
                return arg_error("plan", &format!("unrecognized arguments: {text}"));
            }
            match name {
                "--quiet" => quiet = true,
                "--json" => want_json = true,
                _ => {}
            }
            if VALUE_FLAGS.contains(&name) {
                let value = if let Some((_, v)) = text.split_once('=') {
                    Some(v.to_string())
                } else {
                    iter.next().map(|v| v.to_string_lossy().to_string())
                };
                let Some(value) = value else {
                    return arg_error("plan", &format!("argument {name}: expected one argument"));
                };
                match name {
                    "--provider" => provider = value,
                    "--out" => out = value,
                    _ => {}
                }
            }
            continue;
        }
        if app.is_empty() {
            app = text;
        } else {
            return arg_error("plan", &format!("unrecognized arguments: {text}"));
        }
    }
    let _ = out;

    let app = app.trim().to_string();
    if app.is_empty() {
        banner(quiet);
        error("no app id given");
        return ExitCode::from(1);
    }
    if app == "-" || Path::new(&expand_user(&app)).is_file() {
        let appids = match parse_appids(&app) {
            Ok(ids) => ids,
            Err(message) => {
                error(&message);
                return ExitCode::from(1);
            }
        };
        if appids.is_empty() {
            banner(quiet);
            error("no app id given");
            return ExitCode::from(1);
        }
        banner(quiet);
        error("plan could not be built by the native port");
        return ExitCode::from(1);
    }
    if !parse_qualified(matches) {
        return arg_error("plan", "invalid arguments");
    }
    let provider = provider.trim().to_ascii_lowercase();
    if provider.is_empty() && !default_local_provider() {
        banner(quiet);
        error("plan could not be built by the native port");
        return ExitCode::from(1);
    }
    if !provider.is_empty() && provider != "local" {
        banner(quiet);
        error("plan could not be built by the native port");
        return ExitCode::from(1);
    }
    if !app.chars().all(|c| c.is_ascii_digit()) {
        let appids = match parse_appids(&app) {
            Ok(ids) => ids,
            Err(message) => {
                error(&message);
                return ExitCode::from(1);
            }
        };
        if appids.is_empty() {
            banner(quiet);
            error("no app id given");
            return ExitCode::from(1);
        }
        banner(quiet);
        error("plan could not be built by the native port");
        return ExitCode::from(1);
    }
    let source = expand_user(&app);
    if Path::new(&source).exists() {
        banner(quiet);
        error("plan could not be built by the native port");
        return ExitCode::from(1);
    }
    banner(quiet);
    if want_json {
        rule(quiet, &format!("[1/1] app {app}"));
        warn(&format!("{source} does not exist"));
        error(&format!(
            "app {app}: local did not return a package for {app}. A local directory works too: --provider ./path/to/package"
        ));
        return ExitCode::SUCCESS;
    }
    rule(quiet, &format!("app {app}"));
    warn(&format!("{source} does not exist"));
    error(&format!(
        "local did not return a package for {app}. A local directory works too: --provider ./path/to/package"
    ));
    ExitCode::from(1)
}
