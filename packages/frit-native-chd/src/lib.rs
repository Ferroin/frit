// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

//! Python bindings for the native CHD reader, writer, and codec utilities.

mod helpers;
mod map;
mod reader;
mod source;
mod writer;

use pyo3::create_exception;
use pyo3::exceptions::PyOSError;
use pyo3::prelude::*;
use pyo3::types::PyModule;

create_exception!(
    frit.native.chd._chd,
    ChdError,
    PyOSError,
    "A CHD format or codec error."
);

fn chd_error(error: chd::Error) -> PyErr {
    let message = error.to_string();
    ChdError::new_err((error as i32, message))
}

#[pymodule(gil_used = false)]
fn _chd(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("ChdError", module.py().get_type::<ChdError>())?;
    module.add_class::<reader::Image>()?;
    module.add_class::<reader::Decoder>()?;
    module.add_class::<reader::Prefetch>()?;
    module.add_function(wrap_pyfunction!(helpers::decode_map, module)?)?;
    module.add_function(wrap_pyfunction!(helpers::encode_huff, module)?)?;
    module.add_function(wrap_pyfunction!(helpers::extract_frames, module)?)?;
    module.add_function(wrap_pyfunction!(helpers::strip_cd_ecc, module)?)?;
    module.add_function(wrap_pyfunction!(writer::write_chd, module)?)?;
    Ok(())
}
