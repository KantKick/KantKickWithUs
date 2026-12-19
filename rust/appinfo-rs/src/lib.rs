//! Python bindings for `appinfo.py`: generated from the signatures in `port.rs` by rust-anything.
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

        const ORIGINAL_PACKAGES: &[&str] = &["appinfo"];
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
    const ORIGINAL_PACKAGES: &[&str] = &["appinfo"];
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

#[allow(dead_code)]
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

    pub fn one_installdir(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "installdir")
    }

    pub fn one_name(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "name")
    }

    pub fn one_source(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "source")
    }

    pub fn one_value(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "value")
    }

    pub fn optional_branch(obj: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
        optional(obj, "branch")
    }
}

fn value_from_py(obj: &Bound<'_, PyAny>) -> PyResult<serde_json::Value> {
    crate::pyconv::FromPy::from_py(obj).map_err(crate::error)
}

fn iter_values(py: Python<'_>, obj: &Bound<'_, PyAny>) -> PyResult<Vec<serde_json::Value>> {
    let listed = py.import("builtins")?.getattr("list")?.call1((obj,))?;
    let listed = listed.cast::<pyo3::types::PyList>()?;
    let mut out = Vec::with_capacity(listed.len());
    for item in listed.iter() {
        out.push(value_from_py(&item)?);
    }
    Ok(out)
}

fn string_arg(obj: &Bound<'_, PyAny>, name: &str) -> PyResult<String> {
    obj.extract::<String>().map_err(|err| {
        if obj.is_instance_of::<pyo3::types::PyString>() {
            crate::error(format!(
                "TypeError: argument '{name}': str holds a lone surrogate, which a Rust String cannot hold"
            ))
        } else {
            err
        }
    })
}

fn one_source_arg(obj: &Bound<'_, PyAny>) -> PyResult<String> {
    string_arg(obj, "source")
}

fn vdf_parse(_py: Python<'_>, name: &str, text: &str) -> PyResult<Option<serde_json::Value>> {
    let parsed = match name {
        "loads" => port::vdf_loads(text),
        "loads_blocks" => port::vdf_loads_blocks(text),
        _ => return Ok(None),
    };
    match parsed {
        Ok(tree) => Ok(Some(tree)),
        Err(err) if err.starts_with("vdf.VdfError:") => Ok(None),
        Err(err) => Err(crate::error(err)),
    }
}

fn truthy_str(obj: &Bound<'_, PyAny>) -> PyResult<String> {
    if !obj.is_truthy()? {
        return Ok(String::new());
    }
    let text = obj.str()?;
    text.extract::<String>()
        .map_err(|_| crate::error("TypeError: str holds a lone surrogate".to_string()))
}

/// Build the kept Python dataclasses for any object markers in a port result.
fn to_py_object(py: Python<'_>, value: &serde_json::Value) -> PyResult<Py<PyAny>> {
    match value {
        serde_json::Value::Array(items) => {
            let mut out = Vec::with_capacity(items.len());
            for item in items {
                out.push(to_py_object(py, item)?);
            }
            Ok(pyo3::types::PyList::new(py, out)?.unbind().into())
        }
        serde_json::Value::Object(o) => {
            if o.len() == 2
                && let (
                    Some(serde_json::Value::String(cls)),
                    Some(serde_json::Value::Object(attrs)),
                ) = (o.get("$object"), o.get("attrs"))
            {
                let class = py.import("appinfo")?.getattr(cls.as_str())?;
                let kwargs = pyo3::types::PyDict::new(py);
                for (key, item) in attrs {
                    kwargs.set_item(key, to_py_object(py, item)?)?;
                }
                return Ok(class.call((), Some(&kwargs))?.unbind());
            }
            if o.len() == 1 {
                if let Some(serde_json::Value::Array(pairs)) = o.get("$dict") {
                    let dict = pyo3::types::PyDict::new(py);
                    for pair in pairs {
                        if let Some([key, item]) = pair.as_array().map(Vec::as_slice) {
                            dict.set_item(to_py_object(py, key)?, to_py_object(py, item)?)?;
                        }
                    }
                    return Ok(dict.into_any().unbind());
                }
                if let Some(serde_json::Value::Array(items)) = o.get("$tuple") {
                    let mut out = Vec::with_capacity(items.len());
                    for item in items {
                        out.push(to_py_object(py, item)?);
                    }
                    return Ok(pyo3::types::PyTuple::new(py, out)?.unbind().into());
                }
                if let Some(serde_json::Value::Array(items)) = o.get("$set") {
                    let mut out = Vec::with_capacity(items.len());
                    for item in items {
                        out.push(to_py_object(py, item)?);
                    }
                    let set = py
                        .import("builtins")?
                        .getattr("set")?
                        .call1((pyo3::types::PyList::new(py, out)?,))?;
                    return Ok(set.unbind());
                }
            }
            let dict = pyo3::types::PyDict::new(py);
            for (key, item) in o {
                dict.set_item(key, to_py_object(py, item)?)?;
            }
            Ok(dict.into_any().unbind())
        }
        other => crate::pyconv::to_py(py, other),
    }
}

