//! Python bindings for `upload.py`: generated from the signatures in `port.rs` by rust-anything.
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

        const ORIGINAL_PACKAGES: &[&str] = &["upload"];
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
    const ORIGINAL_PACKAGES: &[&str] = &["upload"];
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

    pub fn one_prefix(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "prefix")
    }

    pub fn one_separator(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "separator")
    }

    pub fn one_token(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "token")
    }

    pub fn one_want(obj: &Bound<'_, PyAny>) -> PyResult<String> {
        one(obj, "want")
    }
}

fn leading_zero_bits_inner(digest: Bound<'_, PyAny>) -> Result<i64, String> {
    let digest: Vec<u8> = crate::pyconv::FromPy::from_py(&digest)?;
    let out = port::leading_zero_bits(digest)?;
    Ok(out)
}

/// `leading_zero_bits`.
#[pyfunction]
#[pyo3(name = "leading_zero_bits", signature = (digest))]
fn leading_zero_bits_py(digest: Bound<'_, PyAny>) -> PyResult<i64> {
    leading_zero_bits_inner(digest).map_err(crate::error)
}

fn solve_inner(prefix: String, bits: i64, separator: String) -> Result<i64, String> {
    let out = port::solve(prefix, bits, separator)?;
    Ok(out)
}

/// `solve`.
#[pyfunction]
#[pyo3(name = "solve", signature = (prefix, bits, separator=String::from(".")))]
fn solve_py(
    #[pyo3(from_py_with = crate::py_str::one_prefix)] prefix: String,
    bits: i64,
    #[pyo3(from_py_with = crate::py_str::one_separator)] separator: String,
) -> PyResult<i64> {
    solve_inner(prefix, bits, separator).map_err(crate::error)
}

/// Build the kept `Host` and `Liveness` dataclasses for object markers in a port result.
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
            if o.len() == 1 && o.keys().next().is_some_and(|key| key.starts_with('$')) {
                return crate::pyconv::to_py(py, value);
            }
            if o.len() == 2
                && let (
                    Some(serde_json::Value::String(cls)),
                    Some(serde_json::Value::Object(attrs)),
                ) = (o.get("$object"), o.get("attrs"))
                && (cls == "Host" || cls == "Liveness")
            {
                let class = py.import("upload")?.getattr(cls.as_str())?;
                let kwargs = pyo3::types::PyDict::new(py);
                for (key, item) in attrs {
                    kwargs.set_item(key, to_py_object(py, item)?)?;
                }
                return Ok(class.call((), Some(&kwargs))?.unbind());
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

fn python_transport(request: &crate::port::HttpRequest) -> crate::port::HttpResult {
    use crate::port::HttpResult;
    Python::attach(|py| -> Result<HttpResult, String> {
        let urllib = py
            .import("urllib.request")
            .map_err(|error| format!("RuntimeError: {error}"))?;
        let errors = py
            .import("urllib.error")
            .map_err(|error| format!("RuntimeError: {error}"))?;
        let headers = pyo3::types::PyDict::new(py);
        for (key, value) in &request.headers {
            headers
                .set_item(key, value)
                .map_err(|error| format!("RuntimeError: {error}"))?;
        }
        let kwargs = pyo3::types::PyDict::new(py);
        kwargs
            .set_item("headers", &headers)
            .map_err(|error| format!("RuntimeError: {error}"))?;
        kwargs
            .set_item("method", &request.method)
            .map_err(|error| format!("RuntimeError: {error}"))?;
        let built = urllib
            .getattr("Request")
            .and_then(|class| class.call((request.url.as_str(),), Some(&kwargs)))
            .map_err(|error| format!("RuntimeError: {error}"))?;
        let open_kwargs = pyo3::types::PyDict::new(py);
        open_kwargs
            .set_item("timeout", request.timeout)
            .map_err(|error| format!("RuntimeError: {error}"))?;
        let opened = if request.opener {
            py.import("upload")
                .and_then(|module| module.getattr("_KEY_OPENER"))
                .and_then(|opener| opener.call_method("open", (built,), Some(&open_kwargs)))
        } else {
            urllib
                .getattr("urlopen")
                .and_then(|open| open.call((built,), Some(&open_kwargs)))
        };
        let response = match opened {
            Ok(response) => response,
            Err(error) => {
                let value = error.value(py);
                let typed = |name: &str| -> Result<bool, String> {
                    errors
                        .getattr(name)
                        .and_then(|class| value.is_instance(&class))
                        .map_err(|err| format!("RuntimeError: {err}"))
                };
                if typed("HTTPError")? {
                    let code = value
                        .getattr("code")
                        .and_then(|code| code.extract::<i64>())
                        .map_err(|err| format!("RuntimeError: {err}"))?;
                    let body = value
                        .call_method0("read")
                        .ok()
                        .and_then(|raw| raw.extract::<Vec<u8>>().ok())
                        .unwrap_or_default();
                    return Ok(HttpResult::HttpError { code, body });
                }
                if typed("URLError")? {
                    let reason = value
                        .getattr("reason")
                        .ok()
                        .and_then(|reason| reason.str().ok())
                        .map(|reason| reason.to_string_lossy().into_owned())
                        .unwrap_or_default();
                    return Ok(HttpResult::UrlError { reason });
                }
                let builtins = py
                    .import("builtins")
                    .map_err(|err| format!("RuntimeError: {err}"))?;
                let timeout_type = builtins
                    .getattr("TimeoutError")
                    .map_err(|err| format!("RuntimeError: {err}"))?;
                if value
                    .is_instance(&timeout_type)
                    .map_err(|err| format!("RuntimeError: {err}"))?
                {
                    let reason = value
                        .str()
                        .map(|text| text.to_string_lossy().into_owned())
                        .unwrap_or_default();
                    return Ok(HttpResult::Timeout { reason });
                }
                let os_type = builtins
                    .getattr("OSError")
                    .map_err(|err| format!("RuntimeError: {err}"))?;
                if value
                    .is_instance(&os_type)
                    .map_err(|err| format!("RuntimeError: {err}"))?
                {
                    let reason = value
                        .str()
                        .map(|text| text.to_string_lossy().into_owned())
                        .unwrap_or_default();
                    return Ok(HttpResult::OsError { reason });
                }
                let kind = value
                    .get_type()
                    .name()
                    .map(|name| name.to_string())
                    .unwrap_or_else(|_| "Exception".to_string());
                let message = value
                    .str()
                    .map(|text| text.to_string_lossy().into_owned())
                    .unwrap_or_default();
                return Ok(HttpResult::Other {
                    message: format!("{kind}: {message}"),
                });
            }
        };
        let entered = response.call_method0("__enter__").unwrap_or(response);
        let status = entered
            .call_method0("getcode")
            .ok()
            .and_then(|code| code.extract::<Option<i64>>().ok())
            .flatten()
            .filter(|code| *code != 0)
            .unwrap_or(200);
        let read = entered
            .call_method0("read")
            .and_then(|raw| raw.extract::<Vec<u8>>());
        let _ = entered.call_method1("__exit__", (py.None(), py.None(), py.None()));
        match read {
            Ok(body) => Ok(HttpResult::Response { status, body }),
            Err(error) => {
                let message = error
                    .value(py)
                    .str()
                    .map(|text| text.to_string_lossy().into_owned())
                    .unwrap_or_else(|_| error.to_string());
                Ok(HttpResult::Other {
                    message: format!("RuntimeError: {message}"),
                })
            }
        }
    })
    .unwrap_or_else(|message| HttpResult::Other { message })
}

fn python_log(level: &str, message: &str) {
    let _ = Python::attach(|py| -> PyResult<()> {
        let log = py.import("log")?;
        let function = if level == "warn" {
            log.getattr("warn")?
        } else {
            log.getattr("note")?
        };
        function.call1((message,))?;
        Ok(())
    });
}

fn available_inner() -> Result<Vec<serde_json::Value>, String> {
    let out = port::available()?;
    Ok(out)
}

/// `available`.
#[pyfunction]
#[pyo3(name = "available", signature = ())]
fn available_py(py: Python<'_>) -> PyResult<Py<PyAny>> {
    available_inner()
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn find_inner(want: String) -> Result<serde_json::Value, String> {
    let out = port::find(want)?;
    Ok(out)
}

/// `find`.
#[pyfunction]
#[pyo3(name = "find", signature = (want))]
fn find_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_want)] want: String,
) -> PyResult<Py<PyAny>> {
    let value = find_inner(want).map_err(crate::error)?;
    to_py_object(py, &value)
}

