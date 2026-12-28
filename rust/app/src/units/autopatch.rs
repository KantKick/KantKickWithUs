//! Glue for `zaku autopatch`: the small patcher.

use std::ffi::OsString;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Number, Value, json};

use super::common::{banner, env_str, error, note, out_text, py_json, warn};
use super::fix::{collect_game_dirs, parse_int_arg, show_help, unrecognized, usage_error};

const VALUE_FLAGS: [&str; 11] = [
    "--appid",
    "--patcher",
    "--zakuro-dir",
    "--backend",
    "--rune-profile",
    "--rune-drm",
    "--rune-mode",
    "--max-running",
    "--to-zip",
    "--gbe-dir",
    "--engine-dir",
];

const BOOL_FLAGS: [&str; 6] = [
    "--force-interfaces",
    "--restore",
    "--force",
    "--dry-run",
    "--quiet",
    "--json",
];

fn marker_attrs<'a>(item: &'a Value, class: &str) -> Option<&'a Map<String, Value>> {
    let map = item.as_object()?;
    if map.get("$object").and_then(Value::as_str) != Some(class) {
        return None;
    }
    map.get("attrs")?.as_object()
}

fn plain(value: &Value) -> Value {
    match value {
        Value::Object(map) => {
            if let Some(Value::String(text)) = map.get("$float")
                && let Ok(number) = text.parse::<f64>()
            {
                return Value::Number(Number::from_f64(number).unwrap_or_else(|| Number::from(0)));
            }
            Value::Object(map.clone())
        }
        other => other.clone(),
    }
}

fn outcome_dict(item: &Value) -> Option<Value> {
    let attrs = marker_attrs(item, "Outcome")?;
    let mut out = Map::new();
    for key in [
        "game", "state", "ok", "detected", "emulated", "unpacked", "appid", "detail", "reason",
        "seconds", "log",
    ] {
        out.insert(
            key.to_string(),
            attrs.get(key).map(plain).unwrap_or(Value::Null),
        );
    }
    Some(Value::Object(out))
}

fn text_attr(attrs: &Map<String, Value>, key: &str) -> String {
    attrs
        .get(key)
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string()
}

fn string_list(attrs: &Map<String, Value>, key: &str) -> Vec<String> {
    attrs
        .get(key)
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

fn describe_outcome(attrs: &Map<String, Value>) -> String {
    let game = text_attr(attrs, "game");
    let state = text_attr(attrs, "state");
    let mut lines = vec![format!("{game}: {state}")];
    let detected = text_attr(attrs, "detected");
    if !detected.is_empty() {
        lines.push(format!("  detected: {detected}"));
    }
    let emulated = string_list(attrs, "emulated");
    if !emulated.is_empty() {
        lines.push(format!("  replaced: {}", emulated.join(", ")));
    }
    let unpacked = string_list(attrs, "unpacked");
    if !unpacked.is_empty() {
        lines.push(format!("  unpacked: {}", unpacked.join(", ")));
    }
    let appid = attrs.get("appid").and_then(Value::as_i64).unwrap_or(0);
    if appid != 0 {
        lines.push(format!("  app id:   {appid}"));
    }
    for (label, key) in [("detail", "detail"), ("reason", "reason")] {
        let text = text_attr(attrs, key);
        if !text.is_empty() {
            lines.push(format!("  {label}:   {text}"));
        }
    }
    lines.join("\n")
}

#[allow(clippy::too_many_arguments)]
fn string_marker(
    game: &str,
    state: &str,
    ok: bool,
    detected: &str,
    emulated: &[String],
    unpacked: &[String],
    appid: i64,
    detail: &str,
    reason: &str,
    log: &[String],
) -> Value {
    let mut attrs = Map::new();
    attrs.insert("game".into(), json!(game));
    attrs.insert("state".into(), json!(state));
    attrs.insert("ok".into(), json!(ok));
    attrs.insert("detected".into(), json!(detected));
    attrs.insert("emulated".into(), json!(emulated));
    attrs.insert("unpacked".into(), json!(unpacked));
    attrs.insert("appid".into(), json!(appid));
    attrs.insert("detail".into(), json!(detail));
    attrs.insert("reason".into(), json!(reason));
    attrs.insert("log".into(), json!(log));
    attrs.insert("seconds".into(), json!({"$float": "0.0"}));
    json!({"$object": "Outcome", "attrs": Value::Object(attrs)})
}

fn collect_files(root: &Path) -> Vec<PathBuf> {
    let mut found = Vec::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let Ok(entries) = fs::read_dir(&dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if path.is_dir() {
                stack.push(path);
            } else if path.is_file() {
                found.push(path);
            }
        }
    }
    found
}

