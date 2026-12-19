//! Python bindings for `fixrecord.py`: generated from the signatures in `port.rs` by rust-anything.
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

        const ORIGINAL_PACKAGES: &[&str] = &["fixrecord", "safepath"];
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
    const ORIGINAL_PACKAGES: &[&str] = &["fixrecord", "safepath"];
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

    pub fn one_fix_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "fix_id")
    }
}

fn safe_key_inner(fix_id: String) -> Result<String, String> {
    let out = port::safe_key(fix_id)?;
    Ok(out)
}

/// `safe_key`.
#[pyfunction]
#[pyo3(name = "safe_key", signature = (fix_id))]
fn safe_key_py(
    #[pyo3(from_py_with = crate::py_str::one_fix_id)] fix_id: String,
) -> PyResult<String> {
    safe_key_inner(fix_id).map_err(crate::error)
}

fn dir_for_inner(game_dir: Bound<'_, PyAny>) -> Result<std::path::PathBuf, String> {
    let game_dir: serde_json::Value = crate::pyconv::FromPy::from_py(&game_dir)?;
    let out = port::dir_for(game_dir)?;
    Ok(out)
}

/// `dir_for`.
#[pyfunction]
#[pyo3(name = "dir_for", signature = (game_dir))]
fn dir_for_py(py: Python<'_>, game_dir: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    dir_for_inner(game_dir)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn path_for_inner(
    game_dir: Bound<'_, PyAny>,
    fix_id: String,
) -> Result<std::path::PathBuf, String> {
    let game_dir: serde_json::Value = crate::pyconv::FromPy::from_py(&game_dir)?;
    let out = port::path_for(game_dir, fix_id)?;
    Ok(out)
}

/// `path_for`.
#[pyfunction]
#[pyo3(name = "path_for", signature = (game_dir, fix_id))]
fn path_for_py(
    py: Python<'_>,
    game_dir: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_fix_id)] fix_id: String,
) -> PyResult<Py<PyAny>> {
    path_for_inner(game_dir, fix_id)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn read_inner(
    game_dir: Bound<'_, PyAny>,
    fix_id: String,
) -> Result<Option<serde_json::Value>, String> {
    let game_dir: serde_json::Value = crate::pyconv::FromPy::from_py(&game_dir)?;
    let out = port::read(game_dir, fix_id)?;
    Ok(out)
}

/// `read`.
#[pyfunction]
#[pyo3(name = "read", signature = (game_dir, fix_id))]
fn read_py(
    py: Python<'_>,
    game_dir: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_fix_id)] fix_id: String,
) -> PyResult<Py<PyAny>> {
    match read_inner(game_dir, fix_id).map_err(crate::error)? {
        Some(v) => to_py_object(py, &v),
        None => Ok(py.None()),
    }
}

fn list_all_inner(game_dir: Bound<'_, PyAny>) -> Result<Vec<serde_json::Value>, String> {
    let game_dir: serde_json::Value = crate::pyconv::FromPy::from_py(&game_dir)?;
    let out = port::list_all(game_dir)?;
    Ok(out)
}

/// `list_all`.
#[pyfunction]
#[pyo3(name = "list_all", signature = (game_dir))]
fn list_all_py(py: Python<'_>, game_dir: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let out = list_all_inner(game_dir).map_err(crate::error)?;
    let value = serde_json::Value::Array(out);
    to_py_object(py, &value)
}

fn state_inner(
    game_dir: Bound<'_, PyAny>,
    record: Bound<'_, PyAny>,
) -> Result<serde_json::Value, String> {
    let game_dir: serde_json::Value = crate::pyconv::FromPy::from_py(&game_dir)?;
    let record: serde_json::Value = crate::pyconv::FromPy::from_py(&record)?;
    let out = port::state(game_dir, record)?;
    Ok(out)
}

