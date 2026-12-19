//! Shared helpers for the native CLI glue: stderr/stdout formatting that matches
//! `log.py`, Python-style `json.dumps`, and `pathlib`-style path display.

use std::ffi::OsString;
use std::io::Write;
use std::path::{Component, Path, PathBuf};
use std::process::ExitCode;

use serde_json::Value;

pub const LINE_END: &str = if cfg!(windows) { "\r\n" } else { "\n" };

pub fn err_line(text: &str) {
    let mut out = std::io::stderr().lock();
    let body = text.replace("\r\n", "\n").replace('\n', LINE_END);
    let _ = out.write_all(body.as_bytes());
    let _ = out.write_all(LINE_END.as_bytes());
    let _ = out.flush();
}

pub fn note(quiet: bool, text: &str) {
    if !quiet {
        err_line(&format!("  .. {text}"));
    }
}

pub fn warn(text: &str) {
    err_line(&format!("  !! {text}"));
}

pub fn error(text: &str) {
    err_line(&format!("  XX {text}"));
}

pub fn rule(quiet: bool, title: &str) {
    if !quiet {
        let dashes = 58usize.saturating_sub(title.chars().count());
        err_line(&format!("  .. -- {title} {}", "-".repeat(dashes)));
    }
}

/// The `zaku <version> -- <elapsed>` line `main()` prints before every command.
pub fn banner(quiet: bool) {
    note(quiet, "zaku 0.1.0 -- 0s");
}

/// Python `print(text)` on stdout: line endings translated, one trailing newline.
pub fn out_line(text: &str) {
    let mut out = std::io::stdout().lock();
    let body = text.replace('\n', LINE_END);
    let _ = out.write_all(body.as_bytes());
    let _ = out.write_all(LINE_END.as_bytes());
    let _ = out.flush();
}

/// Writes a block that already ends with a newline (JSON), translating to CRLF on Windows.
pub fn out_text(text: &str) {
    let mut out = std::io::stdout().lock();
    let body = if cfg!(windows) {
        text.replace('\n', "\r\n")
    } else {
        text.to_string()
    };
    let _ = out.write_all(body.as_bytes());
    if !body.ends_with(LINE_END) {
        let _ = out.write_all(LINE_END.as_bytes());
    }
    let _ = out.flush();
}

pub fn fallback() -> ExitCode {
    let args: Vec<OsString> = std::env::args_os().skip(1).collect();
    crate::original::run(&args)
}

pub fn env_str(name: &str) -> String {
    std::env::var(name).unwrap_or_default()
}

pub fn home_dir() -> Option<String> {
    #[cfg(windows)]
    {
        if let Ok(profile) = std::env::var("USERPROFILE") {
            return Some(profile);
        }
        if let Ok(homepath) = std::env::var("HOMEPATH") {
            let drive = std::env::var("HOMEDRIVE").unwrap_or_default();
            return Some(format!("{drive}{homepath}"));
        }
        None
    }
    #[cfg(not(windows))]
    {
        std::env::var("HOME").ok()
    }
}

/// `Path(raw).expanduser()` as a string: only the `~` and `~/...` forms.
pub fn expand_user(raw: &str) -> String {
    if raw == "~" {
        if let Some(home) = home_dir() {
            return home;
        }
        return raw.to_string();
    }
    if let Some(rest) = raw.strip_prefix("~/").or_else(|| raw.strip_prefix("~\\"))
        && let Some(home) = home_dir()
    {
        return format!("{home}/{rest}");
    }
    raw.to_string()
}

/// `str(pathlib.Path(raw))`: empty is `.`, trailing separators go, components join
/// with the host separator.
pub fn norm_path(raw: &str) -> String {
    let mut out = String::new();
    for part in Path::new(raw).components() {
        match part {
            Component::Prefix(prefix) => {
                out.push_str(&prefix.as_os_str().to_string_lossy());
            }
            Component::RootDir => out.push(std::path::MAIN_SEPARATOR),
            Component::CurDir => {}
            Component::ParentDir => {
                if !out.is_empty() && !out.ends_with(std::path::MAIN_SEPARATOR) {
                    out.push(std::path::MAIN_SEPARATOR);
                }
                out.push_str("..");
            }
            Component::Normal(name) => {
                if !out.is_empty() && !out.ends_with(std::path::MAIN_SEPARATOR) {
                    out.push(std::path::MAIN_SEPARATOR);
                }
                out.push_str(&name.to_string_lossy());
            }
        }
    }
    if out.is_empty() {
        ".".to_string()
    } else {
        out
    }
}

/// `str(Path(base) / name)`.
pub fn join_path(base: &str, name: &str) -> String {
    let joined: PathBuf = Path::new(base).join(name);
    norm_path(&joined.to_string_lossy())
}

/// Python `json.dumps` string quoting: `ensure_ascii=True`, so non-ASCII escapes to `\uXXXX`.
pub fn py_quote(text: &str) -> String {
    let mut out = String::with_capacity(text.len() + 2);
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            ch if (ch as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", ch as u32)),
            ch if ch.is_ascii() => out.push(ch),
            ch if (ch as u32) <= 0xFFFF => out.push_str(&format!("\\u{:04x}", ch as u32)),
            ch => {
                let mut units = [0u16; 2];
                for unit in ch.encode_utf16(&mut units) {
                    out.push_str(&format!("\\u{:04x}", unit));
                }
            }
        }
    }
    out.push('"');
    out
}

/// Python `json.dumps(value, indent=indent, sort_keys=False, default=str)`.
pub fn py_json(value: &Value, indent: usize, level: usize, out: &mut String) {
    match value {
        Value::Array(items) => {
            if items.is_empty() {
                out.push_str("[]");
                return;
            }
            out.push_str("[\n");
            for (i, item) in items.iter().enumerate() {
                out.push_str(&" ".repeat(indent * (level + 1)));
                py_json(item, indent, level + 1, out);
                if i + 1 < items.len() {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&" ".repeat(indent * level));
            out.push(']');
        }
        Value::Object(map) => {
            if map.is_empty() {
                out.push_str("{}");
                return;
            }
            out.push_str("{\n");
            let len = map.len();
            for (i, (key, item)) in map.iter().enumerate() {
                out.push_str(&" ".repeat(indent * (level + 1)));
                out.push_str(&py_quote(key));
                out.push_str(": ");
                py_json(item, indent, level + 1, out);
                if i + 1 < len {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&" ".repeat(indent * level));
            out.push('}');
        }
        Value::String(text) => out.push_str(&py_quote(text)),
        other => out.push_str(&serde_json::to_string(other).unwrap_or_default()),
    }
}
