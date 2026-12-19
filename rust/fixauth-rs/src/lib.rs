//! Python bindings for `fixauth.py`: generated from the signatures in `port.rs` by rust-anything.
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

        const ORIGINAL_PACKAGES: &[&str] = &["fixauth"];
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
    const ORIGINAL_PACKAGES: &[&str] = &["fixauth"];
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

    pub fn one_origin(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "origin")
    }

    pub fn one_value(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "value")
    }
}

fn session_path_inner(directory: Option<Bound<'_, PyAny>>) -> Result<std::path::PathBuf, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::session_path(directory)?;
    Ok(out)
}

/// `session_path`.
#[pyfunction]
#[pyo3(name = "session_path", signature = (directory=None))]
fn session_path_py(py: Python<'_>, directory: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    session_path_inner(directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

/// Build the kept `Session` dataclass for an object marker in a port result. A
/// luatoolsauth session carries `access`/`refresh`; a fixauth session carries
/// `value`/`origin`.
fn session_marker_to_py(py: Python<'_>, value: &serde_json::Value) -> PyResult<Py<PyAny>> {
    if let Some(object) = value.as_object()
        && object.len() == 2
        && let (Some(serde_json::Value::String(class)), Some(serde_json::Value::Object(attrs))) =
            (object.get("$object"), object.get("attrs"))
        && class == "Session"
    {
        let module = if attrs.contains_key("access") {
            "luatoolsauth"
        } else {
            "fixauth"
        };
        let target = py.import(module)?.getattr("Session")?;
        let kwargs = pyo3::types::PyDict::new(py);
        for (key, item) in attrs {
            kwargs.set_item(key, crate::pyconv::to_py(py, item)?)?;
        }
        return Ok(target.call((), Some(&kwargs))?.unbind());
    }
    crate::pyconv::to_py(py, value)
}

fn store_inner(
    value: String,
    origin: String,
    directory: Option<Bound<'_, PyAny>>,
    expires: f64,
) -> Result<serde_json::Value, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::store(value, origin, directory, expires)?;
    Ok(out)
}

/// `store`.
#[pyfunction]
#[pyo3(name = "store", signature = (value, *, origin=String::from("ryuu"), directory=None, expires=0.0))]
fn store_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_value)] value: String,
    #[pyo3(from_py_with = crate::py_str::one_origin)] origin: String,
    directory: Option<Bound<'_, PyAny>>,
    expires: f64,
) -> PyResult<Py<PyAny>> {
    let out = store_inner(value, origin, directory, expires).map_err(crate::error)?;
    session_marker_to_py(py, &out)
}

fn load_inner(directory: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::load(directory)?;
    Ok(out)
}

/// `load`.
#[pyfunction]
#[pyo3(name = "load", signature = (directory=None))]
fn load_py(py: Python<'_>, directory: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    let out = load_inner(directory).map_err(crate::error)?;
    session_marker_to_py(py, &out)
}

fn logout_inner(directory: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::logout(directory)?;
    Ok(out)
}

/// `logout`.
#[pyfunction]
#[pyo3(name = "logout", signature = (directory=None))]
fn logout_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    logout_inner(directory).map_err(crate::error)
}

fn describe_inner(directory: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::describe(directory)?;
    Ok(out)
}

/// `describe`.
#[pyfunction]
#[pyo3(name = "describe", signature = (directory=None))]
fn describe_py(py: Python<'_>, directory: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    describe_inner(directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn describe_text_inner(directory: Option<Bound<'_, PyAny>>) -> Result<String, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::describe_text(directory)?;
    Ok(out)
}

/// `describe_text`.
#[pyfunction]
#[pyo3(name = "describe_text", signature = (directory=None))]
fn describe_text_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<String> {
    describe_text_inner(directory).map_err(crate::error)
}

fn ryuu_key_path_inner(directory: Option<Bound<'_, PyAny>>) -> Result<std::path::PathBuf, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::ryuu_key_path(directory)?;
    Ok(out)
}

