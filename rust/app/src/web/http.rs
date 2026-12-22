//! Request routing and responses for the web front end.
//!
//! One fallback handler does the dispatch so that every route answers the same
//! JSON `{"error": "no such route"}` for a missing path *and* for a method the
//! path does not take -- the Python server matches path per method the same way,
//! so `POST /api/status` is a 404 and not a 405.

use std::sync::Arc;

use axum::body::{Body, to_bytes};
use axum::extract::State;
use axum::http::{HeaderMap, Method, Request, Response, StatusCode};

use super::data::{
    CSP, INDEX_HTML, MAX_UPLOAD_BYTES, REQUEST_KINDS, REQUEST_KINDS_TEXT, commas, py_repr,
    split_targets, text_of,
};
use super::state::Server;

fn respond(
    status: u16,
    headers: Vec<(&'static str, String)>,
    body: Vec<u8>,
    is_head: bool,
) -> Response<Body> {
    let len = body.len();
    let mut builder = Response::builder()
        .status(status)
        .header("Content-Security-Policy", CSP)
        .header("Content-Length", len.to_string());
    for (key, value) in headers {
        builder = builder.header(key, value);
    }
    let out = if is_head {
        Body::empty()
    } else {
        Body::from(body)
    };
    builder
        .body(out)
        .unwrap_or_else(|_| Response::new(Body::empty()))
}

fn json_bytes(value: &serde_json::Value) -> Vec<u8> {
    serde_json::to_string_pretty(value)
        .unwrap_or_else(|_| "null".to_string())
        .into_bytes()
}

fn json_response(status: u16, value: &serde_json::Value, is_head: bool) -> Response<Body> {
    respond(
        status,
        vec![
            (
                "Content-Type",
                "application/json; charset=utf-8".to_string(),
            ),
            ("Cache-Control", "no-store".to_string()),
        ],
        json_bytes(value),
        is_head,
    )
}

fn text_response(
    status: u16,
    body: &str,
    content_type: &str,
    extra: Vec<(&'static str, String)>,
    is_head: bool,
) -> Response<Body> {
    let mut headers = vec![("Content-Type", content_type.to_string())];
    headers.extend(extra);
    respond(status, headers, body.as_bytes().to_vec(), is_head)
}

fn no_route(is_head: bool) -> Response<Body> {
    json_response(404, &serde_json::json!({"error": "no such route"}), is_head)
}

fn percent_decode(raw: &str) -> String {
    let bytes = raw.as_bytes();
    let mut out: Vec<u8> = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'+' => {
                out.push(b' ');
                i += 1;
            }
            b'%' if i + 2 < bytes.len() => {
                let hex = std::str::from_utf8(&bytes[i + 1..i + 3]).unwrap_or("");
                if let Ok(v) = u8::from_str_radix(hex, 16) {
                    out.push(v);
                    i += 3;
                } else {
                    out.push(b'%');
                    i += 1;
                }
            }
            b => {
                out.push(b);
                i += 1;
            }
        }
    }
    String::from_utf8_lossy(&out).into_owned()
}

/// The parsed query pairs, with Python `parse_qs`'s default of dropping blank
/// values, which is why `?path=` reads the same as no `path` at all.
pub fn parse_query(query: &str) -> Vec<(String, String)> {
    let mut pairs = Vec::new();
    for piece in query.split('&') {
        if piece.is_empty() {
            continue;
        }
        let (k, v) = match piece.split_once('=') {
            Some((k, v)) => (k, v),
            None => (piece, ""),
        };
        let key = percent_decode(k);
        let val = percent_decode(v);
        if val.is_empty() {
            continue;
        }
        pairs.push((key, val));
    }
    pairs
}

fn query_first(query: &str, key: &str) -> Option<String> {
    parse_query(query)
        .into_iter()
        .find(|(k, _)| k == key)
        .map(|(_, v)| v)
}

fn authorised(srv: &Server, headers: &HeaderMap, query: &str, from_query: bool) -> bool {
    if srv.token.is_empty() {
        return true;
    }
    let mut given = headers
        .get("authorization")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .to_string();
    if let Some(rest) = given.strip_prefix("Bearer ") {
        given = rest.to_string();
    }
    if from_query && let Some(token) = query_first(query, "token") {
        given = token;
    }
    given == srv.token
}

fn parse_body(raw: &[u8]) -> serde_json::Value {
    if raw.is_empty() {
        return serde_json::json!({});
    }
    match serde_json::from_slice::<serde_json::Value>(raw) {
        Ok(v) => v,
        Err(_) => serde_json::json!({}),
    }
}