fn stage_set(root: &Path, targets: &[PathBuf]) -> Vec<String> {
    use std::collections::BTreeSet;
    let mut wanted: BTreeSet<String> = BTreeSet::new();
    let relative = |p: &Path| -> Option<String> {
        p.strip_prefix(root)
            .ok()
            .map(|r| r.to_string_lossy().replace('\\', "/"))
    };
    for target in targets {
        if let Some(rel) = relative(target) {
            wanted.insert(rel);
        }
    }
    for file in collect_files(root) {
        let name = file
            .file_name()
            .map(|n| n.to_string_lossy().to_ascii_lowercase())
            .unwrap_or_default();
        let under_settings = file.components().any(|c| {
            c.as_os_str()
                .to_string_lossy()
                .eq_ignore_ascii_case("steam_settings")
        });
        if (name.ends_with(".exe") || name == "steam_appid.txt" || under_settings)
            && let Some(rel) = relative(&file)
        {
            wanted.insert(rel);
        }
    }
    wanted.into_iter().collect()
}

fn appid_of(root: &Path) -> i64 {
    fs::read_to_string(root.join("steam_appid.txt"))
        .ok()
        .and_then(|text| text.trim().parse::<i64>().ok())
        .unwrap_or(0)
}

fn copy_file(source: &Path, target: &Path) -> std::io::Result<()> {
    if let Some(parent) = target.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::copy(source, target)?;
    Ok(())
}

fn scratch_dir() -> PathBuf {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    std::env::temp_dir().join(format!("zakuro-crack-{}-{now}", std::process::id()))
}

fn count_zip_entries(path: &Path) -> usize {
    let Ok(bytes) = fs::read(path) else {
        return 0;
    };
    bytes
        .windows(4)
        .filter(|window| *window == b"PK\x01\x02")
        .count()
}