/// `normalize_oslist`.
#[pyfunction]
#[pyo3(name = "normalize_oslist", signature = (value))]
fn normalize_oslist_py(value: Bound<'_, PyAny>) -> PyResult<String> {
    let text = if value.is_truthy()? {
        if value.is_instance_of::<pyo3::types::PyString>() {
            value
                .extract::<String>()
                .map_err(|_| crate::error("TypeError: str holds a lone surrogate".to_string()))?
        } else {
            let lowered = value.call_method0("lower")?;
            lowered.extract::<String>().map_err(|_| {
                crate::error("TypeError: lower() did not return a string".to_string())
            })?
        }
    } else {
        String::new()
    };
    port::normalize_oslist(text).map_err(crate::error)
}

/// `parse_app_info_print`.
#[pyfunction]
#[pyo3(name = "parse_app_info_print", signature = (text, appid=0))]
fn parse_app_info_print_py(
    py: Python<'_>,
    text: Bound<'_, PyAny>,
    appid: i64,
) -> PyResult<Py<PyAny>> {
    let text = string_arg(&text, "text")?;
    let blocks = vdf_parse(py, "loads_blocks", &text)?;
    match port::parse_app_info_print(blocks, appid).map_err(crate::error)? {
        Some(value) => to_py_object(py, &value),
        None => Ok(py.None()),
    }
}

/// `discover_branches`.
#[pyfunction]
#[pyo3(name = "discover_branches", signature = (depots))]
fn discover_branches_py(depots: Bound<'_, PyAny>) -> PyResult<Vec<String>> {
    let depots = value_from_py(&depots)?;
    port::discover_branches(depots).map_err(crate::error)
}

/// `parse_depots`.
#[pyfunction]
#[pyo3(name = "parse_depots", signature = (depots, appid=0))]
fn parse_depots_py(py: Python<'_>, depots: Bound<'_, PyAny>, appid: i64) -> PyResult<Py<PyAny>> {
    let depots = value_from_py(&depots)?;
    let out = port::parse_depots(depots, appid).map_err(crate::error)?;
    to_py_object(py, &serde_json::Value::Array(out))
}

/// `is_branch`.
#[pyfunction]
#[pyo3(name = "is_branch", signature = (value))]
fn is_branch_py(value: Bound<'_, PyAny>) -> PyResult<bool> {
    let value = value_from_py(&value)?;
    port::is_branch(value).map_err(crate::error)
}

/// `parse_installed_depots`.
#[pyfunction]
#[pyo3(name = "parse_installed_depots", signature = (state))]
fn parse_installed_depots_py(py: Python<'_>, state: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let state = value_from_py(&state)?;
    let out = port::parse_installed_depots(state).map_err(crate::error)?;
    to_py_object(py, &out)
}

/// `parse_shared_depots`.
#[pyfunction]
#[pyo3(name = "parse_shared_depots", signature = (state))]
fn parse_shared_depots_py(py: Python<'_>, state: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let state = value_from_py(&state)?;
    let out = port::parse_shared_depots(state).map_err(crate::error)?;
    to_py_object(py, &out)
}

/// `parse_appmanifest`.
#[pyfunction]
#[pyo3(name = "parse_appmanifest", signature = (text, source=String::from("")))]
fn parse_appmanifest_py(
    py: Python<'_>,
    text: Bound<'_, PyAny>,
    #[pyo3(from_py_with = one_source_arg)] source: String,
) -> PyResult<Py<PyAny>> {
    let text = string_arg(&text, "text")?;
    let tree = vdf_parse(py, "loads", &text)?;
    let out = port::parse_appmanifest(tree, source).map_err(crate::error)?;
    to_py_object(py, &out)
}

