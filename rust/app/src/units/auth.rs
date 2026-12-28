//! Glue for `zaku auth`: the credentials the fix sources need — `status`,
//! storing a credential per service, and `logout`.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value};

use super::common::{banner, env_str, err_line, error, note, out_line, out_text, py_json};
use super::fix::{show_help, unrecognized, usage_error};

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
    let mut cookie = String::new();
    let mut key = String::new();
    let mut code = String::new();
    let mut token = String::new();
    let mut help = matches.get_count("help") > 0;
    let mut unknown: Vec<String> = Vec::new();

    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy();
        match text.as_ref() {
            "--json" => want_json = true,
            "-h" | "--help" => help = true,
            "--cookie" | "--key" | "--code" | "--token" | "--service" => {
                let Some(value) = iter.next() else {
                    return usage_error(
                        "auth",
                        "zaku auth",
                        &format!("argument {text}: expected one argument"),
                    );
                };
                let value = value.to_string_lossy().to_string();
                match text.as_ref() {
                    "--cookie" => cookie = value,
                    "--key" => key = value,
                    "--code" => code = value,
                    "--token" => token = value,
                    _ => service = value,
                }
            }
            other if other.starts_with("--cookie=") => {
                cookie = other["--cookie=".len()..].to_string();
            }
            other if other.starts_with("--key=") => {
                key = other["--key=".len()..].to_string();
            }
            other if other.starts_with("--code=") => {
                code = other["--code=".len()..].to_string();
            }
            other if other.starts_with("--token=") => {
                token = other["--token=".len()..].to_string();
            }
            other if other.starts_with("--service=") => {
                service = other["--service=".len()..].to_string();
            }
            other if other.starts_with('-') => unknown.push(other.to_string()),
            other => {
                if action.is_some() {
                    unknown.push(other.to_string());
                } else if !matches!(other, "status" | "ryuu" | "luatools" | "csrin" | "logout") {
                    return usage_error(
                        "auth",
                        "zaku auth",
                        &format!(
                            "argument action: invalid choice: '{other}' (choose from status, ryuu, luatools, csrin, logout)"
                        ),
                    );
                } else {
                    action = Some(other.to_string());
                }
            }
        }
    }

    if help {
        return show_help("auth");
    }
    if !unknown.is_empty() {
        return unrecognized(&unknown.join(" "));
    }
    if !matches!(service.as_str(), "" | "luatools" | "hubcap" | "csrin") {
        return usage_error(
            "auth",
            "zaku auth",
            &format!(
                "argument --service: invalid choice: '{service}' (choose from , luatools, hubcap, csrin)"
            ),
        );
    }
    let action = action.unwrap_or_else(|| "status".to_string());

    banner(false);
    let directory = empty_dir();

    match action.as_str() {
        "logout" => logout(&directory, &service, want_json),
        "ryuu" => store_ryuu(&directory, &cookie, &key, want_json),
        "luatools" => store_luatools(&directory, &code, &token, want_json),
        "csrin" => store_csrin(&directory, &cookie, want_json),
        _ => status(&directory, want_json),
    }
}

/// Python `str(exc)` for the errors the port functions return, which carry the
/// exception class name as a prefix.
fn plain_error(message: &str) -> String {
    for prefix in [
        "ValueError: ",
        "OSError: ",
        "luatoolsauth.LoginFailed: ",
        "LoginFailed: ",
    ] {
        if let Some(rest) = message.strip_prefix(prefix) {
            return rest.to_string();
        }
    }
    message.to_string()
}

fn print_json_doc(doc: Value) {
    let mut text = String::new();
    py_json(&doc, 1, 0, &mut text);
    out_text(&text);
}