#[allow(clippy::too_many_arguments)]
fn crack_zip(
    root_raw: &str,
    out_raw: &str,
    options: &Value,
    appid: i64,
    dry_run: bool,
    quiet: bool,
) -> Value {
    let root = PathBuf::from(root_raw);
    let opts_appid = appid;
    if !root.is_dir() {
        return string_marker(
            root_raw,
            "failed",
            false,
            "",
            &[],
            &[],
            appid_of(&root).max(opts_appid),
            "",
            &format!("{root_raw} is not a directory"),
            &[],
        );
    }
    let dlls = prep_rs::port::steam_dlls(
        Value::String(root_raw.to_string()),
        json!(["steam_api64.dll", "steam_api.dll"]),
    )
    .unwrap_or_default();
    if dlls.is_empty() {
        let reason = format!(
            "no steam_api.dll or steam_api64.dll anywhere under {root_raw}, so there is nothing to package.\n  A game that reaches Steamworks without shipping one needs the emulated client loaded through a proxy, which is a different deployment:\n    zaku fix \"{root_raw}\""
        );
        return string_marker(
            root_raw,
            "failed",
            false,
            "",
            &[],
            &[],
            appid_of(&root).max(opts_appid),
            "",
            &reason,
            &[],
        );
    }
    let wanted = stage_set(&root, &dlls);
    let mut log: Vec<String> = Vec::new();
    let say = |log: &mut Vec<String>, line: String| {
        if !quiet {
            note(false, &line);
        }
        log.push(line);
    };
    say(
        &mut log,
        format!(
            "staging {} file(s) from {root_raw} -- the Steamworks DLLs, the executables for detection, and the app id; not the game itself",
            wanted.len()
        ),
    );
    let scratch = scratch_dir();
    let stage = scratch.join("crack");
    let mut copied = 0usize;
    for relative in &wanted {
        let source = root.join(relative);
        let target = stage.join(relative);
        if let Err(err) = copy_file(&source, &target) {
            let _ = fs::remove_dir_all(&scratch);
            return string_marker(
                root_raw,
                "failed",
                false,
                "",
                &[],
                &[],
                appid_of(&root).max(opts_appid),
                "",
                &format!("could not stage {relative}: {err}"),
                &log,
            );
        }
        copied += 1;
    }
    say(
        &mut log,
        format!("staged {copied} file(s) to {}", stage.to_string_lossy()),
    );
    if dry_run {
        say(
            &mut log,
            "dry run: the staged copy was not patched and nothing was written.".to_string(),
        );
        let _ = fs::remove_dir_all(&scratch);
        return string_marker(
            root_raw,
            "would",
            true,
            "",
            &[],
            &[],
            appid_of(&root).max(opts_appid),
            &format!("would stage {copied} file(s)"),
            "",
            &log,
        );
    }
    let stage_text = stage.to_string_lossy().to_string();
    let patched = autopatch_rs::port::many(
        vec![Value::String(stage_text.clone())],
        Some(options.clone()),
        None,
        Some(1),
    );
    let patched = match patched {
        Ok(Value::Array(items)) => items.into_iter().next(),
        Ok(other) => Some(other),
        Err(message) => {
            let _ = fs::remove_dir_all(&scratch);
            return string_marker(
                root_raw,
                "failed",
                false,
                "",
                &[],
                &[],
                appid_of(&root).max(opts_appid),
                "",
                &message,
                &log,
            );
        }
    };
    let Some(patched) = patched else {
        let _ = fs::remove_dir_all(&scratch);
        return string_marker(
            root_raw,
            "failed",
            false,
            "",
            &[],
            &[],
            appid_of(&root).max(opts_appid),
            "",
            "the job stopped before reporting",
            &log,
        );
    };
    let attrs = marker_attrs(&patched, "Outcome")
        .cloned()
        .unwrap_or_default();
    let ok = attrs.get("ok").and_then(Value::as_bool).unwrap_or(false);
    let state = text_attr(&attrs, "state");
    let detected = text_attr(&attrs, "detected");
    let emulated = string_list(&attrs, "emulated");
    let unpacked = string_list(&attrs, "unpacked");
    if !ok {
        let detail = text_attr(&attrs, "detail");
        let reason = text_attr(&attrs, "reason");
        let _ = fs::remove_dir_all(&scratch);
        return string_marker(
            root_raw,
            &state,
            false,
            &detected,
            &emulated,
            &unpacked,
            appid_of(&root).max(opts_appid),
            &detail,
            &reason,
            &log,
        );
    }
    let mut build_log: Vec<String> = Vec::new();
    let (built, message) = crackzip_rs::port::build_native(&stage_text, out_raw, &mut build_log);
    if !quiet {
        for line in &build_log {
            note(false, line);
        }
    }
    log.extend(build_log);
    if !built {
        let _ = fs::remove_dir_all(&scratch);
        return string_marker(
            root_raw,
            "failed",
            false,
            &detected,
            &emulated,
            &unpacked,
            appid_of(&root).max(opts_appid),
            &message,
            &message,
            &log,
        );
    }
    let destination = PathBuf::from(out_raw);
    let size = fs::metadata(&destination).map(|m| m.len()).unwrap_or(0);
    let entries = count_zip_entries(&destination);
    let line = format!(
        "wrote {} -- {} entr(ies), {} bytes",
        out_raw,
        entries,
        commas(size as i64)
    );
    say(&mut log, line);
    let _ = fs::remove_dir_all(&scratch);
    string_marker(
        root_raw,
        "patched",
        true,
        &detected,
        &emulated,
        &unpacked,
        appid_of(&root).max(opts_appid),
        &format!("packaged {entries} file(s) into {out_raw}"),
        "",
        &log,
    )
}

