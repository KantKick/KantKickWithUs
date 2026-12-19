//! Python bindings for `depotdownloader.py`: generated from the signatures in `port.rs` by rust-anything.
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

        const ORIGINAL_PACKAGES: &[&str] = &["depotdownloader"];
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
    const ORIGINAL_PACKAGES: &[&str] = &["depotdownloader"];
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

    pub fn list_argv(obj: &Bound<'_, PyAny>) -> PyResult<Vec<String>> {
        list(obj, "argv")
    }

    pub fn list_exe(obj: &Bound<'_, PyAny>) -> PyResult<Vec<String>> {
        list(obj, "exe")
    }

    pub fn list_flags(obj: &Bound<'_, PyAny>) -> PyResult<Vec<String>> {
        list(obj, "flags")
    }

    pub fn list_lines(obj: &Bound<'_, PyAny>) -> PyResult<Vec<String>> {
        list(obj, "lines")
    }

    pub fn one_app_token(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "app_token")
    }

    pub fn one_branch(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "branch")
    }

    pub fn one_filelist(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "filelist")
    }

    pub fn one_language(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "language")
    }

    pub fn optional_branch(obj: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
        optional(obj, "branch")
    }
}

fn manifest_dates_inner(lines: Vec<String>) -> Result<serde_json::Value, String> {
    let out = port::manifest_dates(lines)?;
    Ok(out)
}