/// `read_appmanifest`.
#[pyfunction]
#[pyo3(name = "read_appmanifest", signature = (path))]
fn read_appmanifest_py(py: Python<'_>, path: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let p = py.import("pathlib")?.getattr("Path")?.call1((path,))?;
    let kwargs = pyo3::types::PyDict::new(py);
    kwargs.set_item("encoding", "utf-8")?;
    kwargs.set_item("errors", "ignore")?;
    let text_obj = match p.call_method("read_text", (), Some(&kwargs)) {
        Ok(text) => text,
        Err(err) => {
            let os_cls = py.import("builtins")?.getattr("OSError")?;
            if err.value(py).is_instance(&os_cls).unwrap_or(false) {
                let display: String = p.str()?.extract()?;
                let detail: String = err.value(py).str()?.extract()?;
                return Err(pyo3::exceptions::PyOSError::new_err(format!(
                    "cannot read {display}: {detail}"
                )));
            }
            return Err(err);
        }
    };
    let text = text_obj
        .extract::<String>()
        .map_err(|_| crate::error("TypeError: str holds a lone surrogate".to_string()))?;
    let source: String = p.str()?.extract()?;
    let stem: String = p.getattr("stem")?.extract()?;
    let tree = match vdf_parse(py, "loads", &text)? {
        Some(tree) => tree,
        None => serde_json::Value::Null,
    };
    let prepared = serde_json::json!({
        "tree": tree,
        "source": source,
        "stem": stem
    });
    let out = port::read_appmanifest(prepared).map_err(crate::error)?;
    to_py_object(py, &out)
}

/// `safe_segment`.
#[pyfunction]
#[pyo3(name = "safe_segment", signature = (name))]
fn safe_segment_py(name: Bound<'_, PyAny>) -> PyResult<String> {
    let text = truthy_str(&name)?;
    port::safe_segment(text).map_err(crate::error)
}

/// `destination`.
#[pyfunction]
#[pyo3(name = "destination", signature = (root, appid, installdir=None, name=None))]
fn destination_py(
    py: Python<'_>,
    root: Bound<'_, PyAny>,
    appid: i64,
    installdir: Option<Bound<'_, PyAny>>,
    name: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    let installdir = match &installdir {
        None => String::new(),
        Some(value) => truthy_str(value)?,
    };
    let name = match &name {
        None => String::new(),
        Some(value) => truthy_str(value)?,
    };
    let folder = match port::destination(serde_json::Value::Null, appid, installdir, name)
        .map_err(crate::error)?
    {
        serde_json::Value::String(folder) => folder,
        _ => String::new(),
    };
    let root_path = py
        .import("pathlib")?
        .getattr("Path")?
        .call1((root,))?
        .call_method0("expanduser")?;
    let result = root_path.call_method1("__truediv__", (folder,))?;
    Ok(result.unbind())
}

/// `latest_per_depot`.
#[pyfunction]
#[pyo3(name = "latest_per_depot", signature = (depots, branch=None))]
fn latest_per_depot_py(
    py: Python<'_>,
    depots: Bound<'_, PyAny>,
    branch: Option<String>,
) -> PyResult<Py<PyAny>> {
    let depots = iter_values(py, &depots)?;
    let out = port::latest_per_depot(depots, branch).map_err(crate::error)?;
    to_py_object(py, &serde_json::Value::Array(out))
}

/// `plan_lines`.
#[pyfunction]
#[pyo3(name = "plan_lines", signature = (app, depots=None, branch=Some(String::from("public"))))]
fn plan_lines_py(
    py: Python<'_>,
    app: Bound<'_, PyAny>,
    depots: Option<Bound<'_, PyAny>>,
    branch: Option<String>,
) -> PyResult<Vec<String>> {
    let app = value_from_py(&app)?;
    let depots = match depots {
        None => None,
        Some(depots) => Some(iter_values(py, &depots)?),
    };
    port::plan_lines(app, depots, branch).map_err(crate::error)
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::normalize_oslist_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::parse_app_info_print_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::discover_branches_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::parse_depots_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::is_branch_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::parse_installed_depots_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::parse_shared_depots_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::parse_appmanifest_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::read_appmanifest_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::safe_segment_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::destination_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::latest_per_depot_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::plan_lines_py, m)?)?;
    Ok(())
}
