# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

# cython: language_level=3, freethreading_compatible=False, subinterpreters_compatible=own_gil

import builtins

from cpython.bool cimport PyBool_Check
from cpython.bytes cimport PyBytes_AsString, PyBytes_FromStringAndSize, PyBytes_Size
from cpython.list cimport PyList_AsTuple
from cpython.long cimport Py_ASNATIVEBYTES_BIG_ENDIAN, PyLong_AsUnsignedLongLong, PyLong_Check, PyLong_CheckExact, PyLong_FromUnsignedNativeBytes
from cpython.mem cimport PyMem_Calloc, PyMem_Free
from cpython.number cimport PyNumber_Index
from cpython.pyport cimport PY_SSIZE_T_MAX
from cpython.tuple cimport PyTuple_Size
from libc.stdint cimport uint16_t, uint32_t, uint64_t
from libc.string cimport memcpy, memset


cdef enum:
    _MAX_BEATS_BYTES = 10
    _STACK_ORDER = 8
    _GIL_RELEASE_SIZE = 32768


def unpack_beats_integer(bytes data not None, offset=0):
    '''Return the decoded unsigned BEATS integer and the number of bytes consumed.'''
    cdef Py_ssize_t size = PyBytes_Size(data)
    if not PyLong_CheckExact(offset):
        offset = PyNumber_Index(offset)
    if not 0 <= offset < size:
        raise ValueError('Insufficient data to unpack')

    cdef Py_ssize_t start = offset
    cdef const unsigned char* source = <const unsigned char*>PyBytes_AsString(data) + start
    cdef Py_ssize_t available = size - start
    cdef Py_ssize_t limit = available if available < _MAX_BEATS_BYTES else _MAX_BEATS_BYTES
    cdef Py_ssize_t position
    cdef unsigned int byte, digit, shift = 0
    cdef uint64_t value = 0
    cdef object prefix

    for position in range(limit):
        byte = source[position]
        digit = (byte & 0x7f) + (position != 0)
        if byte & 0x80:
            if position == _MAX_BEATS_BYTES - 1:
                # The last digit starts at bit 63 and can carry past it.
                prefix = value
                return prefix + ((<object>digit) << shift), position + 1
            return value + ((<uint64_t>digit) << shift), position + 1
        if position < _MAX_BEATS_BYTES - 1:
            value += (<uint64_t>digit) << shift
        shift += 7

    if available > _MAX_BEATS_BYTES:
        raise ValueError(f'Integer exceeds {_MAX_BEATS_BYTES} bytes.')
    raise ValueError('Integer terminator not found.')


cdef void _swap16(const unsigned char* source, unsigned char* target, Py_ssize_t size) noexcept nogil:
    cdef Py_ssize_t offset
    cdef uint16_t word = 0
    for offset in range(0, size, 2):
        memcpy(&word, source + offset, 2)
        word = <uint16_t>((word >> 8) | (word << 8))
        memcpy(target + offset, &word, 2)


cdef void _swap32(const unsigned char* source, unsigned char* target, Py_ssize_t size) noexcept nogil:
    cdef Py_ssize_t offset, paired_size = size & ~<Py_ssize_t>7
    cdef uint64_t pair = 0
    cdef uint32_t word = 0
    for offset in range(0, paired_size, 8):
        memcpy(&pair, source + offset, 8)
        # Swap consecutive bytes, then swap the two halves of each 32-bit word.
        pair = ((pair & <uint64_t>0x00ff00ff00ff00ff) << 8) | ((pair >> 8) & <uint64_t>0x00ff00ff00ff00ff)
        pair = ((pair & <uint64_t>0x0000ffff0000ffff) << 16) | ((pair >> 16) & <uint64_t>0x0000ffff0000ffff)
        memcpy(target + offset, &pair, 8)
    if paired_size != size:
        memcpy(&word, source + paired_size, 4)
        word = ((word & 0x000000ff) << 24) | ((word & 0x0000ff00) << 8) | ((word & 0x00ff0000) >> 8) | (word >> 24)
        memcpy(target + paired_size, &word, 4)

