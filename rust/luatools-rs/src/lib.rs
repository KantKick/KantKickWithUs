//! Python bindings for `luatools.py`: generated from the signatures in `port.rs` by rust-anything.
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

        const ORIGINAL_PACKAGES: &[&str] = &["luatools"];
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
    const ORIGINAL_PACKAGES: &[&str] = &["luatools"];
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

    pub fn one_name(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "name")
    }

    pub fn one_text(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "text")
    }

    pub fn optional_source(obj: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
        optional(obj, "source")
    }
}

fn parse_lua_inner(
    text: String,
    source: Option<String>,
    appid: i64,
) -> Result<serde_json::Value, String> {
    let out = port::parse_lua(text, source, appid)?;
    Ok(out)
}

/// Convert a serde_json::Value to Python, constructing dataclass instances for $object markers.
fn value_to_py_with_dataclasses(py: Python<'_>, v: serde_json::Value) -> PyResult<Py<PyAny>> {
    use pyo3::types::PyDict;

    // Check if this is a dataclass marker
    if let serde_json::Value::Object(ref obj) = v
        && let Some(serde_json::Value::String(class_name)) = obj.get("$object")
        && let Some(serde_json::Value::Object(attrs)) = obj.get("attrs")
    {
        // Import luatools module
        let luatools = py.import("luatools")?;

        match class_name.as_str() {
            "LuaPlan" => {
                // Build kwargs dict manually, converting nested DepotKeys
                let kwargs = PyDict::new(py);
                for (k, val) in attrs {
                    let py_val = convert_field_to_py(py, k, val)?;
                    kwargs.set_item(k, py_val)?;
                }
                let cls = luatools.getattr("LuaPlan")?;
                let obj = cls.call((), Some(&kwargs))?;
                return Ok(obj.unbind());
            }
            "DepotKey" => {
                let kwargs = PyDict::new(py);
                for (k, val) in attrs {
                    let py_val = crate::pyconv::to_py(py, val)?;
                    kwargs.set_item(k, py_val)?;
                }
                let cls = luatools.getattr("DepotKey")?;
                let obj = cls.call((), Some(&kwargs))?;
                return Ok(obj.unbind());
            }
            _ => {}
        }
    }

    // For other values, use regular conversion
    crate::pyconv::ToPy::into_py(v, py)
}

fn convert_field_to_py(
    py: Python<'_>,
    field_name: &str,
    v: &serde_json::Value,
) -> PyResult<Py<PyAny>> {
    use pyo3::types::PyDict;

    // For keys and disabled_keys fields, convert DepotKey objects
    if (field_name == "keys" || field_name == "disabled_keys")
        && let serde_json::Value::Object(dict) = v
    {
        let py_dict = PyDict::new(py);
        let luatools = py.import("luatools")?;
        let depot_key_cls = luatools.getattr("DepotKey")?;
        for (k, val) in dict {
            // k is stringified int, convert to int for Python dict key
            let key_int: i64 = k.parse().unwrap_or(0);
            if let serde_json::Value::Object(obj) = val
                && let Some(serde_json::Value::Object(attrs)) = obj.get("attrs")
            {
                let kwargs = PyDict::new(py);
                for (ak, av) in attrs {
                    let py_av = crate::pyconv::to_py(py, av)?;
                    kwargs.set_item(ak, py_av)?;
                }
                let depot_key_obj = depot_key_cls.call((), Some(&kwargs))?;
                py_dict.set_item(key_int, depot_key_obj)?;
                continue;
            }
            // Fallback to regular conversion
            let py_val = crate::pyconv::to_py(py, val)?;
            py_dict.set_item(key_int, py_val)?;
        }
        return Ok(py_dict.into_any().unbind());
    }

    // For other fields, use regular conversion
    // Note: depots, hashes, tokens, names, sizes, disabled_depots are dicts with int keys
    // that are stringified in JSON. Convert them to int-keyed dicts.
    if [
        "depots",
        "hashes",
        "tokens",
        "names",
        "sizes",
        "disabled_depots",
    ]
    .contains(&field_name)
        && let serde_json::Value::Object(dict) = v
    {
        let py_dict = PyDict::new(py);
        for (k, val) in dict {
            let key_int: i64 = k.parse().unwrap_or(0);
            let py_val = crate::pyconv::to_py(py, val)?;
            py_dict.set_item(key_int, py_val)?;
        }
        return Ok(py_dict.into_any().unbind());
    }

    crate::pyconv::to_py(py, v)
}

/// `parse_lua`.
#[pyfunction]
#[pyo3(name = "parse_lua", signature = (text, source=String::from(""), appid=0))]
fn parse_lua_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_text)] text: String,
    #[pyo3(from_py_with = crate::py_str::optional_source)] source: Option<String>,
    appid: i64,
) -> PyResult<Py<PyAny>> {
    parse_lua_inner(text, source, appid)
        .map_err(crate::error)
        .and_then(|v| value_to_py_with_dataclasses(py, v))
}

fn read_lua_inner(path: Bound<'_, PyAny>, appid: i64) -> Result<serde_json::Value, String> {
    let path: serde_json::Value = crate::pyconv::FromPy::from_py(&path)?;
    let out = port::read_lua(path, appid)?;
    Ok(out)
}

/// `read_lua`.
#[pyfunction]
#[pyo3(name = "read_lua", signature = (path, appid=0))]
fn read_lua_py(py: Python<'_>, path: Bound<'_, PyAny>, appid: i64) -> PyResult<Py<PyAny>> {
    read_lua_inner(path, appid)
        .map_err(crate::error)
        .and_then(|v| value_to_py_with_dataclasses(py, v))
}

fn from_manifest_name_inner(name: String) -> Result<serde_json::Value, String> {
    let out = port::from_manifest_name(name)?;
    Ok(out)
}

/// `from_manifest_name`.
#[pyfunction]
#[pyo3(name = "from_manifest_name", signature = (name))]
fn from_manifest_name_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_name)] name: String,
) -> PyResult<Py<PyAny>> {
    from_manifest_name_inner(name)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::parse_lua_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::read_lua_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::from_manifest_name_py, m)?)?;
    Ok(())
}
