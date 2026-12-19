//! The Rust port of `luatoolsauth.py`.
#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use std::sync::OnceLock;

mod pinned;

pub const API_BASE: &str = "https://lua.tools";
pub const SUPABASE_URL: &str = "https://db.lua.tools";
pub const SUPABASE_ANON_KEY: &str = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpYXQiOjE3NzYwMzkzNzYsImV4cCI6MTg5MzQ1NjAwMCwicm9sZSI6ImFub24iLCJpc3MiOiJzdXBhYmFzZSJ9.f_-K38u3odjltP-g_67FVmG32Vg-_-k-lNBvIaVUVBM";
pub const USER_AGENT: &str = "zaku/1 (+https://localhost)";
pub const TIMEOUT: i64 = 30;
pub const REFRESH_MARGIN: i64 = 120;
pub const CODE_LENGTH: usize = 6;
pub const USERINFO: &str = "https://db.lua.tools/auth/v1/user";
pub const CHECK_TIMEOUT: i64 = 15;

#[derive(Debug)]
pub enum HttpError {
    Network(String),
    Other(String),
}

pub type HttpFn = fn(
    &str,
    &str,
    &[(String, String)],
    Option<&[u8]>,
    i64,
    Option<usize>,
    Option<usize>,
) -> Result<(i64, Vec<u8>), HttpError>;

static HTTP: OnceLock<HttpFn> = OnceLock::new();

pub fn set_http(fetcher: HttpFn) {
    let _ = HTTP.set(fetcher);
}

fn login_failed(message: impl Into<String>) -> String {
    format!("luatoolsauth.LoginFailed: {}", message.into())
}

fn py_space(c: char) -> bool {
    matches!(
        c,
        '\t' | '\n'
            | '\u{0b}'
            | '\u{0c}'
            | '\r'
            | ' '
            | '\u{1c}'..='\u{1f}'
            | '\u{85}'
            | '\u{a0}'
            | '\u{1680}'
            | '\u{2000}'..='\u{200a}'
            | '\u{2028}'
            | '\u{2029}'
            | '\u{202f}'
            | '\u{205f}'
            | '\u{3000}'
    )
}

fn py_strip(text: &str) -> String {
    text.trim_matches(py_space).to_string()
}

fn py_truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|x| x != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

fn py_repr(value: &Value) -> String {
    match value {
        Value::String(s) => {
            let mut out = String::from("'");
            for c in s.chars() {
                match c {
                    '\\' => out.push_str("\\\\"),
                    '\'' => out.push_str("\\'"),
                    '\n' => out.push_str("\\n"),
                    '\r' => out.push_str("\\r"),
                    '\t' => out.push_str("\\t"),
                    c => out.push(c),
                }
            }
            out.push('\'');
            out
        }
        other => py_str(other),
    }
}

fn py_str(value: &Value) -> String {
    match value {
        Value::Null => "None".to_string(),
        Value::Bool(true) => "True".to_string(),
        Value::Bool(false) => "False".to_string(),
        Value::Number(n) => n.to_string(),
        Value::String(s) => s.clone(),
        Value::Array(items) => {
            let parts: Vec<String> = items.iter().map(py_repr).collect();
            format!("[{}]", parts.join(", "))
        }
        Value::Object(map) => {
            let parts: Vec<String> = map
                .iter()
                .map(|(key, item)| {
                    format!(
                        "{}: {}",
                        py_repr(&Value::String(key.clone())),
                        py_repr(item)
                    )
                })
                .collect();
            format!("{{{}}}", parts.join(", "))
        }
    }
}

fn py_str_or_empty(value: Option<&Value>) -> String {
    match value {
        Some(item) if py_truthy(item) => py_str(item),
        _ => String::new(),
    }
}

fn py_or_chain<'a>(values: &[Option<&'a Value>]) -> Option<&'a Value> {
    for value in values {
        if let Some(item) = value
            && py_truthy(item)
        {
            return Some(item);
        }
    }
    None
}

fn py_str_chain(values: &[Option<&Value>]) -> String {
    py_or_chain(values).map(py_str).unwrap_or_default()
}