cdef void _permute(const unsigned char* source, unsigned char* target, Py_ssize_t size,
                   const Py_ssize_t* order, Py_ssize_t width) noexcept nogil:
    cdef Py_ssize_t offset, position
    if (width == 2 and order[0] == 1 and order[1] == 0
            or width == 4 and order[0] == 1 and order[1] == 0 and order[2] == 3 and order[3] == 2):
        _swap16(source, target, size)
    elif width == 4:
        if order[0] == 3 and order[1] == 2 and order[2] == 1 and order[3] == 0:
            _swap32(source, target, size)
        else:
            for offset in range(0, size, 4):
                target[offset] = source[offset + order[0]]
                target[offset + 1] = source[offset + order[1]]
                target[offset + 2] = source[offset + order[2]]
                target[offset + 3] = source[offset + order[3]]
    else:
        offset = 0
        while offset < size:
            for position in range(width):
                target[offset + position] = source[offset + order[position]]
            offset += width


def byte_order_transform(bytes data not None, tuple indices not None):
    '''Apply a permutation of integer source indices to each block of bytes.'''
    cdef Py_ssize_t width = PyTuple_Size(indices)
    cdef Py_ssize_t size = PyBytes_Size(data)
    cdef Py_ssize_t position, source_index
    cdef Py_ssize_t local_order[_STACK_ORDER]
    cdef unsigned char local_seen[_STACK_ORDER]
    cdef Py_ssize_t* order = local_order
    cdef unsigned char* seen = local_seen
    cdef const unsigned char* source
    cdef unsigned char* target
    cdef bint identity = True
    cdef bytes result

    if not width:
        raise ZeroDivisionError('integer modulo by zero')
    if size % width:
        raise ValueError('Data length is invalid for specified transform')
    if width > _STACK_ORDER:
        if width > PY_SSIZE_T_MAX // <Py_ssize_t>(sizeof(Py_ssize_t) + 1):
            raise MemoryError
        order = <Py_ssize_t*>PyMem_Calloc(width, sizeof(Py_ssize_t) + 1)
        if order == NULL:
            raise MemoryError
        seen = <unsigned char*>(order + width)
    else:
        memset(seen, 0, width)
    try:
        for position in range(width):
            source_index = indices[position]
            if not 0 <= source_index < width or seen[source_index]:
                raise ValueError('Invalid transform matrix')
            seen[source_index] = 1
            order[position] = source_index
            identity = identity and source_index == position

        if identity or not size:
            return data
        source = <const unsigned char*>PyBytes_AsString(data)
        result = PyBytes_FromStringAndSize(NULL, size)
        target = <unsigned char*>PyBytes_AsString(result)
        if size >= _GIL_RELEASE_SIZE:
            with nogil:
                _permute(source, target, size, order, width)
        else:
            _permute(source, target, size, order, width)
        return result
    finally:
        if order != local_order:
            PyMem_Free(order)


cdef enum:
    _COMPOUND_BOOL = 0
    _COMPOUND_INT = 1
    _COMPOUND_BCD = 2
    _COMPOUND_KIND_SHIFT = 6
    _COMPOUND_WIDTH_MASK = 63


cdef Py_ssize_t _layout_bits(const unsigned char* layout, Py_ssize_t count) except -1:
    cdef Py_ssize_t idx, bits = 0
    cdef unsigned int kind, width
    if count > (PY_SSIZE_T_MAX - 7) // 64:
        raise OverflowError('Compound layout is too large')
    for idx in range(count):
        kind = layout[idx] >> _COMPOUND_KIND_SHIFT
        width = (layout[idx] & _COMPOUND_WIDTH_MASK) + 1
        if (kind > _COMPOUND_BCD or kind == _COMPOUND_BOOL and width != 1
                or kind == _COMPOUND_BCD and width % 4):
            raise ValueError('Invalid compound layout')
        bits += width
    return bits


cdef uint64_t _read_bits(const unsigned char* data, Py_ssize_t offset, unsigned int width) noexcept:
    cdef uint64_t result = 0
    cdef unsigned int available, count
    while width:
        available = 8 - (offset & 7)
        count = available if available < width else width
        result = (result << count) | ((data[offset >> 3] >> (available - count)) & ((1 << count) - 1))
        offset += count
        width -= count
    return result


cdef void _write_bits(unsigned char* data, Py_ssize_t* offset, unsigned int width, uint64_t value) noexcept:
    cdef unsigned int available, count
    while width:
        available = 8 - (offset[0] & 7)
        count = available if available < width else width
        width -= count
        data[offset[0] >> 3] |= <unsigned char>(((value >> width) & ((1 << count) - 1)) << (available - count))
        offset[0] += count