fn store_ryuu(directory: &Value, cookie: &str, key: &str, want_json: bool) -> ExitCode {
    let value = cookie.trim();
    let api_key = key.trim();
    if value.is_empty() && api_key.is_empty() {
        err_line("store one of the two Ryuu credentials:");
        err_line(
            "  session cookie: log in at https://generator.ryuu.lol once, then F12 -> Application -> Cookies -> https://generator.ryuu.lol -> copy 'session'",
        );
        err_line("      zaku auth ryuu --cookie <VALUE>");
        err_line("  API key: from the generator, or already in ZY_RYUU_KEY");
        err_line("      zaku auth ryuu --key <KEY>");
        err_line(
            "  the cookie is the one measured to download a fix archive; the key is documented for the generator API and named by the archive's 401, and has not been measured here",
        );
        return ExitCode::from(2);
    }
    let mut where_paths: Vec<String> = Vec::new();
    if !value.is_empty() {
        if let Err(error) = fixauth_rs::port::store(
            value.to_string(),
            "ryuu".to_string(),
            directory.clone(),
            0.0,
        ) {
            err_line(&plain_error(&error));
            return ExitCode::from(2);
        }
        match fixauth_rs::port::session_path(directory.clone()) {
            Ok(path) => where_paths.push(path_string(path)),
            Err(error) => {
                err_line(&plain_error(&error));
                return ExitCode::from(2);
            }
        }
    }
    if !api_key.is_empty() {
        match fixauth_rs::port::store_ryuu_key(api_key.to_string(), directory.clone()) {
            Ok(path) => where_paths.push(path_string(path)),
            Err(error) => {
                err_line(&plain_error(&error));
                return ExitCode::from(2);
            }
        }
    }
    if want_json {
        let mut doc = Map::new();
        doc.insert("stored".into(), Value::Bool(true));
        match fixauth_rs::port::describe(directory.clone()) {
            Ok(info) => extend_map(&mut doc, info),
            Err(error) => {
                err_line(&plain_error(&error));
                return ExitCode::from(2);
            }
        }
        doc.insert("key".into(), describe_ryuu_key(directory));
        print_json_doc(Value::Object(doc));
    } else {
        for path in &where_paths {
            note(false, &format!("stored at {path}"));
        }
        note(
            false,
            "  the values are not printed and never will be. `zaku auth logout` removes them.",
        );
    }
    ExitCode::SUCCESS
}

fn store_luatools(directory: &Value, code: &str, token: &str, want_json: bool) -> ExitCode {
    let code = code.trim();
    let pasted = token.trim();
    if !pasted.is_empty() {
        let where_token =
            match fixauth_rs::port::store_lua_token(pasted.to_string(), directory.clone()) {
                Ok(path) => path,
                Err(error) => {
                    err_line(&plain_error(&error));
                    return ExitCode::from(2);
                }
            };
        if want_json {
            let mut doc = Map::new();
            doc.insert("stored".into(), Value::Bool(true));
            match fixauth_rs::port::describe_lua_token(directory.clone()) {
                Ok(info) => extend_map(&mut doc, info),
                Err(error) => {
                    err_line(&plain_error(&error));
                    return ExitCode::from(2);
                }
            }
            print_json_doc(Value::Object(doc));
        } else {
            note(false, &format!("stored at {}", path_string(where_token)));
            note(
                false,
                "  the value is never printed. It has no refresh token, so it works until the service refuses it; `zaku auth logout --service luatools` removes it.",
            );
        }
        return ExitCode::SUCCESS;
    }
    if code.is_empty() {
        err_line("a login code goes after --code, or a token after --token");
        err_line(
            "  run `/login` in the LuaTools Discord bot; it answers with a 6-character code that is valid for five minutes",
        );
        err_line("  then: zaku auth luatools --code ABC123");
        err_line("  or paste a token you already have: zaku auth luatools --token <TOKEN>");
        err_line("  browsing needs none of this: `zaku fixes` works as a guest");
        return ExitCode::from(2);
    }
    let session = match luatoolsauth_rs::port::sign_in(code.to_string()) {
        Ok(session) => session,
        Err(error) => {
            err_line(&plain_error(&error));
            return ExitCode::from(2);
        }
    };
    let email = session
        .get("attrs")
        .and_then(|attrs| attrs.get("email"))
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let path = match fixauth_rs::port::store_lua(session, directory.clone()) {
        Ok(path) => path,
        Err(error) => {
            err_line(&plain_error(&error));
            return ExitCode::from(2);
        }
    };
    if want_json {
        let mut doc = Map::new();
        doc.insert("stored".into(), Value::Bool(true));
        match fixauth_rs::port::describe_lua(directory.clone()) {
            Ok(info) => extend_map(&mut doc, info),
            Err(error) => {
                err_line(&plain_error(&error));
                return ExitCode::from(2);
            }
        }
        print_json_doc(Value::Object(doc));
    } else {
        note(
            false,
            &format!(
                "signed in{}",
                if email.is_empty() {
                    String::new()
                } else {
                    format!(" as {email}")
                }
            ),
        );
        note(false, &format!("  at {}", path_string(path)));
        note(
            false,
            "  the value is never printed, and this session renews itself. `zaku auth logout --service luatools` removes it.",
        );
    }
    ExitCode::SUCCESS
}