fn parse_py_float(text: &str) -> Option<f64> {
    let stripped = py_strip(text);
    if stripped.is_empty() {
        return None;
    }
    let lower = stripped.to_ascii_lowercase();
    let (sign, rest) = if let Some(rest) = lower.strip_prefix('+') {
        (1.0, rest)
    } else if let Some(rest) = lower.strip_prefix('-') {
        (-1.0, rest)
    } else {
        (1.0, lower.as_str())
    };
    match rest {
        "inf" | "infinity" => return Some(sign * f64::INFINITY),
        "nan" => return Some(f64::NAN),
        _ => {}
    }
    let bytes = rest.as_bytes();
    for (index, byte) in bytes.iter().enumerate() {
        if *byte == b'_'
            && (index == 0
                || index + 1 >= bytes.len()
                || !bytes[index - 1].is_ascii_digit()
                || !bytes[index + 1].is_ascii_digit())
        {
            return None;
        }
    }
    let mut cleaned = rest.replace('_', "");
    if cleaned.starts_with('.') {
        cleaned.insert(0, '0');
    }
    if cleaned.ends_with('.') {
        cleaned.push('0');
    }
    cleaned.parse::<f64>().ok().map(|value| sign * value)
}

fn py_float(value: &Value) -> Option<f64> {
    match value {
        Value::Number(n) => n.as_f64(),
        Value::Bool(b) => Some(if *b { 1.0 } else { 0.0 }),
        Value::String(s) => parse_py_float(s),
        _ => None,
    }
}

fn float_value(value: f64) -> Value {
    if value.is_nan() {
        json!({"$num": "NaN"})
    } else if value.is_infinite() {
        json!({"$num": if value > 0.0 { "Infinity" } else { "-Infinity" }})
    } else if value == 0.0 && value.is_sign_negative() {
        json!({"$num": "-0"})
    } else {
        json!(value)
    }
}

fn json_object(body: &[u8]) -> Map<String, Value> {
    let text = String::from_utf8_lossy(body);
    match serde_json::from_str::<Value>(&text) {
        Ok(Value::Object(map)) => map,
        _ => Map::new(),
    }
}

struct Session {
    access: String,
    refresh: Value,
    expires_at: f64,
    email: String,
    display_name: String,
    extra: Map<String, Value>,
}

impl Session {
    fn marker(&self) -> Value {
        let mut attrs = Map::new();
        attrs.insert("access".to_string(), Value::String(self.access.clone()));
        attrs.insert("refresh".to_string(), self.refresh.clone());
        attrs.insert("expires_at".to_string(), float_value(self.expires_at));
        attrs.insert("email".to_string(), Value::String(self.email.clone()));
        attrs.insert(
            "display_name".to_string(),
            Value::String(self.display_name.clone()),
        );
        attrs.insert("extra".to_string(), Value::Object(self.extra.clone()));
        let mut out = Map::new();
        out.insert("$object".to_string(), Value::String("Session".to_string()));
        out.insert("attrs".to_string(), Value::Object(attrs));
        Value::Object(out)
    }
}

fn session_from(payload: &Map<String, Value>) -> Session {
    let access = py_strip(&py_str_or_empty(payload.get("access_token")));
    let refresh = Value::String(py_strip(&py_str_or_empty(payload.get("refresh_token"))));
    let mut expires_at = 0.0;
    if payload.get("expires_in").is_some_and(py_truthy) {
        if let Some(value) = payload.get("expires_in").and_then(py_float) {
            expires_at = pinned::now_secs() + value;
        } else {
            expires_at = 0.0;
        }
    } else if payload.get("expires_at").is_some_and(py_truthy) {
        if let Some(value) = payload.get("expires_at").and_then(py_float) {
            expires_at = value;
        } else {
            expires_at = 0.0;
        }
    }

    let empty = Map::new();
    let user = payload
        .get("user")
        .and_then(Value::as_object)
        .unwrap_or(&empty);
    let meta = user
        .get("user_metadata")
        .and_then(Value::as_object)
        .unwrap_or(&empty);
    let claims = meta
        .get("custom_claims")
        .and_then(Value::as_object)
        .unwrap_or(&empty);
    let name = py_or_chain(&[
        claims.get("global_name"),
        meta.get("full_name"),
        meta.get("name"),
    ]);
    let display_name = name
        .filter(|value| py_truthy(value))
        .map(py_str)
        .unwrap_or_default();
    let email = py_str_or_empty(user.get("email"));
    let token_type = payload
        .get("token_type")
        .cloned()
        .unwrap_or_else(|| Value::String(String::new()));
    let provider = user
        .get("app_metadata")
        .and_then(Value::as_object)
        .and_then(|map| map.get("provider"))
        .cloned()
        .unwrap_or_else(|| Value::String(String::new()));
    let mut extra = Map::new();
    extra.insert("token_type".to_string(), token_type);
    extra.insert("provider".to_string(), provider);

    Session {
        access,
        refresh,
        expires_at,
        email,
        display_name,
        extra,
    }
}

