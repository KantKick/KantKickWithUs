//! Coverage for the web routes the CLI wiring calls beyond the 22 recorded
//! HTTP cases: credential storing, fix catalogue browse, Ryuu requests, job
//! start/cancel/clear, library add, package upload, static files and the
//! `web` argument parser.

use std::collections::HashMap;
use std::fs;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};

const TOKEN: &str = "test-token";

static NEXT_ROOT: AtomicUsize = AtomicUsize::new(0);

fn copy_dir(src: &Path, dst: &Path) {
    fs::create_dir_all(dst).unwrap();
    for entry in fs::read_dir(src).unwrap() {
        let entry = entry.unwrap();
        let ty = entry.file_type().unwrap();
        let to = dst.join(entry.file_name());
        if ty.is_dir() {
            copy_dir(&entry.path(), &to);
        } else {
            fs::copy(entry.path(), to).unwrap();
        }
    }
}

fn free_port() -> u16 {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    listener.local_addr().unwrap().port()
}

struct Running {
    child: Child,
    root: PathBuf,
}

impl Drop for Running {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
        let _ = fs::remove_dir_all(&self.root);
    }
}

fn start_server() -> (Running, u16) {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let repo = manifest.join("../..");
    let files = repo.join("rust/app-cases/http/files");
    let n = NEXT_ROOT.fetch_add(1, Ordering::SeqCst);
    let root = std::env::temp_dir().join(format!("zaku-web-routes-{}-{n}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    fs::create_dir_all(&root).unwrap();
    copy_dir(&files.join("rec-home"), &root.join("rec-home"));
    copy_dir(&files.join("rec-config"), &root.join("rec-config"));
    copy_dir(&files.join("game"), &root.join("game"));
    fs::write(root.join("afile.txt"), "not a folder").unwrap();

    let port = free_port();
    let child = Command::new(env!("CARGO_BIN_EXE_zaku"))
        .args([
            "web",
            "--host",
            "127.0.0.1",
            "--port",
            &port.to_string(),
            "--token",
            TOKEN,
            "--out",
            "rec-home/depots",
        ])
        .current_dir(&root)
        .env("USERPROFILE", "rec-home")
        .env("HOME", "rec-home")
        .env("ZAKURO_CONFIG_HOME", "rec-config")
        .env_remove("ZY_FIXES_TOKEN")
        .env_remove("ZY_RYUU_KEY")
        .env_remove("ZY_HUBCAP_KEY")
        .env_remove("ZAKU_UPLOAD_TOKEN")
        .env_remove("ZAKU_TOKEN")
        .env_remove("ZC_MAX_RUNNING")
        .env_remove("ZAKURO_LIBRARY_DIR")
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .expect("start zaku web");

    let running = Running { child, root };
    let deadline = Instant::now() + Duration::from_secs(15);
    while Instant::now() < deadline {
        if TcpStream::connect(("127.0.0.1", port)).is_ok() {
            return (running, port);
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    drop(running);
    panic!("zaku web did not start listening on port {port}");
}

fn read_response(stream: &mut TcpStream) -> (u16, HashMap<String, String>, Vec<u8>) {
    let mut raw = Vec::new();
    stream.read_to_end(&mut raw).unwrap();
    let split = raw
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .unwrap_or_else(|| {
            panic!(
                "no header terminator in response: {:?}",
                String::from_utf8_lossy(&raw)
            )
        });
    let head = String::from_utf8_lossy(&raw[..split]).into_owned();
    let body = raw[split + 4..].to_vec();
    let mut lines = head.split("\r\n");
    let status = lines
        .next()
        .unwrap_or("")
        .split_whitespace()
        .nth(1)
        .and_then(|s| s.parse::<u16>().ok())
        .unwrap_or(0);
    let mut headers = HashMap::new();
    for line in lines {
        if let Some((k, v)) = line.split_once(':') {
            headers.insert(k.trim().to_lowercase(), v.trim().to_string());
        }
    }
    (status, headers, body)
}

fn request_with(
    port: u16,
    method: &str,
    path: &str,
    headers: &[(String, String)],
    body: Option<&[u8]>,
    declared_length: Option<usize>,
) -> (u16, HashMap<String, String>, Vec<u8>) {
    let mut stream = TcpStream::connect(("127.0.0.1", port)).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(10)))
        .unwrap();
    let mut head =
        format!("{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n");
    for (k, v) in headers {
        head.push_str(&format!("{k}: {v}\r\n"));
    }
    if let Some(len) = declared_length {
        head.push_str(&format!("Content-Length: {len}\r\n"));
    } else if let Some(body) = body
        && !body.is_empty()
    {
        head.push_str(&format!("Content-Length: {}\r\n", body.len()));
    }
    head.push_str("\r\n");
    stream.write_all(head.as_bytes()).unwrap();
    if let Some(body) = body
        && !body.is_empty()
    {
        let _ = stream.write_all(body);
    }
    let (status, map, response_body) = read_response(&mut stream);
    (status, map, response_body)
}

fn auth() -> Vec<(String, String)> {
    vec![("Authorization".to_string(), format!("Bearer {TOKEN}"))]
}

/// Decode a chunked response body, which axum uses for streamed answers.
fn decoded_body(headers: &HashMap<String, String>, body: &[u8]) -> Vec<u8> {
    if headers.get("transfer-encoding").map(String::as_str) != Some("chunked") {
        return body.to_vec();
    }
    let mut out = Vec::new();
    let mut rest = body;
    while let Some(pos) = rest.windows(2).position(|w| w == b"\r\n") {
        let size_text = String::from_utf8_lossy(&rest[..pos]);
        let size = usize::from_str_radix(size_text.trim(), 16).unwrap_or(0);
        if size == 0 {
            break;
        }
        let start = pos + 2;
        if start + size > rest.len() {
            break;
        }
        out.extend_from_slice(&rest[start..start + size]);
        rest = &rest[start + size + 2..];
    }
    out
}

fn json_request(
    port: u16,
    method: &str,
    path: &str,
    body: Option<&str>,
) -> (u16, serde_json::Value) {
    let mut headers = auth();
    headers.push(("Content-Type".to_string(), "application/json".to_string()));
    let (status, _headers, raw) =
        request_with(port, method, path, &headers, body.map(str::as_bytes), None);
    let value = serde_json::from_slice(&raw).unwrap_or_else(|err| {
        panic!(
            "{method} {path} did not answer JSON ({err}): {:?}",
            String::from_utf8_lossy(&raw)
        )
    });
    (status, value)
}

fn credential_ready(value: &serde_json::Value, id: &str) -> bool {
    value["credentials"]
        .as_array()
        .unwrap()
        .iter()
        .find(|entry| entry["id"] == id)
        .unwrap_or_else(|| panic!("no credential entry {id}"))["ready"]
        .as_bool()
        .unwrap()
}

#[test]
fn credential_route_stores_fixauth_shape_and_clears() {
    let (server, port) = start_server();

    let (status, answer) = json_request(
        port,
        "POST",
        "/api/credential",
        Some(r#"{"service":"lua","value":" lua-secret "}"#),
    );
    assert_eq!(status, 201);
    assert_eq!(answer["stored"], serde_json::json!(true));
    assert_eq!(answer["service"], serde_json::json!("lua"));
    assert!(credential_ready(&answer, "lua"));
    let text = serde_json::to_string(&answer).unwrap();
    assert!(
        !text.contains("lua-secret"),
        "the stored value came back: {text}"
    );

    let token_file = server
        .root
        .join("rec-home/.local/share/zaku/luatools-token.json");
    let saved: serde_json::Value =
        serde_json::from_str(&fs::read_to_string(&token_file).unwrap()).unwrap();
    assert_eq!(saved["token"], serde_json::json!("lua-secret"));
    assert!(
        saved.get("value").is_none(),
        "lua token must use fixauth's token key"
    );
    assert!(saved["stored"].is_number());
    let raw = fs::read_to_string(&token_file).unwrap();
    assert!(
        raw.contains("\n \""),
        "credential file must use indent=1: {raw:?}"
    );
    #[cfg(windows)]
    assert!(
        raw.contains("\r\n \""),
        "fixauth text mode writes CRLF on Windows: {raw:?}"
    );
    #[cfg(not(windows))]
    assert!(
        !raw.contains('\r'),
        "fixauth text mode keeps LF on unix: {raw:?}"
    );
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(
            fs::metadata(&token_file).unwrap().permissions().mode() & 0o777,
            0o600
        );
    }

    let (status, answer) = json_request(
        port,
        "POST",
        "/api/credential",
        Some(r#"{"service":"lua","value":"   "}"#),
    );
    assert_eq!(status, 400);
    assert_eq!(answer, serde_json::json!({"error": "no value given"}));

    let (status, answer) = json_request(
        port,
        "POST",
        "/api/credential/clear",
        Some(r#"{"service":"lua"}"#),
    );
    assert_eq!(status, 200);
    assert_eq!(answer["removed"], serde_json::json!(true));
    assert_eq!(answer["service"], serde_json::json!("lua"));
    assert!(!credential_ready(&answer, "lua"));
    assert!(!token_file.exists());

    let (status, answer) = json_request(
        port,
        "POST",
        "/api/credential/clear",
        Some(r#"{"service":"lua"}"#),
    );
    assert_eq!(status, 200);
    assert_eq!(answer["removed"], serde_json::json!(false));

    let (status, answer) = json_request(
        port,
        "POST",
        "/api/credential",
        Some(r#"{"service":"ryuu_cookie","value":"session-cookie"}"#),
    );
    assert_eq!(status, 201);
    assert!(credential_ready(&answer, "ryuu_cookie"));
    let session_file = server.root.join("rec-home/.local/share/zaku/ryuu-session");
    let saved: serde_json::Value =
        serde_json::from_str(&fs::read_to_string(&session_file).unwrap()).unwrap();
    assert_eq!(saved["value"], serde_json::json!("session-cookie"));
    assert_eq!(saved["origin"], serde_json::json!("ryuu"));
    assert_eq!(saved["expires"], serde_json::json!(0.0));
    assert!(
        !serde_json::to_string(&answer)
            .unwrap()
            .contains("session-cookie")
    );

    let (status, answer) = json_request(
        port,
        "POST",
        "/api/credential",
        Some(r#"{"service":"hubcap","value":"hk"}"#),
    );
    assert_eq!(status, 201);
    assert!(credential_ready(&answer, "hubcap"));
    let hubcap_file = server.root.join("rec-home/.local/share/zaku/hubcap-key");
    let saved: serde_json::Value =
        serde_json::from_str(&fs::read_to_string(&hubcap_file).unwrap()).unwrap();
    assert_eq!(saved["value"], serde_json::json!("hk"));
}

#[test]
fn credential_test_route_validates_then_reports_unwired() {
    let (_server, port) = start_server();
    let (status, answer) = json_request(
        port,
        "POST",
        "/api/credential/test",
        Some(r#"{"service":"nope"}"#),
    );
    assert_eq!(status, 400);
    assert_eq!(
        answer,
        serde_json::json!({"error": "no such credential: 'nope'. It is one of: lua, ryuu_cookie, ryuu_key, hubcap, upload."})
    );
    let (status, answer) = json_request(
        port,
        "POST",
        "/api/credential/test",
        Some(r#"{"service":"lua"}"#),
    );
    assert_eq!(status, 200);
    assert_eq!(
        answer,
        serde_json::json!({
            "service": "lua",
            "ok": false,
            "detail": "no lua.tools token is set, so there is nothing to ask"
        })
    );
}

#[test]
fn fixes_route_validates_requests() {
    let (_server, port) = start_server();
    let (status, _headers, body) =
        request_with(port, "GET", "/api/fixes?game=%20%20", &auth(), None, None);
    assert_eq!(status, 400);
    let answer: serde_json::Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(
        answer,
        serde_json::json!({"error": "a game is required: /api/fixes?game=<appid or name>"})
    );

    let (status, _headers, body) = request_with(
        port,
        "GET",
        "/api/fixes?game=2130460&source=nope",
        &auth(),
        None,
        None,
    );
    assert_eq!(status, 400);
    let answer: serde_json::Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(
        answer,
        serde_json::json!({"error": "no such fix source: 'nope'. It is one of: lua, ryuu, hvauto, crakfiles"})
    );
}

#[test]
fn ryuu_request_route_validates_and_reports_error() {
    let (_server, port) = start_server();
    let (status, answer) = json_request(
        port,
        "POST",
        "/api/ryuu/request",
        Some(r#"{"game":"2130460","request":"update"}"#),
    );
    assert_eq!(status, 200);
    assert_eq!(answer["ok"], serde_json::json!(false));
    assert_eq!(answer["request"], serde_json::json!("update"));
    assert!(
        answer["error"]
            .as_str()
            .unwrap()
            .contains("no Ryuu credential is stored")
    );

    let (status, answer) = json_request(
        port,
        "POST",
        "/api/ryuu/request",
        Some(r#"{"game":"1","request":"branch","branch":"public"}"#),
    );
    assert_eq!(status, 200);
    assert_eq!(answer["request"], serde_json::json!("branch"));
    assert_eq!(answer["ok"], serde_json::json!(false));

    let (status, answer) = json_request(
        port,
        "POST",
        "/api/ryuu/request",
        Some(r#"{"game":"1","request":"nope"}"#),
    );
    assert_eq!(status, 400);
    assert_eq!(
        answer,
        serde_json::json!({"error": "no such request: 'nope'. It is one of: update, game, branch"})
    );
}

#[test]
fn jobs_routes_start_cancel_and_clear() {
    let (_server, port) = start_server();

    let (status, answer) = json_request(port, "POST", "/api/jobs", Some(r#"{"kind":"nope"}"#));
    assert_eq!(status, 400);
    assert_eq!(
        answer,
        serde_json::json!({"error": "no such thing to run: 'nope'. It is one of: archive, auto, crack, fix, fixapply, fixes, getraw, luatools, scan, upload, verify."})
    );

    let (status, answer) = json_request(port, "GET", "/api/jobs/abc", None);
    assert_eq!(status, 404);
    assert_eq!(answer, serde_json::json!({"error": "no such job"}));

    // The event stream takes its token from the query string.
    let (status, _headers, body) = request_with(
        port,
        "GET",
        "/api/jobs/abc/events?token=test-token",
        &[],
        None,
        None,
    );
    assert_eq!(status, 404);
    let answer: serde_json::Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(answer, serde_json::json!({"error": "no such job"}));

    let (status, _headers, body) =
        request_with(port, "GET", "/api/jobs/abc/events", &[], None, None);
    assert_eq!(status, 401);
    assert_eq!(
        body,
        b"a token is needed: send Authorization: Bearer <token>"
    );

    let (status, answer) = json_request(port, "POST", "/api/jobs/abc/cancel", None);
    assert_eq!(status, 409);
    assert_eq!(answer, serde_json::json!({"cancelled": false}));

    let (status, answer) = json_request(port, "GET", "/api/jobs/clear", None);
    assert_eq!(status, 404);
    assert_eq!(answer, serde_json::json!({"error": "no such job"}));

    // A known kind starts a real job: a queued job record comes back 202.
    let (status, answer) = json_request(
        port,
        "POST",
        "/api/jobs",
        Some(r#"{"kind":"scan","target":"game"}"#),
    );
    assert_eq!(status, 202);
    let job_id = answer["id"].as_str().expect("job id").to_string();
    assert_eq!(job_id.len(), 12);
    assert_eq!(answer["title"], serde_json::json!("scan game"));
    assert_eq!(answer["appid"], serde_json::json!(0));
    assert!(
        matches!(
            answer["state"].as_str(),
            Some("queued" | "running" | "done" | "failed")
        ),
        "unexpected job state: {answer}"
    );

    // Wait for the job to finish, then read it back from the list and detail route.
    let deadline = Instant::now() + Duration::from_secs(20);
    let final_job = loop {
        let (status, job) = json_request(port, "GET", &format!("/api/jobs/{job_id}"), None);
        assert_eq!(status, 200);
        if matches!(job["state"].as_str(), Some("done" | "failed" | "cancelled")) {
            break job;
        }
        assert!(Instant::now() < deadline, "job did not finish: {job}");
        std::thread::sleep(Duration::from_millis(50));
    };
    assert_eq!(final_job["id"], serde_json::json!(job_id));
    if final_job["state"] == serde_json::json!("failed") {
        let error = final_job["error"].as_str().unwrap_or("");
        assert!(error.starts_with("scan exited "), "{error}");
    }
    assert!(final_job["log"].as_array().is_some());

    let (status, list) = json_request(port, "GET", "/api/jobs", None);
    assert_eq!(status, 200);
    let rows = list.as_array().unwrap();
    assert_eq!(rows.len(), 1);
    assert_eq!(rows[0]["id"], serde_json::json!(job_id));

    // The event stream ends on the terminal state and sends the job snapshot.
    let (status, headers, body) = request_with(
        port,
        "GET",
        &format!("/api/jobs/{job_id}/events?token={TOKEN}"),
        &[],
        None,
        None,
    );
    assert_eq!(status, 200);
    assert_eq!(
        headers.get("content-type").map(String::as_str),
        Some("text/event-stream; charset=utf-8")
    );
    let decoded = decoded_body(&headers, &body);
    let text = String::from_utf8_lossy(&decoded);
    assert!(text.starts_with("data: "), "{text}");
    assert!(text.contains(&job_id), "{text}");
    assert!(text.contains("\"state\""), "{text}");

    let (status, answer) = json_request(port, "POST", &format!("/api/jobs/{job_id}/cancel"), None);
    assert_eq!(status, 409);
    assert_eq!(answer, serde_json::json!({"cancelled": false}));

    let (status, answer) = json_request(port, "POST", "/api/jobs/clear", None);
    assert_eq!(status, 200);
    assert_eq!(answer, serde_json::json!({"cleared": 1}));

    let (status, list) = json_request(port, "GET", "/api/jobs", None);
    assert_eq!(status, 200);
    assert_eq!(list, serde_json::json!([]));

    // A targets list starts one job per target and returns them all.
    let (status, answer) = json_request(
        port,
        "POST",
        "/api/jobs",
        Some(r#"{"kind":"scan","targets":["game","other"],"options":{"json":true}}"#),
    );
    assert_eq!(status, 202);
    assert_eq!(answer["started"], serde_json::json!(2));
    assert_eq!(answer["jobs"].as_array().unwrap().len(), 2);
    assert_eq!(answer["max_running"], serde_json::json!(2));
    for row in answer["jobs"].as_array().unwrap() {
        assert!(matches!(
            row["state"].as_str(),
            Some("queued" | "running" | "done" | "failed")
        ));
    }
    // Wait for those jobs to end before the server is torn down.
    let deadline = Instant::now() + Duration::from_secs(20);
    loop {
        let (_, list) = json_request(port, "GET", "/api/jobs", None);
        let active = list
            .as_array()
            .unwrap()
            .iter()
            .any(|row| matches!(row["state"].as_str(), Some("queued" | "running")));
        if !active {
            break;
        }
        assert!(Instant::now() < deadline, "jobs did not finish: {list}");
        std::thread::sleep(Duration::from_millis(50));
    }
}

#[test]
fn library_post_route_validates_and_appends() {
    let (server, port) = start_server();

    let (status, answer) = json_request(port, "POST", "/api/library", Some(r#"{}"#));
    assert_eq!(status, 400);
    assert_eq!(answer, serde_json::json!({"error": "no path given"}));

    let (status, answer) = json_request(
        port,
        "POST",
        "/api/library",
        Some(r#"{"path":"missing-dir"}"#),
    );
    assert_eq!(status, 400);
    assert_eq!(
        answer,
        serde_json::json!({"error": "missing-dir does not exist"})
    );

    let (status, answer) = json_request(
        port,
        "POST",
        "/api/library",
        Some(r#"{"path":"afile.txt"}"#),
    );
    assert_eq!(status, 400);
    assert_eq!(
        answer,
        serde_json::json!({"error": "afile.txt is a file, not a folder"})
    );

    let (status, answer) = json_request(port, "POST", "/api/library", Some(r#"{"path":"game"}"#));
    assert_eq!(status, 201);
    assert_eq!(answer, serde_json::json!({"added": "game", "dest": "game"}));

    let library_file = server.root.join("rec-home/.local/share/zaku/library.jsonl");
    let text = fs::read_to_string(&library_file).unwrap();
    let lines: Vec<&str> = text.lines().collect();
    assert_eq!(lines.len(), 1);
    let entry: serde_json::Value = serde_json::from_str(lines[0]).unwrap();
    assert!(
        lines[0].starts_with(
            r#"{"appid": 0, "branch": "", "build_source": "none", "buildid": 0, "depots": [], "dest": "game", "fetched_at": ""#
        ),
        "library.append writes Python json.dumps(sort_keys=True) layout: {}",
        lines[0]
    );
    assert_eq!(entry["version"], serde_json::json!(1));
    assert_eq!(entry["appid"], serde_json::json!(0));
    assert_eq!(entry["name"], serde_json::json!("game"));
    assert_eq!(entry["dest"], serde_json::json!("game"));
    assert_eq!(entry["tool_version"], serde_json::json!("added by hand"));
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(
            fs::metadata(&library_file).unwrap().permissions().mode() & 0o777,
            0o600
        );
    }

    // An appid-0 line is not a fetch, so `latest()` keeps it out of the list.
    let (status, answer) = json_request(port, "GET", "/api/library", None);
    assert_eq!(status, 200);
    assert_eq!(answer, serde_json::json!({"count": 0, "entries": []}));
}

#[test]
fn upload_route_writes_packages_and_refuses_bad_names() {
    let (server, port) = start_server();

    let (status, _headers, body) = request_with(
        port,
        "POST",
        "/api/upload?name=notes.txt",
        &auth(),
        Some(b"x"),
        None,
    );
    assert_eq!(status, 400);
    let answer: serde_json::Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(
        answer,
        serde_json::json!({"error": "notes.txt is not a package. zaku takes a <appid>.lua, a .manifest, or the <appid>.zip lua.tools serves."})
    );

    let (status, _headers, body) = request_with(
        port,
        "POST",
        "/api/upload?name=x.lua",
        &auth(),
        Some(b""),
        None,
    );
    assert_eq!(status, 400);
    let answer: serde_json::Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(answer, serde_json::json!({"error": "x.lua is empty"}));

    let payload = b"print(1)\n";
    let (status, _headers, body) = request_with(
        port,
        "POST",
        "/api/upload?name=..%2F..%2Fevil.lua",
        &auth(),
        Some(payload),
        None,
    );
    assert_eq!(status, 201);
    let answer: serde_json::Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(answer["name"], serde_json::json!("evil.lua"));
    assert_eq!(answer["bytes"], serde_json::json!(payload.len()));
    let written = server.root.join("rec-home/depots/packages/evil.lua");
    assert_eq!(fs::read(&written).unwrap(), payload);
    let path_text = answer["path"].as_str().unwrap().replace('\\', "/");
    assert!(path_text.ends_with("packages/evil.lua"), "{path_text}");

    let declared = 8 * 1024 * 1024 + 1;
    let (status, _headers, body) = request_with(
        port,
        "POST",
        "/api/upload?name=big.lua",
        &auth(),
        None,
        Some(declared),
    );
    assert_eq!(status, 413);
    let answer: serde_json::Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(
        answer,
        serde_json::json!({"error": "that is 8,388,609 bytes; the limit is 8,388,608"})
    );
}

#[test]
fn static_routes_methods_and_head() {
    let (_server, port) = start_server();
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let index = fs::read(manifest.join("../../static/index.html")).unwrap();

    for path in ["/index.html", "/static/index.html"] {
        let (status, headers, body) = request_with(port, "GET", path, &auth(), None, None);
        assert_eq!(status, 200, "{path}");
        assert_eq!(body, index, "{path}");
        assert_eq!(
            headers.get("content-type").map(String::as_str),
            Some("text/html; charset=utf-8")
        );
        assert_eq!(
            headers.get("cache-control").map(String::as_str),
            Some("no-cache")
        );
    }

    let (status, headers, body) = request_with(port, "HEAD", "/api/status", &auth(), None, None);
    assert_eq!(status, 200);
    assert!(body.is_empty());
    assert_eq!(
        headers.get("content-type").map(String::as_str),
        Some("application/json; charset=utf-8")
    );
    let length: usize = headers.get("content-length").unwrap().parse().unwrap();
    let (_, _, full) = request_with(port, "GET", "/api/status", &auth(), None, None);
    assert_eq!(length, full.len());

    let (status, _headers, body) = request_with(port, "PUT", "/api/status", &auth(), None, None);
    assert_eq!(status, 404);
    let answer: serde_json::Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(answer, serde_json::json!({"error": "no such route"}));

    let (status, headers, body) = request_with(port, "GET", "/", &[], None, None);
    assert_eq!(status, 401);
    assert_eq!(
        body,
        b"a token is needed: send Authorization: Bearer <token>"
    );
    assert_eq!(
        headers.get("www-authenticate").map(String::as_str),
        Some("Bearer realm=\"zaku\"")
    );
}

#[test]
fn web_flag_errors_exit_two() {
    let bin = env!("CARGO_BIN_EXE_zaku");
    let bad_port = Command::new(bin)
        .args(["web", "--port", "nope"])
        .output()
        .unwrap();
    assert_eq!(bad_port.status.code(), Some(2));
    assert!(
        String::from_utf8_lossy(&bad_port.stderr)
            .contains("argument --port: invalid int value: 'nope'")
    );

    let bad_flag = Command::new(bin).args(["web", "--bogus"]).output().unwrap();
    assert_eq!(bad_flag.status.code(), Some(2));
    assert!(String::from_utf8_lossy(&bad_flag.stderr).contains("unrecognized arguments: --bogus"));

    let help = Command::new(bin).args(["web", "--help"]).output().unwrap();
    assert_eq!(help.status.code(), Some(0));
    assert!(String::from_utf8_lossy(&help.stdout).contains("usage: zaku web"));
}
