// Copyright (c) 2026 Austin S. Hemmelgarn
// SPDX-License-Identifier: GPL-3.0-or-later

use pyo3::exceptions::{
    PyMemoryError, PyOverflowError, PyTypeError, PyValueError, PyZeroDivisionError,
};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBytes, PyInt, PyTuple};
use pyo3::{PyTypeInfo, ffi};
use std::{mem::MaybeUninit, ptr, slice};

const MAX_BEATS_BYTES: usize = 10;
const STACK_ORDER: usize = 8;
const GIL_RELEASE_SIZE: usize = 32_768;
const COMPOUND_BOOL: u8 = 0;
const COMPOUND_INT: u8 = 1;
const COMPOUND_BCD: u8 = 2;

fn require_exact<T: PyTypeInfo>(value: &Bound<'_, T>, argument: &str) -> PyResult<()> {
    if !value.as_any().is_exact_instance_of::<T>() {
        return Err(PyTypeError::new_err(format!(
            "Argument '{argument}' has incorrect type (expected {}, got {})",
            T::type_object(value.py()).name()?,
            value.as_any().get_type().name()?,
        )));
    }
    Ok(())
}

fn beats_offset(value: &Bound<'_, PyAny>) -> PyResult<isize> {
    if let Ok(offset) = value.cast_exact::<PyInt>() {
        return Ok(offset.extract().unwrap_or(isize::MAX));
    }
    // SAFETY: value stays alive and PyNumber_Index returns an owned integer or an exception.
    let offset =
        unsafe { Bound::from_owned_ptr_or_err(value.py(), ffi::PyNumber_Index(value.as_ptr())) }?;
    Ok(offset.extract().unwrap_or(isize::MAX))
}

/// Return the decoded unsigned BEATS integer and the number of bytes consumed.
#[pyfunction]
#[pyo3(signature = (data, offset = 0))]
fn unpack_beats_integer(
    data: &Bound<'_, PyBytes>,
    #[pyo3(from_py_with = beats_offset)] offset: isize,
) -> PyResult<(u128, usize)> {
    require_exact(data, "data")?;
    let source = data.as_bytes();
    let start = usize::try_from(offset)
        .ok()
        .filter(|&start| start < source.len())
        .ok_or_else(|| PyValueError::new_err("Insufficient data to unpack"))?;
    let source = &source[start..];
    let mut value = 0;
    for (position, &byte) in source.iter().take(MAX_BEATS_BYTES).enumerate() {
        let digit = u128::from(byte & 0x7f) + u128::from(position != 0);
        value += digit << (position * 7);
        if byte & 0x80 != 0 {
            return Ok((value, position + 1));
        }
    }
    if source.len() > MAX_BEATS_BYTES {
        return Err(PyValueError::new_err(format!(
            "Integer exceeds {MAX_BEATS_BYTES} bytes."
        )));
    }
    Err(PyValueError::new_err("Integer terminator not found."))
}

fn swap16(source: &[u8], dest: &mut [MaybeUninit<u8>]) {
    for (pair, output) in source
        .as_chunks::<2>()
        .0
        .iter()
        .zip(dest.as_chunks_mut::<2>().0)
    {
        *output = u16::from_ne_bytes(*pair)
            .swap_bytes()
            .to_ne_bytes()
            .map(MaybeUninit::new);
    }
}

fn swap32(source: &[u8], dest: &mut [MaybeUninit<u8>]) {
    let (pairs, tail) = source.as_chunks::<8>();
    let (output, output_tail) = dest.as_chunks_mut::<8>();
    // Process two 32-bit words per iteration, preserving their relative order.
    for (pair, output) in pairs.iter().zip(output) {
        let word = u64::from_ne_bytes(*pair);
        let bytes = ((word & 0x00ff_00ff_00ff_00ff) << 8) | ((word >> 8) & 0x00ff_00ff_00ff_00ff);
        let halves =
            ((bytes & 0x0000_ffff_0000_ffff) << 16) | ((bytes >> 16) & 0x0000_ffff_0000_ffff);
        *output = halves.to_ne_bytes().map(MaybeUninit::new);
    }
    if let Ok(word) = <[u8; 4]>::try_from(tail) {
        let bytes = u32::from_ne_bytes(word).swap_bytes().to_ne_bytes();
        output_tail.copy_from_slice(&bytes.map(MaybeUninit::new));
    }
}

fn permute(source: &[u8], dest: &mut [MaybeUninit<u8>], order: &[usize]) {
    match order {
        [1, 0] | [1, 0, 3, 2] => swap16(source, dest),
        [3, 2, 1, 0] => swap32(source, dest),
        _ => {
            let width = order.len();
            for (block, output) in source.chunks_exact(width).zip(dest.chunks_exact_mut(width)) {
                for (byte, &index) in output.iter_mut().zip(order) {
                    byte.write(block[index]);
                }
            }
        }
    }
}

