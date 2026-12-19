//! Python bindings for `filesyard_upload.py`: generated from the signatures in `port.rs` by rust-anything.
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

        const ORIGINAL_PACKAGES: &[&str] = &["filesyard_upload"];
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
    const ORIGINAL_PACKAGES: &[&str] = &["filesyard_upload"];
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

fn default_timeout_api() -> Py<PyAny> {
    Python::attach(|py| pyo3::types::PyInt::new(py, 60).into_any().unbind())
}

fn default_json_api() -> Py<PyAny> {
    Python::attach(|py| {
        pyo3::types::PyBool::new(py, false)
            .to_owned()
            .into_any()
            .unbind()
    })
}

fn default_timeout_put() -> Py<PyAny> {
    Python::attach(|py| pyo3::types::PyInt::new(py, 600).into_any().unbind())
}

fn api_inner(
    py: Python<'_>,
    method: Bound<'_, PyAny>,
    path: Bound<'_, PyAny>,
    key: Bound<'_, PyAny>,
    data: Option<Bound<'_, PyAny>>,
    timeout: Py<PyAny>,
    json_body: Py<PyAny>,
) -> Result<serde_json::Value, String> {
    let method: serde_json::Value = crate::pyconv::FromPy::from_py(&method)?;
    let path: serde_json::Value = crate::pyconv::FromPy::from_py(&path)?;
    let key: serde_json::Value = crate::pyconv::FromPy::from_py(&key)?;
    let data: Option<serde_json::Value> = match &data {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let timeout: serde_json::Value = crate::pyconv::FromPy::from_py(timeout.bind(py))?;
    let json_body: serde_json::Value = crate::pyconv::FromPy::from_py(json_body.bind(py))?;
    let out = port::api(method, path, key, data, timeout, json_body)?;
    Ok(out)
}

/// `api`.
#[pyfunction]
#[pyo3(name = "api", signature = (method, path, key, data=None, timeout=default_timeout_api(), json_body=default_json_api()))]
fn api_py(
    py: Python<'_>,
    method: Bound<'_, PyAny>,
    path: Bound<'_, PyAny>,
    key: Bound<'_, PyAny>,
    data: Option<Bound<'_, PyAny>>,
    timeout: Py<PyAny>,
    json_body: Py<PyAny>,
) -> PyResult<Py<PyAny>> {
    api_inner(py, method, path, key, data, timeout, json_body)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn checked_url_inner(url: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let url: serde_json::Value = crate::pyconv::FromPy::from_py(&url)?;
    let out = port::checked_url(url)?;
    Ok(out)
}

/// `checked_url`.
#[pyfunction]
#[pyo3(name = "checked_url", signature = (url))]
fn checked_url_py(py: Python<'_>, url: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    checked_url_inner(url)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn put_part_inner(
    py: Python<'_>,
    url: Bound<'_, PyAny>,
    data: Bound<'_, PyAny>,
    timeout: Py<PyAny>,
) -> Result<serde_json::Value, String> {
    let url: serde_json::Value = crate::pyconv::FromPy::from_py(&url)?;
    let data: serde_json::Value = crate::pyconv::FromPy::from_py(&data)?;
    let timeout: serde_json::Value = crate::pyconv::FromPy::from_py(timeout.bind(py))?;
    let out = port::put_part(url, data, timeout)?;
    Ok(out)
}

/// `put_part`.
#[pyfunction]
#[pyo3(name = "put_part", signature = (url, data, timeout=default_timeout_put()))]
fn put_part_py(
    py: Python<'_>,
    url: Bound<'_, PyAny>,
    data: Bound<'_, PyAny>,
    timeout: Py<PyAny>,
) -> PyResult<Py<PyAny>> {
    put_part_inner(py, url, data, timeout)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn md5_hex_inner(etag: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let etag: serde_json::Value = crate::pyconv::FromPy::from_py(&etag)?;
    let out = port::md5_hex(etag)?;
    Ok(out)
}

/// `md5_hex`.
#[pyfunction]
#[pyo3(name = "md5_hex", signature = (etag))]
fn md5_hex_py(py: Python<'_>, etag: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    md5_hex_inner(etag)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn human_inner(n: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let n: serde_json::Value = crate::pyconv::FromPy::from_py(&n)?;
    let out = port::human(n)?;
    Ok(out)
}

/// `human`.
#[pyfunction]
#[pyo3(name = "human", signature = (n))]
fn human_py(py: Python<'_>, n: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    human_inner(n)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn verify_stored_parts_inner(
    py: Python<'_>,
    path: Bound<'_, PyAny>,
    done: Bound<'_, PyAny>,
    part_size: Bound<'_, PyAny>,
    size: Bound<'_, PyAny>,
) -> Result<Py<PyAny>, String> {
    let path: serde_json::Value = crate::pyconv::FromPy::from_py(&path)?;
    let done: serde_json::Value = crate::pyconv::FromPy::from_py(&done)?;
    let part_size: serde_json::Value = crate::pyconv::FromPy::from_py(&part_size)?;
    let size: serde_json::Value = crate::pyconv::FromPy::from_py(&size)?;
    let mut stdout = String::new();
    let (ret, failure): (Py<PyAny>, Option<String>) =
        match port::verify_stored_parts(path, done, part_size, size, &mut stdout) {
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

/// `verify_stored_parts`.
#[pyfunction]
#[pyo3(name = "verify_stored_parts", signature = (path, done, part_size, size))]
fn verify_stored_parts_py(
    py: Python<'_>,
    path: Bound<'_, PyAny>,
    done: Bound<'_, PyAny>,
    part_size: Bound<'_, PyAny>,
    size: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    verify_stored_parts_inner(py, path, done, part_size, size).map_err(crate::error)
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::api_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::checked_url_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::put_part_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::md5_hex_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::human_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::verify_stored_parts_py, m)?)?;
    Ok(())
}
