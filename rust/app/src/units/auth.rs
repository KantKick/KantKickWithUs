//! Glue for `zaku auth`: the credentials the fix sources need — `status` and
//! `logout`. Storing a credential and the JSON views still fall back.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::Value;

use super::common::{banner, env_str, fallback, note, out_line};

const RYUU_KEY_ENV: &str = "ZY_RYUU_KEY";
const HUBCAP_KEY_ENV: &str = "ZY_HUBCAP_KEY";
const UPLOAD_TOKEN_ENV: &str = "ZAKU_UPLOAD_TOKEN";
const CSRIN_ENV: &str = "ZY_CSRIN_COOKIE";

fn empty_dir() -> Value {
    Value::String(String::new())
}

fn from_env(name: &str) -> bool {
    !env_str(name).trim().is_empty()
}

fn path_string(path: std::path::PathBuf) -> String {
    path.to_string_lossy().to_string()
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut action: Option<String> = None;
    let mut service = String::new();
    let mut want_json = false;

    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy();
        match text.as_ref() {
            "--json" => want_json = true,
            "-h" | "--help" => return fallback(),
            "--cookie" | "--key" | "--code" | "--token" => {
                if iter.next().is_none() {
                    return fallback();
                }
            }
            other
                if other.starts_with("--cookie=")
                    || other.starts_with("--key=")
                    || other.starts_with("--code=")
                    || other.starts_with("--token=") => {}
            "--service" => {
                let Some(value) = iter.next() else {
                    return fallback();
                };
                service = value.to_string_lossy().to_string();
            }
            other if other.starts_with("--service=") => {
                service = other["--service=".len()..].to_string();
            }
            other if other.starts_with('-') => return fallback(),
            other => {
                if action.is_some()
                    || !matches!(other, "status" | "ryuu" | "luatools" | "csrin" | "logout")
                {
                    return fallback();
                }
                action = Some(other.to_string());
            }
        }
    }

    if !matches!(service.as_str(), "" | "luatools" | "hubcap" | "csrin") {
        return fallback();
    }
    let action = action.unwrap_or_else(|| "status".to_string());
    if !matches!(action.as_str(), "status" | "logout") || want_json {
        return fallback();
    }

    banner(false);
    let directory = empty_dir();

    if action == "logout" {
        return logout(&directory, &service);
    }
    status(&directory)
}

fn logout(directory: &Value, wanted: &str) -> ExitCode {
    let removed = match fixauth_rs::port::logout(directory.clone()) {
        Ok(flag) => flag,
        Err(_) => return fallback(),
    };
    let removed_key = match fixauth_rs::port::drop_ryuu_key(directory.clone()) {
        Ok(flag) => flag,
        Err(_) => return fallback(),
    };
    let removed_hubcap = if matches!(wanted, "" | "hubcap") {
        match fixauth_rs::port::drop_hubcap_key(directory.clone()) {
            Ok(flag) => flag,
            Err(_) => return fallback(),
        }
    } else {
        false
    };
    let removed_upload = if wanted.is_empty() {
        match fixauth_rs::port::drop_upload_token(directory.clone()) {
            Ok(flag) => flag,
            Err(_) => return fallback(),
        }
    } else {
        false
    };
    let removed_csrin = if matches!(wanted, "" | "csrin") {
        match fixauth_rs::port::drop_csrin(directory.clone()) {
            Ok(flag) => flag,
            Err(_) => return fallback(),
        }
    } else {
        false
    };
    let mut removed_lua = false;
    let mut removed_lua_token = false;
    if matches!(wanted, "" | "luatools") {
        removed_lua = match fixauth_rs::port::drop_lua(directory.clone()) {
            Ok(flag) => flag,
            Err(_) => return fallback(),
        };
        removed_lua_token = match fixauth_rs::port::drop_lua_token(directory.clone()) {
            Ok(flag) => flag,
            Err(_) => return fallback(),
        };
    }

    if removed {
        match fixauth_rs::port::session_path(directory.clone()) {
            Ok(path) => note(false, &format!("removed {}", path_string(path))),
            Err(_) => return fallback(),
        }
    }
    if removed_key {
        match fixauth_rs::port::ryuu_key_path(directory.clone()) {
            Ok(path) => note(false, &format!("removed {}", path_string(path))),
            Err(_) => return fallback(),
        }
    }
    if !(removed
        || removed_key
        || removed_lua
        || removed_lua_token
        || removed_hubcap
        || removed_upload
        || removed_csrin)
    {
        note(false, "no stored credential to remove");
    }
    if removed_lua {
        match fixauth_rs::port::lua_session_path(directory.clone()) {
            Ok(path) => note(false, &format!("removed {}", path_string(path))),
            Err(_) => return fallback(),
        }
    }
    if removed_lua_token {
        match fixauth_rs::port::lua_token_path(directory.clone()) {
            Ok(path) => note(false, &format!("removed {}", path_string(path))),
            Err(_) => return fallback(),
        }
    }
    if removed_hubcap {
        match fixauth_rs::port::hubcap_key_path(directory.clone()) {
            Ok(path) => note(false, &format!("removed {}", path_string(path))),
            Err(_) => return fallback(),
        }
    }
    if removed_csrin {
        match fixauth_rs::port::csrin_cookie_path(directory.clone()) {
            Ok(path) => note(false, &format!("removed {}", path_string(path))),
            Err(_) => return fallback(),
        }
    }
    if removed_upload {
        match fixauth_rs::port::upload_token_path(directory.clone()) {
            Ok(path) => note(false, &format!("removed {}", path_string(path))),
            Err(_) => return fallback(),
        }
    }
    ExitCode::SUCCESS
}