fn permutation(
    indices: &Bound<'_, PyTuple>,
    order: &mut [usize],
    seen: &mut [bool],
) -> PyResult<bool> {
    let mut identity = true;
    for (position, slot) in order.iter_mut().enumerate() {
        let index: isize = indices.get_item(position)?.extract()?;
        let index = usize::try_from(index)
            .ok()
            .filter(|&index| index < seen.len() && !seen[index])
            .ok_or_else(|| PyValueError::new_err("Invalid transform matrix"))?;
        seen[index] = true;
        *slot = index;
        identity &= index == position;
    }
    Ok(identity)
}

/// Apply a permutation of integer source indices to each block of bytes.
#[pyfunction]
fn byte_order_transform<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyBytes>,
    indices: &Bound<'py, PyTuple>,
) -> PyResult<Bound<'py, PyBytes>> {
    require_exact(data, "data")?;
    require_exact(indices, "indices")?;
    let source = data.as_bytes();
    let width = indices.len();
    if width == 0 {
        return Err(PyZeroDivisionError::new_err("integer modulo by zero"));
    }
    if !source.len().is_multiple_of(width) {
        return Err(PyValueError::new_err(
            "Data length is invalid for specified transform",
        ));
    }
    let mut local_order = [0; STACK_ORDER];
    let mut local_seen = [false; STACK_ORDER];
    let mut heap_order = Vec::new();
    let mut heap_seen = Vec::new();
    let (order, seen) = if width <= STACK_ORDER {
        (&mut local_order[..width], &mut local_seen[..width])
    } else {
        heap_order
            .try_reserve_exact(width)
            .map_err(|_| PyMemoryError::new_err(()))?;
        heap_seen
            .try_reserve_exact(width)
            .map_err(|_| PyMemoryError::new_err(()))?;
        heap_order.resize(width, 0);
        heap_seen.resize(width, false);
        (heap_order.as_mut_slice(), heap_seen.as_mut_slice())
    };
    if permutation(indices, order, seen)? || source.is_empty() {
        return Ok(data.clone());
    }
    // SAFETY: source.len() came from CPython and is nonzero. A NULL source allocates a private bytes
    // object whose payload may be filled before exposing it to Python. Only this call can access it,
    // even while detached. permute initializes the entire output because the validated order covers
    // each block and source.len() is a multiple of the block width.
    let result = unsafe {
        Bound::from_owned_ptr_or_err(
            py,
            ffi::PyBytes_FromStringAndSize(ptr::null(), source.len() as isize),
        )
    }?
    .cast_into::<PyBytes>()?;
    // SAFETY: result is a uniquely owned bytes object with source.len() writable bytes.
    let dest = unsafe {
        slice::from_raw_parts_mut(ffi::PyBytes_AsString(result.as_ptr()).cast(), source.len())
    };
    if source.len() >= GIL_RELEASE_SIZE {
        py.detach(|| permute(source, dest, order));
    } else {
        permute(source, dest, order);
    }
    Ok(result)
}

fn field(spec: u8) -> (u8, usize) {
    (spec >> 6, usize::from(spec & 63) + 1)
}

fn layout_bits(layout: &[u8]) -> PyResult<usize> {
    if layout.len() > (isize::MAX as usize - 7) / 64 {
        return Err(PyOverflowError::new_err("Compound layout is too large"));
    }
    let mut bits = 0;
    for &spec in layout {
        let (kind, width) = field(spec);
        if kind > COMPOUND_BCD
            || kind == COMPOUND_BOOL && width != 1
            || kind == COMPOUND_BCD && !width.is_multiple_of(4)
        {
            return Err(PyValueError::new_err("Invalid compound layout"));
        }
        bits += width;
    }
    Ok(bits)
}

fn read_bits(data: &[u8], mut offset: usize, mut width: usize) -> u64 {
    let mut result = 0;
    while width != 0 {
        let available = 8 - (offset & 7);
        let count = available.min(width);
        let byte = u64::from(data[offset / 8]);
        result = (result << count) | ((byte >> (available - count)) & ((1 << count) - 1));
        width -= count;
        offset += count;
    }
    result
}

fn write_bits(data: &mut [u8], offset: &mut usize, mut width: usize, value: u64) {
    while width != 0 {
        let available = 8 - (*offset & 7);
        let count = available.min(width);
        width -= count;
        let bits = (value >> width) & ((1 << count) - 1);
        data[*offset / 8] |= (bits << (available - count)) as u8;
        *offset += count;
    }
}