/// `state`.
#[pyfunction]
#[pyo3(name = "state", signature = (game_dir, record))]
fn state_py(
    py: Python<'_>,
    game_dir: Bound<'_, PyAny>,
    record: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    let out = state_inner(game_dir, record).map_err(crate::error)?;
    to_py_object(py, &out)
}

fn applied_inner(game_dir: Bound<'_, PyAny>) -> Result<Vec<serde_json::Value>, String> {
    let game_dir: serde_json::Value = crate::pyconv::FromPy::from_py(&game_dir)?;
    let out = port::applied(game_dir)?;
    Ok(out)
}

/// `applied`.
#[pyfunction]
#[pyo3(name = "applied", signature = (game_dir))]
fn applied_py(py: Python<'_>, game_dir: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let out = applied_inner(game_dir).map_err(crate::error)?;
    let value = serde_json::Value::Array(out);
    to_py_object(py, &value)
}

fn describe_one_inner(item: Bound<'_, PyAny>) -> Result<String, String> {
    let item: serde_json::Value = crate::pyconv::FromPy::from_py(&item)?;
    let out = port::describe_one(item)?;
    Ok(out)
}

/// `describe_one`.
#[pyfunction]
#[pyo3(name = "describe_one", signature = (item))]
fn describe_one_py(item: Bound<'_, PyAny>) -> PyResult<String> {
    describe_one_inner(item).map_err(crate::error)
}

fn write_inner(
    game_dir: Bound<'_, PyAny>,
    record: Bound<'_, PyAny>,
) -> Result<std::path::PathBuf, String> {
    let game_dir: serde_json::Value = crate::pyconv::FromPy::from_py(&game_dir)?;
    let record: serde_json::Value = crate::pyconv::FromPy::from_py(&record)?;
    let out = port::write(game_dir, record)?;
    Ok(out)
}

/// `write`.
#[pyfunction]
#[pyo3(name = "write", signature = (game_dir, record))]
fn write_py(
    py: Python<'_>,
    game_dir: Bound<'_, PyAny>,
    record: Bound<'_, PyAny>,
) -> PyResult<Py<PyAny>> {
    write_inner(game_dir, record)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn to_py_object(py: Python<'_>, value: &serde_json::Value) -> PyResult<Py<PyAny>> {
    match value {
        serde_json::Value::Array(items) => {
            let mut out = Vec::with_capacity(items.len());
            for item in items {
                out.push(to_py_object(py, item)?);
            }
            Ok(pyo3::types::PyList::new(py, out)?.unbind().into())
        }
        serde_json::Value::Object(map) => {
            if map.len() == 1 && map.keys().next().is_some_and(|key| key.starts_with('$')) {
                return crate::pyconv::to_py(py, value);
            }
            if let (Some(serde_json::Value::String(class)), Some(serde_json::Value::Object(attrs))) =
                (map.get("$object"), map.get("attrs"))
                && matches!(class.as_str(), "Record" | "Entry" | "Applied")
            {
                let target = py.import("fixrecord")?.getattr(class.as_str())?;
                let kwargs = pyo3::types::PyDict::new(py);
                if class == "Applied" {
                    let mut record = None;
                    for (key, item) in attrs {
                        if key == "record" {
                            record = Some(to_py_object(py, item)?);
                        } else {
                            kwargs.set_item(key, to_py_object(py, item)?)?;
                        }
                    }
                    if let Some(record) = record {
                        kwargs.set_item("record", record)?;
                    }
                } else {
                    for (key, item) in attrs {
                        kwargs.set_item(key, to_py_object(py, item)?)?;
                    }
                }
                return Ok(target.call((), Some(&kwargs))?.unbind());
            }
            let dict = pyo3::types::PyDict::new(py);
            for (key, item) in map {
                dict.set_item(key, to_py_object(py, item)?)?;
            }
            Ok(dict.into_any().unbind())
        }
        other => crate::pyconv::to_py(py, other),
    }
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::safe_key_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::dir_for_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::path_for_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::read_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::list_all_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::state_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::applied_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::describe_one_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::write_py, m)?)?;
    Ok(())
}
