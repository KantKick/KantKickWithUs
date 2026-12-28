//! Glue for `zaku depots` and `zaku tools`: fetch depot manifests, and hash the
//! vendored RUNE payload with `tools manifest`.

use std::ffi::OsString;
use std::path::Path;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::Value;

use super::appinfo::{appinfo_failure, arg_error, help_for, resolve_appid};
use super::common::{banner, error, expand_user, norm_path, note, out_text, py_json, rule, warn};

const PROFILES: [&str; 4] = ["Steam stub patcher", "emu", "steakclient", "steamclient"];

/// Python `f"{n:,}"` for an unsigned byte count.
fn comma_u64(value: u64) -> String {
    let digits = value.to_string();
    let mut out = String::new();
    for (index, ch) in digits.chars().enumerate() {
        if index > 0 && (digits.len() - index).is_multiple_of(3) {
            out.push(',');
        }
        out.push(ch);
    }
    out
}

/// `Drift.describe()` from `rune.py`.
fn drift_describe(item: &rune_rs::port::Drift) -> String {
    match item.why.as_str() {
        "changed" => {
            let got: String = item.got.chars().take(16).collect();
            let expected: String = item.expected.chars().take(16).collect();
            format!(
                "{}: sha256 {} is not the pinned {} ({} bytes)",
                item.path,
                got,
                expected,
                comma_u64(item.size)
            )
        }
        "missing" => format!("{}: pinned in the manifest and not on disk", item.path),
        _ => format!(
            "{}: on disk and not in the manifest ({} bytes)",
            item.path,
            comma_u64(item.size)
        ),
    }
}

