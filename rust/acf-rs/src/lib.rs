//! Python bindings for `acf.py`: generated from the signatures in `port.rs` by rust-anything.
//! Regenerate with `rust-anything refresh` after changing them.

#![allow(clippy::too_many_arguments)]
// Without the module (a front door links the crate as a plain library) nothing calls these.
#![cfg_attr(not(feature = "python-module"), allow(dead_code, unused_imports))]

use pyo3::prelude::*;

mod bridge {
    //! Pure-Rust replacements for the neighbour modules `acf.py` imports: `log`,
    //! `safepath`, `vdf` and `depotkeys.find_config_vdf`.

    #![forbid(unsafe_code)]

    use serde_json::{Map, Value};
    use std::fs;
    use std::io::{IsTerminal as _, Write as _};
    use std::path::{Path, PathBuf};
    use std::sync::Mutex;

    static LOG_LOCK: Mutex<()> = Mutex::new(());

    fn emit_log(prefix: &str, colour: &str, message: &str) {
        let guard = LOG_LOCK.lock().unwrap_or_else(|poison| poison.into_inner());
        let coloured = std::io::stderr().is_terminal() && std::env::var_os("NO_COLOR").is_none();
        let line = if coloured {
            format!("{colour}{prefix}\u{1b}[0m {message}\n")
        } else {
            format!("{prefix} {message}\n")
        };
        let mut stderr = std::io::stderr().lock();
        let _ = stderr.write_all(line.as_bytes());
        let _ = stderr.flush();
        drop(guard);
    }

    pub fn log_note(message: &str) {
        emit_log("  ..", "\u{1b}[90m", message);
    }

    pub fn log_warn(message: &str) {
        emit_log("  !!", "\u{1b}[33m", message);
    }