fn decode_bcd(py: Python<'_>, encoded: u64) -> PyResult<Bound<'_, PyAny>> {
    let mut remaining = encoded;
    let mut decimal = 0;
    let mut place = 1;
    while remaining != 0 {
        let digit = remaining & 0xf;
        if digit > 9 {
            // Use Python's conversion for the same invalid-digit diagnostic.
            return py
                .import("builtins")?
                .getattr("int")?
                .call1((format!("{encoded:x}"),));
        }
        decimal += digit * place;
        place *= 10;
        remaining >>= 4;
    }
    Ok(PyInt::new(py, decimal).into_any())
}

/// Return the packed integer and the decoded subfields of a big-endian compound field.
#[pyfunction]
fn unpack_compound<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyBytes>,
    layout: &Bound<'py, PyBytes>,
) -> PyResult<(Bound<'py, PyAny>, Bound<'py, PyTuple>)> {
    require_exact(data, "data")?;
    require_exact(layout, "layout")?;
    let layout = layout.as_bytes();
    let size = layout_bits(layout)?.div_ceil(8);
    let source = data
        .as_bytes()
        .get(..size)
        .ok_or_else(|| PyValueError::new_err("Insufficient data to unpack"))?;
    let mut offset = size * 8;
    let mut values = Vec::new();
    values
        .try_reserve_exact(layout.len())
        .map_err(|_| PyMemoryError::new_err(()))?;
    // Decode in reverse so the first invalid field reported matches the Python codec.
    for &spec in layout.iter().rev() {
        let (kind, width) = field(spec);
        offset -= width;
        let value = read_bits(source, offset, width);
        values.push(match kind {
            COMPOUND_BOOL => PyBool::new(py, value != 0).to_owned().into_any(),
            COMPOUND_INT => PyInt::new(py, value).into_any(),
            _ => decode_bcd(py, value)?,
        });
    }
    // SAFETY: source is a readable buffer of size bytes. The API returns an owned reference or an exception.
    let packed = unsafe {
        Bound::from_owned_ptr_or_err(
            py,
            ffi::PyLong_FromUnsignedNativeBytes(
                source.as_ptr().cast(),
                size,
                ffi::Py_ASNATIVEBYTES_BIG_ENDIAN,
            ),
        )
    }?;
    Ok((packed, PyTuple::new(py, values.into_iter().rev())?))
}

fn encode_field(
    value: &Bound<'_, PyAny>,
    index: usize,
    kind: u8,
    width: usize,
) -> PyResult<Option<u64>> {
    let wrong_type =
        || PyTypeError::new_err(format!("Incorrect subfield type for subfield {index}"));
    let is_bool = value.is_instance_of::<PyBool>();
    if kind == COMPOUND_BOOL {
        if !is_bool {
            return Err(wrong_type());
        }
        return Ok(Some(u64::from(value.is_truthy()?)));
    }
    if !value.is_instance_of::<PyInt>() {
        return Err(wrong_type());
    }
    if !value.is_exact_instance_of::<PyInt>() && (kind == COMPOUND_BCD || !is_bool) {
        return Ok(None);
    }
    if value.lt(0)? {
        return Err(PyValueError::new_err(format!(
            "Integer subfield {index} must be a non-negative integer"
        )));
    }
    if kind == COMPOUND_INT {
        if value.call_method0("bit_length")?.extract::<usize>()? > width {
            return Err(PyValueError::new_err(format!(
                "{value} is too large to pack into an integer subfield of {width} bits"
            )));
        }
        return Ok(Some(value.extract()?));
    }
    if value.str()?.len()? > width / 4 {
        return Err(PyValueError::new_err(format!(
            "{value} is too large to pack into a BCD subfield of {width} bits"
        )));
    }
    let mut decimal: u64 = value.extract()?;
    let mut encoded = 0;
    let mut shift = 0;
    while decimal != 0 {
        encoded |= (decimal % 10) << shift;
        decimal /= 10;
        shift += 4;
    }
    Ok(Some(encoded))
}

/// Pack a big-endian compound field, or return None when Python semantics are needed.
#[pyfunction]
fn pack_compound<'py>(
    py: Python<'py>,
    values: &Bound<'py, PyAny>,
    layout: &Bound<'py, PyBytes>,
) -> PyResult<Option<Bound<'py, PyBytes>>> {
    require_exact(layout, "layout")?;
    let layout = layout.as_bytes();
    let bits = layout_bits(layout)?;
    if values.len()? != layout.len() {
        return Err(PyValueError::new_err(
            "Incorrect number of subfields for compound field",
        ));
    }
    if bits == 0 {
        return Err(PyValueError::new_err(
            "Size must be a positive integer for INTEGER",
        ));
    }
    let size = bits.div_ceil(8);
    let mut complete = false;
    let result = PyBytes::new_with(py, size, |dest| {
        let mut offset = size * 8 - bits;
        let mut count = 0;
        for (index, value) in values.try_iter()?.enumerate() {
            let value = value?;
            let Some(&spec) = layout.get(index) else {
                return Ok(());
            };
            let (kind, width) = field(spec);
            let Some(encoded) = encode_field(&value, index, kind, width)? else {
                return Ok(());
            };
            write_bits(dest, &mut offset, width, encoded);
            count += 1;
        }
        complete = count == layout.len();
        Ok(())
    })?;
    Ok(complete.then_some(result))
}

#[pymodule(gil_used = false)]
fn _struct(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(byte_order_transform, module)?)?;
    module.add_function(wrap_pyfunction!(pack_compound, module)?)?;
    module.add_function(wrap_pyfunction!(unpack_beats_integer, module)?)?;
    module.add_function(wrap_pyfunction!(unpack_compound, module)?)
}