/// `manifest_dates`.
#[pyfunction]
#[pyo3(name = "manifest_dates", signature = (lines))]
fn manifest_dates_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::list_lines)] lines: Vec<String>,
) -> PyResult<Py<PyAny>> {
    manifest_dates_inner(lines)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn transferred_bytes_inner(lines: Vec<String>) -> Result<i64, String> {
    let out = port::transferred_bytes(lines)?;
    Ok(out)
}

/// `transferred_bytes`.
#[pyfunction]
#[pyo3(name = "transferred_bytes", signature = (lines))]
fn transferred_bytes_py(
    #[pyo3(from_py_with = crate::py_str::list_lines)] lines: Vec<String>,
) -> PyResult<i64> {
    transferred_bytes_inner(lines).map_err(crate::error)
}

fn redact_inner(argv: Vec<String>) -> Result<Vec<String>, String> {
    let out = port::redact(argv)?;
    Ok(out)
}

/// `redact`.
#[pyfunction]
#[pyo3(name = "redact", signature = (argv))]
fn redact_py(
    #[pyo3(from_py_with = crate::py_str::list_argv)] argv: Vec<String>,
) -> PyResult<Vec<String>> {
    redact_inner(argv).map_err(crate::error)
}

fn path_arg(obj: &Bound<'_, PyAny>) -> Result<std::path::PathBuf, String> {
    if let Ok(text) = obj.extract::<String>() {
        return Ok(std::path::PathBuf::from(text));
    }
    crate::pyconv::FromPy::from_py(obj)
}

fn flags_in_binary_inner(path: Bound<'_, PyAny>) -> Result<serde_json::Value, String> {
    let path: std::path::PathBuf = path_arg(&path)?;
    let out = port::flags_in_binary(path)?;
    Ok(out)
}

/// `flags_in_binary`.
#[pyfunction]
#[pyo3(name = "flags_in_binary", signature = (path))]
fn flags_in_binary_py(py: Python<'_>, path: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let value = flags_in_binary_inner(path).map_err(crate::error)?;
    if let serde_json::Value::Object(o) = &value
        && let Some(serde_json::Value::Array(items)) = o.get("$set")
    {
        let values: Vec<Py<PyAny>> = items
            .iter()
            .map(|item| crate::pyconv::ToPy::into_py(item.clone(), py))
            .collect::<PyResult<_>>()?;
        return Ok(pyo3::types::PyFrozenSet::new(py, values)?.unbind().into());
    }
    crate::pyconv::ToPy::into_py(value, py)
}

fn iter_depot_values(obj: &Bound<'_, PyAny>) -> Result<Vec<serde_json::Value>, String> {
    use pyo3::types::{PyDict, PyString};
    if let Ok(dict) = obj.cast::<PyDict>() {
        let mut out = Vec::new();
        for (key, _) in dict.iter() {
            out.push(crate::pyconv::FromPy::from_py(&key)?);
        }
        return Ok(out);
    }
    if let Ok(text) = obj.cast::<PyString>() {
        let text: String = text.extract::<String>().map_err(|e| e.to_string())?;
        return Ok(text
            .chars()
            .map(|ch| serde_json::Value::String(ch.to_string()))
            .collect());
    }
    if let Ok(iter) = obj.try_iter() {
        let mut out = Vec::new();
        for item in iter {
            let item = item.map_err(|e| e.to_string())?;
            out.push(crate::pyconv::FromPy::from_py(&item)?);
        }
        return Ok(out);
    }
    let name = obj
        .get_type()
        .name()
        .map(|s| s.to_string())
        .unwrap_or_else(|_| "object".to_string());
    Err(format!("TypeError: '{name}' object is not iterable"))
}

fn build_argv_inner(
    exe: Vec<String>,
    appid: i64,
    depots: Bound<'_, PyAny>,
    dest: Bound<'_, PyAny>,
    creds: Option<Bound<'_, PyAny>>,
    branch: String,
    language: String,
    max_threads: i64,
    validate: bool,
    filelist: String,
    manifest_files: Option<Bound<'_, PyAny>>,
    keys_file: Option<Bound<'_, PyAny>>,
    app_token: String,
    extra: Option<Bound<'_, PyAny>>,
    version: Option<Bound<'_, PyAny>>,
) -> Result<Vec<String>, String> {
    if let Some(c) = &creds {
        let value: serde_json::Value = crate::pyconv::FromPy::from_py(c)?;
        let truthy = match &value {
            serde_json::Value::Null => false,
            serde_json::Value::Bool(b) => *b,
            serde_json::Value::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
            serde_json::Value::String(s) => !s.is_empty(),
            serde_json::Value::Array(a) => !a.is_empty(),
            serde_json::Value::Object(o) => !o.is_empty(),
        };
        let credentials = value.as_object().is_some_and(|o| {
            (o.get("$object").and_then(|v| v.as_str()) == Some("Credentials")
                && o.get("attrs").is_some_and(|v| v.is_object()))
                || (o.len() == 1
                    && o.get("$object")
                        .and_then(|v| v.as_object())
                        .and_then(|inner| inner.get("$object"))
                        .and_then(|v| v.as_str())
                        == Some("Credentials"))
        });
        if truthy && !credentials {
            let name = c
                .get_type()
                .name()
                .map(|s| s.to_string())
                .unwrap_or_else(|_| "object".to_string());
            return Err(format!(
                "AttributeError: '{name}' object has no attribute 'anonymous'"
            ));
        }
    }
    let depots: Vec<serde_json::Value> = iter_depot_values(&depots)?;
    let dest: std::path::PathBuf = path_arg(&dest)?;
    let creds: Option<serde_json::Value> = match &creds {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let manifest_files: Option<serde_json::Value> = match &manifest_files {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let keys_file: Option<std::path::PathBuf> = match &keys_file {
        None => None,
        Some(v) => Some(path_arg(v)?),
    };
    let extra: Option<Vec<String>> = match &extra {
        None => None,
        Some(v) => Some(
            crate::pyconv::FromPy::from_py(v).map_err(|e| crate::pyconv::argument("extra", e))?,
        ),
    };
    let version: Option<serde_json::Value> = match &version {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::build_argv(
        exe,
        appid,
        depots,
        dest,
        creds,
        branch,
        language,
        max_threads,
        validate,
        filelist,
        manifest_files,
        keys_file,
        app_token,
        extra,
        version,
    )?;
    Ok(out)
}

/// `build_argv`.
#[pyfunction]
#[pyo3(name = "build_argv", signature = (exe, *, appid, depots, dest, creds=None, branch=String::from(""), language=String::from(""), max_threads=0, validate=None, filelist=String::from(""), manifest_files=None, keys_file=None, app_token=String::from(""), extra=None, version=None))]
fn build_argv_py(
    #[pyo3(from_py_with = crate::py_str::list_exe)] exe: Vec<String>,
    appid: i64,
    depots: Bound<'_, PyAny>,
    dest: Bound<'_, PyAny>,
    creds: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_branch)] branch: String,
    #[pyo3(from_py_with = crate::py_str::one_language)] language: String,
    max_threads: i64,
    validate: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_filelist)] filelist: String,
    manifest_files: Option<Bound<'_, PyAny>>,
    keys_file: Option<Bound<'_, PyAny>>,
    #[pyo3(from_py_with = crate::py_str::one_app_token)] app_token: String,
    #[pyo3(from_py_with = crate::pyconv::given)] extra: Option<Bound<'_, PyAny>>,
    version: Option<Bound<'_, PyAny>>,
) -> PyResult<Vec<String>> {
    let validate = validate
        .as_ref()
        .is_some_and(|v| v.is_truthy().unwrap_or(false));
    build_argv_inner(
        exe,
        appid,
        depots,
        dest,
        creds,
        branch,
        language,
        max_threads,
        validate,
        filelist,
        manifest_files,
        keys_file,
        app_token,
        extra,
        version,
    )
    .map_err(crate::error)
}

