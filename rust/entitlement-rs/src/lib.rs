//! Python bindings for `entitlement.py`: generated from the signatures in `port.rs` by rust-anything.
//! Regenerate with `rust-anything refresh` after changing them.

#![allow(clippy::too_many_arguments)]
// Without the module (a front door links the crate as a plain library) nothing calls these.
#![cfg_attr(not(feature = "python-module"), allow(dead_code, unused_imports))]

use pyo3::prelude::*;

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

        const ORIGINAL_PACKAGES: &[&str] = &["entitlement"];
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
    const ORIGINAL_PACKAGES: &[&str] = &["entitlement"];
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

pub mod support {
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

    fn py_exc_message(e: &PyErr) -> String {
        Python::attach(|py| {
            e.value(py)
                .str()
                .map(|s| s.to_string_lossy().into_owned())
                .unwrap_or_default()
        })
    }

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

    pub fn copy2(src: &str, dst: &str) -> Result<(), String> {
        Python::attach(|py| -> PyResult<()> {
            py.import("shutil")?.call_method1("copy2", (src, dst))?;
            Ok(())
        })
        .map_err(|e| py_exc_message(&e))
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

    pub fn one_steam_root(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "steam_root")
    }
}

fn to_py_object(py: Python<'_>, value: &serde_json::Value) -> PyResult<Py<PyAny>> {
    use pyo3::types::{PyDict, PyList};
    if let serde_json::Value::Array(items) = value {
        let list = PyList::empty(py);
        for item in items {
            list.append(to_py_object(py, item)?)?;
        }
        return Ok(list.unbind().into_any());
    }
    if let Some(map) = value.as_object()
        && map.len() == 2
        && map.get("$object").and_then(|v| v.as_str()) == Some("Status")
        && let Some(attrs) = map.get("attrs").and_then(|v| v.as_object())
    {
        let kwargs = PyDict::new(py);
        for (key, item) in attrs {
            kwargs.set_item(key, to_py_object(py, item)?)?;
        }
        let class = py.import("entitlement")?.getattr("Status")?;
        return Ok(class.call((), Some(&kwargs))?.unbind());
    }
    crate::pyconv::ToPy::into_py(value.clone(), py)
}

fn platform_kind_inner() -> Result<String, String> {
    let out = port::platform_kind()?;
    Ok(out)
}

/// `platform_kind`.
#[pyfunction]
#[pyo3(name = "platform_kind", signature = ())]
fn platform_kind_py() -> PyResult<String> {
    platform_kind_inner().map_err(crate::error)
}

fn steam_roots_inner() -> Result<Vec<std::path::PathBuf>, String> {
    let out = port::steam_roots()?;
    Ok(out)
}

