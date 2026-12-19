//! Python bindings for `verify_depot.py`: generated from the signatures in `port.rs` by rust-anything.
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

        const ORIGINAL_PACKAGES: &[&str] = &["verify_depot"];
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
    const ORIGINAL_PACKAGES: &[&str] = &["verify_depot"];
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

    pub fn one_key_hex(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "key_hex")
    }

    pub fn one_source(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "source")
    }

    pub fn one_spec(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "spec")
    }
}

fn check_depot_inner(
    dest: Bound<'_, PyAny>,
    depot: i64,
    manifest_id: i64,
    raw: Bound<'_, PyAny>,
    key_hex: String,
    source: String,
) -> Result<serde_json::Value, String> {
    let dest: std::path::PathBuf = crate::pyconv::FromPy::from_py(&dest)?;
    let raw: Vec<u8> = crate::pyconv::FromPy::from_py(&raw)?;
    let out = port::check_depot(dest, depot, manifest_id, raw, key_hex, source)?;
    Ok(out)
}

/// `check_depot`.
#[pyfunction]
#[pyo3(name = "check_depot", signature = (dest, depot, manifest_id, raw, key_hex=None, source=String::from("")))]
fn check_depot_py(
    py: Python<'_>,
    dest: Bound<'_, PyAny>,
    depot: i64,
    manifest_id: i64,
    raw: Bound<'_, PyAny>,
    key_hex: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_source)] source: String,
) -> PyResult<Py<PyAny>> {
    let key_hex = match key_hex {
        Some(obj) => crate::py_str::one_key_hex(&obj)?,
        None => String::new(),
    };
    check_depot_inner(dest, depot, manifest_id, raw, key_hex, source)
        .map_err(crate::error)
        .and_then(|v| to_py_verify(py, &v))
}

fn report_inner(py: Python<'_>, result: Bound<'_, PyAny>) -> Result<Py<PyAny>, String> {
    let result: serde_json::Value = crate::pyconv::FromPy::from_py(&result)?;
    let mut stdout = String::new();
    let (ret, failure): (Py<PyAny>, Option<String>) = match port::report(result, &mut stdout) {
        Ok(_) => (py.None(), None),
        Err(e) => (py.None(), Some(e)),
    };
    let after: Vec<Py<PyAny>> = vec![];
    let exception: Py<PyAny> = match failure {
        Some(e) => crate::error(e).into_value(py).into_any(),
        None => py.None(),
    };
    let items = [
        ret,
        pyo3::types::PyList::new(py, after)
            .map_err(|e| e.to_string())?
            .into_any()
            .unbind(),
        pyo3::types::PyString::new(py, &stdout).into_any().unbind(),
        exception,
    ];
    pyo3::types::PyTuple::new(py, items)
        .map(|t| t.into_any().unbind())
        .map_err(|e| e.to_string())
}

/// `report`.
#[pyfunction]
#[pyo3(name = "report", signature = (result))]
fn report_py(py: Python<'_>, result: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    report_inner(py, result).map_err(crate::error)
}

fn from_package_inner(
    py: Python<'_>,
    dest: Bound<'_, PyAny>,
    spec: String,
    appid: i64,
) -> Result<Py<PyAny>, String> {
    let dest: std::path::PathBuf = crate::pyconv::FromPy::from_py(&dest)?;
    let mut stdout = String::new();
    let (ret, failure): (Py<PyAny>, Option<String>) =
        match port::from_package(dest, spec, appid, &mut stdout) {
            Ok(out) => (
                to_py_verify(py, &serde_json::Value::Array(out)).map_err(|e| e.to_string())?,
                None,
            ),
            Err(e) => (py.None(), Some(e)),
        };
    let after: Vec<Py<PyAny>> = vec![];
    let exception: Py<PyAny> = match failure {
        Some(e) => crate::error(e).into_value(py).into_any(),
        None => py.None(),
    };
    let items = [
        ret,
        pyo3::types::PyList::new(py, after)
            .map_err(|e| e.to_string())?
            .into_any()
            .unbind(),
        pyo3::types::PyString::new(py, &stdout).into_any().unbind(),
        exception,
    ];
    pyo3::types::PyTuple::new(py, items)
        .map(|t| t.into_any().unbind())
        .map_err(|e| e.to_string())
}

/// `from_package`.
#[pyfunction]
#[pyo3(name = "from_package", signature = (dest, spec, appid))]
fn from_package_py(
    py: Python<'_>,
    dest: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_spec)] spec: String,
    appid: i64,
) -> PyResult<Py<PyAny>> {
    from_package_inner(py, dest, spec, appid).map_err(crate::error)
}

fn from_fixture_inner(dest: Bound<'_, PyAny>) -> Result<Vec<serde_json::Value>, String> {
    let dest: std::path::PathBuf = crate::pyconv::FromPy::from_py(&dest)?;
    let out = port::from_fixture(dest)?;
    Ok(out)
}

