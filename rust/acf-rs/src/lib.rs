//! Python bindings for `acf.py`: generated from the signatures in `port.rs` by rust-anything.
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

        const ORIGINAL_PACKAGES: &[&str] = &["acf"];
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
    const ORIGINAL_PACKAGES: &[&str] = &["acf"];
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

    pub fn one_buildid(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "buildid")
    }

    pub fn one_config_vdf(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "config_vdf")
    }

    pub fn one_explicit(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "explicit")
    }

    pub fn one_installdir(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "installdir")
    }

    pub fn one_last_owner(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "last_owner")
    }

    #[allow(dead_code)]
    pub fn one_library(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "library")
    }

    pub fn one_name(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "name")
    }

    #[allow(dead_code)]
    pub fn one_steam_root(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "steam_root")
    }
}

fn library_roots_inner(explicit: String) -> Result<Vec<std::path::PathBuf>, String> {
    let out = port::library_roots(explicit)?;
    Ok(out)
}

/// `library_roots`.
#[pyfunction]
#[pyo3(name = "library_roots", signature = (explicit=String::from("")))]
fn library_roots_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_explicit)] explicit: String,
) -> PyResult<Py<PyAny>> {
    library_roots_inner(explicit)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn libraryfolders_path_inner(steam_root: Bound<'_, PyAny>) -> Result<std::path::PathBuf, String> {
    let steam_root: std::path::PathBuf = crate::pyconv::FromPy::from_py(&steam_root)?;
    let out = port::libraryfolders_path(steam_root)?;
    Ok(out)
}

/// `libraryfolders_path`.
#[pyfunction]
#[pyo3(name = "libraryfolders_path", signature = (steam_root))]
fn libraryfolders_path_py(py: Python<'_>, steam_root: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    libraryfolders_path_inner(steam_root)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn acf_path_inner(library: Bound<'_, PyAny>, appid: i64) -> Result<std::path::PathBuf, String> {
    let library: std::path::PathBuf = crate::pyconv::FromPy::from_py(&library)?;
    let out = port::acf_path(library, appid)?;
    Ok(out)
}

/// `acf_path`.
#[pyfunction]
#[pyo3(name = "acf_path", signature = (library, appid))]
fn acf_path_py(py: Python<'_>, library: Bound<'_, PyAny>, appid: i64) -> PyResult<Py<PyAny>> {
    acf_path_inner(library, appid)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn dumps_inner(tree: Bound<'_, PyAny>) -> Result<String, String> {
    let tree: serde_json::Value = crate::pyconv::FromPy::from_py(&tree)?;
    let out = port::dumps(tree)?;
    Ok(out)
}

/// `dumps`.
#[pyfunction]
#[pyo3(name = "dumps", signature = (tree))]
fn dumps_py(tree: Bound<'_, PyAny>) -> PyResult<String> {
    dumps_inner(tree).map_err(crate::error)
}

fn build_acf_inner(
    appid: i64,
    name: String,
    installdir: String,
    buildid: String,
    depots: Bound<'_, PyAny>,
    size_on_disk: i64,
    last_owner: String,
) -> Result<serde_json::Value, String> {
    let depots: serde_json::Value = crate::pyconv::FromPy::from_py(&depots)?;
    let out = port::build_acf(
        appid,
        name,
        installdir,
        buildid,
        depots,
        size_on_disk,
        last_owner,
    )?;
    Ok(out)
}

/// `build_acf`.
#[pyfunction]
#[pyo3(name = "build_acf", signature = (appid, name, installdir, buildid, depots, size_on_disk, last_owner=String::from("0")))]
fn build_acf_py(
    py: Python<'_>,
    appid: i64,
    #[pyo3(from_py_with = crate::py_str::one_name)] name: String,
    #[pyo3(from_py_with = crate::py_str::one_installdir)] installdir: String,
    #[pyo3(from_py_with = crate::py_str::one_buildid)] buildid: String,
    depots: Bound<'_, PyAny>,
    size_on_disk: i64,
    #[pyo3(from_py_with = crate::py_str::one_last_owner)] last_owner: String,
) -> PyResult<Py<PyAny>> {
    build_acf_inner(
        appid,
        name,
        installdir,
        buildid,
        depots,
        size_on_disk,
        last_owner,
    )
    .map_err(crate::error)
    .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn err_is(py: Python<'_>, err: &PyErr, module: &str, name: &str) -> bool {
    py.import(module)
        .and_then(|m| m.getattr(name))
        .is_ok_and(|cls| err.value(py).is_instance(&cls).unwrap_or(false))
}

fn err_text(py: Python<'_>, err: &PyErr) -> PyResult<String> {
    err.value(py).str()?.extract()
}

fn log_warn(py: Python<'_>, message: &str) -> PyResult<()> {
    py.import("log")?.getattr("warn")?.call1((message,))?;
    Ok(())
}

fn log_note(py: Python<'_>, message: &str) -> PyResult<()> {
    py.import("log")?.getattr("note")?.call1((message,))?;
    Ok(())
}

fn write_acf_impl(
    py: Python<'_>,
    appid: i64,
    name: String,
    installdir: String,
    buildid: String,
    depots: serde_json::Value,
    size_on_disk: i64,
    library: &Bound<'_, PyAny>,
    last_owner: String,
) -> PyResult<Option<Py<PyAny>>> {
    if let Some(message) = port::write_acf_guard(&depots).map_err(crate::error)? {
        log_warn(py, &message)?;
        return Ok(None);
    }
    let pathlib = py.import("pathlib")?;
    let target = pathlib
        .getattr("Path")?
        .call1((library,))?
        .call_method1("joinpath", ("steamapps",))?
        .call_method1("joinpath", (format!("appmanifest_{appid}.acf"),))?;
    let parent = target.getattr("parent")?;
    let safepath = py.import("safepath")?;
    if let Err(err) = safepath.getattr("makedirs")?.call1((library, &parent)) {
        if err_is(py, &err, "safepath", "Outside") {
            log_warn(py, &err_text(py, &err)?)?;
            return Ok(None);
        }
        if err_is(py, &err, "builtins", "OSError") {
            let parent_text: String = parent.str()?.extract()?;
            log_warn(
                py,
                &format!("could not create {parent_text}: {}", err_text(py, &err)?),
            )?;
            return Ok(None);
        }
        return Err(err);
    }
    let content = port::write_acf_content(
        appid,
        name,
        installdir,
        buildid,
        depots,
        size_on_disk,
        last_owner,
    )
    .map_err(crate::error)?;
    if let Err(err) = safepath
        .getattr("write_text")?
        .call1((library, &target, &content))
    {
        if err_is(py, &err, "safepath", "Outside") {
            log_warn(py, &err_text(py, &err)?)?;
            return Ok(None);
        }
        if err_is(py, &err, "builtins", "OSError") || err_is(py, &err, "builtins", "ValueError") {
            let target_text: String = target.str()?.extract()?;
            log_warn(
                py,
                &format!("could not write {target_text}: {}", err_text(py, &err)?),
            )?;
            return Ok(None);
        }
        return Err(err);
    }
    if let Err(err) = target.call_method1("chmod", (0o444u32,))
        && !err_is(py, &err, "builtins", "OSError")
    {
        return Err(err);
    }
    Ok(Some(target.unbind()))
}

/// `write_acf`.
#[pyfunction]
#[pyo3(name = "write_acf", signature = (appid, name, installdir, buildid, depots, size_on_disk, library, last_owner=String::from("0")))]
fn write_acf_py(
    py: Python<'_>,
    appid: i64,
    #[pyo3(from_py_with = crate::py_str::one_name)] name: String,
    #[pyo3(from_py_with = crate::py_str::one_installdir)] installdir: String,
    #[pyo3(from_py_with = crate::py_str::one_buildid)] buildid: String,
    depots: Bound<'_, PyAny>,
    size_on_disk: i64,
    library: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_last_owner)] last_owner: String,
) -> PyResult<Py<PyAny>> {
    let depots: serde_json::Value =
        crate::pyconv::FromPy::from_py(&depots).map_err(crate::error)?;
    match write_acf_impl(
        py,
        appid,
        name,
        installdir,
        buildid,
        depots,
        size_on_disk,
        &library,
        last_owner,
    )? {
        Some(path) => Ok(path),
        None => Ok(py.None()),
    }
}

fn ensure_library_has_app_impl(
    py: Python<'_>,
    library: &Bound<'_, PyAny>,
    appid: i64,
) -> PyResult<bool> {
    let pathlib = py.import("pathlib")?;
    let path = pathlib
        .getattr("Path")?
        .call1((library,))?
        .call_method1("joinpath", ("steamapps",))?
        .call_method1("joinpath", ("libraryfolders.vdf",))?;
    let wanted: String = library.str()?.extract()?;
    let mut tree_json = serde_json::json!({});
    let is_file = match path.call_method0("is_file") {
        Ok(value) => value.extract::<bool>().unwrap_or(false),
        Err(err) => {
            if err_is(py, &err, "builtins", "OSError") {
                false
            } else {
                return Err(err);
            }
        }
    };
    if is_file {
        let read: PyResult<serde_json::Value> = (|| {
            let kwargs = pyo3::types::PyDict::new(py);
            kwargs.set_item("encoding", "utf-8")?;
            kwargs.set_item("errors", "replace")?;
            let text = path.call_method("read_text", (), Some(&kwargs))?;
            let tree = py.import("vdf")?.getattr("loads")?.call1((text,))?;
            crate::pyconv::FromPy::from_py(&tree).map_err(crate::error)
        })();
        match read {
            Ok(value) => tree_json = value,
            Err(err)
                if err_is(py, &err, "builtins", "OSError")
                    || err_is(py, &err, "builtins", "ValueError") => {}
            Err(err) => return Err(err),
        }
    }
    let outcome = port::ensure_library_has_app(wanted, appid, tree_json).map_err(crate::error)?;
    if outcome.get("action").and_then(|v| v.as_str()) == Some("return") {
        return Ok(outcome
            .get("value")
            .and_then(|v| v.as_bool())
            .unwrap_or(false));
    }
    if let Some(note) = outcome.get("added_note").and_then(|v| v.as_str()) {
        log_note(py, note)?;
    }
    let content = outcome
        .get("content")
        .and_then(|v| v.as_str())
        .unwrap_or_default()
        .to_string();
    let safepath = py.import("safepath")?;
    let parent = path.getattr("parent")?;
    let path_text: String = path.str()?.extract()?;
    for step in 0..2 {
        let result = if step == 0 {
            safepath.getattr("makedirs")?.call1((library, &parent))
        } else {
            safepath
                .getattr("write_text")?
                .call1((library, &path, &content))
        };
        if let Err(err) = result {
            if err_is(py, &err, "safepath", "Outside") {
                log_warn(py, &err_text(py, &err)?)?;
                return Ok(false);
            }
            if err_is(py, &err, "builtins", "OSError") || err_is(py, &err, "builtins", "ValueError")
            {
                log_warn(
                    py,
                    &format!(
                        "could not update {path_text}: {} -- Steam will not show the game until that file names this library",
                        err_text(py, &err)?
                    ),
                )?;
                return Ok(false);
            }
            return Err(err);
        }
    }
    if let Some(note) = outcome.get("registered_note").and_then(|v| v.as_str()) {
        log_note(py, note)?;
    }
    Ok(true)
}

/// `ensure_library_has_app`.
#[pyfunction]
#[pyo3(name = "ensure_library_has_app", signature = (library, appid))]
fn ensure_library_has_app_py(
    py: Python<'_>,
    library: Bound<'_, PyAny>,
    appid: i64,
) -> PyResult<bool> {
    ensure_library_has_app_impl(py, &library, appid)
}

fn last_owner_impl(py: Python<'_>, hint: &str) -> PyResult<String> {
    let depotkeys = py.import("depotkeys")?;
    let found = depotkeys.getattr("find_config_vdf")?.call1((hint,))?;
    let mut tree = serde_json::Value::Null;
    if !found.is_none() {
        let bytes = match found.call_method0("read_bytes") {
            Ok(value) => Some(value),
            Err(err) => {
                if err_is(py, &err, "builtins", "OSError") {
                    None
                } else {
                    return Err(err);
                }
            }
        };
        if let Some(obj) = bytes {
            let raw = obj.cast::<pyo3::types::PyBytes>()?.as_bytes().to_vec();
            let binary = raw[..raw.len().min(4096)].contains(&0);
            let parsed: PyResult<Bound<'_, PyAny>> = (|| {
                let vdf = py.import("vdf")?;
                if binary {
                    vdf.getattr("loads_binary")?
                        .call1((pyo3::types::PyBytes::new(py, &raw),))
                } else {
                    let text = pyo3::types::PyBytes::new(py, &raw)
                        .call_method1("decode", ("utf-8", "replace"))?;
                    vdf.getattr("loads")?.call1((text,))
                }
            })();
            match parsed {
                Ok(tree_obj) => {
                    tree = crate::pyconv::FromPy::from_py(&tree_obj).map_err(crate::error)?;
                }
                Err(err)
                    if err_is(py, &err, "builtins", "OSError")
                        || err_is(py, &err, "builtins", "ValueError") => {}
                Err(err) => return Err(err),
            }
        }
    }
    port::last_owner(serde_json::json!({"tree": tree})).map_err(crate::error)
}

