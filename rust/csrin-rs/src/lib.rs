//! Python bindings for `csrin.py`: generated from the signatures in `port.rs` by rust-anything.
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

        const ORIGINAL_PACKAGES: &[&str] = &["csrin"];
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
    const ORIGINAL_PACKAGES: &[&str] = &["csrin"];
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

    pub fn one_charset(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "charset")
    }

    pub fn one_fallback(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "fallback")
    }

    #[allow(dead_code)]
    pub fn one_forum_id(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "forum_id")
    }

    pub fn one_href(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "href")
    }

    pub fn one_html(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "html")
    }

    pub fn one_name(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "name")
    }

    pub fn one_term(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "term")
    }

    pub fn one_url(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "url")
    }

    pub fn optional_page_url(obj: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
        optional(obj, "page_url")
    }

    pub fn optional_forum_id(obj: &Bound<'_, PyAny>) -> PyResult<Option<String>> {
        optional(obj, "forum_id")
    }
}

fn forum_url_inner(forum_id: String, page: i64) -> Result<String, String> {
    let out = port::forum_url(forum_id, page)?;
    Ok(out)
}

/// `forum_url`.
#[pyfunction]
#[pyo3(name = "forum_url", signature = (forum_id=None, page=0))]
fn forum_url_py(
    #[pyo3(from_py_with = crate::py_str::optional_forum_id)] forum_id: Option<String>,
    page: i64,
) -> PyResult<String> {
    forum_url_inner(forum_id.unwrap_or_default(), page).map_err(crate::error)
}

fn search_url_inner(term: String, forum_id: String, page: i64) -> Result<String, String> {
    let out = port::search_url(term, forum_id, page)?;
    Ok(out)
}

/// `search_url`.
#[pyfunction]
#[pyo3(name = "search_url", signature = (term, forum_id=None, page=0))]
fn search_url_py(
    #[pyo3(from_py_with = crate::py_str::one_term)] term: String,
    #[pyo3(from_py_with = crate::py_str::optional_forum_id)] forum_id: Option<String>,
    page: i64,
) -> PyResult<String> {
    search_url_inner(term, forum_id.unwrap_or_default(), page).map_err(crate::error)
}

fn topic_url_inner(topic_id: Bound<'_, PyAny>, start: i64) -> Result<String, String> {
    let topic_id: serde_json::Value = crate::pyconv::FromPy::from_py(&topic_id)?;
    let out = port::topic_url(topic_id, start)?;
    Ok(out)
}

/// `topic_url`.
#[pyfunction]
#[pyo3(name = "topic_url", signature = (topic_id, start=0))]
fn topic_url_py(topic_id: Bound<'_, PyAny>, start: i64) -> PyResult<String> {
    topic_url_inner(topic_id, start).map_err(crate::error)
}

fn absolute_inner(href: String, page_url: Option<String>) -> Result<String, String> {
    let out = port::absolute(href, page_url)?;
    Ok(out)
}

/// `absolute`.
#[pyfunction]
#[pyo3(name = "absolute", signature = (href, page_url=default_page_url()))]
fn absolute_py(
    #[pyo3(from_py_with = crate::py_str::one_href)] href: String,
    #[pyo3(from_py_with = crate::py_str::optional_page_url)] page_url: Option<String>,
) -> PyResult<String> {
    absolute_inner(href, page_url).map_err(crate::error)
}

fn topic_id_of_inner(url: String) -> Result<String, String> {
    let out = port::topic_id_of(url)?;
    Ok(out)
}

/// `topic_id_of`.
#[pyfunction]
#[pyo3(name = "topic_id_of", signature = (url))]
fn topic_id_of_py(#[pyo3(from_py_with = crate::py_str::one_url)] url: String) -> PyResult<String> {
    topic_id_of_inner(url).map_err(crate::error)
}

fn text_of_inner(html: String) -> Result<String, String> {
    let out = port::text_of(html)?;
    Ok(out)
}

/// `text_of`.
#[pyfunction]
#[pyo3(name = "text_of", signature = (html))]
fn text_of_py(#[pyo3(from_py_with = crate::py_str::one_html)] html: String) -> PyResult<String> {
    text_of_inner(html).map_err(crate::error)
}

