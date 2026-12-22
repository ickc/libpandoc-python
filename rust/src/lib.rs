//! `libpandoc._core`: libpandoc-rs for CPython, on bytes. The package's
//! Python code is above it (`src/libpandoc/__init__.py`); Pyodide's
//! `_wasm.py` has the same functions.
//!
//! The GIL is released while pandoc runs, so conversions in different Python
//! threads run in parallel, and taken again for a filter.
//!
//! Copyright (C) 2026 Kolen Cheung
//! SPDX-License-Identifier: GPL-2.0-or-later

#![forbid(unsafe_code)]

use std::collections::HashMap;
use std::ffi::{CStr, CString};
use std::sync::{Mutex, MutexGuard, PoisonError};

use libpandoc::CancelToken;
use libpandoc::binding::{self, Answer, Hook};
use pyo3::exceptions::{PyImportError, PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyTuple};

/// (status, output, error_kind, error_message, log)
type Result5<'py> = (
    i32,
    Bound<'py, PyBytes>,
    Option<String>,
    Option<String>,
    Bound<'py, PyBytes>,
);

fn answer<'py>(py: Python<'py>, r: libpandoc::Result<Answer>) -> PyResult<Result5<'py>> {
    let r = r.map_err(failed)?;
    Ok((
        r.status,
        PyBytes::new(py, &r.output),
        r.kind,
        r.message,
        PyBytes::new(py, &r.log),
    ))
}

/// A call that did not reach pandoc.
fn failed(e: libpandoc::Error) -> PyErr {
    PyRuntimeError::new_err(e.message)
}

/// The arguments, NUL-terminated.
fn strings(args: &Bound<'_, PyTuple>) -> PyResult<Vec<CString>> {
    args.iter()
        .map(|a| {
            CString::new(a.cast::<PyBytes>()?.as_bytes())
                .map_err(|_| PyValueError::new_err("embedded null byte"))
        })
        .collect()
}

fn borrowed(args: &[CString]) -> Vec<&CStr> {
    args.iter().map(CString::as_c_str).collect()
}

/// `call` with the Python functions `(doc, context) -> doc` as pandoc's
/// callbacks, the GIL released. The first exception one raises is raised
/// here, as it was, in place of pandoc's error, which has its text.
fn with_filters<T: Send>(
    py: Python<'_>,
    filters: &Bound<'_, PyTuple>,
    call: impl FnOnce(&mut [Hook<'_>]) -> T + Send,
) -> PyResult<T> {
    let fns: Vec<Py<PyAny>> = filters.iter().map(Bound::unbind).collect();
    let error: Mutex<Option<PyErr>> = Mutex::new(None);
    let result = py.detach(|| {
        let mut hooks: Vec<Hook<'_>> = fns
            .iter()
            .map(|f| {
                let error = &error;
                Hook(Box::new(move |doc: &[u8], context: &[u8]| {
                    Python::attach(|py| {
                        let run = || -> PyResult<Vec<u8>> {
                            let args = (PyBytes::new(py, doc), PyBytes::new(py, context));
                            let out = f.bind(py).call1(args)?;
                            Ok(out.cast::<PyBytes>()?.as_bytes().to_vec())
                        };
                        run().map_err(|e| {
                            let text = e.value(py).to_string();
                            locked(error).get_or_insert(e);
                            text.into()
                        })
                    })
                }))
            })
            .collect();
        call(&mut hooks)
    });
    match error.into_inner().unwrap_or_else(PoisonError::into_inner) {
        Some(e) => Err(e),
        None => Ok(result),
    }
}

fn locked<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(PoisonError::into_inner)
}

/// convert(options: bytes, input: bytes | None) -> (status, output, error_kind, error_message, log)
#[pyfunction]
fn convert<'py>(py: Python<'py>, options: &[u8], input: Option<&[u8]>) -> PyResult<Result5<'py>> {
    answer(py, py.detach(|| binding::convert(options, input, &mut [])))
}

/// As convert; the options name filters[i], a function (doc: bytes, context:
/// bytes) -> bytes, as {"type": "callback", "index": i}.
#[pyfunction]
fn convert_filters<'py>(
    py: Python<'py>,
    options: &[u8],
    input: Option<&[u8]>,
    filters: &Bound<'py, PyTuple>,
) -> PyResult<Result5<'py>> {
    answer(
        py,
        with_filters(py, filters, |hooks| binding::convert(options, input, hooks))?,
    )
}

/// convert_args(args: tuple[bytes, ...], input: bytes | None), as convert
#[pyfunction]
fn convert_args<'py>(
    py: Python<'py>,
    args: &Bound<'py, PyTuple>,
    input: Option<&[u8]>,
) -> PyResult<Result5<'py>> {
    let args = strings(args)?;
    answer(
        py,
        py.detach(|| binding::convert_args(&borrowed(&args), input, &mut [])),
    )
}