    fn py_strip(text: &str) -> &str {
        text.trim_matches(|ch: char| ch.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&ch))
    }

    pub fn py_path(raw: &str) -> String {
        let text = raw.replace('/', "\\");
        if text.starts_with(r"\\?\") {
            return text;
        }
        let (drive, rest) = split_drive(&text);
        let rooted = rest.starts_with('\\');
        let body = rest.trim_start_matches('\\');
        let mut components = Vec::new();
        for component in body.split('\\') {
            if component.is_empty() || component == "." {
                continue;
            }
            components.push(component);
        }

        let mut out = String::new();
        out.push_str(&drive);
        if rooted {
            out.push('\\');
        }
        if components.is_empty() {
            if drive.is_empty() && !rooted {
                out.push('.');
            } else if drive.starts_with("\\\\") && !rooted {
                out.push('\\');
            }
            return out;
        }
        if !drive.is_empty() && !rooted && !rest.is_empty() && !rest.starts_with('\\') {
            // A drive-relative path stays drive-relative: `C:foo`, not `C:.\foo`.
        } else if !out.is_empty() && !out.ends_with('\\') {
            out.push('\\');
        }
        out.push_str(&components.join("\\"));
        out
    }

    fn parts(text: &str) -> (String, bool, Vec<String>) {
        let (drive, rest) = split_drive(text);
        let rooted = rest.starts_with('\\');
        let components = rest
            .trim_start_matches('\\')
            .split('\\')
            .filter(|part| !part.is_empty() && *part != ".")
            .map(|part| part.to_string())
            .collect();
        (drive, rooted, components)
    }

    fn split_drive(text: &str) -> (String, &str) {
        let mut chars = text.chars();
        let first = match chars.next() {
            Some(ch) => ch,
            None => return (String::new(), text),
        };
        if first != '\\' && first != '/' && first.len_utf16() == 1 && chars.next() == Some(':') {
            let end = first.len_utf8() + 1;
            return (text[..end].to_string(), &text[end..]);
        }
        if (first == '\\' || first == '/')
            && text.len() > 1
            && (text.as_bytes()[1] == b'\\' || text.as_bytes()[1] == b'/')
        {
            let rest = &text[2..];
            let server_end = rest.find(['\\', '/']).unwrap_or(rest.len());
            if server_end == 0 {
                return (String::new(), text);
            }
            let after_server = &rest[server_end..];
            let trimmed = after_server.trim_start_matches(['\\', '/']);
            if trimmed.is_empty() {
                return (String::new(), text);
            }
            let share_end = trimmed.find(['\\', '/']).unwrap_or(trimmed.len());
            let end = 2 + server_end + (after_server.len() - trimmed.len()) + share_end;
            return (text[..end].to_string(), &text[end..]);
        }
        (String::new(), text)
    }

    fn eq_norm(left: &str, right: &str) -> bool {
        left.to_lowercase() == right.to_lowercase()
    }

    fn eq_drive(left: &str, right: &str) -> bool {
        eq_norm(left, right)
    }

    pub fn join(base: &str, candidate: &str) -> String {
        let base = py_path(base);
        let candidate = py_path(candidate);
        if candidate == "." {
            return base;
        }
        let (cand_drive, cand_rest) = split_drive(&candidate);
        if !cand_drive.is_empty() && cand_rest.starts_with('\\') {
            return candidate;
        }
        if !cand_drive.is_empty() {
            let (base_drive, base_rest) = split_drive(&base);
            if eq_drive(&base_drive, &cand_drive) && !base_rest.is_empty() {
                let tail = cand_rest.trim_start_matches('\\');
                if tail.is_empty() {
                    return base;
                }
                return py_path(&format!("{}\\{}", base.trim_end_matches('\\'), tail));
            }
            return candidate;
        }
        if cand_rest.starts_with('\\') {
            let (base_drive, _) = split_drive(&base);
            return py_path(&format!("{}{}", base_drive, candidate));
        }
        if base == "." {
            return candidate;
        }
        let (base_drive, base_rest) = split_drive(&base);
        if !base_drive.is_empty() && base_rest.is_empty() {
            return py_path(&format!("{}{}", base_drive, candidate));
        }
        py_path(&format!("{}\\{}", base.trim_end_matches('\\'), candidate))
    }

    pub fn parent_text(path: &str) -> String {
        let normal = py_path(path);
        let Some(index) = normal.rfind('\\') else {
            return ".".to_string();
        };
        if index == 0 {
            return normal[..1].to_string();
        }
        let head = &normal[..index];
        let (drive, rest) = split_drive(head);
        if !drive.is_empty() && rest.is_empty() {
            return format!("{drive}\\");
        }
        head.to_string()
    }

    fn cwd_text() -> String {
        std::env::current_dir()
            .map(|path| py_path(&path.to_string_lossy()))
            .unwrap_or_else(|_| ".".to_string())
    }

    fn resolve(raw: &str) -> String {
        let path = py_path(raw);
        let leading_space = {
            let (_, _, components) = parts(&path);
            let count = components
                .iter()
                .take_while(|part| !part.is_empty() && part.chars().all(|ch| ch == ' '))
                .count();
            count == 1 && components.len() > 1
        };
        let resolved = resolve_plain(raw);
        if leading_space {
            format!("\\\\?\\{resolved}")
        } else {
            resolved
        }
    }

    fn resolve_plain(raw: &str) -> String {
        let path = py_path(raw);
        let (drive, rest) = split_drive(&path);
        if !drive.is_empty() && !rest.starts_with('\\') {
            let first = drive.chars().next().unwrap_or('\\');
            if !first.is_ascii_alphabetic() || !Path::new(&format!("{drive}\\")).exists() {
                return path;
            }
            if rest.is_empty() {
                let cwd = cwd_text();
                let (cwd_drive, _) = split_drive(&cwd);
                if eq_drive(&drive, &cwd_drive) {
                    return resolve_existing(&cwd);
                }
                return resolve_existing(&format!("{drive}\\"));
            }
            let cwd = cwd_text();
            let (cwd_drive, _) = split_drive(&cwd);
            let absolute = if eq_drive(&drive, &cwd_drive) {
                join(&cwd, rest.trim_start_matches('\\'))
            } else {
                format!("{}\\{}", drive, rest.trim_start_matches('\\'))
            };
            return resolve_existing(&absolute);
        }
        if !drive.is_empty() {
            return resolve_existing(&path);
        }
        if rest.starts_with('\\') {
            let cwd = cwd_text();
            let (cwd_drive, _) = split_drive(&cwd);
            return resolve_existing(&format!("{}{}", cwd_drive, path));
        }
        resolve_existing(&join(&cwd_text(), &path))
    }

    fn resolve_existing(absolute: &str) -> String {
        let normalized = lexical_abs(absolute);
        if let Ok(actual) = fs::canonicalize(&normalized) {
            return py_path(&strip_verbatim(&actual.to_string_lossy()));
        }
        let (drive, rooted, components) = parts(&normalized);
        for take in (0..components.len()).rev() {
            let ancestor = compose(&drive, rooted, &components[..take]);
            if let Ok(actual) = fs::canonicalize(&ancestor) {
                let mut out = strip_verbatim(&actual.to_string_lossy());
                for component in &components[take..] {
                    out = join(&out, component);
                }
                return lexical_abs(&out);
            }
        }
        normalized
    }

    fn strip_verbatim(text: &str) -> String {
        if let Some(rest) = text.strip_prefix(r"\\?\UNC\") {
            return format!(r"\\{}", rest);
        }
        if let Some(rest) = text.strip_prefix(r"\\?\") {
            return rest.to_string();
        }
        text.to_string()
    }

    fn lexical_abs(text: &str) -> String {
        let (drive, rooted, components) = parts(text);
        let mut out: Vec<String> = Vec::new();
        for component in components {
            if component == "." {
                continue;
            }
            if component == ".." {
                if let Some(last) = out.last()
                    && last != ".."
                {
                    out.pop();
                    continue;
                }
                if !rooted {
                    out.push(component);
                }
                continue;
            }
            out.push(component);
        }
        compose(&drive, rooted, &out)
    }

    fn compose(drive: &str, rooted: bool, components: &[String]) -> String {
        let mut out = String::new();
        out.push_str(drive);
        if rooted {
            out.push('\\');
        }
        if components.is_empty() {
            if drive.is_empty() && !rooted {
                out.push('.');
            }
            return out;
        }
        if !out.is_empty() && !out.ends_with('\\') {
            out.push('\\');
        }
        out.push_str(&components.join("\\"));
        out
    }

    fn target_inside(base: &str, target: &str) -> bool {
        if base.starts_with(r"\\?\") != target.starts_with(r"\\?\") {
            return false;
        }
        if eq_norm(base, target) {
            return true;
        }
        let (bd, br, bc) = parts(base);
        let (td, tr, tc) = parts(target);
        if !eq_drive(&bd, &td) || br != tr || tc.len() < bc.len() {
            return false;
        }
        bc.iter().zip(tc.iter()).all(|(a, b)| eq_norm(a, b))
    }

    fn inside(root: &str, candidate: &str) -> bool {
        let base = resolve(root);
        let target = resolve(&join(root, candidate));
        target_inside(&base, &target)
    }

    fn why_outside(root: &str, candidate: &str) -> String {
        let base = py_path(root);
        let target = py_path(&resolve(&join(root, candidate)));
        let cand = py_path(candidate);
        format!(
            "{cand} is not inside {base}, and resolves to {target}. \
             This tool writes only inside the game directory it was given, so it will not write there."
        )
    }

    pub enum SafeError {
        Outside(String),
        Io(String),
    }

    impl SafeError {
        pub fn message(&self) -> &str {
            match self {
                SafeError::Outside(message) | SafeError::Io(message) => message,
            }
        }
    }

    fn require(root: &str, candidate: &str, what: &str) -> Result<String, SafeError> {
        let path = join(root, candidate);
        if inside(root, &path) {
            return Ok(path);
        }
        let prefix = if what.is_empty() {
            String::new()
        } else {
            format!("refusing to write {what}: ")
        };
        Err(SafeError::Outside(format!(
            "{prefix}{}",
            why_outside(root, candidate)
        )))
    }

    fn fs_lookup(path: &Path) -> PathBuf {
        if fs::symlink_metadata(path).is_ok() {
            return path.to_path_buf();
        }
        #[cfg(windows)]
        if let Some(trimmed_path) = win32_trimmed(path) {
            return trimmed_path;
        }
        path.to_path_buf()
    }

    #[cfg(windows)]
    fn win32_trimmed(path: &Path) -> Option<PathBuf> {
        let text = path.to_string_lossy();
        if text.starts_with(r"\\?\") {
            return None;
        }
        let end = text.trim_end_matches(['\\', '/']).len();
        if end == 0 {
            return None;
        }
        let start = text[..end]
            .rfind(['\\', '/'])
            .map(|index| index + 1)
            .unwrap_or(0);
        let part = &text[start..end];
        if part == "." || part == ".." {
            return None;
        }
        let trimmed = part.trim_end_matches([' ', '.']);
        if trimmed == part {
            return None;
        }
        let mut rebuilt = String::with_capacity(text.len());
        rebuilt.push_str(&text[..start]);
        rebuilt.push_str(trimmed);
        rebuilt.push_str(&text[end..]);
        Some(PathBuf::from(rebuilt))
    }

    fn fs_exists(path: &Path) -> bool {
        fs::metadata(fs_lookup(path)).is_ok()
    }

    fn fs_is_dir(path: &Path) -> bool {
        fs::metadata(fs_lookup(path))
            .map(|meta| meta.is_dir())
            .unwrap_or(false)
    }

    fn io_class(error: &std::io::Error) -> &'static str {
        if let Some(code) = error.raw_os_error() {
            return match code {
                2 | 3 => "FileNotFoundError",
                5 | 32 => "PermissionError",
                183 => "FileExistsError",
                267 => "NotADirectoryError",
                _ => "OSError",
            };
        }
        match error.kind() {
            std::io::ErrorKind::NotFound => "FileNotFoundError",
            std::io::ErrorKind::PermissionDenied => "PermissionError",
            std::io::ErrorKind::AlreadyExists => "FileExistsError",
            std::io::ErrorKind::NotADirectory => "NotADirectoryError",
            _ => "OSError",
        }
    }

    fn io_error(error: std::io::Error) -> String {
        format!("{}: {}", io_class(&error), error)
    }

    fn mkdir_all(path: &Path) -> Result<(), String> {
        if fs_is_dir(path) {
            return Ok(());
        }
        if fs_exists(path) {
            return Err(format!(
                "FileExistsError: [WinError 183] Cannot create a file when that file already exists: '{}'",
                py_path(&path.to_string_lossy())
            ));
        }
        match fs::create_dir(fs_lookup(path)) {
            Ok(()) => Ok(()),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                let parent = path.parent().filter(|p| !p.as_os_str().is_empty());
                match parent {
                    Some(parent) => {
                        mkdir_all(parent)?;
                        match fs::create_dir(fs_lookup(path)) {
                            Ok(()) => Ok(()),
                            Err(error)
                                if error.kind() == std::io::ErrorKind::AlreadyExists
                                    && fs_is_dir(path) =>
                            {
                                Ok(())
                            }
                            Err(error) => Err(io_error(error)),
                        }
                    }
                    None => Err(io_error(error)),
                }
            }
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists && fs_is_dir(path) => {
                Ok(())
            }
            Err(error) => Err(io_error(error)),
        }
    }

    fn open_for_write(path: &Path) -> Result<fs::File, String> {
        if fs_is_dir(path) {
            let text = py_path(&path.to_string_lossy());
            return Err(format!(
                "PermissionError: [Errno 13] Permission denied: '{text}'"
            ));
        }
        fs::OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .open(fs_lookup(path))
            .map_err(io_error)
    }

    pub fn makedirs(root: &str, candidate: &str) -> Result<PathBuf, SafeError> {
        let made = require(root, candidate, "a directory")?;
        mkdir_all(Path::new(&made)).map_err(SafeError::Io)?;
        Ok(PathBuf::from(made))
    }

    pub fn write_text(root: &str, candidate: &str, text: &str) -> Result<PathBuf, SafeError> {
        let written = require(root, candidate, "a generated file")?;
        let path = Path::new(&written);
        let parent = match path.parent() {
            Some(parent) if !parent.as_os_str().is_empty() => parent,
            _ => Path::new("."),
        };
        mkdir_all(parent).map_err(SafeError::Io)?;
        let mut file = open_for_write(path).map_err(SafeError::Io)?;
        file.write_all(text.as_bytes())
            .map_err(|e| SafeError::Io(io_error(e)))?;
        Ok(PathBuf::from(written))
    }

    fn find_config_vdf(hint: &str) -> Option<PathBuf> {
        let raw = if !hint.is_empty() {
            hint.to_string()
        } else {
            let env = std::env::var("ZC_STEAM_CONFIG_VDF").unwrap_or_default();
            let trimmed = py_strip(&env);
            if trimmed.is_empty() {
                return None;
            }
            trimmed.to_string()
        };
        let path = PathBuf::from(crate::port::expanduser(&raw));
        fs::metadata(&path)
            .map(|meta| meta.is_file())
            .unwrap_or(false)
            .then_some(path)
    }

    fn vdf_error(message: impl Into<String>) -> String {
        format!("vdf.VdfError: {}", message.into())
    }

    struct Reader {
        text: Vec<char>,
        at: usize,
    }

    impl Reader {
        fn new(text: &str) -> Self {
            let text = text.trim_start_matches('\u{feff}');
            Self {
                text: text.chars().collect(),
                at: 0,
            }
        }

        fn eof(&self) -> bool {
            self.at >= self.text.len()
        }

        fn skip(&mut self) {
            while self.at < self.text.len() {
                let c = self.text[self.at];
                if matches!(c, ' ' | '\t' | '\r' | '\n') {
                    self.at += 1;
                    continue;
                }
                if c == '/' && self.text.get(self.at + 1) == Some(&'/') {
                    match self.text[self.at..].iter().position(|&c| c == '\n') {
                        Some(offset) => self.at += offset + 1,
                        None => self.at = self.text.len(),
                    }
                    continue;
                }
                break;
            }
        }

        fn peek(&mut self) -> char {
            self.skip();
            if self.eof() { '\0' } else { self.text[self.at] }
        }

        fn at_brace(&mut self) -> bool {
            self.peek() == '{'
        }

        fn token(&mut self) -> Result<String, String> {
            self.skip();
            if self.eof() {
                return Err(vdf_error("unexpected end of text"));
            }
            let c = self.text[self.at];
            if c == '"' {
                self.at += 1;
                let mut out = String::new();
                loop {
                    if self.eof() {
                        return Err(vdf_error("a quoted key or value never closed"));
                    }
                    let here = self.text[self.at];
                    if here == '\\' && self.at + 1 < self.text.len() {
                        let next = self.text[self.at + 1];
                        out.push(match next {
                            'n' => '\n',
                            't' => '\t',
                            '"' => '"',
                            '\\' => '\\',
                            other => other,
                        });
                        self.at += 2;
                        continue;
                    }
                    if here == '"' {
                        self.at += 1;
                        return Ok(out);
                    }
                    out.push(here);
                    self.at += 1;
                }
            }
            let start = self.at;
            while self.at < self.text.len()
                && !matches!(self.text[self.at], ' ' | '\t' | '\r' | '\n' | '{' | '}')
            {
                self.at += 1;
            }
            if self.at == start {
                return Err(vdf_error(format!("unexpected {c} at offset {start}")));
            }
            Ok(self.text[start..self.at].iter().collect())
        }
    }

    fn parse_body(reader: &mut Reader, top: bool) -> Result<Map<String, Value>, String> {
        let mut out = Map::new();
        loop {
            reader.skip();
            if reader.eof() {
                if top {
                    return Ok(out);
                }
                return Err(vdf_error("a block opened with { never closed"));
            }
            if reader.peek() == '}' {
                reader.at += 1;
                return Ok(out);
            }
            let key = reader.token()?;
            if reader.at_brace() {
                reader.at += 1;
                let body = parse_body(reader, false)?;
                out.insert(key, Value::Object(body));
            } else {
                out.insert(key, Value::String(reader.token()?));
            }
        }
    }

    pub fn vdf_loads(text: &str) -> Result<Value, String> {
        Ok(Value::Object(parse_body(&mut Reader::new(text), true)?))
    }

    fn binary_string(data: &[u8], at: usize) -> Result<(String, usize), String> {
        let end = data[at..]
            .iter()
            .position(|&b| b == 0)
            .map(|offset| at + offset)
            .ok_or_else(|| vdf_error("a binary KeyValues string never closed"))?;
        Ok((
            String::from_utf8_lossy(&data[at..end]).into_owned(),
            end + 1,
        ))
    }

    fn parse_binary(
        data: &[u8],
        mut at: usize,
        top: bool,
    ) -> Result<(Map<String, Value>, usize), String> {
        let mut out = Map::new();
        loop {
            if at >= data.len() {
                if top {
                    return Ok((out, at));
                }
                return Err(vdf_error(
                    "a binary KeyValues block opened with 0x00 never closed",
                ));
            }
            let kind = data[at];
            at += 1;
            if kind == 8 || kind == 11 {
                return Ok((out, at));
            }
            let (name, next) = binary_string(data, at)?;
            at = next;
            match kind {
                0 => {
                    let (block, next) = parse_binary(data, at, false)?;
                    at = next;
                    out.insert(name, Value::Object(block));
                }
                1 => {
                    let (value, next) = binary_string(data, at)?;
                    at = next;
                    out.insert(name, Value::String(value));
                }
                5 => {
                    return Err(vdf_error(
                        "binary KeyValues type 5 (WideString) is not supported; nothing \
                         in Steam's own files uses it",
                    ));
                }
                2 | 3 | 4 | 6 | 7 | 10 => {
                    let width = if kind == 7 || kind == 10 { 8 } else { 4 };
                    let chunk = data.get(at..at + width).ok_or_else(|| {
                        vdf_error("a binary KeyValues number ran off the end of the file")
                    })?;
                    at += width;
                    let value = if kind == 3 {
                        let bits = [chunk[0], chunk[1], chunk[2], chunk[3]];
                        format!("{}", f32::from_le_bytes(bits))
                    } else if width == 8 {
                        let raw = [
                            chunk[0], chunk[1], chunk[2], chunk[3], chunk[4], chunk[5], chunk[6],
                            chunk[7],
                        ];
                        if kind == 7 {
                            u64::from_le_bytes(raw).to_string()
                        } else {
                            i64::from_le_bytes(raw).to_string()
                        }
                    } else {
                        i32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]).to_string()
                    };
                    out.insert(name, Value::String(value));
                }
                other => {
                    return Err(vdf_error(format!(
                        "binary KeyValues type {other} is not one this parser knows"
                    )));
                }
            }
        }
    }

    pub fn vdf_loads_binary(data: &[u8]) -> Result<Value, String> {
        if data.is_empty() {
            return Err(vdf_error("no binary KeyValues data"));
        }
        let head = &data[..data.len().min(4096)];
        if !head.contains(&0) {
            return Err(vdf_error(
                "this has no null bytes in it, so it is the text KeyValues dialect rather \
                 than the binary one; use loads() for it",
            ));
        }
        Ok(Value::Object(parse_binary(data, 0, true)?.0))
    }

    pub fn config_tree(hint: &str) -> Value {
        let Some(path) = find_config_vdf(hint) else {
            return Value::Null;
        };
        let Ok(raw) = fs::read(&path) else {
            return Value::Null;
        };
        let head = &raw[..raw.len().min(4096)];
        let parsed = if head.contains(&0) {
            vdf_loads_binary(&raw)
        } else {
            vdf_loads(&String::from_utf8_lossy(&raw))
        };
        parsed.unwrap_or(Value::Null)
    }
}
pub mod js;
pub mod port;