fn anchors_inner(html: String) -> Result<Vec<serde_json::Value>, String> {
    let out = port::anchors(html)?;
    Ok(out)
}

/// `anchors`.
#[pyfunction]
#[pyo3(name = "anchors", signature = (html))]
fn anchors_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_html)] html: String,
) -> PyResult<Py<PyAny>> {
    anchors_inner(html)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn topic_rows_inner(
    html: String,
    page_url: Option<String>,
) -> Result<Vec<serde_json::Value>, String> {
    let out = port::topic_rows(html, page_url)?;
    Ok(out)
}

/// `topic_rows`.
#[pyfunction]
#[pyo3(name = "topic_rows", signature = (html, page_url=default_page_url()))]
fn topic_rows_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_html)] html: String,
    #[pyo3(from_py_with = crate::py_str::optional_page_url)] page_url: Option<String>,
) -> PyResult<Py<PyAny>> {
    let out = topic_rows_inner(html, page_url).map_err(crate::error)?;
    to_py_object(py, &serde_json::Value::Array(out))
}

fn thread_title_inner(html: String) -> Result<String, String> {
    let out = port::thread_title(html)?;
    Ok(out)
}

/// `thread_title`.
#[pyfunction]
#[pyo3(name = "thread_title", signature = (html))]
fn thread_title_py(
    #[pyo3(from_py_with = crate::py_str::one_html)] html: String,
) -> PyResult<String> {
    thread_title_inner(html).map_err(crate::error)
}

fn downloads_of_inner(
    html: String,
    page_url: Option<String>,
) -> Result<Vec<serde_json::Value>, String> {
    let out = port::downloads_of(html, page_url)?;
    Ok(out)
}

/// `downloads_of`.
#[pyfunction]
#[pyo3(name = "downloads_of", signature = (html, page_url=default_page_url()))]
fn downloads_of_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_html)] html: String,
    #[pyo3(from_py_with = crate::py_str::optional_page_url)] page_url: Option<String>,
) -> PyResult<Py<PyAny>> {
    let out = downloads_of_inner(html, page_url).map_err(crate::error)?;
    to_py_object(py, &serde_json::Value::Array(out))
}

fn links_of_inner(
    html: String,
    page_url: Option<String>,
) -> Result<Vec<serde_json::Value>, String> {
    let out = port::links_of(html, page_url)?;
    Ok(out)
}

/// `links_of`.
#[pyfunction]
#[pyo3(name = "links_of", signature = (html, page_url=default_page_url()))]
fn links_of_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_html)] html: String,
    #[pyo3(from_py_with = crate::py_str::optional_page_url)] page_url: Option<String>,
) -> PyResult<Py<PyAny>> {
    let out = links_of_inner(html, page_url).map_err(crate::error)?;
    to_py_object(py, &serde_json::Value::Array(out))
}

fn page_count_inner(html: String) -> Result<i64, String> {
    let out = port::page_count(html)?;
    Ok(out)
}

/// `page_count`.
#[pyfunction]
#[pyo3(name = "page_count", signature = (html))]
fn page_count_py(#[pyo3(from_py_with = crate::py_str::one_html)] html: String) -> PyResult<i64> {
    page_count_inner(html).map_err(crate::error)
}

fn is_login_wall_inner(html: String, status: i64) -> Result<bool, String> {
    let out = port::is_login_wall(html, status)?;
    Ok(out)
}

/// `is_login_wall`.
#[pyfunction]
#[pyo3(name = "is_login_wall", signature = (html, status=200))]
fn is_login_wall_py(
    #[pyo3(from_py_with = crate::py_str::one_html)] html: String,
    status: i64,
) -> PyResult<bool> {
    is_login_wall_inner(html, status).map_err(crate::error)
}

fn safe_name_inner(name: String, fallback: String) -> Result<String, String> {
    let out = port::safe_name(name, fallback)?;
    Ok(out)
}

/// `safe_name`.
#[pyfunction]
#[pyo3(name = "safe_name", signature = (name, fallback=String::from("download")))]
fn safe_name_py(
    #[pyo3(from_py_with = crate::py_str::one_name)] name: String,
    #[pyo3(from_py_with = crate::py_str::one_fallback)] fallback: String,
) -> PyResult<String> {
    safe_name_inner(name, fallback).map_err(crate::error)
}