/// `ryuu_key_path`.
#[pyfunction]
#[pyo3(name = "ryuu_key_path", signature = (directory=None))]
fn ryuu_key_path_py(py: Python<'_>, directory: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    ryuu_key_path_inner(directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn store_ryuu_key_inner(
    value: String,
    directory: Option<Bound<'_, PyAny>>,
) -> Result<std::path::PathBuf, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::store_ryuu_key(value, directory)?;
    Ok(out)
}

/// `store_ryuu_key`.
#[pyfunction]
#[pyo3(name = "store_ryuu_key", signature = (value, *, directory=None))]
fn store_ryuu_key_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_value)] value: String,
    directory: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    store_ryuu_key_inner(value, directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn load_ryuu_key_inner(directory: Option<Bound<'_, PyAny>>) -> Result<String, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::load_ryuu_key(directory)?;
    Ok(out)
}

/// `load_ryuu_key`.
#[pyfunction]
#[pyo3(name = "load_ryuu_key", signature = (directory=None))]
fn load_ryuu_key_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<String> {
    load_ryuu_key_inner(directory).map_err(crate::error)
}

fn drop_ryuu_key_inner(directory: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::drop_ryuu_key(directory)?;
    Ok(out)
}

/// `drop_ryuu_key`.
#[pyfunction]
#[pyo3(name = "drop_ryuu_key", signature = (directory=None))]
fn drop_ryuu_key_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    drop_ryuu_key_inner(directory).map_err(crate::error)
}

fn describe_ryuu_key_text_inner(directory: Option<Bound<'_, PyAny>>) -> Result<String, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::describe_ryuu_key_text(directory)?;
    Ok(out)
}

/// `describe_ryuu_key_text`.
#[pyfunction]
#[pyo3(name = "describe_ryuu_key_text", signature = (directory=None))]
fn describe_ryuu_key_text_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<String> {
    describe_ryuu_key_text_inner(directory).map_err(crate::error)
}

fn hubcap_key_path_inner(
    directory: Option<Bound<'_, PyAny>>,
) -> Result<std::path::PathBuf, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::hubcap_key_path(directory)?;
    Ok(out)
}

/// `hubcap_key_path`.
#[pyfunction]
#[pyo3(name = "hubcap_key_path", signature = (directory=None))]
fn hubcap_key_path_py(py: Python<'_>, directory: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    hubcap_key_path_inner(directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn store_hubcap_key_inner(
    value: String,
    directory: Option<Bound<'_, PyAny>>,
) -> Result<std::path::PathBuf, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::store_hubcap_key(value, directory)?;
    Ok(out)
}

/// `store_hubcap_key`.
#[pyfunction]
#[pyo3(name = "store_hubcap_key", signature = (value, *, directory=None))]
fn store_hubcap_key_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_value)] value: String,
    directory: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    store_hubcap_key_inner(value, directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn load_hubcap_key_inner(directory: Option<Bound<'_, PyAny>>) -> Result<String, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::load_hubcap_key(directory)?;
    Ok(out)
}

/// `load_hubcap_key`.
#[pyfunction]
#[pyo3(name = "load_hubcap_key", signature = (directory=None))]
fn load_hubcap_key_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<String> {
    load_hubcap_key_inner(directory).map_err(crate::error)
}

fn drop_hubcap_key_inner(directory: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::drop_hubcap_key(directory)?;
    Ok(out)
}

/// `drop_hubcap_key`.
#[pyfunction]
#[pyo3(name = "drop_hubcap_key", signature = (directory=None))]
fn drop_hubcap_key_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    drop_hubcap_key_inner(directory).map_err(crate::error)
}

fn upload_token_path_inner(
    directory: Option<Bound<'_, PyAny>>,
) -> Result<std::path::PathBuf, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::upload_token_path(directory)?;
    Ok(out)
}