fn http_request(
    method: &str,
    url: &str,
    headers: &[(String, String)],
    body: Option<&[u8]>,
    timeout: i64,
    success_limit: Option<usize>,
    error_limit: Option<usize>,
) -> Result<(i64, Vec<u8>), HttpError> {
    if let Some(fetcher) = HTTP.get() {
        return fetcher(
            method,
            url,
            headers,
            body,
            timeout,
            success_limit,
            error_limit,
        );
    }
    #[cfg(feature = "python-module")]
    {
        python_http(
            method,
            url,
            headers,
            body,
            timeout,
            success_limit,
            error_limit,
        )
    }
    #[cfg(not(feature = "python-module"))]
    {
        native_http(
            method,
            url,
            headers,
            body,
            timeout,
            success_limit,
            error_limit,
        )
    }
}

#[cfg(not(feature = "python-module"))]
fn native_http(
    method: &str,
    url: &str,
    headers: &[(String, String)],
    body: Option<&[u8]>,
    timeout: i64,
    success_limit: Option<usize>,
    error_limit: Option<usize>,
) -> Result<(i64, Vec<u8>), HttpError> {
    use std::time::Duration;
    let tls = ureq::tls::TlsConfig::builder()
        .provider(ureq::tls::TlsProvider::NativeTls)
        .build();
    let mut config = ureq::Agent::config_builder()
        .http_status_as_error(false)
        .tls_config(tls);
    if timeout > 0 {
        config = config.timeout_global(Some(Duration::from_secs(timeout as u64)));
    }
    let agent: ureq::Agent = config.build().into();
    let upper = method.to_ascii_uppercase();
    let parsed_method = match ureq::http::Method::from_bytes(upper.as_bytes()) {
        Ok(value) => value,
        Err(_) => {
            return Err(HttpError::Other(format!(
                "ValueError: unknown method {method}"
            )));
        }
    };
    let mut builder = ureq::http::Request::builder()
        .method(parsed_method)
        .uri(url);
    for (name, value) in headers {
        builder = builder.header(name.as_str(), value.as_str());
    }
    let payload = body.map(|bytes| bytes.to_vec()).unwrap_or_default();
    let built = match builder.body(payload) {
        Ok(built) => built,
        Err(error) => return Err(HttpError::Other(format!("ValueError: {error}"))),
    };
    let mut response = match agent.run(built) {
        Ok(response) => response,
        Err(ureq::Error::Timeout(_)) => return Err(HttpError::Network("timed out".to_string())),
        Err(error) => return Err(HttpError::Network(error.to_string())),
    };
    let status = i64::from(response.status().as_u16());
    let mut bytes = match response.body_mut().read_to_vec() {
        Ok(bytes) => bytes,
        Err(error) => return Err(HttpError::Network(error.to_string())),
    };
    let limit = if (200..300).contains(&status) {
        success_limit
    } else {
        error_limit
    };
    if let Some(limit) = limit {
        bytes.truncate(limit);
    }
    Ok((status, bytes))
}

#[cfg(feature = "python-module")]
fn pyerr_typed(py: pyo3::Python<'_>, error: &pyo3::PyErr) -> String {
    use pyo3::prelude::*;
    let value = error.value(py);
    let name = value
        .get_type()
        .name()
        .map(|name| name.to_string())
        .unwrap_or_else(|_| "Exception".to_string());
    let message = value
        .str()
        .map(|text| text.to_string_lossy().into_owned())
        .unwrap_or_else(|_| error.to_string());
    format!("{name}: {message}")
}