/// As convert_args; the arguments name filters[i] as
/// --lua-filter=libpandoc:callback/i.
#[pyfunction]
fn convert_args_filters<'py>(
    py: Python<'py>,
    args: &Bound<'py, PyTuple>,
    input: Option<&[u8]>,
    filters: &Bound<'py, PyTuple>,
) -> PyResult<Result5<'py>> {
    let args = strings(args)?;
    let run = |hooks: &mut [Hook<'_>]| binding::convert_args(&borrowed(&args), input, hooks);
    answer(py, with_filters(py, filters, run)?)
}

/// main(argv: tuple[bytes, ...], filters: bytes | None, callbacks: tuple) ->
/// int: the pandoc command in this process (argv[0]: the program's name); a
/// callback's exception is raised after pandoc has reported the failure.
#[pyfunction]
fn main(
    py: Python<'_>,
    argv: &Bound<'_, PyTuple>,
    filters: Option<&[u8]>,
    callbacks: &Bound<'_, PyTuple>,
) -> PyResult<i32> {
    let args = strings(argv)?;
    let run = |hooks: &mut [Hook<'_>]| binding::main(&borrowed(&args), filters, hooks);
    with_filters(py, callbacks, run)?.map_err(failed)
}

/// read_many(request: bytes), as convert
#[pyfunction]
fn read_many<'py>(py: Python<'py>, request: &[u8]) -> PyResult<Result5<'py>> {
    answer(py, py.detach(|| binding::read_many(request)))
}

/// query(query: bytes), as convert
#[pyfunction]
fn query<'py>(py: Python<'py>, query: &[u8]) -> PyResult<Result5<'py>> {
    answer(py, py.detach(|| binding::query(query)))
}

/// set_num_threads(n: int) -> int: the number of pandoc's threads, until they
/// have grown; the number in effect
#[pyfunction]
fn set_num_threads(py: Python<'_>, n: i32) -> i32 {
    py.detach(|| binding::set_num_threads(n))
}

/// The cancel tokens Python holds, by number.
static TOKENS: Mutex<Option<HashMap<i64, CancelToken>>> = Mutex::new(None);

/// cancel_token_new() -> int: a cancel token (0: pandoc's runtime isn't running)
#[pyfunction]
fn cancel_token_new(py: Python<'_>) -> i64 {
    py.detach(|| match CancelToken::new() {
        Ok(t) => {
            let id = t.id();
            locked(&TOKENS).get_or_insert_default().insert(id, t);
            id
        }
        Err(_) => 0,
    })
}

/// cancel(token: int) -> int: cancel the calls using it (0; -1: no such token)
#[pyfunction]
fn cancel(py: Python<'_>, token: i64) -> i32 {
    py.detach(|| {
        let t = locked(&TOKENS)
            .as_ref()
            .and_then(|m| m.get(&token).cloned());
        t.map_or(-1, |t| {
            t.cancel();
            0
        })
    })
}

/// cancel_token_free(token: int) -> None: forget a token
#[pyfunction]
fn cancel_token_free(py: Python<'_>, token: i64) {
    py.detach(|| {
        let t = locked(&TOKENS).as_mut().and_then(|m| m.remove(&token));
        drop(t); // (the lock released)
    });
}

/// abi_version() -> int: LIBPANDOC_ABI_VERSION of the loaded library
#[pyfunction]
fn abi_version() -> i32 {
    binding::abi_version()
}

/// Low-level binding to libpandoc. Use the libpandoc package instead.
#[pymodule(gil_used = false)]
fn _core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    binding::load().map_err(|e| PyImportError::new_err(e.message))?;
    m.add("MIN_ABI_VERSION", binding::MIN_ABI_VERSION)?;
    m.add_function(wrap_pyfunction!(convert, m)?)?;
    m.add_function(wrap_pyfunction!(convert_filters, m)?)?;
    m.add_function(wrap_pyfunction!(convert_args, m)?)?;
    m.add_function(wrap_pyfunction!(convert_args_filters, m)?)?;
    m.add_function(wrap_pyfunction!(main, m)?)?;
    m.add_function(wrap_pyfunction!(read_many, m)?)?;
    m.add_function(wrap_pyfunction!(query, m)?)?;
    m.add_function(wrap_pyfunction!(set_num_threads, m)?)?;
    m.add_function(wrap_pyfunction!(cancel_token_new, m)?)?;
    m.add_function(wrap_pyfunction!(cancel, m)?)?;
    m.add_function(wrap_pyfunction!(cancel_token_free, m)?)?;
    m.add_function(wrap_pyfunction!(abi_version, m)?)?;
    Ok(())
}