/// `upload_token_path`.
#[pyfunction]
#[pyo3(name = "upload_token_path", signature = (directory=None))]
fn upload_token_path_py(
    py: Python<'_>,
    directory: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    upload_token_path_inner(directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn store_upload_token_inner(
    value: String,
    directory: Option<Bound<'_, PyAny>>,
) -> Result<std::path::PathBuf, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::store_upload_token(value, directory)?;
    Ok(out)
}

/// `store_upload_token`.
#[pyfunction]
#[pyo3(name = "store_upload_token", signature = (value, *, directory=None))]
fn store_upload_token_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_value)] value: String,
    directory: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    store_upload_token_inner(value, directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn load_upload_token_inner(directory: Option<Bound<'_, PyAny>>) -> Result<String, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::load_upload_token(directory)?;
    Ok(out)
}

/// `load_upload_token`.
#[pyfunction]
#[pyo3(name = "load_upload_token", signature = (directory=None))]
fn load_upload_token_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<String> {
    load_upload_token_inner(directory).map_err(crate::error)
}

fn drop_upload_token_inner(directory: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::drop_upload_token(directory)?;
    Ok(out)
}

/// `drop_upload_token`.
#[pyfunction]
#[pyo3(name = "drop_upload_token", signature = (directory=None))]
fn drop_upload_token_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    drop_upload_token_inner(directory).map_err(crate::error)
}

fn csrin_cookie_path_inner(
    directory: Option<Bound<'_, PyAny>>,
) -> Result<std::path::PathBuf, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::csrin_cookie_path(directory)?;
    Ok(out)
}

/// `csrin_cookie_path`.
#[pyfunction]
#[pyo3(name = "csrin_cookie_path", signature = (directory=None))]
fn csrin_cookie_path_py(
    py: Python<'_>,
    directory: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    csrin_cookie_path_inner(directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn store_csrin_inner(
    value: String,
    directory: Option<Bound<'_, PyAny>>,
) -> Result<std::path::PathBuf, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::store_csrin(value, directory)?;
    Ok(out)
}

/// `store_csrin`.
#[pyfunction]
#[pyo3(name = "store_csrin", signature = (value, *, directory=None))]
fn store_csrin_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_value)] value: String,
    directory: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    store_csrin_inner(value, directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn load_csrin_inner(directory: Option<Bound<'_, PyAny>>) -> Result<String, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::load_csrin(directory)?;
    Ok(out)
}

/// `load_csrin`.
#[pyfunction]
#[pyo3(name = "load_csrin", signature = (directory=None))]
fn load_csrin_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<String> {
    load_csrin_inner(directory).map_err(crate::error)
}

fn drop_csrin_inner(directory: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::drop_csrin(directory)?;
    Ok(out)
}

/// `drop_csrin`.
#[pyfunction]
#[pyo3(name = "drop_csrin", signature = (directory=None))]
fn drop_csrin_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    drop_csrin_inner(directory).map_err(crate::error)
}

fn lua_session_path_inner(
    directory: Option<Bound<'_, PyAny>>,
) -> Result<std::path::PathBuf, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::lua_session_path(directory)?;
    Ok(out)
}

/// `lua_session_path`.
#[pyfunction]
#[pyo3(name = "lua_session_path", signature = (directory=None))]
fn lua_session_path_py(py: Python<'_>, directory: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    lua_session_path_inner(directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn store_lua_inner(
    session: Bound<'_, PyAny>,
    directory: Option<Bound<'_, PyAny>>,
) -> Result<std::path::PathBuf, String> {
    let session: serde_json::Value = crate::pyconv::FromPy::from_py(&session)?;
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::store_lua(session, directory)?;
    Ok(out)
}

