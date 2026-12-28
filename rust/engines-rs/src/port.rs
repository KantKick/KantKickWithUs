//! The Rust port of `engines.py`.
//!
//! Finds the vendored engines and checks that each one is present, loadable and
//! usable. Recordings use fixture engines and small generated PE files.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use std::collections::HashSet;
use std::env;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::process::{Command as Program, Stdio}; // SPAWNS: the vendored Steamless CLI with --help
use std::sync::OnceLock;

const LOADER_NAME: &str = "coldloader.dll";
const MAX_EXE_BYTES: usize = 512 << 20;
const PROXY_MARKERS: [(&str, [&str; 2]); 2] = [
    ("winmm.dll", ["timeGetTime", "mciSendStringA"]),
    ("version.dll", ["GetFileVersionInfoA", "VerQueryValueA"]),
];
const PROXY_FILES: [&str; 2] = ["winmm.dll", "version.dll"];

fn py_path_str(text: &str) -> String {
    if text.is_empty() {
        return ".".to_string();
    }
    let t = text.replace('/', "\\");
    let mut drive_relative = false;
    let (prefix, rest): (String, String) = if let Some(after) = t.strip_prefix("\\\\?\\") {
        (String::new(), after.to_string())
    } else if let Some(after) = t.strip_prefix("\\\\") {
        let mut it = after.splitn(3, '\\');
        let server = it.next().unwrap_or("");
        let share = it.next().unwrap_or("");
        let tail = it.next().unwrap_or("");
        if !server.is_empty() && !share.is_empty() {
            (format!("\\\\{server}\\{share}"), tail.to_string())
        } else {
            ("\\\\".to_string(), after.to_string())
        }
    } else if t.len() >= 2 && t.as_bytes()[1] == b':' && t.as_bytes()[0].is_ascii_alphabetic() {
        let mut p = t[..2].to_string();
        let r = &t[2..];
        if let Some(x) = r.strip_prefix('\\') {
            p.push('\\');
            (p, x.to_string())
        } else {
            drive_relative = true;
            (p, r.to_string())
        }
    } else if let Some(x) = t.strip_prefix('\\') {
        ("\\".to_string(), x.to_string())
    } else {
        (String::new(), t)
    };
    let parts: Vec<&str> = rest
        .split('\\')
        .filter(|p| !p.is_empty() && *p != ".")
        .collect();
    let joined = parts.join("\\");
    let out = if prefix.is_empty() {
        joined
    } else if prefix.ends_with('\\') || drive_relative || joined.is_empty() {
        format!("{prefix}{joined}")
    } else {
        format!("{prefix}\\{joined}")
    };
    if out.is_empty() { ".".to_string() } else { out }
}

fn clean_path(path: &Path) -> String {
    let absolute = fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    let raw = absolute.to_string_lossy();
    let stripped = if let Some(rest) = raw.strip_prefix(r"\\?\UNC\") {
        format!(r"\\{rest}")
    } else if let Some(rest) = raw.strip_prefix(r"\\?\") {
        rest.to_string()
    } else {
        raw.to_string()
    };
    py_path_str(&stripped)
}

fn walk_up(start: &Path) -> Option<String> {
    let mut current = if start.is_dir() {
        start.to_path_buf()
    } else {
        start.parent()?.to_path_buf()
    };
    for _ in 0..12 {
        if current.join("engines.py").is_file() {
            return Some(clean_path(&current));
        }
        current = current.parent()?.to_path_buf();
    }
    None
}

fn repo_root() -> &'static str {
    static ROOT: OnceLock<String> = OnceLock::new();
    ROOT.get_or_init(|| {
        let mut starts = Vec::new();
        if let Ok(cwd) = env::current_dir() {
            starts.push(cwd);
        }
        if let Ok(exe) = env::current_exe() {
            starts.push(exe);
        }
        for arg in env::args_os().skip(1) {
            let path = PathBuf::from(arg);
            if path.exists() {
                starts.push(path);
            }
        }
        for start in starts {
            if let Some(found) = walk_up(&start) {
                return found;
            }
        }
        ".".to_string()
    })
}

fn vendor_dir() -> PathBuf {
    PathBuf::from(repo_root()).join("vendor")
}

fn default_dir(name: &str) -> PathBuf {
    PathBuf::from(py_path_str(&vendor_dir().join(name).to_string_lossy()))
}

fn value_type_name(v: &Value) -> &'static str {
    match v {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(n) => {
            if n.is_f64() {
                "float"
            } else {
                "int"
            }
        }
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(o) => {
            if o.contains_key("$path") {
                "WindowsPath"
            } else {
                "dict"
            }
        }
    }
}

fn type_error(v: &Value) -> String {
    format!(
        "TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not '{}'",
        value_type_name(v)
    )
}

