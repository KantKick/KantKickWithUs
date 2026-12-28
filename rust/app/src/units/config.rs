//! Glue for `zaku config`: says where the settings file is, and with `--init`
//! writes a commented starting point without overwriting an existing one.

use std::ffi::OsString;
use std::path::Path;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value, json};

use super::common::{
    banner, env_str, error, expand_user, join_path, norm_path, note, out_text, py_json,
};
use super::fix::{show_help, unrecognized};

const CONFIG_EXAMPLE: &str = r#"{
  "_comment": [
    "Defaults for every zaku command. Command-line flags always win.",
    "Credentials do not belong here: they come from ZC_STEAM_USER/ZC_STEAM_PASS",
    "or ~/.steam/credentials, never from a file somebody might commit."
  ],
  "root": "C:/Games",
  "steam": { "home": "", "steamcmd": "" },
  "depotdownloader": { "path": "" },
  "library": { "path": "" },
  "defaults": { "branch": "public", "max_threads": 0, "max_running": 2 }
}
"#;

/// `config_home()` from `zakuro_cli.py`.
pub fn config_home() -> String {
    let override_home = env_str("ZAKURO_CONFIG_HOME");
    let override_home = override_home.trim();
    if !override_home.is_empty() {
        return norm_path(&expand_user(override_home));
    }
    if cfg!(windows) {
        let base = env_str("APPDATA");
        let base = base.trim();
        if !base.is_empty() {
            return join_path(&expand_user(base), "zaku");
        }
        let home = expand_user("~");
        return join_path(&join_path(&join_path(&home, "AppData"), "Roaming"), "zaku");
    }
    let base = env_str("XDG_CONFIG_HOME");
    let base = base.trim();
    if !base.is_empty() {
        return join_path(&expand_user(base), "zaku");
    }
    let home = expand_user("~");
    join_path(&join_path(&home, ".config"), "zaku")
}

#[allow(dead_code)]
pub fn config_file() -> String {
    join_path(&config_home(), "config.json")
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut init = false;
    let mut want_json = false;
    let mut help = matches.get_count("help") > 0;
    let mut unknown: Vec<String> = Vec::new();

    for arg in matches.get_many::<OsString>("args").into_iter().flatten() {
        let text = arg.to_string_lossy();
        match text.as_ref() {
            "--init" => init = true,
            "--json" => want_json = true,
            "-h" | "--help" => help = true,
            other => unknown.push(other.to_string()),
        }
    }
    if help {
        return show_help("config");
    }
    if !unknown.is_empty() {
        return unrecognized(&unknown.join(" "));
    }

    banner(false);

    let target = join_path(&config_home(), "config.json");
    let target_path = Path::new(&target);

    if init {
        if target_path.exists() {
            error(&format!(
                "{target} already exists; edit it rather than having it replaced"
            ));
            return ExitCode::from(1);
        }
        if let Some(parent) = target_path.parent()
            && let Err(err) = std::fs::create_dir_all(parent)
        {
            error(&format!("could not write {target}: {err}"));
            return ExitCode::from(1);
        }
        let body = if cfg!(windows) {
            CONFIG_EXAMPLE.replace('\n', "\r\n")
        } else {
            CONFIG_EXAMPLE.to_string()
        };
        if let Err(err) = std::fs::write(target_path, body) {
            error(&format!("could not write {target}: {err}"));
            return ExitCode::from(1);
        }
        note(false, &format!("wrote {target}"));
    }

    note(false, &target);

    if want_json {
        let mut payload = Map::new();
        payload.insert("path".to_string(), Value::String(target.clone()));
        payload.insert("exists".to_string(), json!(target_path.is_file()));
        payload.insert("home".to_string(), Value::String(config_home()));
        let mut text = String::new();
        py_json(&Value::Object(payload), 2, 0, &mut text);
        out_text(&text);
    }

    ExitCode::SUCCESS
}