/// rusty_alloc: faster than the system allocator per call, and batches on all cores do
/// not serialize on it.
#[cfg(feature = "global-allocator")]
#[global_allocator]
static GLOBAL: rusty_alloc_api::RustyAlloc = rusty_alloc_api::RustyAlloc;

pub mod pyconv;
pub mod pynum;

#[allow(unused_imports)]
use pynum::Num;

fn encoded_error(message: &str) -> Option<PyErr> {
    let value: serde_json::Value = serde_json::from_str(message).ok()?;
    let error = value.get("$error")?;
    let kind = error.get("type")?.as_str()?;
    let encoded = error.get("message")?;
    Python::attach(|py| {
        use pyo3::types::{PyList, PyString, PyType};

        const ORIGINAL_PACKAGES: &[&str] = &["acf"];
        let (marker, inner) = encoded.as_object()?.iter().next()?;
        let points = match marker.as_str() {
            "$utf16" => inner
                .as_array()?
                .iter()
                .map(|unit| {
                    let unit = unit.as_u64()?;
                    (unit <= u16::MAX as u64).then_some(unit as u32)
                })
                .collect::<Option<Vec<_>>>()?,
            "$codepoints" => inner
                .as_array()?
                .iter()
                .map(|point| {
                    let point = point.as_u64()?;
                    (point <= 0x10FFFF).then_some(point as u32)
                })
                .collect::<Option<Vec<_>>>()?,
            _ => return None,
        };
        let builtins = py.import("builtins").ok()?;
        let chr = builtins.getattr("chr").ok()?;
        let chars = PyList::empty(py);
        for point in points {
            chars.append(chr.call1((point,)).ok()?).ok()?;
        }
        let text = PyString::new(py, "").call_method1("join", (chars,)).ok()?;
        let (module, name) = kind.rsplit_once('.').unwrap_or(("builtins", kind));
        let target = if module == "builtins" {
            builtins.into_any()
        } else {
            let loaded = py.import("sys").ok()?.getattr("modules").ok()?;
            let top = module.split('.').next().unwrap_or(module);
            match loaded.get_item(module) {
                Ok(module) => module,
                Err(_) if ORIGINAL_PACKAGES.contains(&top) => py.import(module).ok()?.into_any(),
                Err(_) => return None,
            }
        };
        let class = target.getattr(name).ok()?.cast_into::<PyType>().ok()?;
        if !class
            .is_subclass_of::<pyo3::exceptions::PyException>()
            .ok()?
        {
            return None;
        }
        let value = if kind == "KeyError" {
            let key = py
                .import("ast")
                .ok()?
                .call_method1("literal_eval", (&text,))
                .ok()?;
            class.call1((key,)).ok()?
        } else {
            match class.call1((&text,)) {
                Ok(value) if value.is_instance(&class).ok()? => value,
                _ => {
                    let value = class.call_method1("__new__", (&class, &text)).ok()?;
                    if !value.is_instance(&class).ok()? {
                        return None;
                    }
                    py.import("builtins")
                        .ok()?
                        .getattr("BaseException")
                        .ok()?
                        .getattr("args")
                        .ok()?
                        .call_method1("__set__", (&value, (&text,)))
                        .ok()?;
                    value
                }
            }
        };
        Some(PyErr::from_value(value))
    })
}