#[cfg(feature = "python-module")]
fn python_http(
    method: &str,
    url: &str,
    headers: &[(String, String)],
    body: Option<&[u8]>,
    timeout: i64,
    success_limit: Option<usize>,
    error_limit: Option<usize>,
) -> Result<(i64, Vec<u8>), HttpError> {
    use pyo3::prelude::*;
    use pyo3::types::{PyBytes, PyDict};

    Python::attach(|py| {
        let urllib = py
            .import("urllib.request")
            .map_err(|e| HttpError::Other(pyerr_typed(py, &e)))?;
        let errors = py
            .import("urllib.error")
            .map_err(|e| HttpError::Other(pyerr_typed(py, &e)))?;
        let http_error = errors
            .getattr("HTTPError")
            .map_err(|e| HttpError::Other(pyerr_typed(py, &e)))?;
        let url_error = errors
            .getattr("URLError")
            .map_err(|e| HttpError::Other(pyerr_typed(py, &e)))?;

        let hdrs = PyDict::new(py);
        for (key, value) in headers {
            hdrs.set_item(key, value)
                .map_err(|e| HttpError::Other(pyerr_typed(py, &e)))?;
        }
        let kwargs = PyDict::new(py);
        kwargs
            .set_item("headers", &hdrs)
            .map_err(|e| HttpError::Other(pyerr_typed(py, &e)))?;
        kwargs
            .set_item("method", method)
            .map_err(|e| HttpError::Other(pyerr_typed(py, &e)))?;
        if let Some(data) = body {
            kwargs
                .set_item("data", PyBytes::new(py, data))
                .map_err(|e| HttpError::Other(pyerr_typed(py, &e)))?;
        }
        let request = urllib
            .getattr("Request")
            .and_then(|function| function.call((url,), Some(&kwargs)))
            .map_err(|e| HttpError::Other(pyerr_typed(py, &e)))?;

        let open = || -> PyResult<(i64, Vec<u8>)> {
            let open_kwargs = PyDict::new(py);
            open_kwargs.set_item("timeout", timeout)?;
            let response = urllib
                .getattr("urlopen")?
                .call((&request,), Some(&open_kwargs))?;
            let status = response.getattr("status")?.extract::<i64>()?;
            let body = match success_limit {
                Some(limit) => response.call_method1("read", (limit,))?,
                None => response.call_method0("read")?,
            };
            let bytes = if body.is_none() {
                Vec::new()
            } else {
                body.cast::<PyBytes>()?.as_bytes().to_vec()
            };
            let _ = response.call_method0("close");
            Ok((status, bytes))
        };

        match open() {
            Ok(result) => Ok(result),
            Err(error) => {
                let value = error.value(py);
                if value.is_instance(&http_error).unwrap_or(false) {
                    let code = value
                        .getattr("code")
                        .ok()
                        .and_then(|code| code.extract::<i64>().ok())
                        .unwrap_or(0);
                    let read = || -> PyResult<Vec<u8>> {
                        let body = match error_limit {
                            Some(limit) => value.call_method1("read", (limit,))?,
                            None => value.call_method0("read")?,
                        };
                        if body.is_none() {
                            return Ok(Vec::new());
                        }
                        Ok(body.cast::<PyBytes>()?.as_bytes().to_vec())
                    };
                    let body = read().unwrap_or_default();
                    return Ok((code, body));
                }
                if value.is_instance(&url_error).unwrap_or(false)
                    || value.is_instance_of::<pyo3::exceptions::PyOSError>()
                {
                    let text = value
                        .str()
                        .map(|text| text.to_string_lossy().into_owned())
                        .unwrap_or_default();
                    return Err(HttpError::Network(text));
                }
                Err(HttpError::Other(pyerr_typed(py, &error)))
            }
        }
    })
}