pub async fn handle(State(srv): State<Arc<Server>>, req: Request<Body>) -> Response<Body> {
    let method = req.method().clone();
    let is_head = method == Method::HEAD;
    let uri = req.uri().clone();
    let path = uri.path().to_string();
    let query = uri.query().unwrap_or("").to_string();
    let headers = req.headers().clone();

    // The event stream is authorised from the query string; everything else from
    // the header.
    let from_query = path.ends_with("/events");
    if !authorised(&srv, &headers, &query, from_query) {
        return text_response(
            401,
            "a token is needed: send Authorization: Bearer <token>",
            "text/plain; charset=utf-8",
            vec![("WWW-Authenticate", "Bearer realm=\"zaku\"".to_string())],
            is_head,
        );
    }

    if method == Method::POST {
        let declared = headers
            .get("content-length")
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.trim().parse::<usize>().ok())
            .unwrap_or(0);
        if path == "/api/upload" && declared > MAX_UPLOAD_BYTES {
            let msg = format!(
                "that is {} bytes; the limit is {}",
                commas(declared),
                commas(MAX_UPLOAD_BYTES)
            );
            return json_response(413, &serde_json::json!({"error": msg}), false);
        }
        let limit = if path == "/api/upload" {
            MAX_UPLOAD_BYTES + 1
        } else {
            32 * 1024 * 1024
        };
        let raw = match to_bytes(req.into_body(), limit).await {
            Ok(bytes) => bytes.to_vec(),
            Err(_) => Vec::new(),
        };
        return handle_post(&srv, &path, &query, &raw).await;
    }

    match method {
        Method::GET | Method::HEAD => handle_get(&srv, &path, &query, is_head),
        _ => no_route(is_head),
    }
}

fn handle_get(srv: &Arc<Server>, path: &str, query: &str, is_head: bool) -> Response<Body> {
    match path {
        "/" | "/index.html" => static_response("index.html", is_head),
        "/api/status" => json_response(200, &srv.status(), is_head),
        "/api/check-folder" => {
            let raw = query_first(query, "path").unwrap_or_default();
            let raw = raw.trim();
            json_response(200, &srv.folder_answer(raw), is_head)
        }
        "/api/library" => {
            let entries = srv.library_entries();
            let answer = serde_json::json!({"count": entries.len(), "entries": entries});
            json_response(200, &answer, is_head)
        }
        "/api/jobs" => json_response(200, &serde_json::json!([]), is_head),
        "/api/fixes" => fixes_route(srv, query, is_head),
        _ if path.starts_with("/static/") => static_response(&path["/static/".len()..], is_head),
        _ if path.starts_with("/api/jobs/") => {
            json_response(404, &serde_json::json!({"error": "no such job"}), is_head)
        }
        _ => no_route(is_head),
    }
}

fn content_type_for(name: &str) -> String {
    let ext = name
        .rsplit('.')
        .next()
        .map(|e| e.to_lowercase())
        .unwrap_or_default();
    match ext.as_str() {
        "html" | "htm" => "text/html; charset=utf-8".to_string(),
        "css" => "text/css; charset=utf-8".to_string(),
        "js" | "mjs" => "application/javascript; charset=utf-8".to_string(),
        "json" => "application/json".to_string(),
        "png" => "image/png".to_string(),
        "jpg" | "jpeg" => "image/jpeg".to_string(),
        "svg" => "image/svg+xml".to_string(),
        "ico" => "image/vnd.microsoft.icon".to_string(),
        "txt" => "text/plain; charset=utf-8".to_string(),
        _ => "application/octet-stream".to_string(),
    }
}

fn static_response(name: &str, is_head: bool) -> Response<Body> {
    if name.split(['/', '\\']).any(|part| part == "..")
        || name.starts_with('/')
        || name.contains('\\')
    {
        return respond(
            403,
            vec![("Content-Type", "text/plain".to_string())],
            b"no".to_vec(),
            is_head,
        );
    }
    let clean = name.strip_prefix("./").unwrap_or(name);
    if clean == "index.html" {
        return respond(
            200,
            vec![
                ("Content-Type", content_type_for(clean)),
                ("Cache-Control", "no-cache".to_string()),
            ],
            INDEX_HTML.to_vec(),
            is_head,
        );
    }
    respond(
        404,
        vec![("Content-Type", "text/plain".to_string())],
        b"not found".to_vec(),
        is_head,
    )
}

fn fixes_route(srv: &Arc<Server>, query: &str, is_head: bool) -> Response<Body> {
    let game = query_first(query, "game").unwrap_or_default();
    let game = game.trim().to_string();
    let source = {
        let raw = query_first(query, "source").unwrap_or_default();
        if raw.trim().is_empty() {
            "lua".to_string()
        } else {
            raw.trim().to_lowercase()
        }
    };
    if game.is_empty() {
        return json_response(
            400,
            &serde_json::json!({"error": "a game is required: /api/fixes?game=<appid or name>"}),
            is_head,
        );
    }
    if !matches!(source.as_str(), "lua" | "ryuu" | "hvauto" | "crakfiles") {
        return json_response(
            400,
            &serde_json::json!({"error": format!(
                "no such fix source: {}. It is one of: lua, ryuu, hvauto, crakfiles",
                py_repr(&source)
            )}),
            is_head,
        );
    }
    // The browse route runs `zaku fixes <game> --<source> --json --dry-run`.
    // The catalogue units are not wired into this web server yet, so say so in
    // the same JSON shape the panel reads.
    let _ = srv;
    json_response(
        501,
        &serde_json::json!({
            "ok": false,
            "source": source,
            "error": "`zaku fixes` is not wired into the Rust web server yet"
        }),
        is_head,
    )
}