fn error(message: String) -> PyErr {
    if let Some(error) = encoded_error(&message) {
        return error;
    }
    use pyo3::exceptions as e;
    const ORIGINAL_PACKAGES: &[&str] = &["acf"];
    /// The subclass that prints the message, made once per original class and kept, so every raise
    /// of the class gives the same type. It pickles through `_unpickled_error`, since pickle looks the
    /// name up and finds the original.
    fn printing<'py>(
        py: Python<'py>,
        class: &Bound<'py, pyo3::types::PyType>,
        base_str: &Bound<'py, PyAny>,
    ) -> Option<Bound<'py, pyo3::types::PyType>> {
        static MADE: pyo3::sync::PyOnceLock<Py<pyo3::types::PyDict>> =
            pyo3::sync::PyOnceLock::new();
        let made = MADE
            .get_or_init(py, || pyo3::types::PyDict::new(py).unbind())
            .bind(py);
        if let Ok(Some(found)) = made.get_item(class) {
            return found.cast_into().ok();
        }
        let attrs = pyo3::types::PyDict::new(py);
        attrs.set_item("__str__", base_str).ok()?;
        for key in ["__module__", "__qualname__", "__doc__"] {
            attrs.set_item(key, class.getattr(key).ok()?).ok()?;
        }
        static REDUCE: pyo3::sync::PyOnceLock<Option<Py<PyAny>>> = pyo3::sync::PyOnceLock::new();
        let reduce = REDUCE.get_or_init(py, || {
            let rebuild = NATIVE.get(py)?.bind(py).getattr("_unpickled_error").ok()?;
            let globals = pyo3::types::PyDict::new(py);
            py.run(
                cr"
def make(rebuild):
    def __reduce__(self):
        kind = f'{type(self).__module__}.{type(self).__name__}'
        state = getattr(self, '__dict__', None)
        return (rebuild, (kind, str(self)), state) if state else (rebuild, (kind, str(self)))
    return __reduce__
",
                Some(&globals),
                None,
            )
            .ok()?;
            Some(
                globals
                    .get_item("make")
                    .ok()??
                    .call1((rebuild,))
                    .ok()?
                    .unbind(),
            )
        });
        if let Some(reduce) = reduce {
            attrs.set_item("__reduce__", reduce.bind(py)).ok()?;
        }
        let built = py
            .import("builtins")
            .ok()?
            .getattr("type")
            .ok()?
            .call1((class.name().ok()?, (class,), attrs))
            .ok()?;
        let kept = made
            .call_method1("setdefault", (class, &built))
            .unwrap_or(built);
        kept.cast_into().ok()
    }
    /// The class made without running its `__init__`, for a constructor that takes other arguments
    /// than the message (or none): `__new__` keeps the message as the exception's `args`. A class
    /// whose own `__str__` reads what its `__init__` would have set is raised through a subclass of
    /// the same name and module that prints the message, so `except` on the class still catches it.
    fn without_init<'py>(
        py: Python<'py>,
        class: &Bound<'py, pyo3::types::PyType>,
        text: &str,
    ) -> Option<Bound<'py, PyAny>> {
        let builtins = py.import("builtins").ok()?;
        let base_str = builtins
            .getattr("BaseException")
            .ok()?
            .getattr("__str__")
            .ok()?;
        let target = if class.getattr("__str__").ok()?.is(&base_str) {
            class.clone()
        } else {
            printing(py, class, &base_str)?
        };
        let value = target.call_method1("__new__", (&target, text)).ok()?;
        // A `__new__` of the class's own may hand back another object: leave that one alone.
        if !value.is_instance(class).ok()? {
            return None;
        }
        // It may also drop its arguments: the message goes in `args` either way, through
        // `BaseException.args` itself, since the class may override `__setattr__`.
        builtins
            .getattr("BaseException")
            .ok()?
            .getattr("args")
            .ok()?
            .call_method1("__set__", (&value, (text,)))
            .ok()?;
        Some(value)
    }
    /// `Err("Kind: text")` for a `Kind` the match below does not know: a built-in exception's name or
    /// `package.module.Class`, called with the text, or made without its `__init__` when that takes
    /// other arguments. None when it names no `Exception` subclass or no instance can be made.
    fn named_error(kind: &str, text: &str) -> Option<PyErr> {
        Python::attach(|py| {
            // Each dotted part must be a Python identifier, by Python's own rules (`str.isidentifier`).
            let identifier = |part: &str| {
                pyo3::types::PyString::new(py, part)
                    .call_method0("isidentifier")
                    .and_then(|ok| ok.extract::<bool>())
                    .unwrap_or(false)
            };
            if !kind.split('.').all(identifier) {
                return None;
            }
            let (module, name) = kind.rsplit_once('.').unwrap_or(("builtins", kind));
            let target_mod = if module == "builtins" {
                py.import("builtins").ok()?.into_any()
            } else {
                let sys_modules = py.import("sys").ok()?.getattr("modules").ok()?;
                let top = module.split('.').next().unwrap_or(module);
                match sys_modules.get_item(module) {
                    Ok(loaded) => loaded,
                    Err(_) if ORIGINAL_PACKAGES.contains(&top) => {
                        py.import(module).ok()?.into_any()
                    }
                    Err(_) => return None,
                }
            };
            let class = target_mod.getattr(name).ok()?;
            let class = class.cast_into::<pyo3::types::PyType>().ok()?;
            if !class
                .is_subclass_of::<pyo3::exceptions::PyException>()
                .ok()?
            {
                return None;
            }
            let value = match class.call1((text,)) {
                Ok(value) if value.is_instance(&class).ok()? => value,
                _ => without_init(py, &class, text)?,
            };
            Some(PyErr::from_value(value))
        })
    }
    let (kind, text) = message.split_once(": ").unwrap_or(("", message.as_str()));
    let text = text.to_string();
    match kind {
        "TypeError" => e::PyTypeError::new_err(text),
        "KeyError" => key_error(text),
        "IndexError" => e::PyIndexError::new_err(text),
        "OverflowError" => e::PyOverflowError::new_err(text),
        "ZeroDivisionError" => e::PyZeroDivisionError::new_err(text),
        "AttributeError" => e::PyAttributeError::new_err(text),
        "RuntimeError" => e::PyRuntimeError::new_err(text),
        "NotImplementedError" => e::PyNotImplementedError::new_err(text),
        "LookupError" => e::PyLookupError::new_err(text),
        "ArithmeticError" => e::PyArithmeticError::new_err(text),
        "UnicodeError" => e::PyUnicodeError::new_err(text),
        "ValueError" => e::PyValueError::new_err(text),
        _ => named_error(kind, &text).unwrap_or_else(|| e::PyValueError::new_err(message)),
    }
}