/// `from_fixture`.
#[pyfunction]
#[pyo3(name = "from_fixture", signature = (dest))]
fn from_fixture_py(py: Python<'_>, dest: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    from_fixture_inner(dest)
        .map_err(crate::error)
        .and_then(|v| to_py_verify(py, &serde_json::Value::Array(v)))
}

fn pyerr_text(py: Python<'_>, error: PyErr) -> String {
    let kind = error
        .value(py)
        .get_type()
        .name()
        .map(|n| n.to_string())
        .unwrap_or_else(|_| "Exception".to_string());
    format!("{kind}: {}", error.value(py))
}

/// `str(Path(spec).expanduser())`, computed by Python's pathlib for exact path text.
pub fn py_expanduser(spec: &str) -> Result<String, String> {
    Python::attach(|py| {
        let run = || -> PyResult<String> {
            let path = py
                .import("pathlib")?
                .getattr("Path")?
                .call1((spec,))?
                .call_method0("expanduser")?;
            path.str()?.extract::<String>()
        };
        run().map_err(|e| pyerr_text(py, e))
    })
}

/// The bytes of the original module's `FIXTURE` file, read the way `from_fixture` reads it.
pub fn py_fixture_bytes() -> Result<Vec<u8>, String> {
    Python::attach(|py| {
        let run = || -> PyResult<Vec<u8>> {
            let module = py.import("verify_depot")?;
            let fixture = module.getattr("FIXTURE")?;
            let raw = fixture.call_method0("read_bytes")?;
            Ok(raw.cast::<pyo3::types::PyBytes>()?.as_bytes().to_vec())
        };
        run().map_err(|e| e.value(py).to_string())
    })
}

/// SHA-1 of a file's bytes with Python's hashlib, as `cdn._verify` hashes it.
pub fn py_sha1_file(path: &std::path::Path) -> Option<Vec<u8>> {
    Python::attach(|py| -> PyResult<Vec<u8>> {
        let kwargs = pyo3::types::PyDict::new(py);
        kwargs.set_item("mode", "rb")?;
        let handle = py
            .import("builtins")?
            .getattr("open")?
            .call((path.to_string_lossy().to_string(),), Some(&kwargs))?;
        let digest = py.import("hashlib")?.getattr("sha1")?.call0()?;
        loop {
            let chunk = handle.call_method1("read", (1usize << 20,))?;
            let bytes = chunk.cast::<pyo3::types::PyBytes>()?;
            if bytes.as_bytes().is_empty() {
                break;
            }
            digest.call_method1("update", (chunk,))?;
        }
        let _ = handle.call_method0("close");
        let raw = digest.call_method0("digest")?;
        Ok(raw.cast::<pyo3::types::PyBytes>()?.as_bytes().to_vec())
    })
    .ok()
}

fn to_py_verify(py: Python<'_>, value: &serde_json::Value) -> PyResult<Py<PyAny>> {
    match value {
        serde_json::Value::Array(items) => {
            let mut out = Vec::with_capacity(items.len());
            for item in items {
                out.push(to_py_verify(py, item)?);
            }
            Ok(pyo3::types::PyList::new(py, out)?.into_any().unbind())
        }
        serde_json::Value::Object(o) => {
            if o.len() == 2
                && let (
                    Some(serde_json::Value::String(cls)),
                    Some(serde_json::Value::Object(attrs)),
                ) = (o.get("$object"), o.get("attrs"))
                && cls == "Result"
            {
                let class = py.import("verify_depot")?.getattr("Result")?;
                let kwargs = pyo3::types::PyDict::new(py);
                for (key, item) in attrs {
                    kwargs.set_item(key, to_py_verify(py, item)?)?;
                }
                return Ok(class.call((), Some(&kwargs))?.unbind());
            }
            crate::pyconv::to_py(py, value)
        }
        other => crate::pyconv::to_py(py, other),
    }
}

