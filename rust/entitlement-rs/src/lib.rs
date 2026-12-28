#![allow(clippy::too_many_arguments)]
pub mod port;

pub mod support {
    #[cfg(feature = "python-module")]
    use pyo3::prelude::*;
    use serde_json::{Map, Value, json};
    use std::path::Path;

    pub fn is_py_space(c: char) -> bool {
        matches!(c, '\t' | '\n' | '\u{0b}' | '\u{0c}' | '\r' | ' ' | '\u{1c}'..='\u{1f}'
        | '\u{85}' | '\u{a0}' | '\u{1680}' | '\u{2000}'..='\u{200a}'
        | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}')
    }

    #[cfg(windows)]
    fn normalize_path(spec: &str) -> String {
        let rooted = spec.starts_with('/') || spec.starts_with('\\');
        let mut parts: Vec<&str> = Vec::new();
        for seg in spec.split(['/', '\\']) {
            if seg.is_empty() {
                continue;
            }
            if seg == "." {
                continue;
            }
            parts.push(seg);
        }
        if rooted {
            if parts.is_empty() {
                "\\".to_string()
            } else {
                format!("\\{}", parts.join("\\"))
            }
        } else if parts.is_empty() {
            ".".to_string()
        } else {
            parts.join("\\")
        }
    }

    #[cfg(not(windows))]
    fn normalize_path(spec: &str) -> String {
        if spec.is_empty() {
            ".".to_string()
        } else {
            spec.to_string()
        }
    }

    pub fn py_expanduser(spec: &str) -> Result<String, String> {
        let expanded = if let Some(rest) = spec.strip_prefix('~') {
            if rest.is_empty() || rest.starts_with('/') || rest.starts_with('\\') {
                let home = std::env::var("USERPROFILE")
                    .or_else(|_| std::env::var("HOME"))
                    .or_else(|_| {
                        let drive = std::env::var("HOMEDRIVE").unwrap_or_default();
                        let path = std::env::var("HOMEPATH").unwrap_or_default();
                        Ok(format!("{drive}{path}"))
                    })
                    .map_err(|e: std::env::VarError| e.to_string())?;
                if rest.is_empty() {
                    home
                } else {
                    let rest = rest.trim_start_matches(['/', '\\']);
                    format!("{}/{}", home.trim_end_matches(['/', '\\']), rest)
                }
            } else {
                spec.to_string()
            }
        } else {
            spec.to_string()
        };
        Ok(normalize_path(&expanded))
    }

    pub fn py_path_join(base: &str, parts: &[&str]) -> Result<String, String> {
        let mut s = base.to_string();
        for part in parts {
            if !s.is_empty() && !s.ends_with('/') && !s.ends_with('\\') {
                s.push('/');
            }
            s.push_str(part);
        }
        Ok(normalize_path(&s))
    }

    pub fn py_path_with_suffix(spec: &str, suffix: &str) -> Result<String, String> {
        let n = normalize_path(spec);
        let p = std::path::Path::new(&n);
        if suffix.is_empty() {
            // remove suffix
            let stem = p
                .file_stem()
                .map(|s| s.to_string_lossy().into_owned())
                .unwrap_or_default();
            let parent = p
                .parent()
                .map(|x| x.to_string_lossy().into_owned())
                .unwrap_or_default();
            if parent.is_empty() || parent == "." {
                if stem.is_empty() {
                    Ok(".".to_string())
                } else {
                    Ok(stem)
                }
            } else {
                Ok(format!("{}\\{}", parent, stem))
            }
        } else {
            let new_ext = suffix.trim_start_matches('.');
            let new_path = p.with_extension(new_ext);
            Ok(normalize_path(&new_path.to_string_lossy()))
        }
    }

    #[cfg(feature = "python-module")]
    fn py_exc_message(e: &PyErr) -> String {
        Python::attach(|py| {
            e.value(py)
                .str()
                .map(|s| s.to_string_lossy().into_owned())
                .unwrap_or_default()
        })
    }

    #[cfg(feature = "python-module")]
    pub fn read_text_replace(path: &str) -> Result<String, String> {
        Python::attach(|py| -> PyResult<String> {
            let kwargs = pyo3::types::PyDict::new(py);
            kwargs.set_item("encoding", "utf-8")?;
            kwargs.set_item("errors", "replace")?;
            let handle = py
                .import("builtins")?
                .getattr("open")?
                .call((path,), Some(&kwargs))?;
            let text = handle.call_method0("read");
            let _ = handle.call_method0("close");
            text.and_then(|t| t.extract::<String>())
        })
        .map_err(|e| py_exc_message(&e))
    }