async fn handle_post(srv: &Arc<Server>, path: &str, query: &str, raw: &[u8]) -> Response<Body> {
    let body = parse_body(raw);
    match path {
        "/api/targets" => {
            let text = text_of(body.get("text"));
            let targets = split_targets(&text);
            json_response(200, &serde_json::json!({"targets": targets}), false)
        }
        "/api/credential" => {
            let service = text_of(body.get("service")).trim().to_lowercase();
            let value = text_of(body.get("value"));
            if service.is_empty() {
                return json_response(
                    400,
                    &serde_json::json!({"error": "a service is required: lua, ryuu_cookie, ryuu_key, hubcap, upload"}),
                    false,
                );
            }
            match srv.store_credential(&service, &value) {
                Ok(answer) => json_response(201, &answer, false),
                Err(msg) => json_response(400, &serde_json::json!({"error": msg}), false),
            }
        }
        "/api/credential/clear" => {
            let service = text_of(body.get("service")).trim().to_lowercase();
            match srv.clear_credential(&service) {
                Ok(answer) => json_response(200, &answer, false),
                Err(msg) => json_response(400, &serde_json::json!({"error": msg}), false),
            }
        }
        "/api/credential/test" => {
            let service = text_of(body.get("service")).trim().to_lowercase();
            if !matches!(
                service.as_str(),
                "lua" | "ryuu_cookie" | "ryuu_key" | "hubcap" | "upload"
            ) {
                return json_response(
                    400,
                    &serde_json::json!({"error": srv.unknown_credential(&service)}),
                    false,
                );
            }
            json_response(
                501,
                &serde_json::json!({
                    "error": format!("the {service} probe is not wired into the Rust web server yet")
                }),
                false,
            )
        }
        "/api/ryuu/request" => ryuu_request_route(&body),
        "/api/jobs" => start_job_route(&body),
        "/api/jobs/clear" => json_response(200, &serde_json::json!({"cleared": 0}), false),
        "/api/library" => {
            let raw_path = text_of(body.get("path"));
            match srv.add_library(&raw_path) {
                Ok(answer) => json_response(201, &answer, false),
                Err(msg) => json_response(400, &serde_json::json!({"error": msg}), false),
            }
        }
        "/api/upload" => {
            if raw.len() > MAX_UPLOAD_BYTES {
                return json_response(
                    413,
                    &serde_json::json!({"error": format!(
                        "that is {} bytes; the limit is {}",
                        commas(raw.len()),
                        commas(MAX_UPLOAD_BYTES)
                    )}),
                    false,
                );
            }
            let name = query_first(query, "name").unwrap_or_default();
            match srv.upload(raw, &name) {
                Ok(answer) => json_response(201, &answer, false),
                Err(msg) => json_response(400, &serde_json::json!({"error": msg}), false),
            }
        }
        _ if path.starts_with("/api/jobs/") && path.ends_with("/cancel") => {
            json_response(409, &serde_json::json!({"cancelled": false}), false)
        }
        _ => no_route(false),
    }
}

fn ryuu_request_route(body: &serde_json::Value) -> Response<Body> {
    let game = text_of(body.get("game")).trim().to_string();
    let kind = text_of(body.get("request")).trim().to_lowercase();
    let branch = text_of(body.get("branch")).trim().to_string();
    if game.is_empty() {
        return json_response(
            400,
            &serde_json::json!({"error": "a game is required: POST {game, request, branch?}"}),
            false,
        );
    }
    if !REQUEST_KINDS.contains(&kind.as_str()) {
        return json_response(
            400,
            &serde_json::json!({"error": format!(
                "no such request: {}. It is one of: {}",
                py_repr(&kind),
                REQUEST_KINDS_TEXT
            )}),
            false,
        );
    }
    if kind == "branch" && branch.is_empty() {
        return json_response(
            400,
            &serde_json::json!({"error": "a branch ask needs a branch name: POST {game, request: \"branch\", branch: NAME}"}),
            false,
        );
    }
    json_response(
        501,
        &serde_json::json!({
            "ok": false,
            "request": kind,
            "error": "`zaku fixes --ryuu-request` is not wired into the Rust web server yet"
        }),
        false,
    )
}

fn start_job_route(body: &serde_json::Value) -> Response<Body> {
    let kind = text_of(body.get("kind"));
    let known = [
        "archive", "auto", "crack", "fix", "fixapply", "fixes", "getraw", "luatools", "scan",
        "upload", "verify",
    ];
    if !known.contains(&kind.as_str()) {
        return json_response(
            400,
            &serde_json::json!({"error": format!(
                "no such thing to run: {}. It is one of: {}.",
                py_repr(&kind),
                known.join(", ")
            )}),
            false,
        );
    }
    json_response(
        501,
        &serde_json::json!({"error": "starting jobs needs the CLI units; the Rust web server does not run them yet"}),
        false,
    )
}

/// Kept so the HTTP status constants are typed where they are used.
#[allow(dead_code)]
fn status_code(n: u16) -> StatusCode {
    StatusCode::from_u16(n).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR)
}