fn post(url: &str, payload: &Value, apikey: bool) -> Result<(i64, Vec<u8>), String> {
    let data = serde_json::to_string(payload).map_err(|e| format!("TypeError: {e}"))?;
    let mut headers = vec![
        ("Content-Type".to_string(), "application/json".to_string()),
        ("User-Agent".to_string(), USER_AGENT.to_string()),
        ("Accept".to_string(), "application/json".to_string()),
    ];
    if apikey {
        headers.push(("apikey".to_string(), SUPABASE_ANON_KEY.to_string()));
    }
    match http_request(
        "POST",
        url,
        &headers,
        Some(data.as_bytes()),
        TIMEOUT,
        None,
        None,
    ) {
        Ok(result) => Ok(result),
        Err(HttpError::Network(error)) => {
            Err(login_failed(format!("could not reach {url}: {error}")))
        }
        Err(HttpError::Other(error)) => Err(error),
    }
}

pub fn check_token(token: String) -> Result<Value, String> {
    let value = py_strip(&token);
    if value.is_empty() {
        let mut out = Map::new();
        out.insert("ok".to_string(), Value::Bool(false));
        out.insert(
            "detail".to_string(),
            Value::String("no lua.tools token is set, so there is nothing to ask".to_string()),
        );
        return Ok(Value::Object(out));
    }
    let headers = vec![
        ("apikey".to_string(), SUPABASE_ANON_KEY.to_string()),
        ("Authorization".to_string(), format!("Bearer {value}")),
        ("Accept".to_string(), "application/json".to_string()),
        ("User-Agent".to_string(), USER_AGENT.to_string()),
    ];
    let (status, body) = match http_request(
        "GET",
        USERINFO,
        &headers,
        None,
        CHECK_TIMEOUT,
        Some(65536),
        Some(4096),
    ) {
        Ok(result) => result,
        Err(HttpError::Network(error)) => {
            let mut out = Map::new();
            out.insert("ok".to_string(), Value::Bool(false));
            out.insert(
                "detail".to_string(),
                Value::String(format!("could not reach {SUPABASE_URL}: {error}")),
            );
            return Ok(Value::Object(out));
        }
        Err(HttpError::Other(error)) => return Err(error),
    };
    let payload = json_object(&body);
    let mut out = Map::new();
    if status == 200 {
        let email = py_str_or_empty(payload.get("email"));
        let detail = if !email.is_empty() {
            format!("accepted, signed in as {email}")
        } else {
            "the token is accepted".to_string()
        };
        out.insert("ok".to_string(), Value::Bool(true));
        out.insert("detail".to_string(), Value::String(detail));
    } else {
        let reason = py_str_chain(&[
            payload.get("msg"),
            payload.get("error_description"),
            payload.get("error"),
        ]);
        let mut detail = format!("refused: HTTP {status}");
        if !reason.is_empty() {
            detail.push(' ');
            detail.push_str(&reason);
        }
        out.insert("ok".to_string(), Value::Bool(false));
        out.insert("detail".to_string(), Value::String(detail));
    }
    Ok(Value::Object(out))
}

pub fn normalise_code(code: String) -> Result<String, String> {
    let text = py_strip(&code).to_uppercase().replace(' ', "");
    let length = text.chars().count();
    if length != CODE_LENGTH {
        return Err(login_failed(format!(
            "a lua.tools login code is {CODE_LENGTH} characters; that is {length}. Run `/login` in the LuaTools Discord bot and paste the code it gives you."
        )));
    }
    Ok(text)
}

pub fn redeem_code(code: String) -> Result<String, String> {
    let text = normalise_code(code)?;
    let (status, body) = post(
        &format!("{API_BASE}/api/auth/code/redeem"),
        &json!({"code": text}),
        false,
    )?;
    if status == 410 {
        return Err(login_failed(
            "that code has expired. `/login` issues one valid for five minutes; run `/login` again for a new one.",
        ));
    }
    if status == 400 || status == 404 {
        return Err(login_failed(format!(
            "lua.tools did not accept that code (HTTP {status}). It is single-use, so a code that has already been redeemed is refused here too. Run `/login` again for a new one."
        )));
    }
    if status != 200 {
        return Err(login_failed(format!(
            "the code redemption answered HTTP {status}"
        )));
    }
    let payload = json_object(&body);
    let token = py_strip(&py_str_or_empty(payload.get("token")));
    if token.is_empty() {
        return Err(login_failed(
            "lua.tools accepted the code but sent no token back. The endpoint answers `{\"token\": ...}`; anything else is a change on their side.",
        ));
    }
    Ok(token)
}

