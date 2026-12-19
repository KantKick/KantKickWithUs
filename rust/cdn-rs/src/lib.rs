//! Python bindings for `cdn.py`: generated from the signatures in `port.rs` by rust-anything.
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

        const ORIGINAL_PACKAGES: &[&str] = &["cdn"];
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
    const ORIGINAL_PACKAGES: &[&str] = &["cdn"];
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
        if obj.is_none() {
            Ok(String::new())
        } else {
            one(obj, "key_hex")
        }
    }

    pub fn one_url(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "url")
    }

    pub fn one_value(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        if obj.is_none() {
            Ok(String::new())
        } else {
            one(obj, "value")
        }
    }

    pub fn optional_value(obj: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
        optional(obj, "value")
    }
}

fn decompress_inner(data: Bound<'_, PyAny>) -> Result<Vec<u8>, String> {
    let data: Vec<u8> = crate::pyconv::FromPy::from_py(&data)?;
    let out = port::decompress(data)?;
    Ok(out)
}

/// `decompress`.
#[pyfunction]
#[pyo3(name = "decompress", signature = (data))]
fn decompress_py(py: Python<'_>, data: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    decompress_inner(data)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn aes_decrypt_inner(
    data: Bound<'_, PyAny>,
    key: Bound<'_, PyAny>,
    iv: Option<Bound<'_, PyAny>>,
) -> Result<Option<Vec<u8>>, String> {
    let data: Vec<u8> = crate::pyconv::FromPy::from_py(&data)?;
    let key: Vec<u8> = crate::pyconv::FromPy::from_py(&key)?;
    let iv: Option<Vec<u8>> = match &iv {
        None => None,
        Some(v) if v.is_none() => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::aes_decrypt(data, key, iv)?;
    Ok(out)
}

/// `aes_decrypt`.
#[pyfunction]
#[pyo3(name = "aes_decrypt", signature = (data, key, iv=None))]
fn aes_decrypt_py(
    py: Python<'_>,
    data: Bound<'_, PyAny>,
    key: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::pyconv::given)] iv: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    aes_decrypt_inner(data, key, iv)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn unpad_inner(data: Bound<'_, PyAny>) -> Result<Option<Vec<u8>>, String> {
    let data: Vec<u8> = crate::pyconv::FromPy::from_py(&data)?;
    let out = port::unpad(data)?;
    Ok(out)
}

/// `unpad`.
#[pyfunction]
#[pyo3(name = "unpad", signature = (data))]
fn unpad_py(py: Python<'_>, data: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    unpad_inner(data)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn key_from_hex_inner(value: String) -> Result<Option<Vec<u8>>, String> {
    let out = port::key_from_hex(value)?;
    Ok(out)
}

/// `key_from_hex`.
#[pyfunction]
#[pyo3(name = "key_from_hex", signature = (value))]
fn key_from_hex_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_value)] value: String,
) -> PyResult<Py<PyAny>> {
    key_from_hex_inner(value)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn decrypt_filename_inner(
    blob: Bound<'_, PyAny>,
    key: Bound<'_, PyAny>,
) -> Result<Option<String>, String> {
    let blob: Vec<u8> = crate::pyconv::FromPy::from_py(&blob)?;
    let key: Vec<u8> = crate::pyconv::FromPy::from_py(&key)?;
    let out = port::decrypt_filename(blob, key)?;
    Ok(out)
}

/// `decrypt_filename`.
#[pyfunction]
#[pyo3(name = "decrypt_filename", signature = (blob, key))]
fn decrypt_filename_py(blob: Bound<'_, PyAny>, key: Bound<'_, PyAny>) -> PyResult<Option<String>> {
    decrypt_filename_inner(blob, key).map_err(crate::error)
}

fn parse_retry_after_inner(value: Option<String>, cap: Option<i64>) -> Result<i64, String> {
    let out = port::parse_retry_after(value, cap)?;
    Ok(out)
}

/// `parse_retry_after`.
#[pyfunction]
#[pyo3(name = "parse_retry_after", signature = (value, cap=None))]
fn parse_retry_after_py(
    #[pyo3(from_py_with = crate::py_str::optional_value)] value: Option<String>,
    cap: Option<i64>,
) -> PyResult<i64> {
    parse_retry_after_inner(value, cap).map_err(crate::error)
}

fn http_get_inner(
    url: String,
    timeout: Option<i64>,
    headers: Option<Bound<'_, PyAny>>,
    retry_after: bool,
) -> Result<Option<Vec<u8>>, String> {
    let headers: Option<serde_json::Value> = match &headers {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::http_get(url, timeout, headers, retry_after)?;
    Ok(out)
}

/// `http_get`.
#[pyfunction]
#[pyo3(name = "http_get", signature = (url, timeout=None, headers=None, retry_after=None))]
fn http_get_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_url)] url: String,
    timeout: Option<i64>,
    headers: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] retry_after: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    let retry_after = match &retry_after {
        None => false,
        Some(v) => v.is_truthy()?,
    };
    http_get_inner(url, timeout, headers, retry_after)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn cache_dir_inner(out: Bound<'_, PyAny>) -> Result<std::path::PathBuf, String> {
    let out: serde_json::Value = crate::pyconv::FromPy::from_py(&out)?;
    let out = port::cache_dir(out)?;
    Ok(out)
}