fn path_from_value(v: &Value) -> Result<PathBuf, String> {
    match v {
        Value::String(s) => Ok(PathBuf::from(py_path_str(s))),
        Value::Object(o) => match o.get("$path") {
            Some(Value::String(s)) => Ok(PathBuf::from(py_path_str(s))),
            _ => Err(type_error(v)),
        },
        _ => Err(type_error(v)),
    }
}

fn py_truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().map(|x| x != 0.0 && !x.is_nan()).unwrap_or(true),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => {
            if o.contains_key("$path") {
                !matches!(o.get("$path"), Some(Value::String(s)) if s.is_empty())
            } else {
                !o.is_empty()
            }
        }
    }
}

fn expanduser(path: PathBuf) -> PathBuf {
    let text = path.to_string_lossy().to_string();
    if !text.starts_with('~') {
        return path;
    }
    let sep = text[1..].find(['\\', '/']).map(|pos| pos + 1);
    let cut = sep.unwrap_or(text.len());
    let user = &text[1..cut];
    let home: Option<PathBuf> = if cut == 1 {
        if let Some(profile) = env::var_os("USERPROFILE") {
            Some(PathBuf::from(profile))
        } else {
            match (env::var_os("HOMEDRIVE"), env::var_os("HOMEPATH")) {
                (Some(drive), Some(hp)) => Some(PathBuf::from(drive).join(hp)),
                _ => None,
            }
        }
    } else {
        match (env::var_os("HOMEDRIVE"), env::var_os("HOMEPATH")) {
            (Some(drive), Some(hp)) => {
                let base = PathBuf::from(drive).join(hp);
                base.parent().map(|parent| parent.join(user))
            }
            _ => None,
        }
    };
    let Some(base) = home else {
        return path;
    };
    let tail = &text[cut..];
    let raw = format!("{}{tail}", base.to_string_lossy());
    PathBuf::from(py_path_str(&raw))
}

fn env_path(name: &str, default: &str) -> String {
    let raw = env::var(format!("ZC_{name}")).unwrap_or_default();
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        default.to_string()
    } else {
        trimmed.to_string()
    }
}

fn explicit(flag: &str, env_name: &str) -> Result<Option<PathBuf>, String> {
    let env_given = env_path(env_name, "");
    let candidate = if flag.is_empty() {
        env_given
    } else {
        flag.to_string()
    };
    if candidate.is_empty() {
        Ok(None)
    } else {
        Ok(Some(expanduser(PathBuf::from(py_path_str(&candidate)))))
    }
}

fn dir_from(flag: String, env_name: &str, default_name: &str) -> Result<PathBuf, String> {
    match explicit(&flag, env_name)? {
        Some(path) => Ok(path),
        None => Ok(default_dir(default_name)),
    }
}

pub fn steamless_dir(flag: String) -> Result<PathBuf, String> {
    dir_from(flag, "ZAKU_STEAMLESS_DIR", "steamless")
}

pub fn gbe_dir(flag: String) -> Result<PathBuf, String> {
    dir_from(flag, "ZAKU_GBE_DIR", "gbe_fork")
}

pub fn proxy_dir(flag: String) -> Result<PathBuf, String> {
    dir_from(flag, "ZAKU_PROXY_DIR", "coldloader_proxy")
}

pub fn loader_dir(flag: String) -> Result<PathBuf, String> {
    dir_from(flag, "ZAKU_LOADER_DIR", "loader")
}

fn missing(name: &str, directory: String, wanted: Vec<String>) -> Option<Value> {
    Some(json!({
        "$object": "Missing",
        "attrs": {
            "name": name,
            "directory": directory,
            "wanted": {"$tuple": wanted},
        },
    }))
}

fn exists(path: &Path) -> bool {
    fs::metadata(path).is_ok()
}

fn is_file(path: &Path) -> bool {
    fs::metadata(path).map(|m| m.is_file()).unwrap_or(false)
}

fn is_dir(path: &Path) -> bool {
    fs::metadata(path).map(|m| m.is_dir()).unwrap_or(false)
}

fn join_text(base: &str, rest: &str) -> String {
    py_path_str(&PathBuf::from(base).join(rest).to_string_lossy())
}

fn parent_text(path: &str) -> String {
    let norm = py_path_str(path);
    if norm == "." {
        return ".".to_string();
    }
    if norm == "\\" || (norm.len() == 3 && norm.ends_with(":\\")) {
        return norm;
    }
    if !norm.contains('\\') && norm.as_bytes().get(1) == Some(&b':') {
        return if norm.len() <= 2 {
            norm
        } else {
            norm[..2].to_string()
        };
    }
    if norm.ends_with('\\') {
        let trimmed = norm.trim_end_matches('\\');
        if trimmed.is_empty() || trimmed.ends_with(':') {
            return if trimmed.is_empty() {
                "\\".to_string()
            } else {
                format!("{trimmed}\\")
            };
        }
        return match trimmed.rfind('\\') {
            Some(0) => "\\".to_string(),
            Some(idx) => {
                let p = &trimmed[..idx];
                if p.ends_with(':') {
                    format!("{p}\\")
                } else {
                    p.to_string()
                }
            }
            None => ".".to_string(),
        };
    }
    match norm.rfind('\\') {
        Some(0) => "\\".to_string(),
        Some(idx) => {
            let p = &norm[..idx];
            if p.ends_with(':') {
                format!("{p}\\")
            } else {
                p.to_string()
            }
        }
        None => ".".to_string(),
    }
}