    #[cfg(not(feature = "python-module"))]
    pub fn read_text_replace(path: &str) -> Result<String, String> {
        let bytes = std::fs::read(path).map_err(|e| plain_io_error(&e, path))?;
        let text = String::from_utf8_lossy(&bytes)
            .replace("\r\n", "\n")
            .replace('\r', "\n");
        Ok(text)
    }

    #[cfg(feature = "python-module")]
    pub fn read_bytes(path: &str) -> Result<Vec<u8>, String> {
        Python::attach(|py| -> PyResult<Vec<u8>> {
            py.import("pathlib")?
                .getattr("Path")?
                .call1((path,))?
                .call_method0("read_bytes")?
                .extract::<Vec<u8>>()
        })
        .map_err(|e| py_exc_message(&e))
    }

    #[cfg(not(feature = "python-module"))]
    pub fn read_bytes(path: &str) -> Result<Vec<u8>, String> {
        std::fs::read(path).map_err(|e| plain_io_error(&e, path))
    }

    #[cfg(feature = "python-module")]
    pub fn write_bytes(path: &str, data: &[u8]) -> Result<(), String> {
        Python::attach(|py| -> PyResult<()> {
            let bytes = pyo3::types::PyBytes::new(py, data);
            py.import("pathlib")?
                .getattr("Path")?
                .call1((path,))?
                .call_method1("write_bytes", (bytes,))?;
            Ok(())
        })
        .map_err(|e| py_exc_message(&e))
    }

    #[cfg(not(feature = "python-module"))]
    pub fn write_bytes(path: &str, data: &[u8]) -> Result<(), String> {
        std::fs::write(path, data).map_err(|e| plain_io_error(&e, path))
    }

    #[cfg(feature = "python-module")]
    pub fn makedirs(path: &str) -> Result<(), String> {
        Python::attach(|py| -> PyResult<()> {
            let kwargs = pyo3::types::PyDict::new(py);
            kwargs.set_item("parents", true)?;
            kwargs.set_item("exist_ok", true)?;
            py.import("pathlib")?
                .getattr("Path")?
                .call1((path,))?
                .call_method("mkdir", (), Some(&kwargs))?;
            Ok(())
        })
        .map_err(|e| py_exc_message(&e))
    }

    #[cfg(not(feature = "python-module"))]
    pub fn makedirs(path: &str) -> Result<(), String> {
        std::fs::create_dir_all(path).map_err(|e| plain_io_error(&e, path))
    }

    #[cfg(feature = "python-module")]
    pub fn copy2(src: &str, dst: &str) -> Result<(), String> {
        Python::attach(|py| -> PyResult<()> {
            py.import("shutil")?.call_method1("copy2", (src, dst))?;
            Ok(())
        })
        .map_err(|e| py_exc_message(&e))
    }

    #[cfg(not(feature = "python-module"))]
    pub fn copy2(src: &str, dst: &str) -> Result<(), String> {
        std::fs::copy(src, dst).map(|_| ()).map_err(|e| {
            if e.kind() == std::io::ErrorKind::NotFound {
                plain_io_error(&e, src)
            } else {
                plain_io_error(&e, dst)
            }
        })
    }

    #[cfg(not(feature = "python-module"))]
    fn plain_io_error(error: &std::io::Error, path: &str) -> String {
        let (errno, name) = match error.raw_os_error() {
            Some(2) => (2, "No such file or directory"),
            Some(13) => (13, "Permission denied"),
            Some(17) => (17, "File exists"),
            Some(20) => (20, "Not a directory"),
            Some(22) => (22, "Invalid argument"),
            _ => return error.to_string(),
        };
        format!("[Errno {errno}] {name}: '{path}'")
    }

    pub fn py_normalize(path: &str) -> String {
        normalize_path(path)
    }

    pub fn py_inside(root: &str, candidate: &str) -> bool {
        let rb = normalize_path(root);
        let cb = normalize_path(candidate);
        if rb == cb {
            return true;
        }
        let sep = if rb.contains('\\') { '\\' } else { '/' };
        cb.starts_with(&format!("{}{}", rb, sep))
    }

