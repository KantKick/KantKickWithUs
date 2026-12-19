//! The Rust port of `steamcmd.py`.
//!
//! Replace each `unimplemented!` with the port of the source function. Return `Err` where
//! the source throws or raises: the caller gets an error there too. After changing a
//! signature, run `rust-anything refresh` to regenerate the bindings. `rust-anything diff` checks
//! behavior against what the source recorded.

#![forbid(unsafe_code)]

use regex::Regex;
use std::path::Path;
use std::sync::OnceLock;

const CAPTURE_LIMIT: i64 = 4 << 20;

/// Port of `truncate` (`steamcmd.py:438`).
///
/// `limit` defaults to `CAPTURE_LIMIT` in the source.
pub fn truncate(text: String, limit: Option<i64>) -> Result<String, String> {
    let limit = i128::from(limit.unwrap_or(CAPTURE_LIMIT));
    let chars: Vec<char> = text.chars().collect();
    let n = chars.len() as i128;
    if n <= limit {
        return Ok(text);
    }
    let half = limit.div_euclid(2);
    let dropped = n - limit;
    let head_end = if half >= 0 {
        half.min(n)
    } else {
        (n + half).max(0)
    } as usize;
    let tail_start = -half;
    let tail_start = if tail_start >= 0 {
        tail_start.min(n)
    } else {
        (n + tail_start).max(0)
    } as usize;
    let mut out = String::new();
    out.extend(&chars[..head_end]);
    out.push_str(&format!(
        "\n... [{dropped} bytes of progress output dropped] ...\n"
    ));
    out.extend(&chars[tail_start..]);
    Ok(out)
}

/// Port of `extract_blocks` (`steamcmd.py:455`).
///
/// `appid` defaults to `0` in the source.
pub fn extract_blocks(text: String, appid: i64) -> Result<String, String> {
    static HEADER: OnceLock<Regex> = OnceLock::new();
    let header = HEADER.get_or_init(|| {
        Regex::new(r#"(?m)^\s*AppID\s+(\d+)\s+"?([^"\r\n]*)"?\s*\{"#)
            .expect("app id header pattern")
    });
    let mut pieces: Vec<&str> = Vec::new();
    for caps in header.captures_iter(&text) {
        let matched = caps.get(0).expect("whole match");
        if appid != 0 {
            let digits = caps.get(1).expect("app id digits").as_str();
            if digits.parse::<i128>().ok() != Some(i128::from(appid)) {
                continue;
            }
        }
        let mut depth = 0i64;
        let mut at = matched.end() - 1;
        let bytes = text.as_bytes();
        while at < text.len() {
            if bytes[at] == b'{' {
                depth += 1;
            } else if bytes[at] == b'}' {
                depth -= 1;
                if depth == 0 {
                    break;
                }
            }
            at += 1;
        }
        let end = (at + 1).min(text.len());
        pieces.push(&text[matched.start()..end]);
    }
    Ok(pieces.join("\n"))
}

/// Port of `dir_size` (`steamcmd.py:829`).
pub fn dir_size(path: std::path::PathBuf) -> Result<i64, String> {
    let mut total = 0i64;
    walk_size(&path, &mut total);
    Ok(total)
}

fn walk_size(dir: &Path, total: &mut i64) {
    let entries = match std::fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(_) => return,
    };
    for entry in entries.flatten() {
        let path = entry.path();
        let lmeta = match std::fs::symlink_metadata(&path) {
            Ok(meta) => meta,
            Err(_) => continue,
        };
        let is_link = lmeta.file_type().is_symlink();
        let target_is_dir = if is_link {
            std::fs::metadata(&path).is_ok_and(|meta| meta.is_dir())
        } else {
            lmeta.is_dir()
        };
        if target_is_dir {
            if !is_link {
                walk_size(&path, total);
            }
        } else {
            *total = total.saturating_add(lmeta.len() as i64);
        }
    }
}
