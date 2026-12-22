//! Glue for `zaku auth`: the credentials the fix sources need — `status` and
//! `logout`. Storing a credential and the JSON views still fall back.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value};

use super::common::{banner, env_str, fallback, note, out_line, out_text, py_json};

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
    if !matches!(action.as_str(), "status" | "logout") {
        return fallback();
    }

    banner(false);
    let directory = empty_dir();

    if action == "logout" {
        return logout(&directory, &service, want_json);
    }
    status(&directory, want_json)
}

fn mode_string(path: &str) -> String {
    let Ok(meta) = std::fs::metadata(path) else {
        return String::new();
    };
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        return format!("0o{:o}", meta.permissions().mode() & 0o7777);
    }
    #[cfg(not(unix))]
    {
        let _ = meta;
        "0o666".to_string()
    }
}

fn read_stored(path: &str) -> f64 {
    let Ok(text) = std::fs::read_to_string(path) else {
        return 0.0;
    };
    let Ok(Value::Object(map)) = serde_json::from_str::<Value>(&text) else {
        return 0.0;
    };
    map.get("stored").and_then(Value::as_f64).unwrap_or(0.0)
}

fn describe_string(
    path: String,
    service: &str,
    present: bool,
    env: &str,
    with_stored: bool,
    csrin_order: bool,
) -> Value {
    let exists = std::path::Path::new(&path).is_file();
    let mode = mode_string(&path);
    let from_env = from_env(env);
    let mut out = Map::new();
    out.insert("service".into(), Value::String(service.to_string()));
    out.insert("path".into(), Value::String(path));
    if csrin_order {
        out.insert("present".into(), Value::Bool(present));
        out.insert("exists".into(), Value::Bool(exists));
        out.insert("from_env".into(), Value::Bool(from_env));
        out.insert("mode".into(), Value::String(mode));
    } else {
        out.insert("exists".into(), Value::Bool(exists));
        out.insert("present".into(), Value::Bool(present));
        if with_stored {
            let stored = read_stored(out.get("path").and_then(Value::as_str).unwrap_or(""));
            out.insert("stored".into(), serde_json::json!(stored));
        }
        out.insert("mode".into(), Value::String(mode));
        out.insert("env".into(), Value::String(env.to_string()));
        out.insert("from_env".into(), Value::Bool(from_env));
    }
    Value::Object(out)
}

fn describe_ryuu_key(directory: &Value) -> Result<Value, ()> {
    let path = fixauth_rs::port::ryuu_key_path(directory.clone()).map_err(|_| ())?;
    let present = !fixauth_rs::port::load_ryuu_key(directory.clone())
        .map_err(|_| ())?
        .is_empty();
    Ok(describe_string(
        path_string(path),
        "ryuu-key",
        present,
        RYUU_KEY_ENV,
        true,
        false,
    ))
}

fn describe_hubcap_key(directory: &Value) -> Result<Value, ()> {
    let path = fixauth_rs::port::hubcap_key_path(directory.clone()).map_err(|_| ())?;
    let present = !fixauth_rs::port::load_hubcap_key(directory.clone())
        .map_err(|_| ())?
        .is_empty();
    Ok(describe_string(
        path_string(path),
        "hubcap-key",
        present,
        HUBCAP_KEY_ENV,
        true,
        false,
    ))
}

fn describe_upload_token(directory: &Value) -> Result<Value, ()> {
    let path = fixauth_rs::port::upload_token_path(directory.clone()).map_err(|_| ())?;
    let present = !fixauth_rs::port::load_upload_token(directory.clone())
        .map_err(|_| ())?
        .is_empty();
    Ok(describe_string(
        path_string(path),
        "upload",
        present,
        UPLOAD_TOKEN_ENV,
        false,
        true,
    ))
}

fn describe_csrin(directory: &Value) -> Result<Value, ()> {
    let path = fixauth_rs::port::csrin_cookie_path(directory.clone()).map_err(|_| ())?;
    let present = !fixauth_rs::port::load_csrin(directory.clone())
        .map_err(|_| ())?
        .is_empty();
    Ok(describe_string(
        path_string(path),
        "csrin",
        present,
        CSRIN_ENV,
        false,
        true,
    ))
}

fn extend_map(map: &mut Map<String, Value>, value: Value) {
    if let Value::Object(fields) = value {
        for (key, item) in fields {
            map.insert(key, item);
        }
    }
}