/// `steam_roots`.
#[pyfunction]
#[pyo3(name = "steam_roots", signature = ())]
fn steam_roots_py(py: Python<'_>) -> PyResult<Py<PyAny>> {
    steam_roots_inner()
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn find_steam_root_inner() -> Result<Option<std::path::PathBuf>, String> {
    let out = port::find_steam_root()?;
    Ok(out)
}

/// `find_steam_root`.
#[pyfunction]
#[pyo3(name = "find_steam_root", signature = ())]
fn find_steam_root_py(py: Python<'_>) -> PyResult<Py<PyAny>> {
    find_steam_root_inner()
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn config_vdf_inner(steam_root: Bound<'_, PyAny>) -> Result<std::path::PathBuf, String> {
    let steam_root: std::path::PathBuf = crate::pyconv::FromPy::from_py(&steam_root)?;
    let out = port::config_vdf(steam_root)?;
    Ok(out)
}

/// `config_vdf`.
#[pyfunction]
#[pyo3(name = "config_vdf", signature = (steam_root))]
fn config_vdf_py(py: Python<'_>, steam_root: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    config_vdf_inner(steam_root)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn stplug_in_inner(steam_root: Bound<'_, PyAny>) -> Result<std::path::PathBuf, String> {
    let steam_root: std::path::PathBuf = crate::pyconv::FromPy::from_py(&steam_root)?;
    let out = port::stplug_in(steam_root)?;
    Ok(out)
}

/// `stplug_in`.
#[pyfunction]
#[pyo3(name = "stplug_in", signature = (steam_root))]
fn stplug_in_py(py: Python<'_>, steam_root: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    stplug_in_inner(steam_root)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn write_stplug_in_inner(
    package: Bound<'_, PyAny>,
    steam_root: Bound<'_, PyAny>,
) -> Result<std::path::PathBuf, String> {
    let package: serde_json::Value = crate::pyconv::FromPy::from_py(&package)?;
    let steam_root: std::path::PathBuf = crate::pyconv::FromPy::from_py(&steam_root)?;
    let out = port::write_stplug_in(package, steam_root)?;
    Ok(out)
}

/// `write_stplug_in`.
#[pyfunction]
#[pyo3(name = "write_stplug_in", signature = (package, steam_root))]
fn write_stplug_in_py(
    py: Python<'_>,
    package: Bound<'_, PyAny>,
    steam_root: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    write_stplug_in_inner(package, steam_root)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn depot_key_slots_inner(steam_root: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let steam_root: std::path::PathBuf = crate::pyconv::FromPy::from_py(&steam_root)?;
    let out = port::depot_key_slots(steam_root)?;
    Ok(out)
}

/// `depot_key_slots`.
#[pyfunction]
#[pyo3(name = "depot_key_slots", signature = (steam_root))]
fn depot_key_slots_py(py: Python<'_>, steam_root: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    depot_key_slots_inner(steam_root)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn existing_keys_inner(steam_root: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let steam_root: std::path::PathBuf = crate::pyconv::FromPy::from_py(&steam_root)?;
    let out = port::existing_keys(steam_root)?;
    Ok(out)
}

/// `existing_keys`.
#[pyfunction]
#[pyo3(name = "existing_keys", signature = (steam_root))]
fn existing_keys_py(py: Python<'_>, steam_root: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    existing_keys_inner(steam_root)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn status_inner() -> Result<serde_json::Value, String> {
    let out = port::status()?;
    Ok(out)
}

/// `status`.
#[pyfunction]
#[pyo3(name = "status", signature = ())]
fn status_py(py: Python<'_>) -> PyResult<Py<PyAny>> {
    status_inner()
        .map_err(crate::error)
        .and_then(|v| to_py_object(py, &v))
}

fn available_inner() -> Result<bool, String> {
    let out = port::available()?;
    Ok(out)
}

/// `available`.
#[pyfunction]
#[pyo3(name = "available", signature = ())]
fn available_py() -> PyResult<bool> {
    available_inner().map_err(crate::error)
}

fn install_inner(force: bool) -> Result<serde_json::Value, String> {
    let out = port::install(force)?;
    Ok(out)
}

/// `install`.
#[pyfunction]
#[pyo3(name = "install", signature = (*, force=false))]
fn install_py(py: Python<'_>, force: bool) -> PyResult<Py<PyAny>> {
    install_inner(force)
        .map_err(crate::error)
        .and_then(|v| to_py_object(py, &v))
}

fn remove_inner() -> Result<serde_json::Value, String> {
    let out = port::remove()?;
    Ok(out)
}

/// `remove`.
#[pyfunction]
#[pyo3(name = "remove", signature = ())]
fn remove_py(py: Python<'_>) -> PyResult<Py<PyAny>> {
    remove_inner()
        .map_err(crate::error)
        .and_then(|v| to_py_object(py, &v))
}

fn ensure_inner(
    package: Bound<'_, PyAny>,
    install_missing: bool,
    steam_root: String,
) -> Result<serde_json::Value, String> {
    let package: serde_json::Value = crate::pyconv::FromPy::from_py(&package)?;
    let out = port::ensure(package, install_missing, steam_root)?;
    Ok(out)
}

/// `ensure`.
#[pyfunction]
#[pyo3(name = "ensure", signature = (package, *, install_missing=false, steam_root=String::from("")))]
fn ensure_py(
    py: Python<'_>,
    package: Bound<'_, PyAny>,
    install_missing: bool,
    #[pyo3(from_py_with = crate::py_str::one_steam_root)] steam_root: String,
) -> PyResult<Py<PyAny>> {
    ensure_inner(package, install_missing, steam_root)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::platform_kind_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::steam_roots_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::find_steam_root_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::config_vdf_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::stplug_in_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::write_stplug_in_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::depot_key_slots_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::existing_keys_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::status_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::available_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::install_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::remove_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::ensure_py, m)?)?;
    Ok(())
}