/// `store_lua`.
#[pyfunction]
#[pyo3(name = "store_lua", signature = (session, directory=None))]
fn store_lua_py(
    py: Python<'_>,
    session: Bound<'_, PyAny>,
    directory: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    store_lua_inner(session, directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn load_lua_inner(directory: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::load_lua(directory)?;
    Ok(out)
}

/// `load_lua`.
#[pyfunction]
#[pyo3(name = "load_lua", signature = (directory=None))]
fn load_lua_py(py: Python<'_>, directory: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    let out = load_lua_inner(directory).map_err(crate::error)?;
    session_marker_to_py(py, &out)
}

fn lua_token_path_inner(directory: Option<Bound<'_, PyAny>>) -> Result<std::path::PathBuf, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::lua_token_path(directory)?;
    Ok(out)
}

/// `lua_token_path`.
#[pyfunction]
#[pyo3(name = "lua_token_path", signature = (directory=None))]
fn lua_token_path_py(py: Python<'_>, directory: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    lua_token_path_inner(directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn store_lua_token_inner(
    value: String,
    directory: Option<Bound<'_, PyAny>>,
) -> Result<std::path::PathBuf, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::store_lua_token(value, directory)?;
    Ok(out)
}

/// `store_lua_token`.
#[pyfunction]
#[pyo3(name = "store_lua_token", signature = (value, *, directory=None))]
fn store_lua_token_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_value)] value: String,
    directory: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    store_lua_token_inner(value, directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn load_lua_token_inner(directory: Option<Bound<'_, PyAny>>) -> Result<String, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::load_lua_token(directory)?;
    Ok(out)
}

/// `load_lua_token`.
#[pyfunction]
#[pyo3(name = "load_lua_token", signature = (directory=None))]
fn load_lua_token_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<String> {
    load_lua_token_inner(directory).map_err(crate::error)
}

fn drop_lua_token_inner(directory: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::drop_lua_token(directory)?;
    Ok(out)
}

/// `drop_lua_token`.
#[pyfunction]
#[pyo3(name = "drop_lua_token", signature = (directory=None))]
fn drop_lua_token_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    drop_lua_token_inner(directory).map_err(crate::error)
}

fn describe_lua_token_inner(
    directory: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::describe_lua_token(directory)?;
    Ok(out)
}

/// `describe_lua_token`.
#[pyfunction]
#[pyo3(name = "describe_lua_token", signature = (directory=None))]
fn describe_lua_token_py(
    py: Python<'_>,
    directory: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    describe_lua_token_inner(directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn drop_lua_inner(directory: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::drop_lua(directory)?;
    Ok(out)
}

/// `drop_lua`.
#[pyfunction]
#[pyo3(name = "drop_lua", signature = (directory=None))]
fn drop_lua_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    drop_lua_inner(directory).map_err(crate::error)
}

fn describe_lua_inner(directory: Option<Bound<'_, PyAny>>) -> Result<serde_json::Value, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::describe_lua(directory)?;
    Ok(out)
}

/// `describe_lua`.
#[pyfunction]
#[pyo3(name = "describe_lua", signature = (directory=None))]
fn describe_lua_py(py: Python<'_>, directory: Option<Bound<'_, PyAny>>) -> PyResult<Py<PyAny>> {
    describe_lua_inner(directory)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn describe_lua_text_inner(directory: Option<Bound<'_, PyAny>>) -> Result<String, String> {
    let directory: serde_json::Value = match &directory {
        None => serde_json::Value::String(String::new()),
        Some(v) => crate::pyconv::FromPy::from_py(v)?,
    };
    let out = port::describe_lua_text(directory)?;
    Ok(out)
}

/// `describe_lua_text`.
#[pyfunction]
#[pyo3(name = "describe_lua_text", signature = (directory=None))]
fn describe_lua_text_py(directory: Option<Bound<'_, PyAny>>) -> PyResult<String> {
    describe_lua_text_inner(directory).map_err(crate::error)
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::session_path_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::store_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::load_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::logout_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::describe_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::describe_text_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::ryuu_key_path_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::store_ryuu_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::load_ryuu_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::drop_ryuu_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::describe_ryuu_key_text_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::hubcap_key_path_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::store_hubcap_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::load_hubcap_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::drop_hubcap_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::upload_token_path_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::store_upload_token_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::load_upload_token_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::drop_upload_token_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::csrin_cookie_path_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::store_csrin_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::load_csrin_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::drop_csrin_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::lua_session_path_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::store_lua_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::load_lua_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::lua_token_path_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::store_lua_token_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::load_lua_token_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::drop_lua_token_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::describe_lua_token_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::drop_lua_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::describe_lua_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::describe_lua_text_py, m)?)?;
    Ok(())
}