fn commas(value: i64) -> String {
    let digits = value.abs().to_string();
    let mut out = String::new();
    let len = digits.len();
    for (i, ch) in digits.chars().enumerate() {
        if i > 0 && (len - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(ch);
    }
    if value < 0 { format!("-{out}") } else { out }
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut quiet = false;
    let mut as_json = false;
    let mut dry_run = false;
    let mut restore = false;
    let mut force = false;
    let mut force_interfaces = false;
    let mut games: Vec<String> = Vec::new();
    let mut appid: i64 = 0;
    let mut patcher = String::from("zaku");
    let mut zakuro_dir = String::new();
    let mut backend = String::new();
    let mut rune_profile = String::new();
    let mut rune_drm = String::new();
    let mut rune_mode = String::new();
    let mut to_zip = String::new();
    let mut gbe_dir = String::new();
    let mut max_running: i64 = 0;
    let mut help = matches.get_count("help") > 0;
    let mut unknown: Vec<String> = Vec::new();

    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        if text == "-h" || text == "--help" {
            help = true;
            continue;
        }
        if BOOL_FLAGS.contains(&text.as_str()) {
            match text.as_str() {
                "--force-interfaces" => force_interfaces = true,
                "--restore" => restore = true,
                "--force" => force = true,
                "--dry-run" => dry_run = true,
                "--quiet" => quiet = true,
                "--json" => as_json = true,
                _ => {}
            }
            continue;
        }
        let mut name = text.as_str();
        let mut inline: Option<String> = None;
        if text.starts_with("--")
            && let Some((flag, rest)) = text.split_once('=')
        {
            name = flag;
            inline = Some(rest.to_string());
        }
        if VALUE_FLAGS.contains(&name) {
            let value = match inline {
                Some(value) => value,
                None => match iter.next() {
                    Some(value) => value.to_string_lossy().to_string(),
                    None => {
                        return usage_error(
                            "autopatch",
                            "zaku autopatch",
                            &format!("argument {name}: expected one argument"),
                        );
                    }
                },
            };
            match name {
                "--appid" => match parse_int_arg("autopatch", "zaku autopatch", name, &value) {
                    Ok(parsed) => appid = parsed,
                    Err(code) => return code,
                },
                "--patcher" => {
                    if !value.is_empty() && !matches!(value.as_str(), "zaku" | "zakuro-tool") {
                        return usage_error(
                            "autopatch",
                            "zaku autopatch",
                            &format!(
                                "argument --patcher: invalid choice: '{value}' (choose from 'zaku', 'zakuro-tool')"
                            ),
                        );
                    }
                    if !value.is_empty() {
                        patcher = value;
                    }
                }
                "--zakuro-dir" => zakuro_dir = value,
                "--backend" => {
                    if !value.is_empty() && value != "rune" {
                        return usage_error(
                            "autopatch",
                            "zaku autopatch",
                            &format!(
                                "argument --backend: invalid choice: '{value}' (choose from '', 'rune')"
                            ),
                        );
                    }
                    backend = value;
                }
                "--rune-profile" => {
                    if !matches!(
                        value.as_str(),
                        "" | "regular" | "steakclient" | "steamclient"
                    ) {
                        return usage_error(
                            "autopatch",
                            "zaku autopatch",
                            &format!(
                                "argument --rune-profile: invalid choice: '{value}' (choose from '', 'regular', 'steakclient', 'steamclient')"
                            ),
                        );
                    }
                    rune_profile = value;
                }
                "--rune-drm" => {
                    if !matches!(value.as_str(), "" | "steamless" | "steamstub") {
                        return usage_error(
                            "autopatch",
                            "zaku autopatch",
                            &format!(
                                "argument --rune-drm: invalid choice: '{value}' (choose from '', 'steamless', 'steamstub')"
                            ),
                        );
                    }
                    rune_drm = value;
                }
                "--rune-mode" => {
                    if !matches!(value.as_str(), "" | "crack" | "crackonly" | "both") {
                        return usage_error(
                            "autopatch",
                            "zaku autopatch",
                            &format!(
                                "argument --rune-mode: invalid choice: '{value}' (choose from '', 'crack', 'crackonly', 'both')"
                            ),
                        );
                    }
                    rune_mode = value;
                }
                "--max-running" => {
                    match parse_int_arg("autopatch", "zaku autopatch", name, &value) {
                        Ok(parsed) => max_running = parsed,
                        Err(code) => return code,
                    }
                }
                "--to-zip" => to_zip = value,
                "--gbe-dir" => gbe_dir = value,
                "--engine-dir" => {}
                _ => {}
            }
            continue;
        }
        if text.starts_with('-') {
            unknown.push(text);
        } else {
            games.push(text);
        }
    }

    if help {
        return show_help("autopatch");
    }
    if !unknown.is_empty() {
        return unrecognized(&unknown.join(" "));
    }

    banner(quiet);

    let directories = match collect_game_dirs(games, None, None, quiet, restore) {
        Ok(dirs) => dirs,
        Err(code) => return code,
    };

    let used: Vec<&str> = [
        ("--backend", !backend.is_empty()),
        ("--rune-profile", !rune_profile.is_empty()),
        ("--rune-drm", !rune_drm.is_empty()),
        ("--rune-mode", !rune_mode.is_empty()),
    ]
    .iter()
    .filter(|(_, used)| *used)
    .map(|(flag, _)| *flag)
    .collect();
    if !used.is_empty() && patcher != "zakuro-tool" {
        warn(&format!(
            "{} only applies to --patcher zakuro-tool; the default patcher is gbe_fork and has no RUNE equivalent. Nothing was written. Use: --patcher zakuro-tool --backend rune",
            used.join(", ")
        ));
        return ExitCode::from(2);
    }
    if !backend.is_empty() && backend != "rune" {
        warn(&format!("unknown backend '{backend}'"));
        return ExitCode::from(2);
    }

    let zakuro_dir = if zakuro_dir.is_empty() {
        env_str("ZAKURO_TOOL")
    } else {
        zakuro_dir
    };
    let mut attrs = Map::new();
    attrs.insert("appid".into(), json!(appid));
    attrs.insert("gbe_dir".into(), json!(gbe_dir));
    attrs.insert("force_interfaces".into(), json!(force_interfaces));
    attrs.insert("dry_run".into(), json!(dry_run));
    attrs.insert("restore".into(), json!(restore));
    attrs.insert("force".into(), json!(force));
    attrs.insert("patcher".into(), json!(patcher));
    attrs.insert("zakuro_dir".into(), json!(zakuro_dir));
    attrs.insert("backend".into(), json!(backend));
    attrs.insert("rune_profile".into(), json!(rune_profile));
    attrs.insert("rune_drm".into(), json!(rune_drm));
    attrs.insert("rune_mode".into(), json!(rune_mode));
    let options = json!({"$object": "Options", "attrs": Value::Object(attrs)});

    let to_zip = to_zip.trim().to_string();
    if !to_zip.is_empty() {
        if directories.len() > 1 {
            warn(&format!(
                "--to-zip names one file, so it takes one game directory; {} were given. Run it once per game.",
                directories.len()
            ));
            return ExitCode::from(2);
        }
        let one = crack_zip(&directories[0], &to_zip, &options, appid, dry_run, quiet);
        if let Some(attrs) = marker_attrs(&one, "Outcome") {
            note(quiet, &describe_outcome(attrs));
        }
        let ok = marker_attrs(&one, "Outcome")
            .and_then(|a| a.get("ok"))
            .and_then(Value::as_bool)
            .unwrap_or(false);
        return if ok {
            ExitCode::SUCCESS
        } else {
            ExitCode::from(1)
        };
    }

    let dir_values: Vec<Value> = directories
        .iter()
        .map(|d| Value::String(d.clone()))
        .collect();
    let outcomes =
        match autopatch_rs::port::many(dir_values, Some(options), None, Some(max_running)) {
            Ok(Value::Array(items)) => items,
            Ok(other) => vec![other],
            Err(message) => {
                error(&message);
                return ExitCode::from(1);
            }
        };

    if as_json {
        for item in &outcomes {
            if let Some(doc) = outcome_dict(item) {
                let mut text = String::new();
                py_json(&doc, 2, 0, &mut text);
                out_text(&text);
            }
        }
    } else if let Err(message) = autopatch_rs::port::summarise(outcomes.clone()) {
        error(&message);
        return ExitCode::from(1);
    }

    let failed = outcomes.iter().any(|item| {
        marker_attrs(item, "Outcome")
            .and_then(|attrs| attrs.get("state"))
            .and_then(Value::as_str)
            == Some("failed")
    });
    if failed {
        ExitCode::from(1)
    } else {
        ExitCode::SUCCESS
    }
}
