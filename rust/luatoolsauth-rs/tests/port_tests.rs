use luatoolsauth_rs::port::*;
use serde_json::{Map, Value, json};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::sync::{Mutex, Once};
use std::thread;
use std::time::{Duration, Instant};

static TEST_LOCK: Mutex<()> = Mutex::new(());
static TEST_ADDR: Mutex<Option<SocketAddr>> = Mutex::new(None);
static LAST_REQUEST: Mutex<Option<RecordedRequest>> = Mutex::new(None);
static INIT: Once = Once::new();

#[derive(Clone, Debug)]
struct RecordedRequest {
    method: String,
    url: String,
    headers: Vec<(String, String)>,
    body: Option<Vec<u8>>,
    timeout: i64,
}

fn init_http() {
    INIT.call_once(|| set_http(test_http));
}

fn test_http(
    method: &str,
    url: &str,
    headers: &[(String, String)],
    body: Option<&[u8]>,
    timeout: i64,
    success_limit: Option<usize>,
    error_limit: Option<usize>,
) -> Result<(i64, Vec<u8>), HttpError> {
    let addr = match *TEST_ADDR.lock().unwrap_or_else(|e| e.into_inner()) {
        Some(addr) => addr,
        None => return Err(HttpError::Network("connection refused".to_string())),
    };
    *LAST_REQUEST.lock().unwrap_or_else(|e| e.into_inner()) = Some(RecordedRequest {
        method: method.to_string(),
        url: url.to_string(),
        headers: headers.to_vec(),
        body: body.map(|bytes| bytes.to_vec()),
        timeout,
    });
    let host = url
        .split_once("://")
        .map(|(_, rest)| rest)
        .unwrap_or(url)
        .split('/')
        .next()
        .unwrap_or("");
    let path = url
        .split_once("://")
        .and_then(|(_, rest)| rest.find('/').map(|index| &rest[index..]))
        .unwrap_or("/");
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_secs(2))
        .map_err(|error| HttpError::Network(error.to_string()))?;
    let mut request = format!("{method} {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n");
    for (key, value) in headers {
        request.push_str(&format!("{key}: {value}\r\n"));
    }
    if let Some(bytes) = body {
        request.push_str(&format!("Content-Length: {}\r\n", bytes.len()));
    }
    request.push_str("\r\n");
    stream
        .write_all(request.as_bytes())
        .map_err(|error| HttpError::Network(error.to_string()))?;
    if let Some(bytes) = body {
        stream
            .write_all(bytes)
            .map_err(|error| HttpError::Network(error.to_string()))?;
    }
    let mut response = Vec::new();
    stream
        .read_to_end(&mut response)
        .map_err(|error| HttpError::Network(error.to_string()))?;
    let split = response
        .windows(4)
        .position(|window| window == b"\r\n\r\n")
        .ok_or_else(|| HttpError::Other("malformed response".to_string()))?;
    let head = String::from_utf8_lossy(&response[..split]);
    let status = head
        .lines()
        .next()
        .and_then(|line| line.split_whitespace().nth(1))
        .and_then(|code| code.parse::<i64>().ok())
        .ok_or_else(|| HttpError::Other("malformed status".to_string()))?;
    let mut payload = response[split + 4..].to_vec();
    let limit = if status >= 400 {
        error_limit
    } else {
        success_limit
    };
    if let Some(limit) = limit
        && payload.len() > limit
    {
        payload.truncate(limit);
    }
    Ok((status, payload))
}