fn build_plan_inner(
    appid: i64,
    depots: Bound<'_, PyAny>,
    dest: Bound<'_, PyAny>,
    branch: Option<String>,
    include_shared: bool,
    include_language: bool,
    only: Option<Bound<'_, PyAny>>,
    exclude: Option<Bound<'_, PyAny>>,
) -> Result<serde_json::Value, String> {
    let depots: Vec<serde_json::Value> = iter_depot_values(&depots)?;
    let dest: std::path::PathBuf = path_arg(&dest)?;
    let only: Option<Vec<i64>> = match &only {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let exclude: Option<Vec<i64>> = match &exclude {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::build_plan(
        appid,
        depots,
        dest,
        branch,
        include_shared,
        include_language,
        only,
        exclude,
    )?;
    Ok(out)
}

/// `build_plan`.
#[pyfunction]
#[pyo3(name = "build_plan", signature = (appid, depots, dest, branch=Some(String::from("public")), include_shared=None, include_language=None, only=None, exclude=None))]
fn build_plan_py(
    py: Python<'_>,
    appid: i64,
    depots: Bound<'_, PyAny>,
    dest: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::optional_branch)] branch: Option<String>,
    include_shared: Option<Bound<'_, PyAny>>,
    include_language: Option<Bound<'_, PyAny>>,
    only: Option<Bound<'_, PyAny>>,
    exclude: Option<Bound<'_, PyAny>>,
) -> PyResult<Py<PyAny>> {
    let include_shared = include_shared
        .as_ref()
        .is_some_and(|v| v.is_truthy().unwrap_or(false));
    let include_language = include_language
        .as_ref()
        .is_some_and(|v| v.is_truthy().unwrap_or(false));
    build_plan_inner(
        appid,
        depots,
        dest,
        branch,
        include_shared,
        include_language,
        only,
        exclude,
    )
    .map_err(crate::error)
    .and_then(|v| to_py_plan(py, v))
}

fn to_py_plan(py: Python<'_>, value: serde_json::Value) -> PyResult<Py<PyAny>> {
    match value {
        serde_json::Value::Object(o) if o.len() == 1 && o.get("$tuple").is_some() => {
            let Some(serde_json::Value::Array(items)) = o.into_iter().next().map(|(_, v)| v) else {
                return Err(pyo3::exceptions::PyTypeError::new_err("bad tuple"));
            };
            let values: Vec<Py<PyAny>> = items
                .into_iter()
                .map(|item| to_py_plan(py, item))
                .collect::<PyResult<_>>()?;
            Ok(pyo3::types::PyTuple::new(py, values)?.unbind().into())
        }
        serde_json::Value::Array(items) => {
            let values: Vec<Py<PyAny>> = items
                .into_iter()
                .map(|item| to_py_plan(py, item))
                .collect::<PyResult<_>>()?;
            Ok(pyo3::types::PyList::new(py, values)?.unbind().into())
        }
        serde_json::Value::Object(o)
            if o.len() == 2
                && o.get("$object").and_then(|v| v.as_str()) == Some("Depot")
                && o.get("attrs").is_some_and(|v| v.is_object()) =>
        {
            let Some(serde_json::Value::Object(attrs)) = o.get("attrs") else {
                return crate::pyconv::ToPy::into_py(serde_json::Value::Object(o), py);
            };
            let kwargs = pyo3::types::PyDict::new(py);
            for (key, item) in attrs {
                kwargs.set_item(key, crate::pyconv::ToPy::into_py(item.clone(), py)?)?;
            }
            let class = py.import("appinfo")?.getattr("Depot")?;
            Ok(class.call((), Some(&kwargs))?.unbind())
        }
        other => crate::pyconv::ToPy::into_py(other, py),
    }
}

fn refused_a_credential_inner(result: Bound<'_, PyAny>) -> Result<bool, String> {
    let result: serde_json::Value = crate::pyconv::FromPy::from_py(&result)?;
    let out = port::refused_a_credential(result)?;
    Ok(out)
}

/// `refused_a_credential`.
#[pyfunction]
#[pyo3(name = "refused_a_credential", signature = (result))]
fn refused_a_credential_py(result: Bound<'_, PyAny>) -> PyResult<bool> {
    refused_a_credential_inner(result).map_err(crate::error)
}

fn filtered_flags_inner(flags: Vec<String>) -> Result<Vec<String>, String> {
    let out = port::filtered_flags(flags)?;
    Ok(out)
}

/// `filtered_flags`.
#[pyfunction]
#[pyo3(name = "filtered_flags", signature = (flags))]
fn filtered_flags_py(
    #[pyo3(from_py_with = crate::py_str::list_flags)] flags: Vec<String>,
) -> PyResult<Vec<String>> {
    filtered_flags_inner(flags).map_err(crate::error)
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::manifest_dates_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::transferred_bytes_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::redact_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::flags_in_binary_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::build_argv_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::build_plan_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::refused_a_credential_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::filtered_flags_py, m)?)?;
    Ok(())
}
