// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

use std::ffi::c_int;

use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::ffi;
use pyo3::ffi as pyo3_ffi;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyType};

mod fritcrypto;
mod rvz;
mod wii;

const MODULE: &str = "frit.native.dolphin._dolphin";

fn module_error<E: pyo3::PyTypeInfo>(name: &str, message: impl Into<String>) -> PyErr {
    let message = message.into();
    Python::attach(|py| {
        let class = PyModule::import(py, MODULE)
            .and_then(|module| module.getattr(name))
            .and_then(|obj| obj.cast_into::<PyType>().map_err(Into::into));
        match class {
            Ok(class) => PyErr::from_type(class, message),
            Err(_) => PyErr::new::<E, _>(message),
        }
    })
}

fn decode(message: &'static str) -> PyErr {
    module_error::<PyValueError>("DecodeError", message)
}

fn crypto_error(message: impl Into<String>) -> PyErr {
    module_error::<PyRuntimeError>("CryptoError", message)
}

fn be32(data: &[u8]) -> u32 {
    u32::from_be_bytes(data[..4].try_into().unwrap())
}

/// Return the selected implementations of single-message SHA-1, batched SHA-1, and AES.
#[pyfunction]
fn crypto_implementations(py: Python<'_>) -> PyResult<Bound<'_, PyDict>> {
    let dict = PyDict::new(py);
    for (name, implementation) in ["sha1", "sha1_many", "aes"]
        .into_iter()
        .zip(fritcrypto::implementations())
    {
        dict.set_item(name, implementation)?;
    }
    Ok(dict)
}

fn signed_size(size: isize, message: &'static str) -> PyResult<usize> {
    usize::try_from(size).map_err(|_| decode(message))
}

/// Decode WIA PURGE segments starting at `start` and verify the trailing SHA-1 digest.
#[pyfunction]
fn unpack_purge<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyBytes>,
    start: isize,
    expected_size: isize,
) -> PyResult<Bound<'py, PyBytes>> {
    let expected = signed_size(expected_size, "Invalid WIA PURGE decoded size")?;
    let data = data.as_bytes();
    let end = data
        .len()
        .checked_sub(20)
        .ok_or_else(|| decode("Truncated WIA PURGE data"))?;
    let start = signed_size(start, "Truncated WIA PURGE data")?;
    let body = data
        .get(start..end)
        .ok_or_else(|| decode("Truncated WIA PURGE data"))?;

    py.detach(|| {
        purge_segments(body, expected, |_, _| {})?;
        if fritcrypto::sha1(&data[..end]) != data[end..] {
            return Err(decode("WIA PURGE data SHA-1 mismatch"));
        }
        Ok(())
    })?;
    PyBytes::new_with(py, expected, |output| {
        py.detach(|| {
            purge_segments(body, expected, |offset, bytes| {
                output[offset..offset + bytes.len()].copy_from_slice(bytes);
            })
        })
    })
}

fn purge_segments(
    mut body: &[u8],
    expected: usize,
    mut segment: impl FnMut(usize, &[u8]),
) -> PyResult<()> {
    let mut written = 0;
    while !body.is_empty() {
        let (header, rest) = body
            .split_first_chunk::<8>()
            .ok_or_else(|| decode("Truncated WIA PURGE segment header"))?;
        let offset = be32(header) as usize;
        let size = be32(&header[4..]) as usize;
        let (bytes, rest) = rest
            .split_at_checked(size)
            .ok_or_else(|| decode("Truncated WIA PURGE segment"))?;
        if offset < written || offset > expected || size > expected - offset {
            return Err(decode("Invalid WIA PURGE segment"));
        }
        segment(offset, bytes);
        written = offset + size;
        body = rest;
    }
    Ok(())
}

fn init_module(module: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = module.py();
    module.add(
        "DecodeError",
        PyErr::new_type(
            py,
            c"frit.native.dolphin._dolphin.DecodeError",
            Some(c"Malformed RVZ packing, WIA PURGE data, Wii hash exceptions, or encrypted data."),
            Some(&py.get_type::<PyValueError>()),
            None,
        )?,
    )?;
    module.add(
        "CryptoError",
        PyErr::new_type(
            py,
            c"frit.native.dolphin._dolphin.CryptoError",
            Some(c"A cryptographic operation failed."),
            Some(&py.get_type::<PyRuntimeError>()),
            None,
        )?,
    )?;
    module.add_function(wrap_pyfunction!(crypto_implementations, module)?)?;
    module.add_function(wrap_pyfunction!(rvz::unpack_rvz, module)?)?;
    module.add_function(wrap_pyfunction!(rvz::pack_rvz, module)?)?;
    module.add_function(wrap_pyfunction!(unpack_purge, module)?)?;
    module.add_function(wrap_pyfunction!(wii::reconstruct_wii_sectors, module)?)?;
    module.add_function(wrap_pyfunction!(wii::deconstruct_wii_sectors, module)?)?;
    module.add_function(wrap_pyfunction!(wii::decrypt_wii_sectors, module)?)?;
    module.add_function(wrap_pyfunction!(wii::decrypt_nfs_blocks, module)?)?;
    Ok(())
}

// The PyO3 module macro does not yet expose the multiple-interpreters slot. CPython calls
// this exec slot separately for each module instance, including the exception classes.
unsafe extern "C" fn exec_module(module: *mut ffi::PyObject) -> c_int {
    // SAFETY: CPython calls the slot with an attached thread and a live module object.
    unsafe { pyo3::impl_::trampoline::module_exec(module, init_module) }
}

ffi::PyABIInfo_VAR!(ABI_INFO);

static mut SLOTS: [ffi::PySlot; 6] = [
    ffi::PySlot_STATIC_DATA(ffi::Py_mod_abi, (&raw mut ABI_INFO).cast()),
    ffi::PySlot_STATIC_DATA(ffi::Py_mod_name, c"_dolphin".as_ptr().cast_mut().cast()),
    ffi::PySlot_DATA(ffi::Py_mod_gil, ffi::Py_MOD_GIL_NOT_USED),
    ffi::PySlot_DATA(
        ffi::Py_mod_multiple_interpreters,
        ffi::Py_MOD_PER_INTERPRETER_GIL_SUPPORTED,
    ),
    // SAFETY: exec_module has the ABI and signature required by the exec slot.
    unsafe { ffi::PySlot_FUNC(ffi::Py_mod_exec, exec_module as *mut _) },
    ffi::PySlot_END(),
];

#[unsafe(export_name = "PyModExport__dolphin")]
pub extern "C" fn export_module() -> *mut ffi::PySlot {
    (&raw mut SLOTS).cast()
}