fn start_server(responses: Vec<(u16, String)>) -> (SocketAddr, thread::JoinHandle<()>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    listener.set_nonblocking(true).unwrap();
    let addr = listener.local_addr().unwrap();
    let handle = thread::spawn(move || {
        let deadline = Instant::now() + Duration::from_secs(5);
        for (status, body) in responses {
            loop {
                match listener.accept() {
                    Ok((mut stream, _)) => {
                        let mut buffer = Vec::new();
                        let mut chunk = [0u8; 4096];
                        let mut header_end = None;
                        let mut content_length = 0usize;
                        loop {
                            match stream.read(&mut chunk) {
                                Ok(0) => break,
                                Ok(n) => {
                                    buffer.extend_from_slice(&chunk[..n]);
                                    if header_end.is_none()
                                        && let Some(index) = buffer
                                            .windows(4)
                                            .position(|window| window == b"\r\n\r\n")
                                    {
                                        header_end = Some(index + 4);
                                        let head = String::from_utf8_lossy(&buffer[..index]);
                                        for line in head.lines() {
                                            if let Some((key, value)) = line.split_once(':')
                                                && key.eq_ignore_ascii_case("content-length")
                                            {
                                                content_length = value.trim().parse().unwrap_or(0);
                                            }
                                        }
                                    }
                                    if let Some(end) = header_end
                                        && buffer.len() >= end + content_length
                                    {
                                        break;
                                    }
                                }
                                Err(_) => break,
                            }
                        }
                        let response = format!(
                            "HTTP/1.1 {status} OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                            body.len()
                        );
                        let _ = stream.write_all(response.as_bytes());
                        let _ = stream.flush();
                        let _ = stream.shutdown(std::net::Shutdown::Write);
                        break;
                    }
                    Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => {
                        if Instant::now() > deadline {
                            return;
                        }
                        thread::sleep(Duration::from_millis(5));
                    }
                    Err(_) => return,
                }
            }
        }
    });
    (addr, handle)
}

fn with_server<T>(responses: Vec<(u16, String)>, run: impl FnOnce() -> T) -> T {
    init_http();
    let (addr, handle) = start_server(responses);
    *TEST_ADDR.lock().unwrap_or_else(|e| e.into_inner()) = Some(addr);
    let result = run();
    *TEST_ADDR.lock().unwrap_or_else(|e| e.into_inner()) = None;
    let _ = handle.join();
    result
}

fn last_request() -> RecordedRequest {
    LAST_REQUEST
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone()
        .unwrap()
}

fn session_marker(refresh: Value) -> Value {
    let mut attrs = Map::new();
    attrs.insert("refresh".to_string(), refresh);
    let mut out = Map::new();
    out.insert("$object".to_string(), Value::String("Session".to_string()));
    out.insert("attrs".to_string(), Value::Object(attrs));
    Value::Object(out)
}

fn error_message(result: Result<Value, String>) -> String {
    match result {
        Ok(value) => panic!("expected an error, got {value}"),
        Err(error) => error,
    }
}

#[test]
fn normalises_codes_like_python() {
    assert_eq!(normalise_code("abc123".into()).unwrap(), "ABC123");
    assert_eq!(normalise_code(" abc 123 ".into()).unwrap(), "ABC123");
    assert_eq!(normalise_code("ab c12 3".into()).unwrap(), "ABC123");
    assert_eq!(normalise_code("ßßß".into()).unwrap(), "SSSSSS");
    assert_eq!(normalise_code("ıabcde".into()).unwrap(), "IABCDE");
    assert_eq!(normalise_code("İabcde".into()).unwrap(), "İABCDE");
    assert_eq!(normalise_code("abc123\u{3000}".into()).unwrap(), "ABC123");
    assert_eq!(
        normalise_code("ａｂｃ１２３".into()).unwrap(),
        "ＡＢＣ１２３"
    );
    let error = normalise_code("abcde".into()).unwrap_err();
    assert_eq!(
        error,
        "luatoolsauth.LoginFailed: a lua.tools login code is 6 characters; that is 5. Run `/login` in the LuaTools Discord bot and paste the code it gives you."
    );
    assert!(normalise_code("ﬁabcde".into()).is_err());
    assert!(normalise_code("abc\u{a0}123".into()).is_err());
}

#[test]
fn empty_and_invalid_inputs_do_not_touch_the_network() {
    let _guard = TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    init_http();
    *TEST_ADDR.lock().unwrap_or_else(|e| e.into_inner()) = None;
    let empty = check_token("  \u{a0}\t".into()).unwrap();
    assert_eq!(
        empty,
        json!({"ok": false, "detail": "no lua.tools token is set, so there is nothing to ask"})
    );
    assert_eq!(
        error_message(verify_magic_token("   ".into())),
        "luatoolsauth.LoginFailed: no token to verify; the code redemption returned none"
    );
    assert!(redeem_code("abc".into()).is_err());
    assert!(sign_in("abc".into()).is_err());
}