/// `cache_dir`.
#[pyfunction]
#[pyo3(name = "cache_dir", signature = (out))]
fn cache_dir_py(py: Python<'_>, out: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    cache_dir_inner(out)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn manifest_name_inner(depot_id: i64, manifest_id: i64) -> Result<String, String> {
    let out = port::manifest_name(depot_id, manifest_id)?;
    Ok(out)
}

/// `manifest_name`.
#[pyfunction]
#[pyo3(name = "manifest_name", signature = (depot_id, manifest_id))]
fn manifest_name_py(depot_id: i64, manifest_id: i64) -> PyResult<String> {
    manifest_name_inner(depot_id, manifest_id).map_err(crate::error)
}

fn has_magic_inner(raw: Bound<'_, PyAny>) -> Result<bool, String> {
    let raw: Vec<u8> = crate::pyconv::FromPy::from_py(&raw)?;
    let out = port::has_magic(raw)?;
    Ok(out)
}

/// `has_magic`.
#[pyfunction]
#[pyo3(name = "has_magic", signature = (raw))]
fn has_magic_py(raw: Bound<'_, PyAny>) -> PyResult<bool> {
    has_magic_inner(raw).map_err(crate::error)
}

fn cached_manifest_inner(
    out: Bound<'_, PyAny>,
    depot_id: i64,
    manifest_id: i64,
) -> Result<Option<Vec<u8>>, String> {
    let out: serde_json::Value = crate::pyconv::FromPy::from_py(&out)?;
    let out = port::cached_manifest(out, depot_id, manifest_id)?;
    Ok(out)
}

/// `cached_manifest`.
#[pyfunction]
#[pyo3(name = "cached_manifest", signature = (out, depot_id, manifest_id))]
fn cached_manifest_py(
    py: Python<'_>,
    out: Bound<'_, PyAny>,
    depot_id: i64,
    manifest_id: i64,
) -> PyResult<Py<PyAny>> {
    cached_manifest_inner(out, depot_id, manifest_id)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn cache_manifest_inner(
    out: Bound<'_, PyAny>,
    depot_id: i64,
    manifest_id: i64,
    raw: Bound<'_, PyAny>,
) -> Result<Option<std::path::PathBuf>, String> {
    let out: serde_json::Value = crate::pyconv::FromPy::from_py(&out)?;
    let raw: Vec<u8> = crate::pyconv::FromPy::from_py(&raw)?;
    let out = port::cache_manifest(out, depot_id, manifest_id, raw)?;
    Ok(out)
}

/// `cache_manifest`.
#[pyfunction]
#[pyo3(name = "cache_manifest", signature = (out, depot_id, manifest_id, raw))]
fn cache_manifest_py(
    py: Python<'_>,
    out: Bound<'_, PyAny>,
    depot_id: i64,
    manifest_id: i64,
    raw: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    cache_manifest_inner(out, depot_id, manifest_id, raw)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn fetch_manifest_inner(
    py: Python<'_>,
    depot_id: i64,
    manifest_id: i64,
    out: Bound<'_, PyAny>,
    mirrors: Option<Bound<'_, PyAny>>,
    cache: bool,
    outcome: Option<Bound<'_, PyAny>>,
    app_id: i64,
) -> Result<Py<PyAny>, String> {
    let out: serde_json::Value = crate::pyconv::FromPy::from_py(&out)?;
    let mirrors: Option<Vec<String>> = match &mirrors {
        None => None,
        Some(v) => Some(
            crate::pyconv::FromPy::from_py(v).map_err(|e| crate::pyconv::argument("mirrors", e))?,
        ),
    };
    let mut outcome: Option<Vec<String>> = match &outcome {
        None => None,
        Some(v) => Some(
            crate::pyconv::FromPy::from_py(v).map_err(|e| crate::pyconv::argument("outcome", e))?,
        ),
    };
    let (ret, failure): (Py<PyAny>, Option<String>) = match port::fetch_manifest(
        depot_id,
        manifest_id,
        out,
        mirrors,
        cache,
        &mut outcome,
        app_id,
    ) {
        Ok(out_) => (
            crate::pyconv::ToPy::into_py(out_, py).map_err(|e| e.to_string())?,
            None,
        ),
        Err(e) => (py.None(), Some(e)),
    };
    let after: Vec<Py<PyAny>> =
        vec![crate::pyconv::ToPy::into_py(outcome, py).map_err(|e| e.to_string())?];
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
        pyo3::types::PyString::new(py, "").into_any().unbind(),
        exception,
    ];
    pyo3::types::PyTuple::new(py, items)
        .map(|t| t.into_any().unbind())
        .map_err(|e| e.to_string())
}

/// `fetch_manifest`.
#[pyfunction]
#[pyo3(name = "fetch_manifest", signature = (depot_id, manifest_id, out=None, mirrors=None, cache=None, outcome=None, app_id=0))]
fn fetch_manifest_py(
    py: Python<'_>,
    depot_id: i64,
    manifest_id: i64,
    out: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] mirrors: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] cache: Option<Bound<'_, PyAny>>,
    outcome: Option<Bound<'_, PyAny>>,
    app_id: i64,
) -> PyResult<Py<PyAny>> {
    let out = match out {
        Some(out) => out,
        None => pyo3::types::PyString::new(py, "").into_any(),
    };
    let cache = match &cache {
        None => true,
        Some(v) => v.is_truthy()?,
    };
    fetch_manifest_inner(
        py,
        depot_id,
        manifest_id,
        out,
        mirrors,
        cache,
        outcome,
        app_id,
    )
    .map_err(crate::error)
}