fn key_error(text: String) -> PyErr {
    if text.is_empty() {
        return pyo3::exceptions::PyKeyError::new_err(());
    }
    let key = Python::attach(|py| {
        let literal = py
            .import("ast")
            .ok()?
            .call_method1("literal_eval", (&text,))
            .ok()
            .filter(|key| {
                key.repr()
                    .and_then(|r| r.extract::<String>())
                    .is_ok_and(|r| r == text)
            });
        if let Some(key) = literal {
            return Some(key.unbind());
        }
        static PRINTED: pyo3::sync::PyOnceLock<Option<Py<PyAny>>> = pyo3::sync::PyOnceLock::new();
        let printed = PRINTED.get_or_init(py, || {
            let globals = pyo3::types::PyDict::new(py);
            py.run(
                cr"
class KeyText(str):
    __slots__ = ()
    def __repr__(self):
        return str.__str__(self)
    def __reduce__(self):
        return (str, (str.__str__(self),))
",
                Some(&globals),
                None,
            )
            .ok()?;
            Some(globals.get_item("KeyText").ok()??.unbind())
        });
        Some(printed.as_ref()?.bind(py).call1((&text,)).ok()?.unbind())
    });
    match key {
        Some(key) => pyo3::exceptions::PyKeyError::new_err((key,)),
        None => pyo3::exceptions::PyKeyError::new_err(text),
    }
}