#[test]
fn refresh_rejects_missing_tokens_and_non_sessions() {
    let _guard = TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    init_http();
    *TEST_ADDR.lock().unwrap_or_else(|e| e.into_inner()) = None;
    let missing = error_message(refresh(session_marker(Value::String(String::new()))));
    assert_eq!(
        missing,
        "luatoolsauth.LoginFailed: no refresh token stored, so this session cannot be renewed. Sign in again with `zaku auth luatools --code`."
    );
    assert!(error_message(refresh(session_marker(json!(0)))).contains("no refresh token stored"));
    assert_eq!(
        error_message(refresh(Value::Null)),
        "AttributeError: 'NoneType' object has no attribute 'refresh'"
    );
    assert_eq!(
        error_message(refresh(json!({}))),
        "AttributeError: 'dict' object has no attribute 'refresh'"
    );
    assert_eq!(
        error_message(refresh(json!("x"))),
        "AttributeError: 'str' object has no attribute 'refresh'"
    );
    assert_eq!(
        error_message(refresh(json!([]))),
        "AttributeError: 'list' object has no attribute 'refresh'"
    );
    assert_eq!(
        error_message(refresh(json!(0))),
        "AttributeError: 'int' object has no attribute 'refresh'"
    );
    assert_eq!(
        error_message(refresh(json!(0.0))),
        "AttributeError: 'float' object has no attribute 'refresh'"
    );
    assert_eq!(
        error_message(refresh(json!(false))),
        "AttributeError: 'bool' object has no attribute 'refresh'"
    );
}