fn default_page_url() -> Option<String> {
    Some(String::from("https://cs.rin.ru/forum/"))
}

fn py_err_string(py: Python<'_>, err: pyo3::PyErr) -> String {
    let class = err
        .get_type(py)
        .name()
        .map(|name| name.to_string())
        .unwrap_or_default();
    format!("{class}: {}", err.value(py))
}

/// Build the kept `csrin` dataclasses for object markers in a port result.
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
                && matches!(
                    class.as_str(),
                    "Topic" | "Download" | "Link" | "Thread" | "Search"
                )
            {
                let target = py.import("csrin")?.getattr(class.as_str())?;
                let kwargs = pyo3::types::PyDict::new(py);
                for (key, item) in attrs {
                    kwargs.set_item(key, to_py_object(py, item)?)?;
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

fn py_decode(raw: &[u8], encoding: &str, replace: bool) -> Result<Option<String>, String> {
    Python::attach(|py| {
        let bytes = pyo3::types::PyBytes::new(py, raw);
        let result = if replace {
            bytes.call_method1("decode", (encoding, "replace"))
        } else {
            bytes.call_method1("decode", (encoding,))
        };
        match result {
            Ok(text) => text
                .extract::<String>()
                .map(Some)
                .map_err(|e| py_err_string(py, e)),
            Err(err) => {
                let class = err
                    .get_type(py)
                    .name()
                    .map(|name| name.to_string())
                    .unwrap_or_default();
                if class == "LookupError" || class == "UnicodeDecodeError" {
                    Ok(None)
                } else {
                    Err(py_err_string(py, err))
                }
            }
        }
    })
}

fn py_lower(text: &str) -> String {
    Python::attach(|py| -> Option<String> {
        pyo3::types::PyString::new(py, text)
            .call_method0("lower")
            .ok()?
            .extract::<String>()
            .ok()
    })
    .unwrap_or_else(|| text.to_lowercase())
}

fn py_unescape(text: &str) -> String {
    Python::attach(|py| -> Option<String> {
        py.import("html")
            .ok()?
            .call_method1("unescape", (text,))
            .ok()?
            .extract::<String>()
            .ok()
    })
    .unwrap_or_else(|| text.to_string())
}

fn py_collapse(text: &str) -> String {
    Python::attach(|py| -> Option<String> {
        let parts = pyo3::types::PyString::new(py, text)
            .call_method0("split")
            .ok()?;
        pyo3::types::PyString::new(py, " ")
            .call_method1("join", (parts,))
            .ok()?
            .extract::<String>()
            .ok()
    })
    .unwrap_or_else(|| text.split_whitespace().collect::<Vec<_>>().join(" "))
}

fn py_str_json(json_text: &str) -> String {
    Python::attach(|py| -> Option<String> {
        let parsed = py
            .import("json")
            .ok()?
            .call_method1("loads", (json_text,))
            .ok()?;
        py.import("builtins")
            .ok()?
            .getattr("str")
            .ok()?
            .call1((parsed,))
            .ok()?
            .extract::<String>()
            .ok()
    })
    .unwrap_or_else(|| json_text.to_string())
}

fn py_isdigit(text: &str) -> bool {
    Python::attach(|py| -> Option<bool> {
        pyo3::types::PyString::new(py, text)
            .call_method0("isdigit")
            .ok()?
            .extract::<bool>()
            .ok()
    })
    .unwrap_or_else(|| !text.is_empty() && text.chars().all(|ch| ch.is_ascii_digit()))
}

fn py_int(text: &str) -> Result<i64, String> {
    Python::attach(|py| {
        let int_fn = py
            .import("builtins")
            .and_then(|builtins| builtins.getattr("int"))
            .map_err(|err| py_err_string(py, err))?;
        let out = int_fn
            .call1((text,))
            .map_err(|err| py_err_string(py, err))?;
        out.extract::<i64>().map_err(|err| py_err_string(py, err))
    })
}

fn py_strip_nondigits(text: &str) -> String {
    Python::attach(|py| -> Option<String> {
        py.import("re")
            .ok()?
            .call_method1("sub", ("\\D", "", text))
            .ok()?
            .extract::<String>()
            .ok()
    })
    .unwrap_or_else(|| text.chars().filter(|ch| ch.is_ascii_digit()).collect())
}

fn py_urlencode(pairs: &[(String, String)]) -> Result<String, String> {
    Python::attach(|py| {
        let list = pyo3::types::PyList::empty(py);
        for (key, value) in pairs {
            list.append((key.as_str(), value.as_str()))
                .map_err(|err| py_err_string(py, err))?;
        }
        let encoded = py
            .import("urllib.parse")
            .and_then(|module| module.call_method1("urlencode", (list,)))
            .map_err(|err| py_err_string(py, err))?;
        encoded
            .extract::<String>()
            .map_err(|err| py_err_string(py, err))
    })
}

fn py_urljoin(base: &str, href: &str) -> String {
    Python::attach(|py| -> Option<String> {
        py.import("urllib.parse")
            .ok()?
            .call_method1("urljoin", (base, href))
            .ok()?
            .extract::<String>()
            .ok()
    })
    .unwrap_or_else(|| href.to_string())
}

fn py_urlsplit(url: &str) -> Result<port::UrlParts, String> {
    Python::attach(|py| {
        let parsed = py
            .import("urllib.parse")
            .and_then(|module| module.call_method1("urlsplit", (url,)))
            .map_err(|err| py_err_string(py, err))?;
        let get = |name: &str| -> Result<String, String> {
            parsed
                .getattr(name)
                .and_then(|value| value.extract::<String>())
                .map_err(|err| py_err_string(py, err))
        };
        Ok(port::UrlParts {
            scheme: get("scheme")?,
            netloc: get("netloc")?,
            path: get("path")?,
            query: get("query")?,
        })
    })
}

fn py_parse_qsl(query: &str, keep_blank: bool) -> Result<Vec<(String, String)>, String> {
    Python::attach(|py| {
        let kwargs = pyo3::types::PyDict::new(py);
        kwargs
            .set_item("keep_blank_values", keep_blank)
            .map_err(|err| py_err_string(py, err))?;
        let result = py
            .import("urllib.parse")
            .and_then(|module| module.call_method("parse_qsl", (query,), Some(&kwargs)))
            .map_err(|err| py_err_string(py, err))?;
        result
            .extract::<Vec<(String, String)>>()
            .map_err(|err| py_err_string(py, err))
    })
}

fn py_urlunsplit(scheme: &str, netloc: &str, path: &str, query: &str) -> Result<String, String> {
    Python::attach(|py| {
        let result = py
            .import("urllib.parse")
            .and_then(|module| {
                module.call_method1("urlunsplit", ((scheme, netloc, path, query, ""),))
            })
            .map_err(|err| py_err_string(py, err))?;
        result
            .extract::<String>()
            .map_err(|err| py_err_string(py, err))
    })
}

fn decode_inner(raw: Bound<'_, PyAny>, charset: String) -> Result<String, String> {
    let raw: Vec<u8> = crate::pyconv::FromPy::from_py(&raw)?;
    let out = port::decode(raw, charset)?;
    Ok(out)
}

/// `decode`.
#[pyfunction]
#[pyo3(name = "decode", signature = (raw, charset=String::from("")))]
fn decode_py(
    raw: Bound<'_, PyAny>,
    #[pyo3(from_py_with = crate::py_str::one_charset)] charset: String,
) -> PyResult<String> {
    decode_inner(raw, charset).map_err(crate::error)
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::forum_url_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::search_url_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::topic_url_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::absolute_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::topic_id_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::text_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::anchors_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::topic_rows_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::thread_title_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::downloads_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::links_of_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::page_count_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::is_login_wall_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::safe_name_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::decode_py, m)?)?;
    port::set_python_helpers(
        py_decode,
        py_lower,
        py_unescape,
        py_collapse,
        py_str_json,
        py_isdigit,
        py_int,
        py_strip_nondigits,
        py_urlencode,
        py_urljoin,
        py_urlsplit,
        py_parse_qsl,
        py_urlunsplit,
    );
    Ok(())
}