/// `zaku tools manifest`: hash the vendored RUNE payload against its pin.
fn run_manifest(quiet: bool, want_json: bool) -> ExitCode {
    rule(quiet, "vendored payload");
    let lines = match rune_rs::port::describe() {
        Ok(lines) => lines,
        Err(message) => {
            error(message.strip_prefix("SystemExit: ").unwrap_or(&message));
            return ExitCode::from(1);
        }
    };
    for line in &lines {
        note(quiet, line);
    }
    let drift = match rune_rs::port::verify(Value::String(String::new())) {
        Ok(drift) => drift,
        Err(message) => {
            error(message.strip_prefix("SystemExit: ").unwrap_or(&message));
            return ExitCode::from(1);
        }
    };
    note(quiet, "");
    if drift.is_empty() {
        note(quiet, "every vendored file matches its pinned sha256");
    } else {
        warn(&format!(
            "{} file(s) do not match the pinned manifest:",
            drift.len()
        ));
        for item in &drift {
            warn(&format!("  {}", drift_describe(item)));
        }
    }
    if want_json {
        let mut drift_docs = Vec::new();
        for item in &drift {
            drift_docs.push(serde_json::json!({
                "path": item.path,
                "why": item.why,
                "expected": item.expected,
                "got": item.got,
                "bytes": item.size,
            }));
        }
        let mut profiles = serde_json::Map::new();
        for name in PROFILES {
            let value =
                match rune_rs::port::complete(name.to_string(), Value::String(String::new())) {
                    Ok(value) => value,
                    Err(message) => {
                        error(message.strip_prefix("SystemExit: ").unwrap_or(&message));
                        return ExitCode::from(1);
                    }
                };
            let reason = value
                .get("$tuple")
                .and_then(Value::as_array)
                .and_then(|items| items.get(1))
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            profiles.insert(name.to_string(), Value::String(reason));
        }
        let mut payload = serde_json::Map::new();
        payload.insert("drift".to_string(), Value::Array(drift_docs));
        payload.insert("profiles".to_string(), Value::Object(profiles));
        payload.insert("ok".to_string(), Value::Bool(drift.is_empty()));
        let mut text = String::new();
        py_json(&Value::Object(payload), 2, 0, &mut text);
        out_text(&text);
    }
    if drift.is_empty() {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}

fn run_tools(matches: &ArgMatches) -> ExitCode {
    let mut want_json = false;
    let mut quiet = false;
    let mut force = false;
    let mut no_steamcmd = false;
    let mut no_depotdownloader = false;
    let mut action = "status".to_string();
    let mut have_action = false;
    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        let mut take = |flag: &str| -> Option<String> {
            if let Some(rest) = text.strip_prefix(&format!("{flag}=")) {
                return Some(rest.to_string());
            }
            iter.next().map(|v| v.to_string_lossy().to_string())
        };
        match text.as_str() {
            "--json" => want_json = true,
            "--quiet" => quiet = true,
            "--force" => force = true,
            "--no-steamcmd" => no_steamcmd = true,
            "--no-depotdownloader" => no_depotdownloader = true,
            "--max-running" => {
                let Some(value) = take("--max-running") else {
                    return arg_error("tools", "argument --max-running: expected one argument");
                };
                if value.trim().parse::<i64>().is_err() {
                    return arg_error(
                        "tools",
                        &format!("argument --max-running: invalid int value: '{value}'"),
                    );
                }
            }
            "--out" => {
                if take("--out").is_none() {
                    return arg_error("tools", "argument --out: expected one argument");
                }
            }
            other if other.starts_with("--max-running=") => {
                let value = &other["--max-running=".len()..];
                if value.trim().parse::<i64>().is_err() {
                    return arg_error(
                        "tools",
                        &format!("argument --max-running: invalid int value: '{value}'"),
                    );
                }
            }
            other if other.starts_with("--out=") => {}
            "-h" | "--help" => return help_for("tools"),
            other if other.starts_with('-') => {
                return arg_error("tools", &format!("unrecognized arguments: {other}"));
            }
            other => {
                if have_action {
                    return arg_error("tools", &format!("unrecognized arguments: {other}"));
                }
                if !matches!(other, "status" | "install" | "manifest") {
                    return arg_error(
                        "tools",
                        &format!(
                            "argument action: invalid choice: '{}' (choose from 'status', 'install', 'manifest')",
                            other
                        ),
                    );
                }
                have_action = true;
                action = other.to_string();
            }
        }
    }
    banner(quiet);
    if action == "manifest" {
        return run_manifest(quiet, want_json);
    }
    let st = if action == "install" {
        rule(quiet, "installing");
        match depotdownloader_rs::port::install_all("", !no_steamcmd, !no_depotdownloader, force) {
            Ok(st) => st,
            Err(message) => {
                error(&message);
                return ExitCode::from(1);
            }
        }
    } else {
        rule(quiet, "checking");
        depotdownloader_rs::port::status("", false)
    };
    let platform = if cfg!(windows) { "windows" } else { "linux" };
    note(quiet, &format!("platform   {platform}"));
    note(quiet, "python     ");
    note(quiet, &format!("steamcmd   {}", st.steamcmd));
    note(quiet, &format!("depotdl    {}", st.depotdownloader));
    note(quiet, &format!("dotnet     {}", st.dotnet));
    for problem in &st.problems {
        warn(problem);
    }
    if want_json {
        let mut text = String::new();
        py_json(&st.to_dict(), 2, 0, &mut text);
        out_text(&text);
    }
    if st.problems.is_empty() {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}

pub fn run(command: &str, matches: &ArgMatches) -> ExitCode {
    if command == "tools" {
        return run_tools(matches);
    }
    let mut quiet = false;
    let mut want_json = false;
    let mut dry_run = false;
    let mut source: Option<String> = None;
    let mut app = String::new();
    let mut folder = String::new();
    let mut cellid = String::new();
    let mut steamcmd_exe = String::new();
    let mut have_app = false;

    let bool_flags = [
        "--json",
        "--include-shared",
        "--include-language",
        "--validate",
        "--dry-run",
        "--lancache",
        "--all-platforms",
        "--all-languages",
        "--all-archs",
        "--manifest-only",
        "--verify-all",
        "--allow-in-steam-library",
        "--login",
    ];
    let value_flags = [
        "--source",
        "--quiet",
        "--folder",
        "--branch",
        "--out",
        "--manifest-source",
        "--provider",
        "--os",
        "--osarch",
        "--max-running",
        "--max-threads",
        "--max-downloads",
        "--connections",
        "--depot",
        "--manifest",
        "--filelist",
        "--language",
        "--depot-ids",
        "--skip-depot",
        "--steam-user",
        "--steam-pass",
        "--steamcmd",
        "--depotdownloader",
        "--steam-home",
        "--cellid",
        "--config-vdf",
        "--branch-password",
        "--beta-password",
        "--package-token",
    ];
    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        let mut take = |flag: &str| -> Option<String> {
            if let Some(rest) = text.strip_prefix(&format!("{flag}=")) {
                return Some(rest.to_string());
            }
            iter.next().map(|v| v.to_string_lossy().to_string())
        };
        if text == "-h" || text == "--help" {
            return help_for("depots");
        }
        if boolean_flag(&text, &bool_flags) {
            match text.split('=').next().unwrap_or("") {
                "--quiet" => quiet = true,
                "--json" => want_json = true,
                "--dry-run" => dry_run = true,
                _ => {}
            }
            continue;
        }
        let name = text.split('=').next().unwrap_or("");
        if value_flags.contains(&name) {
            let Some(value) = take(name) else {
                return arg_error("depots", &format!("argument {name}: expected one argument"));
            };
            match name {
                "--quiet" => quiet = true,
                "--source" => source = Some(value),
                "--app" => app = value,
                "--folder" => folder = value,
                "--cellid" => cellid = value,
                "--steamcmd" => steamcmd_exe = value,
                "--max-running" | "--max-threads" | "--max-downloads" | "--connections"
                    if value.trim().parse::<i64>().is_err() =>
                {
                    return arg_error(
                        "depots",
                        &format!("argument {name}: invalid int value: '{value}'"),
                    );
                }
                "--max-running" | "--max-threads" | "--max-downloads" | "--connections" => {}
                _ => {}
            }
            continue;
        }
        if text.starts_with('-') {
            return arg_error("depots", &format!("unrecognized arguments: {text}"));
        }
        if have_app {
            return arg_error("depots", &format!("unrecognized arguments: {text}"));
        }
        have_app = true;
        app = text;
    }
    let _ = want_json;

    banner(quiet);
    let raw_cell = cellid.trim();
    if !raw_cell.is_empty() && !raw_cell.chars().all(|c| c.is_ascii_digit()) {
        error(&format!(
            "--cellid must be a CDN cell number, not '{raw_cell}'. Leave it out to use the cell Steam suggests, which is what a run reported in its log as 'Using Steam3 suggested CellID: N'."
        ));
        return ExitCode::from(1);
    }
    match source {
        Some(raw) => {
            let expanded = expand_user(&raw);
            let display = norm_path(&expanded);
            note(quiet, "reading the lua");
            if !Path::new(&expanded).is_file() {
                error(&format!("no such file: {display}"));
                return ExitCode::from(1);
            }
            let parsed = match luatools_rs::port::read_lua(Value::String(expanded.clone()), 0) {
                Ok(value) => value,
                Err(message) => {
                    error(message.strip_prefix("SystemExit: ").unwrap_or(&message));
                    return ExitCode::from(1);
                }
            };
            let attrs = parsed.get("attrs").cloned().unwrap_or(Value::Null);
            let appid = attrs.get("appid").and_then(Value::as_i64).unwrap_or(0);
            if appid == 0 {
                error(&format!("{display} names no app; nothing to fetch"));
                return ExitCode::from(1);
            }
            let depots = attrs.get("depots").and_then(Value::as_object);
            if depots.is_none_or(|map| map.is_empty()) {
                let unpinned = attrs
                    .get("unpinned")
                    .and_then(Value::as_array)
                    .map(|items| items.len())
                    .unwrap_or(0);
                error(&format!(
                    "{display} pins no depot to a manifest. It has {unpinned} unpinned depot(s), which means the current build rather than a specific one -- use `zaku depots {appid}` for that."
                ));
                return ExitCode::from(1);
            }
            let _ = dry_run;
            error("depots could not be downloaded by the native port");
            ExitCode::from(1)
        }
        None => {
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
            rule(quiet, "app info");
            if let Err(message) = appinfo_failure(appid, &steamcmd_exe, "", quiet) {
                error(&message);
                return ExitCode::from(1);
            }
            ExitCode::from(1)
        }
    }
}

fn boolean_flag(text: &str, bool_flags: &[&str]) -> bool {
    let name = text.split('=').next().unwrap_or("");
    bool_flags.contains(&name)
}