fn wanted_inner(hosts: Bound<'_, PyAny>) -> Result<Vec<serde_json::Value>, String> {
    let hosts: serde_json::Value = crate::pyconv::FromPy::from_py(&hosts)?;
    let out = port::wanted(hosts)?;
    Ok(out)
}

/// `wanted`.
#[pyfunction]
#[pyo3(name = "wanted", signature = (hosts))]
fn wanted_py(py: Python<'_>, hosts: Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
    let out = wanted_inner(hosts).map_err(crate::error)?;
    to_py_object(py, &serde_json::Value::Array(out))
}

fn check_token_inner(
    token: String,
    opener: Option<Bound<'_, PyAny>>,
    timeout: i64,
) -> Result<serde_json::Value, String> {
    let opener: Option<serde_json::Value> = match &opener {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::check_token(token, opener, timeout)?;
    Ok(out)
}

/// `check_token`.
#[pyfunction]
#[pyo3(name = "check_token", signature = (token, *, opener=None, timeout=20))]
fn check_token_py(
    py: Python<'_>,
    #[pyo3(from_py_with = crate::py_str::one_token)] token: String,
    opener: Option<Bound<'_, PyAny>>,
    timeout: i64,
) -> PyResult<Py<PyAny>> {
    check_token_inner(token, opener, timeout)
        .map_err(crate::error)
        .and_then(|v| crate::pyconv::ToPy::into_py(v, py))
}

fn liveness_inner(
    hosts: Option<Bound<'_, PyAny>>,
    timeout: Option<i64>,
) -> Result<Vec<serde_json::Value>, String> {
    let hosts: Option<serde_json::Value> = match &hosts {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::liveness(hosts, timeout)?;
    Ok(out)
}

/// `liveness`.
#[pyfunction]
#[pyo3(name = "liveness", signature = (hosts=None, *, timeout=None))]
fn liveness_py(
    py: Python<'_>,
    hosts: Option<Bound<'_, PyAny>>,
    timeout: Option<i64>,
) -> PyResult<Py<PyAny>> {
    let out = liveness_inner(hosts, timeout).map_err(crate::error)?;
    to_py_object(py, &serde_json::Value::Array(out))
}

#[cfg(feature = "python-module")]
#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let _ = crate::NATIVE.set(m.py(), m.clone().unbind());
    port::set_transport(python_transport);
    port::set_logger(python_log);
    m.add_function(wrap_pyfunction!(crate::unpickled_error, m)?)?;
    m.add_function(wrap_pyfunction!(crate::leading_zero_bits_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::solve_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::available_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::find_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::wanted_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::check_token_py, m)?)?;
    m.add_function(wrap_pyfunction!(crate::liveness_py, m)?)?;
    Ok(())
}