fn status(directory: &Value) -> ExitCode {
    let info = match fixauth_rs::port::describe(directory.clone()) {
        Ok(value) => value,
        Err(_) => return fallback(),
    };
    let lua = match fixauth_rs::port::describe_lua(directory.clone()) {
        Ok(value) => value,
        Err(_) => return fallback(),
    };
    let lua_token = match fixauth_rs::port::describe_lua_token(directory.clone()) {
        Ok(value) => value,
        Err(_) => return fallback(),
    };
    let ryuu_text = match fixauth_rs::port::describe_ryuu_key_text(directory.clone()) {
        Ok(text) => text,
        Err(_) => return fallback(),
    };
    let lua_text = match fixauth_rs::port::describe_lua_text(directory.clone()) {
        Ok(text) => text,
        Err(_) => return fallback(),
    };
    let text = match fixauth_rs::port::describe_text(directory.clone()) {
        Ok(text) => text,
        Err(_) => return fallback(),
    };

    let flag = |value: &Value, key: &str| -> bool {
        value.get(key).and_then(Value::as_bool).unwrap_or(false)
    };

    let ryuu_present = match fixauth_rs::port::load_ryuu_key(directory.clone()) {
        Ok(value) => !value.is_empty(),
        Err(_) => return fallback(),
    };
    let ryuu_env = from_env(RYUU_KEY_ENV);

    let (hubcap_present, hubcap_path) = match (
        fixauth_rs::port::load_hubcap_key(directory.clone()),
        fixauth_rs::port::hubcap_key_path(directory.clone()),
    ) {
        (Ok(value), Ok(path)) => (!value.is_empty(), path_string(path)),
        _ => return fallback(),
    };
    let hubcap_env = from_env(HUBCAP_KEY_ENV);

    let (upload_present, upload_path) = match (
        fixauth_rs::port::load_upload_token(directory.clone()),
        fixauth_rs::port::upload_token_path(directory.clone()),
    ) {
        (Ok(value), Ok(path)) => (!value.is_empty(), path_string(path)),
        _ => return fallback(),
    };
    let upload_env = from_env(UPLOAD_TOKEN_ENV);

    let (csrin_present, csrin_path) = match (
        fixauth_rs::port::load_csrin(directory.clone()),
        fixauth_rs::port::csrin_cookie_path(directory.clone()),
    ) {
        (Ok(value), Ok(path)) => (!value.is_empty(), path_string(path)),
        _ => return fallback(),
    };
    let csrin_env = from_env(CSRIN_ENV);

    out_line(&text);
    out_line("");
    out_line(&ryuu_text);
    out_line("");
    out_line(&lua_text);
    out_line("");
    let hubcap_line = format!(
        "hubcap key: {} ({}){}. The value is never printed.",
        if hubcap_present {
            "stored"
        } else {
            "none stored"
        },
        hubcap_path,
        if hubcap_env {
            format!(", and {HUBCAP_KEY_ENV} is set")
        } else {
            String::new()
        }
    );
    out_line(&hubcap_line);
    out_line("");
    if upload_env && upload_present {
        out_line(&format!(
            "upload token: stored at {upload_path}, but {UPLOAD_TOKEN_ENV} is set and wins. The value is never printed."
        ));
    } else if upload_env {
        out_line(&format!(
            "upload token: none stored; {UPLOAD_TOKEN_ENV} is what an upload would send. A stored one would live at {upload_path}."
        ));
    } else if upload_present {
        out_line(&format!(
            "upload token: stored at {upload_path}. The value is never printed."
        ));
    } else {
        out_line(&format!(
            "upload token: none stored (expected at {upload_path}). Paste one in the page's Keys view, or set {UPLOAD_TOKEN_ENV}."
        ));
    }
    if csrin_env {
        out_line(&format!(
            "csrin: {CSRIN_ENV} is set and wins over anything stored. The value is never printed."
        ));
    } else if csrin_present {
        out_line(&format!(
            "csrin: a session cookie is stored at {csrin_path}. The value is never printed."
        ));
    } else {
        out_line(&format!(
            "csrin: no session cookie (expected at {csrin_path}). The board's member forums answer 401 without one; `zaku auth csrin --cookie` stores it."
        ));
    }

    let any = flag(&info, "present")
        || ryuu_present
        || ryuu_env
        || flag(&lua, "present")
        || flag(&lua_token, "present")
        || hubcap_present
        || hubcap_env
        || upload_present
        || upload_env
        || csrin_present
        || csrin_env;
    if any {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}