fn store_csrin(directory: &Value, cookie: &str, want_json: bool) -> ExitCode {
    let value = cookie.trim();
    if value.is_empty() {
        err_line("store the Cookie header from a signed-in cs.rin.ru request:");
        err_line(
            "  log in at https://cs.rin.ru/ once, then F12 -> Network -> any viewtopic request -> Request Headers -> Cookie",
        );
        err_line("      zaku auth csrin --cookie '<name>=<value>; <name>=<value>'");
        err_line("  or export ZY_CSRIN_COOKIE; the value is never printed");
        err_line(
            "  browsing a member forum needs one: the index is public and f=20/f=22 answer 401 without it",
        );
        return ExitCode::from(2);
    }
    let where_path = match fixauth_rs::port::store_csrin(value.to_string(), directory.clone()) {
        Ok(path) => path,
        Err(error) => {
            err_line(&plain_error(&error));
            return ExitCode::from(2);
        }
    };
    if want_json {
        let mut doc = Map::new();
        doc.insert("stored".into(), Value::Bool(true));
        extend_map(&mut doc, describe_csrin(directory));
        print_json_doc(Value::Object(doc));
    } else {
        note(false, &format!("stored at {}", path_string(where_path)));
        note(
            false,
            "  the value is never printed. `zaku auth logout --service csrin` removes it.",
        );
    }
    ExitCode::SUCCESS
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

fn describe_ryuu_key(directory: &Value) -> Value {
    let path = fixauth_rs::port::ryuu_key_path(directory.clone()).unwrap_or_default();
    let present = !fixauth_rs::port::load_ryuu_key(directory.clone())
        .unwrap_or_default()
        .is_empty();
    describe_string(
        path_string(path),
        "ryuu-key",
        present,
        RYUU_KEY_ENV,
        true,
        false,
    )
}

fn describe_hubcap_key(directory: &Value) -> Value {
    let path = fixauth_rs::port::hubcap_key_path(directory.clone()).unwrap_or_default();
    let present = !fixauth_rs::port::load_hubcap_key(directory.clone())
        .unwrap_or_default()
        .is_empty();
    describe_string(
        path_string(path),
        "hubcap-key",
        present,
        HUBCAP_KEY_ENV,
        true,
        false,
    )
}

fn describe_upload_token(directory: &Value) -> Value {
    let path = fixauth_rs::port::upload_token_path(directory.clone()).unwrap_or_default();
    let present = !fixauth_rs::port::load_upload_token(directory.clone())
        .unwrap_or_default()
        .is_empty();
    describe_string(
        path_string(path),
        "upload",
        present,
        UPLOAD_TOKEN_ENV,
        false,
        true,
    )
}

fn describe_csrin(directory: &Value) -> Value {
    let path = fixauth_rs::port::csrin_cookie_path(directory.clone()).unwrap_or_default();
    let present = !fixauth_rs::port::load_csrin(directory.clone())
        .unwrap_or_default()
        .is_empty();
    describe_string(path_string(path), "csrin", present, CSRIN_ENV, false, true)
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
        Err(message) => {
            error(&plain_error(&message));
            return ExitCode::from(1);
        }
    };
    let removed_key = match fixauth_rs::port::drop_ryuu_key(directory.clone()) {
        Ok(flag) => flag,
        Err(message) => {
            error(&plain_error(&message));
            return ExitCode::from(1);
        }
    };
    let removed_hubcap = if matches!(wanted, "" | "hubcap") {
        match fixauth_rs::port::drop_hubcap_key(directory.clone()) {
            Ok(flag) => flag,
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        }
    } else {
        false
    };
    let removed_upload = if wanted.is_empty() {
        match fixauth_rs::port::drop_upload_token(directory.clone()) {
            Ok(flag) => flag,
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        }
    } else {
        false
    };
    let removed_csrin = if matches!(wanted, "" | "csrin") {
        match fixauth_rs::port::drop_csrin(directory.clone()) {
            Ok(flag) => flag,
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        }
    } else {
        false
    };
    let mut removed_lua = false;
    let mut removed_lua_token = false;
    if matches!(wanted, "" | "luatools") {
        removed_lua = match fixauth_rs::port::drop_lua(directory.clone()) {
            Ok(flag) => flag,
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        };
        removed_lua_token = match fixauth_rs::port::drop_lua_token(directory.clone()) {
            Ok(flag) => flag,
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        };
    }

    if want_json {
        let info = match fixauth_rs::port::describe(directory.clone()) {
            Ok(v) => v,
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        };
        let lua = match fixauth_rs::port::describe_lua(directory.clone()) {
            Ok(v) => v,
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        };
        let key_obj = describe_ryuu_key(directory);
        let hubcap_obj = describe_hubcap_key(directory);
        let upload_obj = describe_upload_token(directory);
        let csrin_obj = describe_csrin(directory);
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
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        }
    }
    if removed_key {
        match fixauth_rs::port::ryuu_key_path(directory.clone()) {
            Ok(path) => note(false, &format!("removed {}", path_string(path))),
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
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
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        }
    }
    if removed_lua_token {
        match fixauth_rs::port::lua_token_path(directory.clone()) {
            Ok(path) => note(false, &format!("removed {}", path_string(path))),
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        }
    }
    if removed_hubcap {
        match fixauth_rs::port::hubcap_key_path(directory.clone()) {
            Ok(path) => note(false, &format!("removed {}", path_string(path))),
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        }
    }
    if removed_csrin {
        match fixauth_rs::port::csrin_cookie_path(directory.clone()) {
            Ok(path) => note(false, &format!("removed {}", path_string(path))),
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        }
    }
    if removed_upload {
        match fixauth_rs::port::upload_token_path(directory.clone()) {
            Ok(path) => note(false, &format!("removed {}", path_string(path))),
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        }
    }
    ExitCode::SUCCESS
}

