//! Phase-5 replacement for `exe_smoke.py`: start the built `zaku` binary as the
//! web server, and check that it serves the page packed into it byte for byte
//! and reports the same upload host table the source crate holds.

use std::fs;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

const TOKEN: &str = "smoke-token";

fn free_port() -> u16 {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    listener.local_addr().unwrap().port()
}

fn get(port: u16, path: &str, token: Option<&str>) -> (u16, Vec<u8>) {
    let mut stream = TcpStream::connect(("127.0.0.1", port)).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(30)))
        .unwrap();
    let mut text =
        format!("GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n");
    if let Some(token) = token {
        text.push_str(&format!("Authorization: Bearer {token}\r\n"));
    }
    text.push_str("\r\n");
    stream.write_all(text.as_bytes()).unwrap();
    let mut raw = Vec::new();
    stream.read_to_end(&mut raw).unwrap();
    let split = raw
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .unwrap_or_else(|| panic!("no header terminator in response"));
    let head = String::from_utf8_lossy(&raw[..split]).into_owned();
    let status = head
        .split("\r\n")
        .next()
        .and_then(|line| line.split_whitespace().nth(1))
        .and_then(|code| code.parse::<u16>().ok())
        .unwrap_or(0);
    (status, raw[split + 4..].to_vec())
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
    let root = std::env::temp_dir().join(format!("zaku-exe-smoke-{}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    fs::create_dir_all(root.join("rec-home")).unwrap();
    fs::create_dir_all(root.join("rec-config")).unwrap();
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
fn serves_the_packed_page_and_matches_source_upload_hosts() {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let on_disk = fs::read(manifest.join("../../static/index.html")).unwrap();
    assert!(!on_disk.is_empty(), "static/index.html is empty");

    let (server, port) = start_server();

    let (status, body) = get(port, "/", Some(TOKEN));
    assert_eq!(status, 200, "GET / answered {status}, not 200");
    assert_eq!(
        body.len(),
        on_disk.len(),
        "the served page is {} bytes and the built one is {}",
        body.len(),
        on_disk.len()
    );
    assert_eq!(
        body, on_disk,
        "GET / is not byte-for-byte static/index.html"
    );

    let (status, payload) = get(port, "/api/status", Some(TOKEN));
    assert_eq!(status, 200, "/api/status answered {status}, not 200");
    let json: serde_json::Value = serde_json::from_slice(&payload).unwrap();
    let served: Vec<String> = json
        .get("upload_hosts")
        .and_then(serde_json::Value::as_array)
        .map(|rows| {
            rows.iter()
                .filter_map(|row| row.get("key").and_then(serde_json::Value::as_str))
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default();
    let source: Vec<String> = upload_rs::port::available()
        .unwrap()
        .iter()
        .filter_map(|row| row.get("key").and_then(serde_json::Value::as_str))
        .map(str::to_string)
        .collect();
    assert_eq!(
        served, source,
        "the server's upload hosts differ from the source crate's"
    );

    drop(server);
}