/// The native module, kept so `error()` can name `_unpickled_error` for pickle.
static NATIVE: pyo3::sync::PyOnceLock<Py<PyModule>> = pyo3::sync::PyOnceLock::new();

/// What unpickling (or copying) an error of an original class calls: the error `error()` raises
/// for `kind: text`.
#[pyfunction]
#[pyo3(name = "_unpickled_error")]
fn unpickled_error(py: Python<'_>, kind: &str, text: &str) -> Py<PyAny> {
    error(format!("{kind}: {text}"))
        .value(py)
        .clone()
        .into_any()
        .unbind()
}

mod py_str {
    use pyo3::prelude::*;
    use pyo3::types::PyString;

    fn lone(obj: &Bound<'_, PyAny>) -> bool {
        obj.is_instance_of::<PyString>() && obj.extract::<String>().is_err()
    }

    fn refused(name: &str) -> PyErr {
        pyo3::exceptions::PyTypeError::new_err(format!(
            "argument '{name}': str holds a lone surrogate, which a Rust String cannot hold"
        ))
    }

    #[allow(dead_code)]
    fn one(obj: &Bound<'_, PyAny>, name: &str) -> PyResult<String> {
        obj.extract::<String>()
            .map_err(|e| if lone(obj) { refused(name) } else { e })
    }

    #[allow(dead_code)]
    fn optional(obj: &Bound<'_, PyAny>, name: &str) -> PyResult<Option<String>> {
        if obj.is_none() {
            Ok(None)
        } else {
            one(obj, name).map(Some)
        }
    }

    #[allow(dead_code)]
    fn list(obj: &Bound<'_, PyAny>, name: &str) -> PyResult<Vec<String>> {
        obj.extract::<Vec<String>>().map_err(|e| {
            let holds_lone = !obj.is_instance_of::<PyString>()
                && obj
                    .try_iter()
                    .is_ok_and(|items| items.flatten().any(|x| lone(&x)));
            if holds_lone { refused(name) } else { e }
        })
    }

    pub fn one_buildid(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "buildid")
    }

    pub fn one_config_vdf(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "config_vdf")
    }

    pub fn one_explicit(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "explicit")
    }

    pub fn one_installdir(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "installdir")
    }

    pub fn one_last_owner(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "last_owner")
    }

    #[allow(dead_code)]
    pub fn one_library(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "library")
    }

    pub fn one_name(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "name")
    }

    #[allow(dead_code)]
    pub fn one_steam_root(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "steam_root")
    }
}