fn parse_manifest_inner(
    raw: Bound<'_, PyAny>,
    key_hex: String,
) -> Result<crate::port::ManifestScan, String> {
    let raw: Vec<u8> = crate::pyconv::FromPy::from_py(&raw)?;
    let out = port::parse_manifest(raw, key_hex)?;
    Ok(out)
}

/// `parse_manifest`.
#[pyfunction]
#[pyo3(name = "parse_manifest", signature = (raw, key_hex=String::from("")))]
fn parse_manifest_py(
    py: Python<'_>,
    raw: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_key_hex)] key_hex: String,
) -> PyResult<Py<PyAny>> {
    let out = parse_manifest_inner(raw, key_hex).map_err(crate::error)?;
    #[cfg(feature = "python-module")]
    {
        crate::pyconv::ToPy::into_py(out, py)
    }
    #[cfg(not(feature = "python-module"))]
    {
        let _ = py;
        crate::pyconv::ToPy::into_py(out.to_value(), py)
    }
}

fn census_entry_inner(
    target: Bound<'_, PyAny>,
    entry: Bound<'_, PyAny>,
    verify: bool,
) -> Result<String, String> {
    let target: std::path::PathBuf = crate::pyconv::FromPy::from_py(&target)?;
    let entry: serde_json::Value = crate::pyconv::FromPy::from_py(&entry)?;
    let out = port::census_entry(target, entry, verify)?;
    Ok(out)
}

/// `census_entry`.
#[pyfunction]
#[pyo3(name = "census_entry", signature = (target, entry, verify=None))]
fn census_entry_py(
    target: Bound<'_, PyAny>,
    entry: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::pyconv::given)] verify: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    let verify = match &verify {
        None => true,
        Some(v) => v.is_truthy()?,
    };
    census_entry_inner(target, entry, verify).map_err(crate::error)
}

fn tally_inner(
    depot_id: i64,
    manifest_id: i64,
    key_hex: String,
    dest: Bound<'_, PyAny>,
    out: Bound<'_, PyAny>,
    verify: bool,
) -> Result<serde_json::Value, String> {
    let dest: serde_json::Value = crate::pyconv::FromPy::from_py(&dest)?;
    let out: serde_json::Value = crate::pyconv::FromPy::from_py(&out)?;
    let out = port::tally(depot_id, manifest_id, key_hex, dest, out, verify)?;
    Ok(out)
}

/// `tally`.
#[pyfunction]
#[pyo3(name = "tally", signature = (depot_id, manifest_id, key_hex, dest, out=None, verify=None))]
fn tally_py(
    py: Python<'_>,
    depot_id: i64,
    manifest_id: i64,
    #[pyo3(from_py_with = crate::py_str::one_key_hex)] key_hex: String,
    dest: Bound<'_, PyAny>,
    out: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::pyconv::given)] verify: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    let out = match out {
        Some(out) => out,
        None => pyo3::types::PyString::new(py, "").into_any(),
    };
    let verify = match &verify {
        None => true,
        Some(v) => v.is_truthy()?,
    };
    tally_inner(depot_id, manifest_id, key_hex, dest, out, verify)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn inspect_inner(
    depot_id: i64,
    manifest_id: i64,
    key_hex: String,
    out: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let out: serde_json::Value = crate::pyconv::FromPy::from_py(&out)?;
    let out = port::inspect(depot_id, manifest_id, key_hex, out)?;
    Ok(out)
}

/// `inspect`.
#[pyfunction]
#[pyo3(name = "inspect", signature = (depot_id, manifest_id, key_hex=String::from(""), out=None))]
fn inspect_py(
    py: Python<'_>,
    depot_id: i64,
    manifest_id: i64,
    #[pyo3(from_py_with = crate::py_str::one_key_hex)] key_hex: String,
    #[pyo3(from_py_with = crate::pyconv::given)] out: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    let out = match out {
        Some(out) => out,
        None => pyo3::types::PyString::new(py, "").into_any(),
    };
    inspect_inner(depot_id, manifest_id, key_hex, out)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::decompress_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::aes_decrypt_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::unpad_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::key_from_hex_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::decrypt_filename_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::parse_retry_after_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::http_get_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::cache_dir_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::manifest_name_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::has_magic_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::cached_manifest_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::cache_manifest_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::fetch_manifest_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::parse_manifest_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::census_entry_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::tally_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::inspect_py, m)?)?;
    Ok(())
}