fn logout(directory: &Value, wanted: &str, want_json: bool) -> ExitCode {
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

    if want_json {
        let info = match fixauth_rs::port::describe(directory.clone()) {
            Ok(v) => v,
            Err(_) => return fallback(),
        };
        let lua = match fixauth_rs::port::describe_lua(directory.clone()) {
            Ok(v) => v,
            Err(_) => return fallback(),
        };
        let key_obj = match describe_ryuu_key(directory) {
            Ok(v) => v,
            Err(_) => return fallback(),
        };
        let hubcap_obj = match describe_hubcap_key(directory) {
            Ok(v) => v,
            Err(_) => return fallback(),
        };
        let upload_obj = match describe_upload_token(directory) {
            Ok(v) => v,
            Err(_) => return fallback(),
        };
        let csrin_obj = match describe_csrin(directory) {
            Ok(v) => v,
            Err(_) => return fallback(),
        };
        let mut doc = Map::new();
        doc.insert("removed".into(), Value::Bool(removed));
        doc.insert("key_removed".into(), Value::Bool(removed_key));
        doc.insert("luatools_removed".into(), Value::Bool(removed_lua));
        doc.insert("hubcap_removed".into(), Value::Bool(removed_hubcap));
        doc.insert("upload_removed".into(), Value::Bool(removed_upload));
        doc.insert("csrin_removed".into(), Value::Bool(removed_csrin));
        extend_map(&mut doc, info);
        doc.insert("key".into(), key_obj);
        doc.insert("luatools".into(), lua);
        doc.insert("hubcap".into(), hubcap_obj);
        doc.insert("upload_token".into(), upload_obj);
        doc.insert("csrin".into(), csrin_obj);
        let mut text = String::new();
        py_json(&Value::Object(doc), 1, 0, &mut text);
        out_text(&text);
    } else if removed {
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

fn status(directory: &Value, want_json: bool) -> ExitCode {
    let info = match fixauth_rs::port::describe(directory.clone()) {
        Ok(value) => value,
        Err(_) => return fallback(),
    };
    if want_json {
        let lua = match fixauth_rs::port::describe_lua(directory.clone()) {
            Ok(v) => v,
            Err(_) => return fallback(),
        };
        let lua_token = match fixauth_rs::port::describe_lua_token(directory.clone()) {
            Ok(v) => v,
            Err(_) => return fallback(),
        };
        let key_obj = match describe_ryuu_key(directory) {
            Ok(v) => v,
            Err(_) => return fallback(),
        };
        let hubcap_obj = match describe_hubcap_key(directory) {
            Ok(v) => v,
            Err(_) => return fallback(),
        };
        let upload_obj = match describe_upload_token(directory) {
            Ok(v) => v,
            Err(_) => return fallback(),
        };
        let lua_present = lua.get("present").and_then(Value::as_bool).unwrap_or(false);
        let lua_token_present = lua_token
            .get("present")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let csrin_obj = match describe_csrin(directory) {
            Ok(v) => v,
            Err(_) => return fallback(),
        };
        let any = info
            .get("present")
            .and_then(Value::as_bool)
            .unwrap_or(false)
            || key_obj
                .get("present")
                .and_then(Value::as_bool)
                .unwrap_or(false)
            || key_obj
                .get("from_env")
                .and_then(Value::as_bool)
                .unwrap_or(false)
            || lua_present
            || lua_token_present
            || hubcap_obj
                .get("present")
                .and_then(Value::as_bool)
                .unwrap_or(false)
            || hubcap_obj
                .get("from_env")
                .and_then(Value::as_bool)
                .unwrap_or(false)
            || upload_obj
                .get("present")
                .and_then(Value::as_bool)
                .unwrap_or(false)
            || upload_obj
                .get("from_env")
                .and_then(Value::as_bool)
                .unwrap_or(false)
            || csrin_obj
                .get("present")
                .and_then(Value::as_bool)
                .unwrap_or(false)
            || csrin_obj
                .get("from_env")
                .and_then(Value::as_bool)
                .unwrap_or(false);
        let mut doc = Map::new();
        extend_map(&mut doc, info);
        doc.insert("key".into(), key_obj);
        doc.insert("luatools".into(), lua);
        doc.insert("luatools_token".into(), lua_token);
        doc.insert("hubcap".into(), hubcap_obj);
        doc.insert("upload_token".into(), upload_obj);
        let mut text = String::new();
        py_json(&Value::Object(doc), 1, 0, &mut text);
        out_text(&text);
        return if any {
            ExitCode::SUCCESS
        } else {
            ExitCode::from(1)
        };
    }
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