fn library_roots_inner(explicit: String) -> Result<Vec<std::path::PathBuf>, String> {
    let out = port::library_roots(explicit)?;
    Ok(out)
}

/// `library_roots`.
#[pyfunction]
#[pyo3(name = "library_roots", signature = (explicit=String::from("")))]
fn library_roots_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_explicit)] explicit: String,
) -> PyResult<Py<PyAny>> {
    library_roots_inner(explicit)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn libraryfolders_path_inner(steam_root: Bound<'_, PyAny>) -> Result<std::path::PathBuf, String> {
    let steam_root: std::path::PathBuf = crate::pyconv::FromPy::from_py(&steam_root)?;
    let out = port::libraryfolders_path(steam_root)?;
    Ok(out)
}

/// `libraryfolders_path`.
#[pyfunction]
#[pyo3(name = "libraryfolders_path", signature = (steam_root))]
fn libraryfolders_path_py(py: Python<'_>, steam_root: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    libraryfolders_path_inner(steam_root)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn acf_path_inner(library: Bound<'_, PyAny>, appid: i64) -> Result<std::path::PathBuf, String> {
    let library: std::path::PathBuf = crate::pyconv::FromPy::from_py(&library)?;
    let out = port::acf_path(library, appid)?;
    Ok(out)
}

/// `acf_path`.
#[pyfunction]
#[pyo3(name = "acf_path", signature = (library, appid))]
fn acf_path_py(py: Python<'_>, library: Bound<'_, PyAny>, appid: i64) -> PyResult<Py<PyAny>> {
    acf_path_inner(library, appid)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn dumps_inner(tree: Bound<'_, PyAny>) -> Result<String, String> {
    let tree: serde_json::Value = crate::pyconv::FromPy::from_py(&tree)?;
    let out = port::dumps(tree)?;
    Ok(out)
}

/// `dumps`.
#[pyfunction]
#[pyo3(name = "dumps", signature = (tree))]
fn dumps_py(tree: Bound<'_, PyAny>) -> PyResult<String> {
    dumps_inner(tree).map_err(crate::error)
}

fn build_acf_inner(
    appid: i64,
    name: String,
    installdir: String,
    buildid: String,
    depots: Bound<'_, PyAny>,
    size_on_disk: i64,
    last_owner: String,
) -> Result<serde_json::Value, String> {
    let depots: serde_json::Value = crate::pyconv::FromPy::from_py(&depots)?;
    let out = port::build_acf(
        appid,
        name,
        installdir,
        buildid,
        depots,
        size_on_disk,
        last_owner,
    )?;
    Ok(out)
}

/// `build_acf`.
#[pyfunction]
#[pyo3(name = "build_acf", signature = (appid, name, installdir, buildid, depots, size_on_disk, last_owner=String::from("0")))]
fn build_acf_py(
    py: Python<'_>,
    appid: i64,
    #[pyo3(from_py_with = crate::py_str::one_name)] name: String,
    #[pyo3(from_py_with = crate::py_str::one_installdir)] installdir: String,
    #[pyo3(from_py_with = crate::py_str::one_buildid)] buildid: String,
    depots: Bound<'_, PyAny>,
    size_on_disk: i64,
    #[pyo3(from_py_with = crate::py_str::one_last_owner)] last_owner: String,
) -> PyResult<Py<PyAny>> {
    build_acf_inner(
        appid,
        name,
        installdir,
        buildid,
        depots,
        size_on_disk,
        last_owner,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn log_warn(message: &str) {
    bridge::log_warn(message);
}

fn log_note(message: &str) {
    bridge::log_note(message);
}

fn chmod_readonly(path: &std::path::Path) {
    let Ok(meta) = std::fs::metadata(path) else {
        return;
    };
    let mut perms = meta.permissions();
    #[cfg(windows)]
    {
        perms.set_readonly(true);
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        perms.set_mode(0o444);
    }
    let _ = std::fs::set_permissions(path, perms);
}

fn write_acf_after_guard(
    appid: i64,
    name: String,
    installdir: String,
    buildid: String,
    depots: serde_json::Value,
    size_on_disk: i64,
    library: &str,
    last_owner: String,
) -> PyResult<Option<std::path::PathBuf>> {
    let root = bridge::py_path(library);
    let target = bridge::join(
        &bridge::join(&root, "steamapps"),
        &format!("appmanifest_{appid}.acf"),
    );
    let parent = bridge::parent_text(&target);
    if let Err(err) = bridge::makedirs(&root, &parent) {
        match err {
            bridge::SafeError::Outside(message) => log_warn(&message),
            other => log_warn(&format!("could not create {parent}: {}", other.message())),
        }
        return Ok(None);
    }
    let content = port::write_acf_content(
        appid,
        name,
        installdir,
        buildid,
        depots,
        size_on_disk,
        last_owner,
    )
    .map_err(crate::error)?;
    if let Err(err) = bridge::write_text(&root, &target, &content) {
        match err {
            bridge::SafeError::Outside(message) => log_warn(&message),
            other => log_warn(&format!("could not write {target}: {}", other.message())),
        }
        return Ok(None);
    }
    chmod_readonly(std::path::Path::new(&target));
    Ok(Some(std::path::PathBuf::from(target)))
}

fn write_acf_checked(
    appid: i64,
    name: String,
    installdir: String,
    buildid: String,
    depots: serde_json::Value,
    size_on_disk: i64,
    library: &str,
    last_owner: String,
) -> PyResult<Option<std::path::PathBuf>> {
    if let Some(message) = port::write_acf_guard(&depots).map_err(crate::error)? {
        log_warn(&message);
        return Ok(None);
    }
    write_acf_after_guard(
        appid,
        name,
        installdir,
        buildid,
        depots,
        size_on_disk,
        library,
        last_owner,
    )
}

/// `write_acf`.
#[pyfunction]
#[pyo3(name = "write_acf", signature = (appid, name, installdir, buildid, depots, size_on_disk, library, last_owner=String::from("0")))]
fn write_acf_py(
    py: Python<'_>,
    appid: i64,
    #[pyo3(from_py_with = crate::py_str::one_name)] name: String,
    #[pyo3(from_py_with = crate::py_str::one_installdir)] installdir: String,
    #[pyo3(from_py_with = crate::py_str::one_buildid)] buildid: String,
    depots: Bound<'_, PyAny>,
    size_on_disk: i64,
    library: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_last_owner)] last_owner: String,
) -> PyResult<Py<PyAny>> {
    let depots: serde_json::Value =
        crate::pyconv::FromPy::from_py(&depots).map_err(crate::error)?;
    if let Some(message) = port::write_acf_guard(&depots).map_err(crate::error)? {
        log_warn(&message);
        return Ok(py.None());
    }
    let library: std::path::PathBuf =
        crate::pyconv::FromPy::from_py(&library).map_err(crate::error)?;
    let root = bridge::py_path(&library.to_string_lossy());
    match write_acf_after_guard(
        appid,
        name,
        installdir,
        buildid,
        depots,
        size_on_disk,
        &root,
        last_owner,
    )? {
        Some(path) => crate::pyconv::ToPy::into_py(path, py),
        None => Ok(py.None()),
    }
}

fn ensure_library_has_app_impl(library: &str, appid: i64) -> PyResult<bool> {
    let root = bridge::py_path(library);
    let path = bridge::join(&bridge::join(&root, "steamapps"), "libraryfolders.vdf");
    let mut tree_json = serde_json::json!({});
    let is_file = std::fs::metadata(&path)
        .map(|meta| meta.is_file())
        .unwrap_or(false);
    if is_file
        && let Ok(raw) = std::fs::read(&path)
        && let Ok(tree) = bridge::vdf_loads(&String::from_utf8_lossy(&raw))
    {
        tree_json = tree;
    }
    let outcome = port::ensure_library_has_app(root, appid, tree_json).map_err(crate::error)?;
    if outcome.get("action").and_then(|v| v.as_str()) == Some("return") {
        return Ok(outcome
            .get("value")
            .and_then(|v| v.as_bool())
            .unwrap_or(false));
    }
    if let Some(note) = outcome.get("added_note").and_then(|v| v.as_str()) {
        log_note(note);
    }
    let content = outcome
        .get("content")
        .and_then(|v| v.as_str())
        .unwrap_or_default()
        .to_string();
    let parent = bridge::parent_text(&path);
    for step in 0..2 {
        let result = if step == 0 {
            bridge::makedirs(library, &parent)
        } else {
            bridge::write_text(library, &path, &content)
        };
        if let Err(err) = result {
            match err {
                bridge::SafeError::Outside(message) => log_warn(&message),
                other => log_warn(&format!(
                    "could not update {path}: {} -- Steam will not show the game until that file names this library",
                    other.message()
                )),
            }
            return Ok(false);
        }
    }
    if let Some(note) = outcome.get("registered_note").and_then(|v| v.as_str()) {
        log_note(note);
    }
    Ok(true)
}

/// `ensure_library_has_app`.
#[pyfunction]
#[pyo3(name = "ensure_library_has_app", signature = (library, appid))]
fn ensure_library_has_app_py(library: Bound<'_, PyAny>, appid: i64) -> PyResult<bool> {
    let library: std::path::PathBuf =
        crate::pyconv::FromPy::from_py(&library).map_err(crate::error)?;
    ensure_library_has_app_impl(&library.to_string_lossy(), appid)
}

fn last_owner_impl(hint: &str) -> PyResult<String> {
    let tree = bridge::config_tree(hint);
    port::last_owner(serde_json::json!({"tree": tree})).map_err(crate::error)
}

/// `last_owner`.
#[pyfunction]
#[pyo3(name = "last_owner", signature = (config_vdf=String::from("")))]
fn last_owner_py(
    #[pyo3(from_py_with = crate::py_str::one_config_vdf)] config_vdf: String,
) -> PyResult<String> {
    last_owner_impl(&config_vdf)
}

/// `emit_library`.
#[pyfunction]
#[pyo3(name = "emit_library", signature = (plan, dest, library=None, steam_root=None))]
fn emit_library_py(
    plan: Bound<'_, PyAny>,
    dest: Bound<'_, PyAny>,
    library: Option<Bound<'_, PyAny>>,
    steam_root: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    let plan: serde_json::Value = crate::pyconv::FromPy::from_py(&plan).map_err(crate::error)?;
    let dest: std::path::PathBuf = crate::pyconv::FromPy::from_py(&dest).map_err(crate::error)?;
    let library_val = match &library {
        Some(value) => crate::pyconv::FromPy::from_py(value).map_err(crate::error)?,
        None => serde_json::Value::Null,
    };
    let steam_val = match &steam_root {
        Some(value) => crate::pyconv::FromPy::from_py(value).map_err(crate::error)?,
        None => serde_json::Value::Null,
    };
    let outcome = port::emit_library(plan, dest, library_val, steam_val).map_err(crate::error)?;
    let appid = outcome.get("appid").and_then(|v| v.as_i64()).unwrap_or(0);
    let total_size = outcome
        .get("total_size")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
    let name = outcome
        .get("name")
        .and_then(|v| v.as_str())
        .unwrap_or_default()
        .to_string();
    let installdir = outcome
        .get("installdir")
        .and_then(|v| v.as_str())
        .unwrap_or_default()
        .to_string();
    let mut pairs: Vec<serde_json::Value> = Vec::new();
    if let Some(items) = outcome.get("depots").and_then(|v| v.as_array()) {
        for pair in items {
            if let Some(values) = pair.as_array()
                && values.len() == 2
            {
                pairs.push(serde_json::json!([values[0], values[1]]));
            }
        }
    }
    let depots = serde_json::json!({"$dict": pairs});
    let library_path = outcome
        .get("library_path")
        .and_then(|v| v.as_str())
        .unwrap_or_default()
        .to_string();
    let root = bridge::py_path(&library_path);
    let written = ensure_library_has_app_impl(&root, appid)?;
    let owner = last_owner_impl("")?;
    let acf = write_acf_checked(
        appid,
        name,
        installdir,
        "0".to_string(),
        depots,
        total_size,
        &root,
        owner,
    )?;
    let _ = written;
    match acf {
        None => Ok("library registered, ACF not written".to_string()),
        Some(path) => Ok(path.to_string_lossy().into_owned()),
    }
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::library_roots_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::libraryfolders_path_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::acf_path_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::dumps_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::build_acf_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::write_acf_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::ensure_library_has_app_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::last_owner_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::emit_library_py, m)?)?;
    Ok(())
}
