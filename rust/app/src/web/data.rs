//! Static tables and small formatting helpers shared by the web routes.
//!
//! Every table here is copied from the Python front end (`zaku_webapp.py`):
//! the page draws its pickers from the status route, so a missing or reordered
//! entry is a visible change on the page and in the recorded HTTP cases.

use serde_json::{Value, json};

pub const CSP: &str = "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://cdn.cloudflare.steamstatic.com; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";

pub const INDEX_HTML: &[u8] = include_bytes!("../../../../static/index.html");

pub const DEFAULT_PORT: u16 = 8074;
pub const MAX_UPLOAD_BYTES: usize = 8 * 1024 * 1024;
#[allow(dead_code)]
pub const EXIT_NEEDS_ATTENTION: i32 = 1;

pub const CREDENTIALS: &[(&str, &str, &str, &str)] = &[
    (
        "lua",
        "lua.tools token",
        "the fix archive, and the lua pinning the build it was cut for",
        "ZY_FIXES_TOKEN",
    ),
    (
        "ryuu_cookie",
        "Ryuu session cookie",
        "a fix archive from Ryuu -- the credential measured to work there",
        "",
    ),
    (
        "ryuu_key",
        "Ryuu API key",
        "sent as X-Auth-Key; the archive's own 401 names it",
        "ZY_RYUU_KEY",
    ),
    (
        "hubcap",
        "Hubcap API key",
        "manifest downloads through the hubcap provider",
        "ZY_HUBCAP_KEY",
    ),
    (
        "upload",
        "FilesYard API key",
        "sending an archive to FilesYard, the one upload host with no anonymous upload. The other hosts take the same key where they take one at all",
        "ZAKU_UPLOAD_TOKEN",
    ),
];

pub const CREDENTIAL_NAMES: &str = "lua, ryuu_cookie, ryuu_key, hubcap, upload";
pub const REQUEST_KINDS: &[&str] = &["update", "game", "branch"];
pub const REQUEST_KINDS_TEXT: &str = "update, game, branch";

pub const FIX_SOURCES: &[(&str, &str, &str)] = &[
    ("lua", "lua.tools", ""),
    ("ryuu", "Ryuu", "ryuu"),
    ("hvauto", "HVAuto", "hvauto"),
    ("crakfiles", "CrakFiles", "crakfiles"),
];

pub const KINDS: &[(&str, &str, &[&str])] = &[
    (
        "archive",
        "pack the whole patched folder to send it on",
        &[
            "dry_run",
            "extras",
            "format",
            "tag",
            "tools_list",
            "zip_path",
        ],
    ),
    (
        "auto",
        "download, patch and fix, in that order",
        &[
            "allow_in_steam_library",
            "api_emulator",
            "branch",
            "dry_run",
            "game_fixes",
            "include_language",
            "os",
            "out",
            "provider",
            "steamless",
        ],
    ),
    (
        "crack",
        "package the patch as a zip",
        &["dry_run", "zip_path"],
    ),
    (
        "fix",
        "patch it so it runs without Steam",
        &[
            "api_emulator",
            "appid",
            "dry_run",
            "force",
            "no_steamless",
            "restore",
        ],
    ),
    (
        "fixapply",
        "apply a fix archive to a game folder. One-way, and recorded",
        &["appid", "dry_run", "fix_id", "fix_title", "force", "from"],
    ),
    (
        "fixes",
        "ask one of the four fix catalogues about a title",
        &[
            "crakfiles",
            "dry_run",
            "fetch",
            "hvauto",
            "out",
            "ryuu",
            "slot",
        ],
    ),
    (
        "getraw",
        "download explicit depot:manifest pairs (no lua needed)",
        &[
            "app_id",
            "depotkey",
            "dry_run",
            "keep_going",
            "keys_file",
            "out",
        ],
    ),
    (
        "luatools",
        "download a package's depots",
        &["dry_run", "out", "validate"],
    ),
    ("scan", "report what a game needs", &["json", "quiet"]),
    (
        "upload",
        "send an archive to the public hosts, and print the links",
        &["dry_run", "to"],
    ),
    (
        "verify",
        "re-check a download against its manifest",
        &["dry_run", "out", "validate"],
    ),
];