/// `last_owner`.
#[pyfunction]
#[pyo3(name = "last_owner", signature = (config_vdf=String::from("")))]
fn last_owner_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_config_vdf)] config_vdf: String,
) -> PyResult<String> {
    last_owner_impl(py, &config_vdf)
}

/// `emit_library`.
#[pyfunction]
#[pyo3(name = "emit_library", signature = (plan, dest, library=None, steam_root=None))]
fn emit_library_py(
    py: Python<'_>,
    plan: Bound<'_, PyAny>,
    dest: Bound<'_, PyAny>,
    library: Option<Bound<'_, PyAny>>,
    steam_root: Option<Bound<'_, PyAny>>,
) -> PyResult<String> {
    let plan: serde_json::Value = crate::pyconv::FromPy::from_py(&plan).map_err(crate::error)?;
    let dest: std::path::PathBuf = crate::pyconv::FromPy::from_py(&dest).map_err(crate::error)?;
    let library_val = match &library {
        Some(value) => crate::pyconv::FromPy::from_py(value).map_err(crate::error)?,
        None => serde_json::Value::Null,
    };
    let steam_val = match &steam_root {
        Some(value) => crate::pyconv::FromPy::from_py(value).map_err(crate::error)?,
        None => serde_json::Value::Null,
    };
    let outcome = port::emit_library(plan, dest, library_val, steam_val).map_err(crate::error)?;
    let appid = outcome.get("appid").and_then(|v| v.as_i64()).unwrap_or(0);
    let total_size = outcome
        .get("total_size")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
    let name = outcome
        .get("name")
        .and_then(|v| v.as_str())
        .unwrap_or_default()
        .to_string();
    let installdir = outcome
        .get("installdir")
        .and_then(|v| v.as_str())
        .unwrap_or_default()
        .to_string();
    let mut pairs: Vec<serde_json::Value> = Vec::new();
    if let Some(items) = outcome.get("depots").and_then(|v| v.as_array()) {
        for pair in items {
            if let Some(values) = pair.as_array()
                && values.len() == 2
            {
                pairs.push(serde_json::json!([values[0], values[1]]));
            }
        }
    }
    let depots = serde_json::json!({"$dict": pairs});
    let library_path = outcome
        .get("library_path")
        .and_then(|v| v.as_str())
        .unwrap_or_default()
        .to_string();
    let library_obj = py
        .import("pathlib")?
        .getattr("Path")?
        .call1((library_path,))?;
    let written = ensure_library_has_app_impl(py, &library_obj, appid)?;
    let owner = last_owner_impl(py, "")?;
    let acf = write_acf_impl(
        py,
        appid,
        name,
        installdir,
        "0".to_string(),
        depots,
        total_size,
        &library_obj,
        owner,
    )?;
    let _ = written;
    match acf {
        None => Ok("library registered, ACF not written".to_string()),
        Some(path) => path.bind(py).str()?.extract::<String>(),
    }
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::library_roots_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::libraryfolders_path_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::acf_path_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::dumps_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::build_acf_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::write_acf_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::ensure_library_has_app_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::last_owner_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::emit_library_py, m)?)?;
    Ok(())
}