fn py_repr(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::new();
    out.push(quote);
    for c in text.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if (c as u32) < 32 || (c as u32) == 127 => {
                out.push_str(&format!("\\x{:02x}", c as u32));
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

fn unreadable_text(path: &str, message: &str) -> String {
    format!("({}, PeError({}))", py_repr(path), py_repr(message))
}

#[derive(Clone)]
struct Section {
    vaddr: u32,
    vsize: u32,
    raw_off: u32,
    raw_size: u32,
}

struct PeFile {
    data: Vec<u8>,
    is_64: bool,
    import_rva: u32,
    export_rva: u32,
    sections: Vec<Section>,
}

fn read_u16(data: &[u8], at: usize) -> Option<u16> {
    let b = data.get(at..at + 2)?;
    Some(u16::from_le_bytes([b[0], b[1]]))
}

fn read_u32(data: &[u8], at: usize) -> Option<u32> {
    let b = data.get(at..at + 4)?;
    Some(u32::from_le_bytes([b[0], b[1], b[2], b[3]]))
}

fn format_thousands(n: usize) -> String {
    let s = n.to_string();
    let mut out = String::new();
    for (i, c) in s.chars().enumerate() {
        if i > 0 && (s.len() - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(c);
    }
    out
}

impl PeFile {
    fn load(path: &Path) -> Result<Self, PeReadError> {
        let data = fs::read(path).map_err(PeReadError::Io)?;
        Self::parse(data).map_err(PeReadError::Pe)
    }

    fn parse(data: Vec<u8>) -> Result<Self, String> {
        let len = data.len();
        if len > MAX_EXE_BYTES {
            return Err(format!(
                "file is {} bytes, refusing to read it",
                format_thousands(len)
            ));
        }
        if len < 0x40 || data.get(0..2) != Some(b"MZ".as_slice()) {
            return Err("no MZ signature: not a PE file".to_string());
        }
        let pe_off = read_u32(&data, 0x3C).unwrap_or(0) as usize;
        if pe_off + 24 > len || data.get(pe_off..pe_off + 4) != Some(b"PE\0\0".as_slice()) {
            return Err("no PE signature where e_lfanew points".to_string());
        }
        let coff = pe_off + 4;
        let sections_count = read_u16(&data, coff + 2).unwrap_or(0) as usize;
        let opt_size = read_u16(&data, coff + 16).unwrap_or(0) as usize;
        let opt = coff + 20;
        if opt_size < 2 || opt + 2 > len {
            return Err("truncated optional header".to_string());
        }
        let magic = read_u16(&data, opt).unwrap_or(0);
        let (is_64, dirs) = match magic {
            0x10B => (false, opt + 96),
            0x20B => (true, opt + 112),
            _ => return Err(format!("unknown optional header magic 0x{magic:04X}")),
        };
        let mut import_rva = 0u32;
        let mut export_rva = 0u32;
        if dirs + 16 <= len {
            import_rva = read_u32(&data, dirs + 8).unwrap_or(0);
        }
        if dirs + 8 <= len {
            export_rva = read_u32(&data, dirs).unwrap_or(0);
        }
        let table = opt + opt_size;
        let mut sections = Vec::new();
        for i in 0..sections_count {
            let at = table + i * 40;
            if at + 40 > len {
                break;
            }
            let vsize = read_u32(&data, at + 8).unwrap_or(0);
            let vaddr = read_u32(&data, at + 12).unwrap_or(0);
            let raw_size = read_u32(&data, at + 16).unwrap_or(0);
            let raw_off = read_u32(&data, at + 20).unwrap_or(0);
            sections.push(Section {
                vaddr,
                vsize,
                raw_off,
                raw_size,
            });
        }
        Ok(Self {
            data,
            is_64,
            import_rva,
            export_rva,
            sections,
        })
    }

    fn offset(&self, rva: u32) -> Option<usize> {
        for s in &self.sections {
            let high = u64::from(s.vaddr) + u64::from(s.vsize.max(s.raw_size));
            if u64::from(rva) >= u64::from(s.vaddr) && u64::from(rva) < high {
                let delta = rva - s.vaddr;
                return Some((u64::from(s.raw_off) + u64::from(delta)) as usize);
            }
        }
        None
    }

    fn cstr(&self, at: usize) -> String {
        let limit = 260usize;
        let end_limit = at.saturating_add(limit).min(self.data.len());
        let slice = self.data.get(at..end_limit).unwrap_or(&[]);
        let end = slice.iter().position(|&b| b == 0).unwrap_or(slice.len());
        slice[..end].iter().map(|&b| b as char).collect()
    }

    fn exports(&self) -> Vec<String> {
        if self.export_rva == 0 {
            return Vec::new();
        }
        let Some(base) = self.offset(self.export_rva) else {
            return Vec::new();
        };
        if base + 40 > self.data.len() {
            return Vec::new();
        }
        let nnames = read_u32(&self.data, base + 24).unwrap_or(0) as usize;
        let names_rva = read_u32(&self.data, base + 32).unwrap_or(0);
        if nnames == 0 || nnames > 0x10000 {
            return Vec::new();
        }
        let Some(table) = self.offset(names_rva) else {
            return Vec::new();
        };
        let mut out = Vec::new();
        for i in 0..nnames {
            let at = table + i * 4;
            let Some(name_rva) = read_u32(&self.data, at) else {
                break;
            };
            let Some(off) = self.offset(name_rva) else {
                continue;
            };
            let name = self.cstr(off);
            if !name.is_empty() && name.bytes().all(|b| (32..127).contains(&b)) {
                out.push(name);
            }
        }
        out
    }

    fn imports(&self) -> Vec<String> {
        if self.import_rva == 0 {
            return Vec::new();
        }
        let Some(base) = self.offset(self.import_rva) else {
            return Vec::new();
        };
        let mut out = Vec::new();
        for i in 0..512 {
            let at = base + i * 20;
            if at + 20 > self.data.len() {
                break;
            }
            let oft = read_u32(&self.data, at).unwrap_or(0);
            let name_rva = read_u32(&self.data, at + 12).unwrap_or(0);
            let first_thunk = read_u32(&self.data, at + 16).unwrap_or(0);
            if oft == 0 && name_rva == 0 && first_thunk == 0 {
                break;
            }
            let Some(off) = self.offset(name_rva) else {
                continue;
            };
            out.push(self.cstr(off).to_lowercase());
        }
        out
    }
}

enum PeReadError {
    Io(io::Error),
    Pe(String),
}

struct ExportReadError {
    io: Option<io::Error>,
    pe: Option<String>,
}

fn io_error_text(exc: &io::Error) -> String {
    let code = exc.raw_os_error();
    match code {
        Some(2) => {
            "FileNotFoundError: [WinError 2] The system cannot find the file specified".to_string()
        }
        Some(3) => {
            "FileNotFoundError: [WinError 3] The system cannot find the path specified".to_string()
        }
        Some(5) => "PermissionError: [WinError 5] Access is denied".to_string(),
        Some(13) => "PermissionError: [WinError 13] Access is denied".to_string(),
        Some(c) => format!("OSError: [WinError {c}] {exc}"),
        None => format!("OSError: {exc}"),
    }
}

fn exports_of(path: &Path) -> Result<HashSet<String>, ExportReadError> {
    if let Err(exc) = fs::metadata(path) {
        return Err(ExportReadError {
            io: Some(exc),
            pe: None,
        });
    }
    match PeFile::load(path) {
        Ok(pe) => Ok(pe.exports().into_iter().collect()),
        Err(PeReadError::Io(exc)) => Err(ExportReadError {
            io: Some(exc),
            pe: None,
        }),
        Err(PeReadError::Pe(msg)) => Err(ExportReadError {
            io: None,
            pe: Some(msg),
        }),
    }
}

fn exports_cached(_path: &Path) -> Result<HashSet<String>, ExportReadError> {
    exports_of(_path)
}

fn system_dir(arch: &str) -> PathBuf {
    let root = env::var("SystemRoot")
        .ok()
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| r"C:\Windows".to_string());
    let base = PathBuf::from(py_path_str(&root));
    base.join(if arch == "x64" {
        "System32"
    } else {
        "SysWOW64"
    })
}

fn spawn_error_text(exc: &io::Error) -> String {
    if exc.kind() == io::ErrorKind::NotFound {
        return "FileNotFoundError: [WinError 2] The system cannot find the file specified"
            .to_string();
    }
    if exc.kind() == io::ErrorKind::PermissionDenied {
        return "PermissionError: [WinError 5] Access is denied".to_string();
    }
    match exc.raw_os_error() {
        Some(2) | Some(123) | Some(161) | Some(267) => {
            "FileNotFoundError: [WinError 2] The system cannot find the file specified".to_string()
        }
        Some(193) | Some(216) => {
            "OSError: [WinError 216] This version of %1 is not compatible with the version of Windows you're running. Check your computer's system information and then contact the software publisher".to_string()
        }
        Some(3) => {
            "FileNotFoundError: [WinError 3] The system cannot find the path specified".to_string()
        }
        Some(5) => "PermissionError: [WinError 5] Access is denied".to_string(),
        Some(code) => format!("OSError: [WinError {code}] {exc}"),
        None => "PermissionError: [WinError 5] Access is denied".to_string(),
    }
}

fn invalid_spawn_name(text: &str) -> bool {
    let mut parts: Vec<&str> = text.split('\\').filter(|p| !p.is_empty()).collect();
    if parts
        .first()
        .is_some_and(|p| p.len() == 2 && p.ends_with(':') && p.as_bytes()[0].is_ascii_alphabetic())
    {
        parts.remove(0);
    }
    for part in parts {
        if part == ".." {
            continue;
        }
        if part.ends_with([' ', '.']) {
            return true;
        }
        if part
            .chars()
            .any(|c| (c as u32) < 32 || matches!(c, '<' | '>' | ':' | '"' | '|' | '?' | '*'))
        {
            return true;
        }
        let base = part.split('.').next().unwrap_or(part).to_lowercase();
        let reserved = matches!(base.as_str(), "con" | "prn" | "aux" | "nul")
            || (base.len() == 4
                && (base.starts_with("com") || base.starts_with("lpt"))
                && base.as_bytes()[3].is_ascii_digit()
                && base.as_bytes()[3] != b'0');
        if reserved {
            return true;
        }
    }
    false
}

fn spawn_missing(parent: String, code: u32) -> Option<Value> {
    let (kind, text) = match code {
        5 => ("PermissionError", "[WinError 5] Access is denied"),
        _ => (
            "FileNotFoundError",
            "[WinError 2] The system cannot find the file specified",
        ),
    };
    let reason = format!("{kind}: {text}");
    missing(
        "Steamless",
        parent,
        vec![format!("a CLI that starts ({reason})")],
    )
}

fn steamless_runnable_path(exe: &Path) -> Result<Option<Value>, String> {
    let exe_text = py_path_str(&exe.to_string_lossy());
    let parent = parent_text(&exe_text);
    if is_dir(exe) || exe.file_name().is_none() {
        return Ok(spawn_missing(parent, 5));
    }
    if invalid_spawn_name(&exe_text) {
        return Ok(spawn_missing(parent, 2));
    }
    let mut cmd = Program::new(exe);
    cmd.arg("--help")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt; // SPAWNS: same engine process as the original
        cmd.creation_flags(0x0800_0000);
    }
    let child = match cmd.spawn() {
        Ok(child) => child,
        Err(exc) => {
            let reason = spawn_error_text(&exc);
            return Ok(missing(
                "Steamless",
                parent,
                vec![format!("a CLI that starts ({reason})")],
            ));
        }
    };
    let output = match child.wait_with_output() {
        Ok(output) => output,
        Err(exc) => {
            let reason = spawn_error_text(&exc);
            return Ok(missing(
                "Steamless",
                parent,
                vec![format!("a CLI that starts ({reason})")],
            ));
        }
    };
    let stdout = String::from_utf8_lossy(&output.stdout);
    let stderr = String::from_utf8_lossy(&output.stderr);
    let banner = format!("{stdout}{stderr}");
    if !banner.contains("Steamless") {
        let trimmed = banner.trim();
        let clipped: String = trimmed.chars().take(80).collect();
        let code = output.status.code().unwrap_or(-1);
        return Ok(missing(
            "Steamless",
            parent,
            vec![format!(
                "a CLI that prints its banner (got {}, exit {code})",
                py_repr(&clipped)
            )],
        ));
    }
    Ok(None)
}

pub fn steamless_runnable(cli: Value) -> Result<Option<Value>, String> {
    let exe = path_from_value(&cli)?;
    steamless_runnable_path(&exe)
}

pub fn steamless_ready(directory: Value) -> Result<Option<Value>, String> {
    let path = if py_truthy(&directory) {
        path_from_value(&directory)?
    } else {
        steamless_dir(String::new())?
    };
    let dir_text = py_path_str(&path.to_string_lossy());
    let cli_text = join_text(&dir_text, "Steamless.CLI.exe");
    let cli = PathBuf::from(&cli_text);
    if !is_file(&cli) {
        return Ok(missing(
            "Steamless",
            dir_text,
            vec!["Steamless.CLI.exe".to_string()],
        ));
    }
    let plugins = PathBuf::from(join_text(&dir_text, "Plugins"));
    if !is_dir(&plugins) {
        return Ok(missing("Steamless", dir_text, vec!["Plugins".to_string()]));
    }
    steamless_runnable_path(&cli)
}

pub fn gbe_ready(directory: Value) -> Result<Option<Value>, String> {
    let path = if py_truthy(&directory) {
        path_from_value(&directory)?
    } else {
        gbe_dir(String::new())?
    };
    let dir_text = py_path_str(&path.to_string_lossy());
    let settings = PathBuf::from(join_text(&dir_text, "steam_settings"));
    if !exists(&settings) {
        return Ok(missing(
            "gbe_fork",
            dir_text,
            vec!["steam_settings".to_string()],
        ));
    }
    for name in ["steam_api.dll", "steam_api64.dll"] {
        let dll_text = join_text(&dir_text, name);
        let dll = PathBuf::from(&dll_text);
        if !is_file(&dll) {
            return Ok(missing("gbe_fork", dir_text, vec![name.to_string()]));
        }
        let names = match PeFile::load(&dll) {
            Ok(pe) => pe.exports(),
            Err(PeReadError::Pe(msg)) => {
                return Ok(missing(
                    "gbe_fork",
                    dir_text,
                    vec![format!("{name} readable as a PE ({msg})")],
                ));
            }
            Err(PeReadError::Io(exc)) => return Err(io_error_text(&exc)),
        };
        if !names.iter().any(|n| n == "SteamAPI_Init") {
            return Ok(missing(
                "gbe_fork",
                dir_text,
                vec![format!("{name} to export SteamAPI_Init")],
            ));
        }
    }
    Ok(None)
}

fn optional_path(value: &Option<Value>) -> Result<Option<PathBuf>, String> {
    match value {
        Some(v) if py_truthy(v) => Ok(Some(path_from_value(v)?)),
        _ => Ok(None),
    }
}

pub fn proxy_ready(directory: Value, native: Option<Value>) -> Result<Option<Value>, String> {
    let path = if py_truthy(&directory) {
        path_from_value(&directory)?
    } else {
        proxy_dir(String::new())?
    };
    let dir_text = py_path_str(&path.to_string_lossy());
    if !cfg!(windows) {
        return Ok(missing(
            "coldloader-proxy",
            dir_text,
            vec!["a Windows host -- forward coverage is measured against the local System32 and SysWOW64, and this host has neither".to_string()],
        ));
    }
    let mut absent = Vec::new();
    for arch in ["x86", "x64"] {
        let dll = PathBuf::from(join_text(
            &join_text(&dir_text, arch),
            "coldloader-proxy.dll",
        ));
        if !is_file(&dll) {
            absent.push(format!("{arch}/coldloader-proxy.dll"));
        }
    }
    if !absent.is_empty() {
        return Ok(missing("coldloader-proxy", dir_text, absent));
    }
    for arch in ["x86", "x64"] {
        let relative = format!("{arch}/coldloader-proxy.dll");
        let dll = PathBuf::from(join_text(
            &join_text(&dir_text, arch),
            "coldloader-proxy.dll",
        ));
        let pe = match PeFile::load(&dll) {
            Ok(pe) => pe,
            Err(PeReadError::Pe(msg)) => {
                return Ok(missing(
                    "coldloader-proxy",
                    dir_text,
                    vec![format!("{relative} readable as a PE ({msg})")],
                ));
            }
            Err(PeReadError::Io(exc)) => return Err(io_error_text(&exc)),
        };
        let want_64 = arch == "x64";
        if pe.is_64 != want_64 {
            let (want, got) = if want_64 {
                ("64", if pe.is_64 { "64" } else { "32" })
            } else {
                ("32", if pe.is_64 { "64" } else { "32" })
            };
            return Ok(missing(
                "coldloader-proxy",
                dir_text,
                vec![format!("{relative} to be {want}-bit, but it is {got}-bit")],
            ));
        }
        let names: HashSet<String> = pe.exports().into_iter().collect();
        if !names.contains("DllMain") {
            return Ok(missing(
                "coldloader-proxy",
                dir_text,
                vec![format!("{relative} to export DllMain")],
            ));
        }
        for real in PROXY_FILES {
            let markers: &[&str] = match real {
                "winmm.dll" => &PROXY_MARKERS[0].1,
                _ => &PROXY_MARKERS[1].1,
            };
            if !markers.iter().any(|m| names.contains(*m)) {
                let msg = format!("{relative} to export the ") + &format!("functions of {real}");
                return Ok(missing("coldloader-proxy", dir_text, vec![msg]));
            }
        }
        let unforwarded = proxy_unforwarded(
            Value::String(dir_text.clone()),
            arch.to_string(),
            native.clone(),
        )?;
        if !unforwarded.is_empty() {
            let mut msg = format!("{arch}: {} export(s) the local ", unforwarded.len());
            msg.push_str("system DLL has and this proxy does not ");
            msg.push_str("forward, so a game importing one would load and then get ");
            msg.push_str("nothing: ");
            msg.push_str(&unforwarded.join(", "));
            return Ok(missing("coldloader-proxy", dir_text, vec![msg]));
        }
        let blind = proxy_unmeasurable(
            Value::String(dir_text.clone()),
            arch.to_string(),
            native.clone(),
        )?;
        if !blind.is_empty() {
            return Ok(missing(
                "coldloader-proxy",
                dir_text,
                blind
                    .into_iter()
                    .map(|reason| format!("{arch}: {reason}"))
                    .collect(),
            ));
        }
    }
    Ok(None)
}

pub fn loader_ready(directory: Value) -> Result<Option<Value>, String> {
    let path = if py_truthy(&directory) {
        path_from_value(&directory)?
    } else {
        loader_dir(String::new())?
    };
    let dir_text = py_path_str(&path.to_string_lossy());
    let mut absent = Vec::new();
    for arch in ["x86", "x64"] {
        let dll = PathBuf::from(join_text(&join_text(&dir_text, arch), LOADER_NAME));
        if !is_file(&dll) {
            absent.push(format!("{arch}/{LOADER_NAME}"));
        }
    }
    if !absent.is_empty() {
        return Ok(missing("coldloader", dir_text, absent));
    }
    let mut strays: Vec<(String, String)> = Vec::new();
    let root = PathBuf::from(&dir_text);
    if let Ok(entries) = fs::read_dir(&root) {
        for entry in entries.flatten() {
            let top = entry.path();
            if !top.is_dir() {
                continue;
            }
            if let Ok(children) = fs::read_dir(&top) {
                for child in children.flatten() {
                    let p = child.path();
                    let name = p
                        .file_name()
                        .map(|n| n.to_string_lossy().to_string())
                        .unwrap_or_default();
                    if name.to_lowercase().ends_with(".dll") && name != LOADER_NAME {
                        let rel = p
                            .strip_prefix(&root)
                            .map(|r| py_path_str(&r.to_string_lossy()))
                            .unwrap_or_else(|_| py_path_str(&p.to_string_lossy()));
                        strays.push((rel.to_lowercase(), rel));
                    }
                }
            }
        }
    }
    strays.sort_by(|a, b| a.0.cmp(&b.0).then(a.1.cmp(&b.1)));
    if !strays.is_empty() {
        let joined = strays
            .into_iter()
            .map(|(_, rel)| rel)
            .collect::<Vec<_>>()
            .join(", ");
        let mut msg = format!("only {LOADER_NAME} may be in {dir_text} -- the proxy ");
        msg.push_str("loads that name and nothing else; also present: ");
        msg.push_str(&joined);
        return Ok(missing("coldloader", dir_text.clone(), vec![msg]));
    }
    for arch in ["x86", "x64"] {
        let relative = format!("{arch}/{LOADER_NAME}");
        let dll = PathBuf::from(join_text(&join_text(&dir_text, arch), LOADER_NAME));
        let pe = match PeFile::load(&dll) {
            Ok(pe) => pe,
            Err(PeReadError::Pe(msg)) => {
                return Ok(missing(
                    "coldloader",
                    dir_text,
                    vec![format!("{relative} readable as a PE ({msg})")],
                ));
            }
            Err(PeReadError::Io(exc)) => return Err(io_error_text(&exc)),
        };
        let want_64 = arch == "x64";
        if pe.is_64 != want_64 {
            let (want, got) = if want_64 {
                ("64", if pe.is_64 { "64" } else { "32" })
            } else {
                ("32", if pe.is_64 { "64" } else { "32" })
            };
            return Ok(missing(
                "coldloader",
                dir_text,
                vec![format!("{relative} to be {want}-bit, but it is {got}-bit")],
            ));
        }
        let external: Vec<String> = pe
            .imports()
            .into_iter()
            .filter(|d| d != "kernel32.dll")
            .map(|d| d.to_lowercase())
            .collect();
        if !external.is_empty() {
            let mut msg = format!("{relative} to import kernel32 and ");
            msg.push_str("nothing else, but it imports ");
            msg.push_str(&external.join(", "));
            return Ok(missing("coldloader", dir_text, vec![msg]));
        }
        let steamish: Vec<String> = pe
            .exports()
            .into_iter()
            .filter(|n| {
                let lower = n.to_lowercase();
                let trimmed = lower.trim_start_matches('i');
                trimmed.starts_with("steam")
            })
            .collect();
        if !steamish.is_empty() {
            let mut msg = format!("{relative} to export nothing ");
            msg.push_str("Steam-shaped -- the API is answered by gbe_fork, ");
            msg.push_str("in one process only; found ");
            msg.push_str(&steamish.join(", "));
            return Ok(missing("coldloader", dir_text, vec![msg]));
        }
    }
    Ok(None)
}

fn measure(
    directory: Value,
    arch: String,
    basis: &str,
    system: Option<Value>,
    native: Option<Value>,
) -> Result<(Vec<String>, Vec<String>), String> {
    let root = if py_truthy(&directory) {
        path_from_value(&directory)?
    } else {
        proxy_dir(String::new())?
    };
    let source = if basis == "native" {
        match optional_path(&native)? {
            Some(path) => path,
            None => system_dir("x64"),
        }
    } else {
        match optional_path(&system)? {
            Some(path) => path,
            None => system_dir(&arch),
        }
    };
    let root_text = py_path_str(&root.to_string_lossy());
    let proxy_text = join_text(&join_text(&root_text, &arch), "coldloader-proxy.dll");
    let have = match exports_cached(Path::new(&proxy_text)) {
        Ok(names) => names,
        Err(err) => {
            if let Some(exc) = err.io {
                return Err(io_error_text(&exc));
            }
            let msg = err.pe.unwrap_or_default();
            return Ok((
                Vec::new(),
                vec![format!(
                    "# the {arch} proxy is unreadable ({})",
                    unreadable_text(&proxy_text, &msg)
                )],
            ));
        }
    };
    let source_text = py_path_str(&source.to_string_lossy());
    let mut gaps = Vec::new();
    let mut problems = Vec::new();
    for real in PROXY_FILES {
        let local_text = join_text(&source_text, real);
        let local = PathBuf::from(&local_text);
        if !is_file(&local) {
            problems.push(format!("# {real} is not present at {local_text}"));
            continue;
        }
        match exports_cached(&local) {
            Ok(names) => {
                let mut missing_names: Vec<String> = names.difference(&have).cloned().collect();
                missing_names.sort();
                gaps.extend(missing_names);
            }
            Err(err) => {
                if let Some(exc) = err.io {
                    return Err(io_error_text(&exc));
                }
                let msg = err.pe.unwrap_or_default();
                problems.push(format!("# {}", unreadable_text(&local_text, &msg)));
            }
        }
    }
    Ok((gaps, problems))
}

pub fn proxy_gaps(
    directory: Value,
    arch: String,
    system: Option<Value>,
) -> Result<Vec<String>, String> {
    let (mut gaps, problems) = measure(directory, arch, "view", system, None)?;
    gaps.extend(problems);
    Ok(gaps)
}

pub fn proxy_unforwarded(
    directory: Value,
    arch: String,
    native: Option<Value>,
) -> Result<Vec<String>, String> {
    let (gaps, _) = measure(directory, arch, "native", None, native)?;
    Ok(gaps)
}

pub fn proxy_unmeasurable(
    directory: Value,
    arch: String,
    native: Option<Value>,
) -> Result<Vec<String>, String> {
    let (_, problems) = measure(directory, arch, "native", None, native)?;
    Ok(problems)
}

fn tree_bytes(root: &Path) -> u64 {
    let mut total = 0u64;
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let Ok(entries) = fs::read_dir(&dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            let meta = fs::metadata(&path).or_else(|_| entry.metadata());
            if let Ok(meta) = meta {
                if meta.is_dir() {
                    stack.push(path);
                } else if meta.is_file() {
                    total += meta.len();
                }
            }
        }
    }
    total
}

