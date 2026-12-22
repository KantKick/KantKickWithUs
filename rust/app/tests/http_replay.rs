//! Replay every recorded HTTP case against the Rust `zaku web` server, and
//! compare the embedded page with `static/index.html`.

use std::collections::HashMap;
use std::fs;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

const TOKEN: &str = "test-token";

struct Case {
    name: String,
    method: String,
    path: String,
    body: Option<String>,
    headers: Vec<(String, String)>,
    status: u16,
    response_headers: Vec<(String, String)>,
    expected_body: Vec<u8>,
}

fn unquote(raw: &str) -> String {
    let raw = raw.trim();
    if let Some(inner) = raw.strip_prefix('\'').and_then(|s| s.strip_suffix('\'')) {
        return inner.to_string();
    }
    if let Some(inner) = raw.strip_prefix('"').and_then(|s| s.strip_suffix('"')) {
        return inner.replace("\\\"", "\"").replace("\\\\", "\\");
    }
    raw.to_string()
}

fn parse_case(dir: &Path, file: &Path) -> Case {
    let name = file.file_stem().unwrap().to_string_lossy().into_owned();
    let text = fs::read_to_string(file).unwrap();
    let mut section = String::new();
    let mut method = String::new();
    let mut path = String::new();
    let mut body = None;
    let mut headers = Vec::new();
    let mut status = 0u16;
    let mut response_headers = Vec::new();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if line.starts_with('[') && line.ends_with(']') {
            section = line[1..line.len() - 1].to_string();
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        let key = key.trim().to_string();
        let value = value.trim();
        match section.as_str() {
            "request" => match key.as_str() {
                "method" => method = unquote(value),
                "path" => path = unquote(value),
                "body" => body = Some(unquote(value)),
                _ => {}
            },
            "request.headers" => headers.push((key, unquote(value))),
            "response" => {
                if key == "status" {
                    status = value.parse().unwrap();
                }
            }
            "response.headers" => response_headers.push((key.to_lowercase(), unquote(value))),
            _ => {}
        }
    }
    let expected_body = fs::read(dir.join(format!("{name}.body"))).unwrap_or_default();
    Case {
        name,
        method,
        path,
        body,
        headers,
        status,
        response_headers,
        expected_body,
    }
}

fn slash_normalize(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut in_slash = false;
    for ch in text.chars() {
        if ch == '/' || ch == '\\' {
            if !in_slash {
                out.push('/');
                in_slash = true;
            }
        } else {
            in_slash = false;
            out.push(ch);
        }
    }
    out
}

/// The recorded files use `[..]` where a normalizer matched; compare segments in
/// order with that as a wildcard of any characters.
fn wildcard_match(pattern: &str, actual: &str) -> bool {
    let parts: Vec<&str> = pattern.split("[..]").collect();
    if parts.len() == 1 {
        return pattern == actual;
    }
    let mut rest = actual;
    if let Some(first) = parts.first()
        && !first.is_empty()
    {
        if !rest.starts_with(first) {
            return false;
        }
        rest = &rest[first.len()..];
    }
    let last = parts.last().copied().unwrap_or("");
    let middle = &parts[1..parts.len() - 1];
    for part in middle {
        if part.is_empty() {
            continue;
        }
        match rest.find(part) {
            Some(pos) => rest = &rest[pos + part.len()..],
            None => return false,
        }
    }
    if last.is_empty() {
        return true;
    }
    rest.len() >= last.len() && rest.ends_with(last)
}

fn matches(expected: &str, actual: &str) -> bool {
    wildcard_match(&slash_normalize(expected), &slash_normalize(actual))
}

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

fn read_response(stream: &mut TcpStream) -> (u16, Vec<(String, String)>, Vec<u8>) {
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
    let status_line = lines.next().unwrap_or("");
    let status = status_line
        .split_whitespace()
        .nth(1)
        .and_then(|s| s.parse::<u16>().ok())
        .unwrap_or(0);
    let mut headers = Vec::new();
    for line in lines {
        if let Some((k, v)) = line.split_once(':') {
            headers.push((k.trim().to_lowercase(), v.trim().to_string()));
        }
    }
    (status, headers, body)
}