    pub fn py_require(root: &str, candidate: &str, what: &str) -> Result<String, String> {
        let under = if std::path::Path::new(candidate).is_absolute() {
            candidate.to_string()
        } else {
            format!("{}/{}", root, candidate)
        };
        let under = normalize_path(&under);
        if py_inside(root, &under) {
            return Ok(under);
        }
        let target = py_normalize(&under);
        let prefix = if what.is_empty() {
            String::new()
        } else {
            format!("refusing to write {what}: ")
        };
        Err(format!(
            "Outside: {prefix}{candidate} is not inside {root}, and resolves to {target}. This tool writes only inside the game directory it was given, so it will not write there."
        ))
    }

    // ------------------------------------------------------------------ KeyValues
    #[derive(Clone)]
    enum Vdf {
        S(String),
        D(IdxMap),
    }
    #[derive(Clone, Default)]
    struct IdxMap {
        entries: Vec<(String, Vdf)>,
    }
    impl IdxMap {
        fn get(&self, key: &str) -> Option<&Vdf> {
            self.entries.iter().find(|(k, _)| k == key).map(|(_, v)| v)
        }
        fn set(&mut self, key: String, value: Vdf) {
            if let Some((_, slot)) = self.entries.iter_mut().find(|(k, _)| *k == key) {
                *slot = value;
            } else {
                self.entries.push((key, value));
            }
        }
    }
    struct Reader {
        chars: Vec<char>,
        at: usize,
    }
    impl Reader {
        fn new(text: &str) -> Self {
            Reader {
                chars: text.trim_start_matches('\u{feff}').chars().collect(),
                at: 0,
            }
        }
        fn eof(&self) -> bool {
            self.at >= self.chars.len()
        }
        fn skip(&mut self) {
            while self.at < self.chars.len() {
                let c = self.chars[self.at];
                if matches!(c, ' ' | '\t' | '\r' | '\n') {
                    self.at += 1;
                    continue;
                }
                if c == '/' && self.at + 1 < self.chars.len() && self.chars[self.at + 1] == '/' {
                    while self.at < self.chars.len() && self.chars[self.at] != '\n' {
                        self.at += 1;
                    }
                    if self.at < self.chars.len() {
                        self.at += 1;
                    }
                    continue;
                }
                break;
            }
        }
        fn peek(&mut self) -> char {
            self.skip();
            if self.eof() {
                '\0'
            } else {
                self.chars[self.at]
            }
        }
        fn token(&mut self) -> Result<String, String> {
            self.skip();
            if self.eof() {
                return Err("unexpected end of text".into());
            }
            let c = self.chars[self.at];
            if c == '"' {
                self.at += 1;
                let mut out = String::new();
                loop {
                    if self.eof() {
                        return Err("a quoted key or value never closed".into());
                    }
                    let here = self.chars[self.at];
                    if here == '\\' && self.at + 1 < self.chars.len() {
                        let nxt = self.chars[self.at + 1];
                        out.push(match nxt {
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
            while self.at < self.chars.len()
                && !matches!(self.chars[self.at], ' ' | '\t' | '\r' | '\n' | '{' | '}')
            {
                self.at += 1;
            }
            if self.at == start {
                return Err(format!("unexpected {c:?} at offset {}", self.at));
            }
            Ok(self.chars[start..self.at].iter().collect())
        }
        fn at_brace(&mut self) -> bool {
            self.peek() == '{'
        }
    }
    fn parse_body(reader: &mut Reader, top: bool) -> Result<IdxMap, String> {
        let mut out = IdxMap::default();
        loop {
            reader.skip();
            if reader.eof() {
                if top {
                    return Ok(out);
                }
                return Err("a block opened with { never closed".into());
            }
            if reader.peek() == '}' {
                reader.at += 1;
                return Ok(out);
            }
            let key = reader.token()?;
            if reader.at_brace() {
                reader.at += 1;
                let child = parse_body(reader, false)?;
                out.set(key, Vdf::D(child));
            } else {
                let value = reader.token()?;
                out.set(key, Vdf::S(value));
            }
        }
    }

    pub fn depot_slots(config_vdf: &str) -> Vec<(String, String)> {
        if !Path::new(config_vdf).is_file() {
            return Vec::new();
        }
        let Ok(text) = read_text_replace(config_vdf) else {
            return Vec::new();
        };
        let Ok(tree) = parse_body(&mut Reader::new(&text), true) else {
            return Vec::new();
        };
        let mut node: Option<&IdxMap> = Some(&tree);
        for key in ["InstallConfigStore", "Software", "Valve", "Steam", "depots"] {
            node = match node.and_then(|m| m.get(key)) {
                Some(Vdf::D(map)) => Some(map),
                _ => return Vec::new(),
            };
        }
        let Some(depots) = node else {
            return Vec::new();
        };
        let mut out = Vec::new();
        for (depot_id, entry) in &depots.entries {
            if let Vdf::D(entry) = entry
                && let Some(Vdf::S(value)) = entry.get("DecryptionKey")
                && !value.is_empty()
            {
                out.push((depot_id.clone(), value.clone()));
            }
        }
        out
    }

    // --------------------------------------------------------------------- package
    pub struct Package {
        pub lua: Option<String>,
        pub appid: i64,
        pub manifests: Vec<(i64, String)>,
    }

    fn json_i64(value: &Value) -> i64 {
        match value {
            Value::Number(n) => n.as_i64().unwrap_or(0),
            Value::Object(m) => m
                .get("$int")
                .and_then(|v| v.as_str())
                .and_then(|s| s.parse::<i64>().ok())
                .unwrap_or(0),
            _ => 0,
        }
    }

    fn json_path(value: &Value) -> Option<String> {
        match value {
            Value::String(s) => Some(s.clone()),
            Value::Object(m) => match m.get("$path") {
                Some(Value::String(s)) => Some(s.clone()),
                _ => None,
            },
            _ => None,
        }
    }

    pub fn package_from_value(value: &Value) -> Result<Package, String> {
        let attrs = match value {
            Value::Object(m)
                if m.len() == 2 && m.contains_key("$object") && m.contains_key("attrs") =>
            {
                match m.get("attrs").and_then(|v| v.as_object()) {
                    Some(attrs) => attrs,
                    None => {
                        return Err(
                            "AttributeError: 'Package' object has no attribute 'lua'".into()
                        );
                    }
                }
            }
            other => {
                let kind = match other {
                    Value::Null => "NoneType",
                    Value::Bool(_) => "bool",
                    Value::Number(_) => "int",
                    Value::String(_) => "str",
                    Value::Array(_) => "list",
                    _ => "dict",
                };
                return Err(format!(
                    "AttributeError: '{kind}' object has no attribute 'lua'"
                ));
            }
        };
        let Some(lua_value) = attrs.get("lua") else {
            return Err("AttributeError: 'Package' object has no attribute 'lua'".into());
        };
        let lua = if lua_value.is_null() {
            None
        } else {
            json_path(lua_value)
        };
        let appid = attrs.get("appid").map(json_i64).unwrap_or(0);
        let mut manifests = Vec::new();
        if let Some(Value::Object(map)) = attrs.get("manifests") {
            if let Some(Value::Array(pairs)) = map.get("$dict") {
                for pair in pairs {
                    if let Some(items) = pair.as_array()
                        && items.len() == 2
                    {
                        manifests.push((
                            json_i64(&items[0]),
                            json_path(&items[1]).unwrap_or_default(),
                        ));
                    }
                }
            } else {
                for (key, val) in map {
                    if let Ok(depot) = key.parse::<i64>() {
                        manifests.push((depot, json_path(val).unwrap_or_default()));
                    }
                }
            }
        }
        Ok(Package {
            lua,
            appid,
            manifests,
        })
    }

    fn strip_comments(text: &str) -> String {
        let mut out = String::new();
        let mut in_long = false;
        let mut quote = '\0';
        for line in text.split_inclusive('\n') {
            let mut current = line.to_string();
            if in_long {
                match current.find("]]") {
                    Some(end) => {
                        current = current[end + 2..].to_string();
                        in_long = false;
                    }
                    None => continue,
                }
            }
            let chars: Vec<char> = current.chars().collect();
            let mut at = 0usize;
            while at < chars.len() {
                let c = chars[at];
                if quote != '\0' {
                    out.push(c);
                    if c == '\\' && at + 1 < chars.len() {
                        out.push(chars[at + 1]);
                        at += 2;
                        continue;
                    }
                    if c == quote {
                        quote = '\0';
                    }
                    at += 1;
                    continue;
                }
                if c == '"' || c == '\'' {
                    quote = c;
                    out.push(c);
                    at += 1;
                    continue;
                }
                if c == '-' && at + 1 < chars.len() && chars[at + 1] == '-' {
                    if at + 3 < chars.len() && chars[at + 2] == '[' && chars[at + 3] == '[' {
                        in_long = true;
                        break;
                    }
                    break;
                }
                out.push(c);
                at += 1;
            }
        }
        out
    }

    #[derive(Clone)]
    enum Arg {
        S(String),
        I(i128),
        N,
    }
    fn split_args(raw: &str) -> Vec<Arg> {
        let mut out = Vec::new();
        let mut depth = 0i32;
        let mut current = String::new();
        let mut quote = '\0';
        for ch in raw.chars() {
            if quote != '\0' {
                current.push(ch);
                if ch == quote {
                    quote = '\0';
                }
                continue;
            }
            if ch == '"' || ch == '\'' {
                quote = ch;
                current.push(ch);
                continue;
            }
            if "([{".contains(ch) {
                depth += 1;
            } else if ")]}".contains(ch) {
                depth -= 1;
            }
            if ch == ',' && depth == 0 {
                out.push(arg_of(&current));
                current.clear();
                continue;
            }
            current.push(ch);
        }
        out.push(arg_of(&current));
        out
    }
    fn arg_of(token: &str) -> Arg {
        let text = token.trim_matches(is_py_space);
        if text.is_empty() || text == "nil" {
            return Arg::N;
        }
        let cs: Vec<char> = text.chars().collect();
        if cs.len() >= 2
            && (cs[0] == '"' || cs[0] == '\'')
            && cs[cs.len() - 1] == cs[0]
            && !cs[1..cs.len() - 1].contains(&cs[0])
        {
            return Arg::S(cs[1..cs.len() - 1].iter().collect());
        }
        let minus = text.chars().take_while(|&c| c == '-').count();
        let digits = &text[minus..];
        if minus <= 1
            && !digits.is_empty()
            && digits.chars().all(|c| c.is_ascii_digit())
            && let Ok(v) = text.parse::<i128>()
        {
            return Arg::I(v);
        }
        Arg::N
    }
    fn arg_is_number(arg: &Arg) -> bool {
        match arg {
            Arg::I(_) => true,
            Arg::S(s) => {
                let t = s.trim_matches(is_py_space);
                let t = t.strip_prefix('-').unwrap_or(t);
                !t.is_empty() && t.chars().all(|c| c.is_ascii_digit())
            }
            Arg::N => false,
        }
    }
    fn arg_as_int(arg: &Arg) -> i128 {
        match arg {
            Arg::I(i) => *i,
            Arg::S(s) => {
                let t = s.trim_matches(is_py_space);
                let stripped = t.strip_prefix('-').unwrap_or(t);
                if !stripped.is_empty() && stripped.chars().all(|c| c.is_ascii_digit()) {
                    t.parse().unwrap_or(0)
                } else {
                    0
                }
            }
            Arg::N => 0,
        }
    }

    struct Calls<'a> {
        chars: Vec<char>,
        at: usize,
        _marker: std::marker::PhantomData<&'a ()>,
    }
    impl<'a> Calls<'a> {
        fn new(text: &'a str) -> Self {
            Calls {
                chars: text.chars().collect(),
                at: 0,
                _marker: std::marker::PhantomData,
            }
        }
        fn next(&mut self) -> Option<(String, Vec<Arg>)> {
            while self.at < self.chars.len() {
                if self.chars[self.at].is_ascii_alphabetic() || self.chars[self.at] == '_' {
                    let start = self.at;
                    self.at += 1;
                    while self.at < self.chars.len()
                        && (self.chars[self.at].is_ascii_alphanumeric()
                            || self.chars[self.at] == '_')
                    {
                        self.at += 1;
                    }
                    let name: String = self.chars[start..self.at].iter().collect();
                    let mut j = self.at;
                    while j < self.chars.len() && self.chars[j].is_whitespace() {
                        j += 1;
                    }
                    if j < self.chars.len() && self.chars[j] == '(' {
                        j += 1;
                        let arg_start = j;
                        while j < self.chars.len() && self.chars[j] != '(' && self.chars[j] != ')' {
                            j += 1;
                        }
                        if j < self.chars.len() && self.chars[j] == ')' {
                            let raw: String = self.chars[arg_start..j].iter().collect();
                            self.at = j + 1;
                            return Some((name, split_args(&raw)));
                        }
                    }
                    continue;
                }
                self.at += 1;
            }
            None
        }
    }

    pub fn lua_depot_ids(path: &str, appid: i64) -> Vec<i64> {
        let text = read_text_replace(path).unwrap_or_default();
        let mut plan_appid = appid as i128;
        let mut depots: Vec<i128> = Vec::new();
        let mut keys: Vec<i128> = Vec::new();
        let mut disabled: Vec<i128> = Vec::new();
        let mut names: Vec<i128> = Vec::new();
        let stripped = strip_comments(&text);
        let mut calls = Calls::new(&stripped);
        while let Some((name, args)) = calls.next() {
            let numbers: Vec<i128> = args
                .iter()
                .filter(|a| arg_is_number(a))
                .map(arg_as_int)
                .collect();
            if name == "addappid" {
                if numbers.is_empty() {
                    continue;
                }
                let a = numbers[0];
                if plan_appid == 0 {
                    plan_appid = a;
                }
                if a != plan_appid {
                    let hex = args.iter().any(|arg| match arg {
                        Arg::S(s) => s.chars().count() == 64,
                        _ => false,
                    });
                    if hex {
                        keys.push(a);
                    }
                }
            } else if name == "setManifestid" {
                let depot = args.first().map(arg_as_int).unwrap_or(0);
                let manifest = args.get(1).map(arg_as_int).unwrap_or(0);
                if depot > 0 && manifest > 0 {
                    depots.push(depot);
                }
            }
        }
        for line in text.lines() {
            let trimmed = line.trim_matches(is_py_space);
            if trimmed
                .get(..8)
                .is_some_and(|p| p.eq_ignore_ascii_case("addappid"))
            {
                let rest = trimmed.get(8..).unwrap_or("");
                let rest = rest.trim_start();
                if let Some(rest) = rest.strip_prefix('(')
                    && let Some(close) = rest.find(')')
                {
                    let inside = &rest[..close];
                    let after = rest[close + 1..].trim_start();
                    if let Some(comment) = after.strip_prefix("--")
                        && !comment.trim_matches(is_py_space).is_empty()
                    {
                        let digits: String = inside
                            .trim_matches(is_py_space)
                            .chars()
                            .take_while(|c| c.is_ascii_digit())
                            .collect();
                        if let Ok(depot) = digits.parse::<i128>() {
                            names.push(depot);
                        }
                    }
                }
            }
            let Some(pos) = line.find("--") else {
                continue;
            };
            let tail = &line[pos + 2..];
            let mut calls = Calls::new(tail);
            while let Some((name, args)) = calls.next() {
                if name == "setManifestid" {
                    let depot = args.first().map(arg_as_int).unwrap_or(0);
                    let manifest = args.get(1).map(arg_as_int).unwrap_or(0);
                    if depot > 0 && manifest > 0 {
                        disabled.push(depot);
                    }
                } else if name == "addappid" {
                    let numbers: Vec<i128> = args
                        .iter()
                        .filter(|a| arg_is_number(a))
                        .map(arg_as_int)
                        .collect();
                    if let Some(a) = numbers.first()
                        && *a != plan_appid
                        && args
                            .iter()
                            .any(|arg| matches!(arg, Arg::S(s) if s.chars().count() == 64))
                    {
                        disabled.push(*a);
                    }
                }
            }
        }
        let mut seen: Vec<i64> = Vec::new();
        for d in depots.into_iter().chain(keys).chain(disabled).chain(names) {
            if let Ok(value) = i64::try_from(d)
                && Some(value) != i64::try_from(plan_appid).ok()
                && !seen.contains(&value)
            {
                seen.push(value);
            }
        }
        seen.sort();
        seen
    }

    pub fn package_depot_manifests(pkg: &Package) -> Vec<i64> {
        let mut out: Vec<i64> = pkg.manifests.iter().map(|(d, _)| *d).collect();
        out.sort();
        out.dedup();
        out
    }

    pub fn status_value(
        kind: &str,
        root: Option<&str>,
        installed: bool,
        files: &[String],
        problems: &[String],
        note: &str,
    ) -> Value {
        let mut attrs = Map::new();
        attrs.insert("kind".into(), Value::String(kind.to_string()));
        attrs.insert(
            "steam_root".into(),
            Value::String(root.unwrap_or("").to_string()),
        );
        attrs.insert("installed".into(), Value::Bool(installed));
        attrs.insert("files".into(), json!(files));
        attrs.insert("problems".into(), json!(problems));
        attrs.insert("note".into(), Value::String(note.to_string()));
        Value::Object(Map::from_iter([
            ("$object".into(), Value::String("Status".into())),
            ("attrs".into(), Value::Object(attrs)),
        ]))
    }
}