pub fn verify_magic_token(token: String) -> Result<Value, String> {
    let magic = py_strip(&token);
    if magic.is_empty() {
        return Err(login_failed(
            "no token to verify; the code redemption returned none",
        ));
    }
    let (status, body) = post(
        &format!("{SUPABASE_URL}/auth/v1/verify"),
        &json!({"type": "magiclink", "token_hash": magic}),
        true,
    )?;
    if status != 200 {
        return Err(login_failed(format!(
            "lua.tools' auth service rejected the redeemed code (HTTP {status})"
        )));
    }
    let session = session_from(&json_object(&body));
    if session.access.is_empty() {
        return Err(login_failed(
            "lua.tools' auth service returned a session with no access token",
        ));
    }
    Ok(session.marker())
}

pub fn refresh(session: Value) -> Result<Value, String> {
    let refresh_value = match &session {
        Value::Object(map) => {
            if let (Some(Value::String(class)), Some(Value::Object(attrs))) =
                (map.get("$object"), map.get("attrs"))
            {
                if class == "Session" {
                    attrs
                        .get("refresh")
                        .cloned()
                        .unwrap_or_else(|| Value::String(String::new()))
                } else if let Some(value) = attrs.get("refresh") {
                    value.clone()
                } else {
                    return Err(format!(
                        "AttributeError: '{class}' object has no attribute 'refresh'"
                    ));
                }
            } else if map.contains_key("$tuple") {
                return Err("AttributeError: 'tuple' object has no attribute 'refresh'".to_string());
            } else if map.contains_key("$set") {
                return Err("AttributeError: 'set' object has no attribute 'refresh'".to_string());
            } else if map.contains_key("$bytes") {
                return Err("AttributeError: 'bytes' object has no attribute 'refresh'".to_string());
            } else if map.contains_key("$path") {
                return Err("AttributeError: 'Path' object has no attribute 'refresh'".to_string());
            } else {
                return Err("AttributeError: 'dict' object has no attribute 'refresh'".to_string());
            }
        }
        Value::Null => {
            return Err("AttributeError: 'NoneType' object has no attribute 'refresh'".to_string());
        }
        Value::String(_) => {
            return Err("AttributeError: 'str' object has no attribute 'refresh'".to_string());
        }
        Value::Array(_) => {
            return Err("AttributeError: 'list' object has no attribute 'refresh'".to_string());
        }
        Value::Bool(_) => {
            return Err("AttributeError: 'bool' object has no attribute 'refresh'".to_string());
        }
        Value::Number(number) => {
            let kind = if number.is_i64() || number.is_u64() {
                "int"
            } else {
                "float"
            };
            return Err(format!(
                "AttributeError: '{kind}' object has no attribute 'refresh'"
            ));
        }
    };
    if !py_truthy(&refresh_value) {
        return Err(login_failed(
            "no refresh token stored, so this session cannot be renewed. Sign in again with `zaku auth luatools --code`.",
        ));
    }
    let (status, body) = post(
        &format!("{SUPABASE_URL}/auth/v1/token?grant_type=refresh_token"),
        &json!({"refresh_token": refresh_value.clone()}),
        true,
    )?;
    if status != 200 {
        return Err(login_failed(format!(
            "lua.tools refused to renew the session (HTTP {status}). It has probably been revoked; sign in again."
        )));
    }
    let renewed = session_from(&json_object(&body));
    if renewed.access.is_empty() {
        return Err(login_failed("the renewal returned no access token"));
    }
    if py_truthy(&renewed.refresh) {
        Ok(renewed.marker())
    } else {
        let kept = Session {
            access: renewed.access,
            refresh: refresh_value,
            expires_at: renewed.expires_at,
            email: renewed.email,
            display_name: renewed.display_name,
            extra: renewed.extra,
        };
        Ok(kept.marker())
    }
}

pub fn sign_in(code: String) -> Result<Value, String> {
    let token = redeem_code(code)?;
    verify_magic_token(token)
}