cdef object _decode_bcd(uint64_t encoded):
    cdef uint64_t remaining = encoded
    cdef uint64_t decimal = 0
    cdef uint64_t place = 1
    cdef unsigned int digit
    while remaining:
        digit = remaining & 0xf
        if digit > 9:
            # Use the Python conversion to produce the same diagnostic.
            return builtins.int(f'{encoded:x}')
        decimal += digit * place
        place *= 10
        remaining >>= 4
    return decimal


def unpack_compound(bytes data not None, bytes layout not None):
    '''Return the packed integer and the decoded subfields of a big-endian compound field.

       Layout bytes encode the kind (boolean, integer, or BCD) in the top
       two bits and the width minus one in the bottom six bits.'''

    cdef const unsigned char* spec = <const unsigned char*>PyBytes_AsString(layout)
    cdef const unsigned char* source = <const unsigned char*>PyBytes_AsString(data)
    cdef Py_ssize_t count = PyBytes_Size(layout)
    cdef Py_ssize_t bits = _layout_bits(spec, count)
    cdef Py_ssize_t size = (bits + 7) // 8
    cdef Py_ssize_t offset = size * 8
    cdef Py_ssize_t idx
    cdef unsigned int kind, width
    cdef uint64_t value
    cdef list values = []

    if PyBytes_Size(data) < size:
        raise ValueError('Insufficient data to unpack')

    # Decode in the same reverse order as the Python path so the first
    # invalid value reported is the same when several fields are invalid.
    for idx in range(count - 1, -1, -1):
        kind = spec[idx] >> _COMPOUND_KIND_SHIFT
        width = (spec[idx] & _COMPOUND_WIDTH_MASK) + 1
        offset -= width
        value = _read_bits(source, offset, width)
        if kind == _COMPOUND_BOOL:
            values.append(value != 0)
        elif kind == _COMPOUND_INT:
            values.append(value)
        else:
            values.append(_decode_bcd(value))
    values.reverse()
    return (PyLong_FromUnsignedNativeBytes(source, size, Py_ASNATIVEBYTES_BIG_ENDIAN), PyList_AsTuple(values))


def pack_compound(values, bytes layout not None):
    '''Pack a big-endian compound field described by the layout.

       Return None when values require the caller's Python numeric or
       sequence semantics.'''

    cdef const unsigned char* spec = <const unsigned char*>PyBytes_AsString(layout)
    cdef Py_ssize_t count = PyBytes_Size(layout)
    cdef Py_ssize_t bits = _layout_bits(spec, count)
    cdef Py_ssize_t size = (bits + 7) // 8
    cdef Py_ssize_t offset = size * 8 - bits
    cdef Py_ssize_t idx = 0
    cdef unsigned int kind, width, shift
    cdef uint64_t encoded, decimal
    cdef unsigned char* target
    cdef object value
    cdef str digits
    cdef bytes result

    if builtins.len(values) != count:
        raise ValueError('Incorrect number of subfields for compound field')
    if not size:
        raise ValueError('Size must be a positive integer for INTEGER')
    result = PyBytes_FromStringAndSize(NULL, size)
    target = <unsigned char*>PyBytes_AsString(result)
    memset(target, 0, size)

    for value in values:
        if idx >= count:
            return None
        kind = spec[idx] >> _COMPOUND_KIND_SHIFT
        width = (spec[idx] & _COMPOUND_WIDTH_MASK) + 1
        if kind == _COMPOUND_BOOL:
            if not PyBool_Check(value):
                raise TypeError(f'Incorrect subfield type for subfield {idx}')
            encoded = value is True
        else:
            if not PyLong_Check(value):
                raise TypeError(f'Incorrect subfield type for subfield {idx}')
            if not PyLong_CheckExact(value) and (kind == _COMPOUND_BCD or not PyBool_Check(value)):
                return None
            if value < 0:
                raise ValueError(f'Integer subfield {idx} must be a positive integers')
            if kind == _COMPOUND_INT:
                if value.bit_length() > width:
                    raise ValueError(f'{value} is too large to pack into an integer subfield of {width} bits')
                encoded = PyLong_AsUnsignedLongLong(value)
            else:
                digits = builtins.str(value)
                if builtins.len(digits) * 4 > width:
                    raise ValueError(f'{value} is too large to pack into a BCD subfield of {width} bits')
                decimal = PyLong_AsUnsignedLongLong(value)
                encoded = 0
                shift = 0
                while decimal:
                    encoded |= (decimal % 10) << shift
                    decimal //= 10
                    shift += 4
        _write_bits(target, &offset, width, encoded)
        idx += 1
    return result if idx == count else None