pub mod support {
    use std::collections::BTreeMap;
    use std::io::Read;
    use std::path::{Path, PathBuf};
    use std::sync::OnceLock;
    const PAYLOAD_MAGIC: u32 = 0x71F6_17D0;
    const METADATA_MAGIC: u32 = 0x1F48_12BE;
    const SIGNATURE_MAGIC: u32 = 0x1B81_B817;
    const END_MAGIC: u32 = 0x32C4_15AB;
    const MAX_BYTES: u64 = 64 << 20;
    pub fn is_py_space(c: char) -> bool {
        matches!(c, '\t' | '\n' | '\u{0b}' | '\u{0c}' | '\r' | ' ' | '\u{1c}'..='\u{1f}'
        | '\u{85}' | '\u{a0}' | '\u{1680}' | '\u{2000}'..='\u{200a}'
        | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}')
    }
    pub fn key_from_hex(value: &str) -> Option<Vec<u8>> {
        let text = value.trim_matches(is_py_space);
        if text.chars().count() != 64 {
            return None;
        }
        let mut digits = String::with_capacity(64);
        for ch in text.chars() {
            if matches!(ch, ' ' | '\t' | '\n' | '\r' | '\u{0b}' | '\u{0c}') {
                continue;
            }
            if !ch.is_ascii_hexdigit() {
                return None;
            }
            digits.push(ch);
        }
        if digits.len() != 64 || !digits.len().is_multiple_of(2) {
            return None;
        }
        digits
            .as_bytes()
            .chunks(2)
            .map(|pair| {
                let hi = (pair[0] as char).to_digit(16)?;
                let lo = (pair[1] as char).to_digit(16)?;
                Some(((hi << 4) | lo) as u8)
            })
            .collect()
    }
    struct Tables {
        sbox: [u8; 256],
        inv_sbox: [u8; 256],
    }
    fn xtime(v: u8) -> u8 {
        if v & 0x80 != 0 {
            (v << 1) ^ 0x1b
        } else {
            v << 1
        }
    }
    fn gmul(mut a: u8, mut b: u8) -> u8 {
        let mut r = 0u8;
        while b != 0 {
            if b & 1 != 0 {
                r ^= a;
            }
            b >>= 1;
            a = xtime(a);
        }
        r
    }
    fn tables() -> &'static Tables {
        static TABLES: OnceLock<Tables> = OnceLock::new();
        TABLES.get_or_init(|| {
            let mut sbox = [0u8; 256];
            sbox[0] = 0x63;
            for i in 1..256u32 {
                for cand in 1..256u32 {
                    if gmul(i as u8, cand as u8) == 1 {
                        let q = cand as u8;
                        let r = |n: u32| q.rotate_left(n);
                        sbox[i as usize] = q ^ r(1) ^ r(2) ^ r(3) ^ r(4) ^ 0x63;
                        break;
                    }
                }
            }
            let mut inv_sbox = [0u8; 256];
            for (i, &v) in sbox.iter().enumerate() {
                inv_sbox[v as usize] = i as u8;
            }
            Tables { sbox, inv_sbox }
        })
    }
    fn expand_key(key: &[u8]) -> Vec<[u8; 16]> {
        const RCON: [u8; 14] = [
            0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36, 0x6c, 0xd8, 0xab, 0x4d,
        ];
        let sbox = &tables().sbox;
        let mut words: Vec<[u8; 4]> = key.as_chunks::<4>().0.to_vec();
        let sub = |x: [u8; 4]| {
            [
                sbox[x[0] as usize],
                sbox[x[1] as usize],
                sbox[x[2] as usize],
                sbox[x[3] as usize],
            ]
        };
        for i in 8..60 {
            let t = words[i - 1];
            let temp = if i % 8 == 0 {
                let s = sub([t[1], t[2], t[3], t[0]]);
                [s[0] ^ RCON[i / 8 - 1], s[1], s[2], s[3]]
            } else if i % 8 == 4 {
                sub(t)
            } else {
                t
            };
            let p = words[i - 8];
            words.push([
                p[0] ^ temp[0],
                p[1] ^ temp[1],
                p[2] ^ temp[2],
                p[3] ^ temp[3],
            ]);
        }
        (0..15)
            .map(|r| {
                let mut rk = [0u8; 16];
                for c in 0..4 {
                    rk[c * 4..c * 4 + 4].copy_from_slice(&words[r * 4 + c]);
                }
                rk
            })
            .collect()
    }
    fn inv_mix_columns(s: &mut [u8; 16]) {
        for col in 0..4 {
            let a = [s[col * 4], s[col * 4 + 1], s[col * 4 + 2], s[col * 4 + 3]];
            s[col * 4] = gmul(a[0], 14) ^ gmul(a[1], 11) ^ gmul(a[2], 13) ^ gmul(a[3], 9);
            s[col * 4 + 1] = gmul(a[0], 9) ^ gmul(a[1], 14) ^ gmul(a[2], 11) ^ gmul(a[3], 13);
            s[col * 4 + 2] = gmul(a[0], 13) ^ gmul(a[1], 9) ^ gmul(a[2], 14) ^ gmul(a[3], 11);
            s[col * 4 + 3] = gmul(a[0], 11) ^ gmul(a[1], 13) ^ gmul(a[2], 9) ^ gmul(a[3], 14);
        }
    }
    fn aes256_decrypt(data: &[u8], key: &[u8], iv: &[u8]) -> Option<Vec<u8>> {
        if key.len() != 32 || (!iv.is_empty() && iv.len() != 16) || !data.len().is_multiple_of(16) {
            return None;
        }
        let keys = expand_key(key);
        let inv_sbox = &tables().inv_sbox;
        let mut out = Vec::with_capacity(data.len());
        let mut previous: Option<&[u8]> = if iv.is_empty() { None } else { Some(iv) };
        for block in data.as_chunks::<16>().0 {
            let mut state = [0u8; 16];
            for i in 0..16 {
                state[i] = block[i] ^ keys[14][i];
            }
            for rnd in (0..14).rev() {
                let mut s = [0u8; 16];
                for i in 0..16 {
                    let src = 4 * ((i / 4 + 4 - i % 4) % 4) + i % 4;
                    s[i] = inv_sbox[state[src] as usize] ^ keys[rnd][i];
                }
                if rnd != 0 {
                    inv_mix_columns(&mut s);
                }
                state = s;
            }
            match previous {
                Some(prev) => {
                    for i in 0..16 {
                        out.push(state[i] ^ prev[i]);
                    }
                    previous = Some(block);
                }
                None => out.extend_from_slice(&state),
            }
        }
        Some(out)
    }
    fn unpad(data: &[u8]) -> Option<&[u8]> {
        let pad = *data.last()? as usize;
        if !(1..=16).contains(&pad)
            || pad > data.len()
            || !data[data.len() - pad..].iter().all(|&b| b as usize == pad)
        {
            return None;
        }
        Some(&data[..data.len() - pad])
    }
    fn base64_decode(text: &str) -> Option<Vec<u8>> {
        const ALPHABET: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        let mut map = [255u8; 256];
        for (i, &ch) in ALPHABET.iter().enumerate() {
            map[ch as usize] = i as u8;
        }
        let mut digits: Vec<u8> = Vec::new();
        for &b in text.as_bytes() {
            if b == b'=' {
                break;
            }
            let v = map[b as usize];
            if v != 255 {
                digits.push(v);
            }
        }
        if digits.len() % 4 == 1 {
            return None;
        }
        let mut out = Vec::new();
        for c in digits.chunks(4) {
            if c.len() >= 2 {
                out.push((c[0] << 2) | (c[1] >> 4));
            }
            if c.len() >= 3 {
                out.push((c[1] << 4) | (c[2] >> 2));
            }
            if c.len() == 4 {
                out.push((c[2] << 6) | c[3]);
            }
        }
        Some(out)
    }
    pub fn decrypt_filename(blob: &[u8], key: &[u8]) -> Option<String> {
        if key.len() != 32 {
            return None;
        }
        let text: String = blob
            .iter()
            .filter(|&&b| b < 128)
            .map(|&b| b as char)
            .filter(|c| !is_py_space(*c))
            .collect();
        let raw = base64_decode(&text)?;
        if raw.len() < 32 {
            return None;
        }
        let iv = aes256_decrypt(&raw[..16], key, &[])?;
        let plain = aes256_decrypt(&raw[16..], key, &iv)?;
        let unpadded = unpad(&plain)?;
        let end = unpadded
            .iter()
            .position(|&b| b == 0)
            .unwrap_or(unpadded.len());
        std::str::from_utf8(&unpadded[..end])
            .ok()
            .map(str::to_string)
    }
    enum FVal {
        Var(u128),
        Bytes(Vec<u8>),
    }
    fn varint(data: &[u8], mut at: usize) -> (i128, usize) {
        let (mut result, mut shift) = (0i128, 0u32);
        while at < data.len() && shift < 70 {
            let byte = data[at];
            at += 1;
            result |= ((byte & 0x7f) as i128) << shift;
            if byte & 0x80 == 0 {
                return (result, at);
            }
            shift += 7;
        }
        (-1, at)
    }
    fn pb_fields(data: &[u8]) -> Vec<(u64, u8, FVal)> {
        let mut out = Vec::new();
        let total = data.len();
        let mut at = 0usize;
        while at < total {
            let (key, next) = varint(data, at);
            at = next;
            if key < 0 {
                break;
            }
            let (number, wire) = ((key as u128 >> 3) as u64, (key & 7) as u8);
            if number == 0 {
                break;
            }
            match wire {
                0 => {
                    let (value, next) = varint(data, at);
                    at = next;
                    if value < 0 {
                        break;
                    }
                    out.push((number, wire, FVal::Var(value as u128)));
                }
                1 => {
                    out.push((
                        number,
                        wire,
                        FVal::Bytes(data[at..(at + 8).min(total)].to_vec()),
                    ));
                    at += 8;
                }
                2 => {
                    let (length, next) = varint(data, at);
                    at = next;
                    if length < 0 || length as u128 > (total - at) as u128 {
                        break;
                    }
                    let end = at + length as usize;
                    out.push((number, wire, FVal::Bytes(data[at..end].to_vec())));
                    at = end;
                }
                5 => {
                    out.push((
                        number,
                        wire,
                        FVal::Bytes(data[at..(at + 4).min(total)].to_vec()),
                    ));
                    at += 4;
                }
                _ => break,
            }
        }
        out
    }
    fn sections(data: &[u8]) -> Vec<(u32, Vec<u8>)> {
        let mut out = Vec::new();
        let mut at = 0usize;
        let total = data.len();
        while at + 8 <= total {
            let magic = u32::from_le_bytes([data[at], data[at + 1], data[at + 2], data[at + 3]]);
            let length =
                u32::from_le_bytes([data[at + 4], data[at + 5], data[at + 6], data[at + 7]])
                    as usize;
            at += 8;
            if magic == END_MAGIC {
                break;
            }
            if length > total - at {
                break;
            }
            if matches!(magic, PAYLOAD_MAGIC | METADATA_MAGIC | SIGNATURE_MAGIC) {
                out.push((magic, data[at..at + length].to_vec()));
            }
            at += length;
        }
        out
    }
    fn unwrap_zip(raw: &[u8]) -> Option<Vec<u8>> {
        let mut archive = zip::ZipArchive::new(std::io::Cursor::new(raw)).ok()?;
        let mut names: Vec<String> = Vec::new();
        for name in archive.file_names() {
            let name = name.ok()?.into_owned();
            if !name.ends_with('/') {
                names.push(name);
            }
        }
        names.sort_by(|a, b| {
            let am = a.to_lowercase().ends_with(".manifest");
            let bm = b.to_lowercase().ends_with(".manifest");
            (!am).cmp(&!bm).then_with(|| a.cmp(b))
        });
        let mut file = archive.by_name(names.first()?).ok()?;
        let mut out = Vec::new();
        file.read_to_end(&mut out).ok()?;
        Some(out)
    }
    #[derive(Clone)]
    pub struct Info {
        pub depot_id: u128,
        pub manifest_id: u128,
        pub files_encrypted: bool,
    }
    fn read_varint10(data: &[u8], mut at: usize) -> (i128, usize) {
        let (mut value, mut shift) = (0i128, 0u32);
        for _ in 0..10 {
            if at >= data.len() {
                return (-1, at);
            }
            let byte = data[at];
            at += 1;
            value |= ((byte & 0x7f) as i128) << shift;
            if byte & 0x80 == 0 {
                return (value, at);
            }
            shift += 7;
        }
        (-1, at)
    }
    fn parse_metadata(meta: &[u8]) -> Option<Info> {
        let mut info = Info {
            depot_id: 0,
            manifest_id: 0,
            files_encrypted: false,
        };
        let mut at = 0usize;
        while at < meta.len() {
            let (tag, next) = read_varint10(meta, at);
            at = next;
            if tag < 0 {
                return None;
            }
            let (field, wire) = (tag >> 3, tag & 7);
            if wire == 0 {
                let (value, next) = read_varint10(meta, at);
                at = next;
                if value < 0 {
                    return None;
                }
                match field {
                    1 => info.depot_id = value as u128,
                    2 => info.manifest_id = value as u128,
                    4 => info.files_encrypted = value != 0,
                    _ => {}
                }
            } else {
                let skipped: i128 = match wire {
                    1 => at as i128 + 8,
                    5 => at as i128 + 4,
                    2 => {
                        let (length, next) = read_varint10(meta, at);
                        if length < 0 {
                            -1
                        } else {
                            next as i128 + length
                        }
                    }
                    _ => -1,
                };
                if skipped < 0 {
                    return None;
                }
                at = skipped as usize;
            }
        }
        Some(info)
    }
    fn metadata_of(data: &[u8]) -> Option<Info> {
        for (magic, payload) in sections(data) {
            if magic != METADATA_MAGIC {
                continue;
            }
            return parse_metadata(&payload);
        }
        None
    }
    fn read_from_bytes(raw: &[u8]) -> Option<Info> {
        if raw.len() < 8 {
            return None;
        }
        let owned;
        let data: &[u8] = if raw.starts_with(b"PK") {
            owned = unwrap_zip(raw)?;
            &owned
        } else {
            raw
        };
        metadata_of(data)
    }
    pub fn read_manifest_file(path: &Path) -> Option<Info> {
        let meta = std::fs::metadata(path).ok()?;
        if !meta.is_file() {
            return None;
        }
        let mut file = std::fs::File::open(path).ok()?;
        let mut raw = Vec::new();
        file.by_ref().take(MAX_BYTES).read_to_end(&mut raw).ok()?;
        if raw.len() < 8 {
            return None;
        }
        if raw.starts_with(b"PK") {
            raw = unwrap_zip(&raw)?;
            if raw.len() < 8 {
                return None;
            }
        }
        metadata_of(&raw)
    }
    #[derive(Clone)]
    pub struct Entry {
        pub size: u128,
        pub sha: Vec<u8>,
    }
    fn read_payload(
        payload: &[u8],
        key: Option<&[u8]>,
        encrypted: bool,
    ) -> Result<BTreeMap<String, Entry>, String> {
        let mut entries = BTreeMap::new();
        for (number, wire, value) in pb_fields(payload) {
            if number != 1 || wire != 2 {
                continue;
            }
            let FVal::Bytes(sub) = value else {
                continue;
            };
            let (mut name, mut size, mut flags, mut sha, mut link) =
                (String::new(), 0u128, 0u128, Vec::new(), String::new());
            let mut unreadable = false;
            for (num, w, val) in pb_fields(&sub) {
                match (num, w, val) {
                    (1, 2, FVal::Bytes(v)) if encrypted => {
                        match decrypt_filename(&v, key.unwrap_or(&[])) {
                            Some(plain) => name = plain,
                            None => {
                                unreadable = true;
                                break;
                            }
                        }
                    }
                    (1, 2, FVal::Bytes(v)) => name = String::from_utf8_lossy(&v).into_owned(),
                    (2, 0, FVal::Var(v)) => size = v,
                    (3, 0, FVal::Var(v)) => flags = v,
                    (5, 2, FVal::Bytes(v)) => sha = v,
                    (7, 2, FVal::Bytes(v)) => link = String::from_utf8_lossy(&v).into_owned(),
                    _ => {}
                }
            }
            if unreadable {
                continue;
            }
            let name = name.replace('\\', "/");
            let name = name.trim_start_matches('/');
            if name.is_empty() || name.ends_with('/') || flags & 0x800 != 0 {
                continue;
            }
            if !link.is_empty() {
                return Err("AttributeError: module 'log' has no attribute 'debug'".to_string());
            }
            entries.insert(name.to_string(), Entry { size, sha });
        }
        Ok(entries)
    }
    pub fn parse_manifest(
        raw: &[u8],
        key_hex: &str,
    ) -> Result<(BTreeMap<String, Entry>, String), String> {
        let key = key_from_hex(key_hex);
        if raw.is_empty() {
            return Ok((BTreeMap::new(), "no manifest bytes".into()));
        }
        let has = raw.starts_with(b"PK") || sections(raw).iter().any(|(m, _)| *m == PAYLOAD_MAGIC);
        if !has {
            return Ok((BTreeMap::new(), "these bytes are not a manifest".into()));
        }
        let owned;
        let data: &[u8] = if raw.starts_with(b"PK") {
            match unwrap_zip(raw) {
                Some(inner) if !inner.is_empty() => {
                    owned = inner;
                    &owned
                }
                _ => {
                    return Ok((
                        BTreeMap::new(),
                        "the zipped manifest could not be opened".into(),
                    ));
                }
            }
        } else {
            raw
        };
        let mut payload: Vec<u8> = Vec::new();
        for (magic, body) in sections(data) {
            if magic == PAYLOAD_MAGIC {
                payload = body;
                break;
            }
        }
        if payload.is_empty() {
            return Ok((BTreeMap::new(), "the manifest holds no file listing".into()));
        }
        if let Some(info) = read_from_bytes(data) {
            let entries = read_payload(&payload, key.as_deref(), info.files_encrypted)?;
            if !entries.is_empty() {
                return Ok((entries, "manifest".into()));
            }
            if info.files_encrypted {
                return Ok((BTreeMap::new(), "the manifest says filenames are encrypted and none of them decoded; the depot key may be wrong".into()));
            }
            return Ok((
                BTreeMap::new(),
                "no files listed; the manifest may be malformed".into(),
            ));
        }
        for encrypted in [false, true] {
            let entries = read_payload(&payload, key.as_deref(), encrypted)?;
            if !entries.is_empty() {
                return Ok((entries, "manifest".into()));
            }
        }
        Ok((
            BTreeMap::new(),
            "no files listed; the key may be wrong".into(),
        ))
    }
    fn sha_is_placeholder(sha: &[u8]) -> bool {
        sha.is_empty() || sha.iter().all(|&b| b == 0)
    }
    pub fn census_entry(target: &Path, entry: &Entry, verify: bool) -> &'static str {
        if entry.size == 0 {
            let placeholder = sha_is_placeholder(&entry.sha);
            if let Ok(meta) = std::fs::metadata(target) {
                if meta.is_dir() {
                    return "ok";
                }
                if meta.is_file() && meta.len() == 0 {
                    if !verify || placeholder {
                        return "ok";
                    }
                    return if verify_file(target, entry) {
                        "ok"
                    } else {
                        "wrong"
                    };
                }
                if placeholder && target.parent().is_some_and(|p| p.is_dir()) {
                    return "empty-absent";
                }
                return "missing";
            }
            if placeholder && target.parent().is_some_and(|p| p.is_dir()) {
                return "empty-absent";
            }
            return "missing";
        }
        match std::fs::metadata(target) {
            Ok(meta) => {
                if !meta.is_file() || meta.len() as u128 != entry.size {
                    return "missing";
                }
            }
            Err(_) => return "missing",
        }
        if !verify {
            return "ok";
        }
        if verify_file(target, entry) {
            "ok"
        } else {
            "wrong"
        }
    }
    fn verify_file(target: &Path, entry: &Entry) -> bool {
        match std::fs::metadata(target) {
            Ok(meta) if meta.is_file() && meta.len() as u128 == entry.size => {}
            _ => return false,
        }
        if entry.sha.is_empty() {
            return false;
        }
        match crate::py_sha1_file(target) {
            Some(digest) => digest == entry.sha,
            None => false,
        }
    }
    pub fn from_manifest_name(name: &str) -> Option<(i64, i64)> {
        let base = name.replace('\\', "/");
        let base = base.rsplit('/').next().unwrap_or("");
        let trimmed = base.trim_end_matches(is_py_space);
        if trimmed.chars().count() < 9 {
            return None;
        }
        let suffix: String = trimmed
            .chars()
            .rev()
            .take(9)
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect();
        if !suffix.eq_ignore_ascii_case(".manifest") {
            return None;
        }
        let stem: String = trimmed.chars().take(trimmed.chars().count() - 9).collect();
        let (prefix, manifest_s) = stem.rsplit_once('_')?;
        let digits = |s: &str| !s.is_empty() && s.chars().all(|c| c.is_ascii_digit());
        if !digits(manifest_s) {
            return None;
        }
        let depot_s: String = prefix
            .chars()
            .rev()
            .take_while(|c| c.is_ascii_digit())
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect();
        if depot_s.is_empty() {
            return None;
        }
        Some((depot_s.parse().ok()?, manifest_s.parse().ok()?))
    }
    pub struct Package {
        pub lua: Option<PathBuf>,
        pub manifests: BTreeMap<i64, PathBuf>,
        pub notes: Vec<String>,
        pub workdir: Option<PathBuf>,
        pub appid: i64,
    }
    impl Package {
        fn new() -> Self {
            Package {
                lua: None,
                manifests: BTreeMap::new(),
                notes: Vec::new(),
                workdir: None,
                appid: 0,
            }
        }
        pub fn release(&mut self) {
            if let Some(dir) = self.workdir.take() {
                let _ = std::fs::remove_dir_all(&dir);
            }
        }
        pub fn depot_manifests(&mut self) -> BTreeMap<i64, u128> {
            let mut out = BTreeMap::new();
            for (&depot, path) in &self.manifests {
                let name = path
                    .file_name()
                    .map(|n| n.to_string_lossy().into_owned())
                    .unwrap_or_default();
                match read_manifest_file(path) {
                    None => self.notes.push(format!(
                        "{name} does not parse; it cannot be checked against its name"
                    )),
                    Some(info) => {
                        if info.depot_id != depot as i128 as u128 || info.manifest_id == 0 {
                            self.notes.push(format!(
                                "{name} claims depot {} manifest {}; not using it",
                                info.depot_id, info.manifest_id
                            ));
                        } else {
                            out.insert(depot, info.manifest_id);
                        }
                    }
                }
            }
            out
        }
    }
    pub fn path_name(path: &Path) -> String {
        path.file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_default()
    }
    fn glob_ext(root: &Path, ext: &str) -> Vec<PathBuf> {
        let mut out = Vec::new();
        if let Ok(entries) = std::fs::read_dir(root) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().into_owned();
                if name.to_lowercase().ends_with(ext) {
                    out.push(entry.path());
                }
            }
        }
        out.sort_by_key(|p| p.to_string_lossy().to_lowercase());
        out
    }
    fn collect(root: &Path, prefer: Option<PathBuf>) -> Package {
        let mut package = Package::new();
        let found = glob_ext(root, ".lua");
        package.lua = prefer.or_else(|| found.first().cloned());
        for path in glob_ext(root, ".manifest") {
            let name = path_name(&path);
            let Some((depot, manifest_id)) = from_manifest_name(&name) else {
                package
                    .notes
                    .push(format!("{name} is not named <depot>_<manifest>.manifest"));
                continue;
            };
            package.manifests.insert(depot, path);
            package
                .notes
                .push(format!("sidecar {depot}_{manifest_id} ({manifest_id})"));
        }
        if let Some(lua) = &package.lua
            && let Some(stem) = lua.file_stem().and_then(|s| s.to_str())
            && !stem.is_empty()
            && stem.chars().all(|c| c.is_ascii_digit())
            && let Ok(v) = stem.parse::<i64>()
        {
            package.appid = v;
        }
        package
    }
    static TMP_COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    fn unpack_local_zip(source: &Path) -> Option<Package> {
        let mut archive = zip::ZipArchive::new(std::fs::File::open(source).ok()?).ok()?;
        let root = std::env::temp_dir().join(format!(
            "zaku-local-{}-{}",
            std::process::id(),
            TMP_COUNTER.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
        ));
        let _ = std::fs::create_dir_all(&root);
        for i in 0..archive.len() {
            let mut member = match archive.by_index(i) {
                Ok(m) => m,
                Err(_) => {
                    let _ = std::fs::remove_dir_all(&root);
                    return None;
                }
            };
            let name = member.name().ok()?.into_owned().replace('\\', "/");
            if name.starts_with('/') || name.contains("/../") || name.split('/').any(|p| p == "..")
            {
                let _ = std::fs::remove_dir_all(&root);
                return None;
            }
            let target = root.join(&name);
            if name.ends_with('/') {
                let _ = std::fs::create_dir_all(&target);
                continue;
            }
            if let Some(parent) = target.parent() {
                let _ = std::fs::create_dir_all(parent);
            }
            let mut data = Vec::new();
            if member.read_to_end(&mut data).is_err() || std::fs::write(&target, &data).is_err() {
                let _ = std::fs::remove_dir_all(&root);
                return None;
            }
        }
        let mut package = collect(&root, None);
        package.workdir = Some(root);
        Some(package)
    }
    pub fn local_fetch(source_display: &str, appid: i64) -> Option<Package> {
        let display =
            crate::py_expanduser(source_display).unwrap_or_else(|_| source_display.to_string());
        let source = PathBuf::from(&display);
        if !source.exists() {
            return None;
        }
        let is_zip =
            source.is_file() && zip::ZipArchive::new(std::fs::File::open(&source).ok()?).is_ok();
        let mut package = if is_zip {
            unpack_local_zip(&source)?
        } else if source.is_dir() {
            collect(&source, None)
        } else if source
            .extension()
            .and_then(|e| e.to_str())
            .is_some_and(|e| e.eq_ignore_ascii_case("lua"))
        {
            let parent = source
                .parent()
                .filter(|p| !p.as_os_str().is_empty())
                .unwrap_or(Path::new("."));
            collect(parent, Some(source.clone()))
        } else if from_manifest_name(&path_name(&source)).is_some() {
            let parent = source
                .parent()
                .filter(|p| !p.as_os_str().is_empty())
                .unwrap_or(Path::new("."));
            let mut pkg = collect(parent, None);
            let (depot, _) = from_manifest_name(&path_name(&source))?;
            pkg.manifests.insert(depot, source.clone());
            pkg
        } else {
            return None;
        };
        if package.appid == 0 {
            package.appid = appid;
        }
        Some(package)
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
    pub fn lua_keys(text: &str, appid: i64) -> BTreeMap<i64, String> {
        let stripped = strip_comments(text);
        let chars: Vec<char> = stripped.chars().collect();
        let mut keys = BTreeMap::new();
        let mut plan_appid = appid as i128;
        let mut i = 0usize;
        while i < chars.len() {
            if chars[i].is_ascii_alphabetic() || chars[i] == '_' {
                let start = i;
                i += 1;
                while i < chars.len() && (chars[i].is_ascii_alphanumeric() || chars[i] == '_') {
                    i += 1;
                }
                let name: String = chars[start..i].iter().collect();
                let mut j = i;
                while j < chars.len() && chars[j].is_whitespace() {
                    j += 1;
                }
                if j < chars.len() && chars[j] == '(' {
                    j += 1;
                    let arg_start = j;
                    while j < chars.len() && chars[j] != '(' && chars[j] != ')' {
                        j += 1;
                    }
                    if j < chars.len() && chars[j] == ')' && name == "addappid" {
                        let args_raw: String = chars[arg_start..j].iter().collect();
                        let args = split_args(&args_raw);
                        let numbers: Vec<i128> = args
                            .iter()
                            .filter(|a| arg_is_number(a))
                            .map(arg_as_int)
                            .collect();
                        if numbers.is_empty() {
                            i = j + 1;
                            continue;
                        }
                        let depot = numbers[0];
                        if plan_appid == 0 {
                            plan_appid = depot;
                        }
                        if depot != plan_appid {
                            let hexarg = args.iter().find_map(|a| match a {
                                Arg::S(s) if s.chars().count() == 64 => Some(s.clone()),
                                _ => None,
                            });
                            if let (Some(hex), Ok(depot64)) = (hexarg, i64::try_from(depot)) {
                                keys.insert(depot64, hex);
                            }
                        }
                        i = j + 1;
                        continue;
                    }
                    if j < chars.len() && chars[j] == ')' {
                        i = j + 1;
                        continue;
                    }
                }
                continue;
            }
            i += 1;
        }
        keys
    }
    pub fn lua_text_of(lua: &Option<PathBuf>) -> String {
        let Some(path) = lua else {
            return String::new();
        };
        match std::fs::read(path) {
            Ok(bytes) => String::from_utf8_lossy(&bytes).into_owned(),
            Err(_) => String::new(),
        }
    }

    pub fn fixture_bytes() -> Result<Vec<u8>, String> {
        crate::py_fixture_bytes()
    }
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::check_depot_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::report_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::from_package_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::from_fixture_py, m)?)?;
    Ok(())
}