#[test]
fn check_token_uses_the_userinfo_endpoint_and_formats_answers() {
    let _guard = TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let result = with_server(vec![(200, r#"{"email":"a@b.c"}"#.to_string())], || {
        check_token("  tok  ".into()).unwrap()
    });
    assert_eq!(
        result,
        json!({"ok": true, "detail": "accepted, signed in as a@b.c"})
    );
    let request = last_request();
    assert_eq!(request.method, "GET");
    assert_eq!(request.url, USERINFO);
    assert_eq!(request.timeout, CHECK_TIMEOUT);
    assert!(request.body.is_none());
    assert!(
        request
            .headers
            .contains(&("apikey".to_string(), SUPABASE_ANON_KEY.to_string()))
    );
    assert!(
        request
            .headers
            .contains(&("Authorization".to_string(), "Bearer tok".to_string()))
    );
    assert!(
        request
            .headers
            .contains(&("Accept".to_string(), "application/json".to_string()))
    );
    assert!(
        request
            .headers
            .contains(&("User-Agent".to_string(), USER_AGENT.to_string()))
    );

    let result = with_server(vec![(200, "{}".to_string())], || {
        check_token("tok".into()).unwrap()
    });
    assert_eq!(
        result,
        json!({"ok": true, "detail": "the token is accepted"})
    );

    let result = with_server(vec![(200, r#"{"email":123}"#.to_string())], || {
        check_token("tok".into()).unwrap()
    });
    assert_eq!(
        result,
        json!({"ok": true, "detail": "accepted, signed in as 123"})
    );

    let result = with_server(vec![(401, r#"{"msg":"bad token"}"#.to_string())], || {
        check_token("tok".into()).unwrap()
    });
    assert_eq!(
        result,
        json!({"ok": false, "detail": "refused: HTTP 401 bad token"})
    );

    let result = with_server(
        vec![(400, r#"{"msg":"","error_description":"desc"}"#.to_string())],
        || check_token("tok".into()).unwrap(),
    );
    assert_eq!(
        result,
        json!({"ok": false, "detail": "refused: HTTP 400 desc"})
    );

    let result = with_server(vec![(403, r#"{"error":"err"}"#.to_string())], || {
        check_token("tok".into()).unwrap()
    });
    assert_eq!(
        result,
        json!({"ok": false, "detail": "refused: HTTP 403 err"})
    );

    let result = with_server(vec![(500, "not json".to_string())], || {
        check_token("tok".into()).unwrap()
    });
    assert_eq!(result, json!({"ok": false, "detail": "refused: HTTP 500"}));
}

#[test]
fn check_token_handles_network_errors_and_read_caps() {
    let _guard = TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    init_http();
    *TEST_ADDR.lock().unwrap_or_else(|e| e.into_inner()) = None;
    let result = check_token("tok".into()).unwrap();
    assert_eq!(
        result,
        json!({"ok": false, "detail": "could not reach https://db.lua.tools: connection refused"})
    );

    let long_email = "a".repeat(70_000);
    let body = format!(r#"{{"email":"{long_email}"}}"#);
    let result = with_server(vec![(200, body)], || check_token("tok".into()).unwrap());
    assert_eq!(
        result,
        json!({"ok": true, "detail": "the token is accepted"})
    );

    let long_reason = "b".repeat(5_000);
    let body = format!(r#"{{"msg":"{long_reason}"}}"#);
    let result = with_server(vec![(401, body)], || check_token("tok".into()).unwrap());
    assert_eq!(result, json!({"ok": false, "detail": "refused: HTTP 401"}));
}

#[test]
fn redeem_code_covers_success_and_refusals() {
    let _guard = TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let token = with_server(vec![(200, r#"{"token":"  MAGIC  "}"#.to_string())], || {
        redeem_code(" abc 123 ".into()).unwrap()
    });
    assert_eq!(token, "MAGIC");
    let request = last_request();
    assert_eq!(request.method, "POST");
    assert_eq!(request.url, "https://lua.tools/api/auth/code/redeem");
    assert_eq!(request.timeout, TIMEOUT);
    assert!(
        request
            .headers
            .contains(&("Content-Type".to_string(), "application/json".to_string()))
    );
    assert!(
        request
            .headers
            .contains(&("User-Agent".to_string(), USER_AGENT.to_string()))
    );
    assert!(
        request
            .headers
            .contains(&("Accept".to_string(), "application/json".to_string()))
    );
    assert!(!request.headers.iter().any(|(key, _)| key == "apikey"));
    let body: Value = serde_json::from_slice(request.body.as_ref().unwrap()).unwrap();
    assert_eq!(body, json!({"code": "ABC123"}));

    let error = with_server(vec![(410, "{}".to_string())], || {
        redeem_code("ABC123".into()).unwrap_err()
    });
    assert_eq!(
        error,
        "luatoolsauth.LoginFailed: that code has expired. `/login` issues one valid for five minutes; run `/login` again for a new one."
    );
    let error = with_server(vec![(400, "{}".to_string())], || {
        redeem_code("ABC123".into()).unwrap_err()
    });
    assert_eq!(
        error,
        "luatoolsauth.LoginFailed: lua.tools did not accept that code (HTTP 400). It is single-use, so a code that has already been redeemed is refused here too. Run `/login` again for a new one."
    );
    let error = with_server(vec![(404, "{}".to_string())], || {
        redeem_code("ABC123".into()).unwrap_err()
    });
    assert!(error.contains("HTTP 404"));
    let error = with_server(vec![(500, "{}".to_string())], || {
        redeem_code("ABC123".into()).unwrap_err()
    });
    assert_eq!(
        error,
        "luatoolsauth.LoginFailed: the code redemption answered HTTP 500"
    );
    let error = with_server(vec![(200, "{}".to_string())], || {
        redeem_code("ABC123".into()).unwrap_err()
    });
    assert_eq!(
        error,
        "luatoolsauth.LoginFailed: lua.tools accepted the code but sent no token back. The endpoint answers `{\"token\": ...}`; anything else is a change on their side."
    );
    let token = with_server(vec![(200, r#"{"token":123}"#.to_string())], || {
        redeem_code("ABC123".into()).unwrap()
    });
    assert_eq!(token, "123");
    let error = with_server(vec![(200, r#"{"token":"   "}"#.to_string())], || {
        redeem_code("ABC123".into()).unwrap_err()
    });
    assert!(error.contains("sent no token back"));
}

#[test]
fn verify_magic_token_builds_sessions_and_errors() {
    let _guard = TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let body = r#"{"access_token":"  ACCESS  ","refresh_token":" REFRESH ","expires_in":"3600","token_type":"bearer","user":{"email":"a@b.c","user_metadata":{"custom_claims":{"global_name":"Global"},"full_name":"Full","name":"Name"},"app_metadata":{"provider":"discord"}}}"#;
    let marker = with_server(vec![(200, body.to_string())], || {
        verify_magic_token("  MAGIC  ".into()).unwrap()
    });
    let request = last_request();
    assert_eq!(request.method, "POST");
    assert_eq!(request.url, "https://db.lua.tools/auth/v1/verify");
    assert!(
        request
            .headers
            .contains(&("apikey".to_string(), SUPABASE_ANON_KEY.to_string()))
    );
    let sent: Value = serde_json::from_slice(request.body.as_ref().unwrap()).unwrap();
    assert_eq!(sent, json!({"type": "magiclink", "token_hash": "MAGIC"}));
    let attrs = marker.get("attrs").unwrap().as_object().unwrap();
    assert_eq!(marker.get("$object").unwrap(), "Session");
    assert_eq!(attrs.get("access").unwrap(), "ACCESS");
    assert_eq!(attrs.get("refresh").unwrap(), "REFRESH");
    assert_eq!(attrs.get("email").unwrap(), "a@b.c");
    assert_eq!(attrs.get("display_name").unwrap(), "Global");
    assert_eq!(
        attrs.get("extra").unwrap(),
        &json!({"token_type": "bearer", "provider": "discord"})
    );
    let expires = attrs.get("expires_at").unwrap().as_f64().unwrap();
    assert!(expires > 1_000_000_000.0);

    let body = r#"{"access_token":"A","expires_at":"1700000000","token_type":null,"user":{"email":123,"user_metadata":{"full_name":"Full","name":"Name"},"app_metadata":{}}}"#;
    let marker = with_server(vec![(200, body.to_string())], || {
        verify_magic_token("MAGIC".into()).unwrap()
    });
    let attrs = marker.get("attrs").unwrap().as_object().unwrap();
    assert_eq!(attrs.get("expires_at").unwrap(), 1_700_000_000.0);
    assert_eq!(attrs.get("email").unwrap(), "123");
    assert_eq!(attrs.get("display_name").unwrap(), "Full");
    assert_eq!(
        attrs.get("extra").unwrap(),
        &json!({"token_type": null, "provider": ""})
    );

    let body = r#"{"access_token":"A","expires_in":"bad","expires_at":"1700000000","user":{"user_metadata":{"name":"Name"}}}"#;
    let marker = with_server(vec![(200, body.to_string())], || {
        verify_magic_token("MAGIC".into()).unwrap()
    });
    let attrs = marker.get("attrs").unwrap().as_object().unwrap();
    assert_eq!(attrs.get("expires_at").unwrap(), 0.0);
    assert_eq!(attrs.get("display_name").unwrap(), "Name");

    let body = r#"{"access_token":"A","expires_in":0,"expires_at":"1700000000","user":{"user_metadata":{"custom_claims":{"global_name":""},"full_name":"Full"}}}"#;
    let marker = with_server(vec![(200, body.to_string())], || {
        verify_magic_token("MAGIC".into()).unwrap()
    });
    let attrs = marker.get("attrs").unwrap().as_object().unwrap();
    assert_eq!(attrs.get("expires_at").unwrap(), 1_700_000_000.0);
    assert_eq!(attrs.get("display_name").unwrap(), "Full");

    let body = r#"{"access_token":"A","user":"not a dict"}"#;
    let marker = with_server(vec![(200, body.to_string())], || {
        verify_magic_token("MAGIC".into()).unwrap()
    });
    let attrs = marker.get("attrs").unwrap().as_object().unwrap();
    assert_eq!(attrs.get("email").unwrap(), "");
    assert_eq!(attrs.get("display_name").unwrap(), "");
    assert_eq!(
        attrs.get("extra").unwrap(),
        &json!({"token_type": "", "provider": ""})
    );

    let error = with_server(vec![(400, "{}".to_string())], || {
        verify_magic_token("MAGIC".into()).unwrap_err()
    });
    assert_eq!(
        error,
        "luatoolsauth.LoginFailed: lua.tools' auth service rejected the redeemed code (HTTP 400)"
    );
    let error = with_server(vec![(200, "{}".to_string())], || {
        verify_magic_token("MAGIC".into()).unwrap_err()
    });
    assert_eq!(
        error,
        "luatoolsauth.LoginFailed: lua.tools' auth service returned a session with no access token"
    );
    let error = with_server(vec![(200, r#"{"access_token":"   "}"#.to_string())], || {
        verify_magic_token("MAGIC".into()).unwrap_err()
    });
    assert!(error.contains("no access token"));
}

#[test]
fn refresh_renews_and_keeps_the_old_refresh_token_when_omitted() {
    let _guard = TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let body = r#"{"access_token":"NEW","refresh_token":"NEWR","expires_in":"60","user":{"email":"a@b.c"}}"#;
    let marker = with_server(vec![(200, body.to_string())], || {
        refresh(session_marker(json!("OLD"))).unwrap()
    });
    let request = last_request();
    assert_eq!(request.method, "POST");
    assert_eq!(
        request.url,
        "https://db.lua.tools/auth/v1/token?grant_type=refresh_token"
    );
    assert!(
        request
            .headers
            .contains(&("apikey".to_string(), SUPABASE_ANON_KEY.to_string()))
    );
    let sent: Value = serde_json::from_slice(request.body.as_ref().unwrap()).unwrap();
    assert_eq!(sent, json!({"refresh_token": "OLD"}));
    let attrs = marker.get("attrs").unwrap().as_object().unwrap();
    assert_eq!(attrs.get("access").unwrap(), "NEW");
    assert_eq!(attrs.get("refresh").unwrap(), "NEWR");

    let body = r#"{"access_token":"NEW","expires_in":"60"}"#;
    let marker = with_server(vec![(200, body.to_string())], || {
        refresh(session_marker(json!("OLD"))).unwrap()
    });
    let attrs = marker.get("attrs").unwrap().as_object().unwrap();
    assert_eq!(attrs.get("access").unwrap(), "NEW");
    assert_eq!(attrs.get("refresh").unwrap(), "OLD");

    let body = r#"{"access_token":"NEW","refresh_token":"","expires_in":"60"}"#;
    let marker = with_server(vec![(200, body.to_string())], || {
        refresh(session_marker(json!("OLD"))).unwrap()
    });
    let attrs = marker.get("attrs").unwrap().as_object().unwrap();
    assert_eq!(attrs.get("refresh").unwrap(), "OLD");

    let body = r#"{"access_token":"NEW","expires_in":"60"}"#;
    let marker = with_server(vec![(200, body.to_string())], || {
        refresh(session_marker(json!(5))).unwrap()
    });
    let attrs = marker.get("attrs").unwrap().as_object().unwrap();
    assert_eq!(attrs.get("refresh").unwrap(), 5);

    let error = with_server(vec![(200, "{}".to_string())], || {
        refresh(session_marker(json!("OLD"))).unwrap_err()
    });
    assert_eq!(
        error,
        "luatoolsauth.LoginFailed: the renewal returned no access token"
    );
    let error = with_server(vec![(400, "{}".to_string())], || {
        refresh(session_marker(json!("OLD"))).unwrap_err()
    });
    assert_eq!(
        error,
        "luatoolsauth.LoginFailed: lua.tools refused to renew the session (HTTP 400). It has probably been revoked; sign in again."
    );
}

#[test]
fn sign_in_chains_redeem_and_verify() {
    let _guard = TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    let verify_body = r#"{"access_token":"ACCESS","refresh_token":"REFRESH","expires_in":"60","user":{"email":"a@b.c"}}"#;
    let marker = with_server(
        vec![
            (200, r#"{"token":"MAGIC"}"#.to_string()),
            (200, verify_body.to_string()),
        ],
        || sign_in("ABC123".into()).unwrap(),
    );
    let attrs = marker.get("attrs").unwrap().as_object().unwrap();
    assert_eq!(attrs.get("access").unwrap(), "ACCESS");
    assert_eq!(attrs.get("refresh").unwrap(), "REFRESH");

    let error = with_server(vec![(410, "{}".to_string())], || {
        sign_in("ABC123".into()).unwrap_err()
    });
    assert!(error.contains("that code has expired"));
    let error = with_server(vec![(200, "{}".to_string())], || {
        sign_in("ABC123".into()).unwrap_err()
    });
    assert!(error.contains("sent no token back"));
}

#[test]
fn network_errors_are_login_failed_with_the_url() {
    let _guard = TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
    init_http();
    *TEST_ADDR.lock().unwrap_or_else(|e| e.into_inner()) = None;
    assert_eq!(
        redeem_code("ABC123".into()).unwrap_err(),
        "luatoolsauth.LoginFailed: could not reach https://lua.tools/api/auth/code/redeem: connection refused"
    );
    assert_eq!(
        verify_magic_token("MAGIC".into()).unwrap_err(),
        "luatoolsauth.LoginFailed: could not reach https://db.lua.tools/auth/v1/verify: connection refused"
    );
    assert_eq!(
        refresh(session_marker(json!("OLD"))).unwrap_err(),
        "luatoolsauth.LoginFailed: could not reach https://db.lua.tools/auth/v1/token?grant_type=refresh_token: connection refused"
    );
}