fn status(directory: &Value, want_json: bool) -> ExitCode {
    let info = match fixauth_rs::port::describe(directory.clone()) {
        Ok(value) => value,
        Err(message) => {
            error(&plain_error(&message));
            return ExitCode::from(1);
        }
    };
    if want_json {
        let lua = match fixauth_rs::port::describe_lua(directory.clone()) {
            Ok(v) => v,
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        };
        let lua_token = match fixauth_rs::port::describe_lua_token(directory.clone()) {
            Ok(v) => v,
            Err(message) => {
                error(&plain_error(&message));
                return ExitCode::from(1);
            }
        };
        let key_obj = describe_ryuu_key(directory);
        let hubcap_obj = describe_hubcap_key(directory);
        let upload_obj = describe_upload_token(directory);
        let lua_present = lua.get("present").and_then(Value::as_bool).unwrap_or(false);
        let lua_token_present = lua_token
            .get("present")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let csrin_obj = describe_csrin(directory);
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
        Err(message) => {
            error(&plain_error(&message));
            return ExitCode::from(1);
        }
    };
    let lua_token = match fixauth_rs::port::describe_lua_token(directory.clone()) {
        Ok(value) => value,
        Err(message) => {
            error(&plain_error(&message));
            return ExitCode::from(1);
        }
    };
    let ryuu_text = match fixauth_rs::port::describe_ryuu_key_text(directory.clone()) {
        Ok(text) => text,
        Err(message) => {
            error(&plain_error(&message));
            return ExitCode::from(1);
        }
    };
    let lua_text = match fixauth_rs::port::describe_lua_text(directory.clone()) {
        Ok(text) => text,
        Err(message) => {
            error(&plain_error(&message));
            return ExitCode::from(1);
        }
    };
    let text = match fixauth_rs::port::describe_text(directory.clone()) {
        Ok(text) => text,
        Err(message) => {
            error(&plain_error(&message));
            return ExitCode::from(1);
        }
    };

    let flag = |value: &Value, key: &str| -> bool {
        value.get(key).and_then(Value::as_bool).unwrap_or(false)
    };

    let ryuu_present = match fixauth_rs::port::load_ryuu_key(directory.clone()) {
        Ok(value) => !value.is_empty(),
        Err(message) => {
            error(&plain_error(&message));
            return ExitCode::from(1);
        }
    };
    let ryuu_env = from_env(RYUU_KEY_ENV);

    let (hubcap_present, hubcap_path) = match (
        fixauth_rs::port::load_hubcap_key(directory.clone()),
        fixauth_rs::port::hubcap_key_path(directory.clone()),
    ) {
        (Ok(value), Ok(path)) => (!value.is_empty(), path_string(path)),
        _ => {
            error("could not read the credential path");
            return ExitCode::from(1);
        }
    };
    let hubcap_env = from_env(HUBCAP_KEY_ENV);

    let (upload_present, upload_path) = match (
        fixauth_rs::port::load_upload_token(directory.clone()),
        fixauth_rs::port::upload_token_path(directory.clone()),
    ) {
        (Ok(value), Ok(path)) => (!value.is_empty(), path_string(path)),
        _ => {
            error("could not read the credential path");
            return ExitCode::from(1);
        }
    };
    let upload_env = from_env(UPLOAD_TOKEN_ENV);

    let (csrin_present, csrin_path) = match (
        fixauth_rs::port::load_csrin(directory.clone()),
        fixauth_rs::port::csrin_cookie_path(directory.clone()),
    ) {
        (Ok(value), Ok(path)) => (!value.is_empty(), path_string(path)),
        _ => {
            error("could not read the credential path");
            return ExitCode::from(1);
        }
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