fn human(count: u64) -> String {
    if count >= (1 << 20) {
        format!("{:.1} MiB", count as f64 / (1u64 << 20) as f64)
    } else if count >= (1 << 10) {
        format!("{:.1} KiB", count as f64 / (1u64 << 10) as f64)
    } else {
        format!("{count} B")
    }
}

fn missing_problem(problem: &Value) -> Vec<String> {
    problem
        .get("attrs")
        .and_then(|a| a.get("wanted"))
        .and_then(|w| w.get("$tuple"))
        .and_then(|a| a.as_array())
        .map(|items| {
            items
                .iter()
                .filter_map(|x| x.as_str().map(str::to_string))
                .collect()
        })
        .unwrap_or_default()
}

pub fn describe() -> Result<Vec<String>, String> {
    let entries = [
        ("steamless", steamless_dir(String::new())?, 0u8),
        ("gbe_fork", gbe_dir(String::new())?, 1u8),
        ("proxy", proxy_dir(String::new())?, 2u8),
        ("loader", loader_dir(String::new())?, 3u8),
    ];
    let mut out = Vec::new();
    for (name, directory, kind) in entries {
        let dir_value = Value::String(py_path_str(&directory.to_string_lossy()));
        let problem = match kind {
            0 => steamless_ready(dir_value)?,
            1 => gbe_ready(dir_value)?,
            2 => proxy_ready(dir_value, None)?,
            _ => loader_ready(dir_value)?,
        };
        let mark = if problem.is_none() {
            "ok"
        } else {
            "INCOMPLETE"
        };
        let size = if is_dir(&directory) {
            tree_bytes(&directory)
        } else {
            0
        };
        let dir_text = py_path_str(&directory.to_string_lossy());
        let mut line = format!("{name:<10} {mark:<11} {dir_text}  ({})", human(size));
        if let Some(p) = problem {
            line.push_str(&format!("  -- {}", missing_problem(&p).join(", ")));
        }
        out.push(line);
    }
    Ok(out)
}