fn request(
    port: u16,
    method: &str,
    path: &str,
    headers: &[(String, String)],
    body: Option<&str>,
) -> (u16, HashMap<String, String>, Vec<u8>) {
    let mut stream = TcpStream::connect(("127.0.0.1", port)).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(10)))
        .unwrap();
    let mut text =
        format!("{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n");
    for (k, v) in headers {
        text.push_str(&format!("{k}: {v}\r\n"));
    }
    if let Some(body) = body
        && !body.is_empty()
    {
        text.push_str(&format!("Content-Length: {}\r\n", body.len()));
    }
    text.push_str("\r\n");
    stream.write_all(text.as_bytes()).unwrap();
    if let Some(body) = body
        && !body.is_empty()
    {
        stream.write_all(body.as_bytes()).unwrap();
    }
    let (status, header_list, response_body) = read_response(&mut stream);
    let map = header_list.into_iter().collect();
    (status, map, response_body)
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
    let root = std::env::temp_dir().join(format!("zaku-http-replay-{}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    fs::create_dir_all(&root).unwrap();
    copy_dir(&files.join("rec-home"), &root.join("rec-home"));
    copy_dir(&files.join("rec-config"), &root.join("rec-config"));
    copy_dir(&files.join("game"), &root.join("game"));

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

#[test]
fn replays_all_recorded_http_cases() {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let cases_dir = manifest.join("../app-cases/http");
    let (server, port) = start_server();
    let mut toml_files: Vec<PathBuf> = fs::read_dir(&cases_dir)
        .unwrap()
        .filter_map(|e| e.ok().map(|e| e.path()))
        .filter(|p| p.extension().and_then(|e| e.to_str()) == Some("toml"))
        .collect();
    toml_files.sort();
    assert!(
        toml_files.len() >= 22,
        "expected at least 22 recorded HTTP cases, found {}",
        toml_files.len()
    );

    let mut failures = Vec::new();
    for file in &toml_files {
        let case = parse_case(&cases_dir, file);
        let (status, headers, body) = request(
            port,
            &case.method,
            &case.path,
            &case.headers,
            case.body.as_deref(),
        );
        if status != case.status {
            failures.push(format!(
                "{}: status {} != expected {}",
                case.name, status, case.status
            ));
        }
        for (key, expected) in &case.response_headers {
            match headers.get(key) {
                Some(actual) if matches(expected, actual) => {}
                Some(actual) => failures.push(format!(
                    "{}: header {key} = {actual:?} does not match {expected:?}",
                    case.name
                )),
                None => failures.push(format!("{}: missing header {key}", case.name)),
            }
        }
        let actual_body = String::from_utf8_lossy(&body).into_owned();
        let expected_body = String::from_utf8_lossy(&case.expected_body).into_owned();
        if !matches(&expected_body, &actual_body) {
            failures.push(format!(
                "{}: body mismatch\n--- expected ---\n{}\n--- actual ---\n{}",
                case.name, expected_body, actual_body
            ));
        }
    }
    drop(server);
    if !failures.is_empty() {
        panic!(
            "{} HTTP case(s) failed:\n{}",
            failures.len(),
            failures.join("\n\n")
        );
    }
}

#[test]
fn embedded_static_matches_index_html_and_head_root() {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let static_file = manifest.join("../../static/index.html");
    let on_disk = fs::read(&static_file).unwrap();
    assert!(!on_disk.is_empty(), "static/index.html is empty");

    let (server, port) = start_server();
    let auth = vec![("Authorization".to_string(), format!("Bearer {TOKEN}"))];
    let (status, headers, body) = request(port, "GET", "/", &auth, None);
    assert_eq!(status, 200);
    assert_eq!(
        body, on_disk,
        "GET / is not byte-for-byte static/index.html"
    );
    assert_eq!(
        headers.get("content-type").map(String::as_str),
        Some("text/html; charset=utf-8")
    );
    assert_eq!(
        headers.get("cache-control").map(String::as_str),
        Some("no-cache")
    );

    let (status, headers, body) = request(port, "HEAD", "/", &auth, None);
    assert_eq!(status, 200);
    assert!(body.is_empty(), "HEAD / returned a body");
    assert_eq!(
        headers
            .get("content-length")
            .and_then(|v| v.parse::<usize>().ok()),
        Some(on_disk.len())
    );
    assert_eq!(
        headers.get("content-type").map(String::as_str),
        Some("text/html; charset=utf-8")
    );
    assert_eq!(
        headers.get("cache-control").map(String::as_str),
        Some("no-cache")
    );
    drop(server);
}