pub fn upload_hosts() -> Value {
    json!([
        {
            "key": "fileditch",
            "name": "FileDitch",
            "url": "https://new.fileditch.com",
            "max_bytes": 150i64 * (1i64 << 30),
            "max_token_bytes": 250i64 * (1i64 << 30),
            "how": "a raw PUT of the file, no envelope",
            "note": "anonymous, no account, 150 GB. Blocks executables by content, which an archive is not",
            "needs_key": false,
            "implemented": true,
            "why": ""
        },
        {
            "key": "0807",
            "name": "0807",
            "url": "https://0807.st",
            "max_bytes": 2i64 * (1i64 << 30),
            "max_token_bytes": 50i64 * (1i64 << 30),
            "how": "one multipart POST with a proof-of-work attached",
            "note": "anonymous, 2 GB per POST; a partner token skips the proof-of-work and raises the limit",
            "needs_key": false,
            "implemented": true,
            "why": ""
        },
        {
            "key": "dropdrive",
            "name": "DropDrive",
            "url": "https://dropdrive.rip",
            "max_bytes": 200i64 * (1i64 << 30),
            "max_token_bytes": 200i64 * (1i64 << 30),
            "how": "a session, one POST per part, then a complete call",
            "note": "anonymous uploads are allowed and need a proof-of-work; an account token skips it",
            "needs_key": false,
            "implemented": true,
            "why": ""
        },
        {
            "key": "vikingfile",
            "name": "VikingFile",
            "url": "https://vikingfile.com",
            "max_bytes": 0,
            "max_token_bytes": 0,
            "how": "a presigned part plan, one PUT per part, then a complete call",
            "note": "anonymous, and the API publishes no size limit: `get-upload-url` planned a declared 20 GB as twenty parts of 1 GiB. PolyUploader's table lists 10 GB for an anonymous upload; the endpoint here did not, so nothing is refused locally",
            "needs_key": false,
            "implemented": true,
            "why": ""
        },
        {
            "key": "filesyard",
            "name": "FilesYard",
            "url": "https://filesyard.com",
            "max_bytes": 0,
            "max_token_bytes": 0,
            "how": "an upload session, one PUT per part straight to storage, then a complete call",
            "note": "an account key in X-API-KEY and no anonymous upload. One POST carries 95 MB, which is not an archive, so this takes the big-file flow instead: 64 MB parts, sent one at a time, straight to storage",
            "needs_key": true,
            "implemented": true,
            "why": ""
        },
        {
            "key": "origrid",
            "name": "Origrid",
            "url": "https://origrid.io",
            "max_bytes": 0,
            "max_token_bytes": 0,
            "how": "an upload session, one PUT per presigned part straight to storage, then a complete call",
            "note": "an account key from the console's API & Webhooks page, sent as `Authorization: Bearer` or `X-API-Key`, and no anonymous upload. Its own description is the reason the parts matter: the bytes go straight to storage and never through its API",
            "needs_key": true,
            "implemented": true,
            "why": ""
        },
        {
            "key": "mocha",
            "name": "Mocha",
            "url": "https://mocha.my",
            "max_bytes": 0,
            "max_token_bytes": 0,
            "how": "unknown",
            "note": "",
            "needs_key": false,
            "implemented": false,
            "why": "its API docs are rendered in the browser rather than served, and its upload endpoint (/api/files/transfers) answers 401 without an account. There is no published request body to implement against, and a guessed one is a request that cannot work."
        }
    ])
}

pub fn fix_sources_json() -> Value {
    let mut out = Vec::new();
    for (id, label, option) in FIX_SOURCES {
        out.push(json!({"id": id, "label": label, "option": option}));
    }
    Value::Array(out)
}

pub fn kinds_json() -> Value {
    let mut out = Vec::new();
    for (id, about, options) in KINDS {
        out.push(json!({
            "id": id,
            "verb": id,
            "about": about,
            "options": options,
        }));
    }
    Value::Array(out)
}

/// Python `repr()` for a short string: single quoted with `\\` and `'` escaped.
pub fn py_repr(s: &str) -> String {
    let mut out = String::from("'");
    for ch in s.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\'' => out.push_str("\\'"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            _ => out.push(ch),
        }
    }
    out.push('\'');
    out
}

/// Python `f"{n:,}"`: thousands grouped with commas.
pub fn commas(n: usize) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    let first = digits.len() % 3;
    if first > 0 {
        out.push_str(&digits[..first]);
    }
    for (i, chunk) in digits.as_bytes()[first..].chunks(3).enumerate() {
        if first > 0 || i > 0 {
            out.push(',');
        }
        out.push_str(std::str::from_utf8(chunk).unwrap_or(""));
    }
    out
}

/// Python `str(value)`-ish for the body values the handlers read: strings kept as
/// they are, numbers spelled, everything else empty (the `or ""` falsy path).
pub fn text_of(value: Option<&Value>) -> String {
    match value {
        Some(Value::String(s)) => s.clone(),
        Some(Value::Number(n)) => n.to_string(),
        Some(Value::Bool(b)) => {
            if *b {
                "True".to_string()
            } else {
                String::new()
            }
        }
        _ => String::new(),
    }
}

pub fn split_targets(text: &str) -> Vec<String> {
    let translated: String = text
        .chars()
        .map(|c| match c {
            ';' | '\r' | '\n' | '\t' => ',',
            other => other,
        })
        .collect();
    let mut parts: Vec<String> = Vec::new();
    for piece in translated.split(',') {
        let tokens: Vec<&str> = piece.split_whitespace().collect();
        if tokens.len() > 1
            && tokens
                .iter()
                .all(|t| !t.is_empty() && t.chars().all(|c| c.is_ascii_digit()))
        {
            for t in tokens {
                parts.push(t.to_string());
            }
        } else if !piece.trim().is_empty() {
            parts.push(piece.trim().to_string());
        }
    }
    let mut seen: Vec<String> = Vec::new();
    for p in parts {
        if !seen.contains(&p) {
            seen.push(p);
        }
    }
    seen
}

pub fn now_rfc3339() -> String {
    // Matches `buildinfo.now()`: UTC in the form 2026-12-17T12:00:00Z.
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0) as i64;
    let days = secs.div_euclid(86_400);
    let rem = secs.rem_euclid(86_400);
    let (h, m, s) = (rem / 3600, (rem % 3600) / 60, rem % 60);
    // Civil date from days since 1970-01-01 (Howard Hinnant's algorithm).
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = if month <= 2 { y + 1 } else { y };
    format!("{year:04}-{month:02}-{d:02}T{h:02}:{m:02}:{s:02}Z")
}
