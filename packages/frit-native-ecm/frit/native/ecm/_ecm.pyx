# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

# cython: language_level=3, freethreading_compatible=False, subinterpreters_compatible=own_gil

from cpython.bytes cimport PyBytes_AsString, PyBytes_FromStringAndSize
from cpython.pyport cimport PY_SSIZE_T_MAX
from libc.stdint cimport uint32_t
from libc.string cimport memcpy, memset


cdef void _make_edc_table(uint32_t* table) noexcept nogil:
    cdef uint32_t value
    cdef unsigned int index, bits
    for index in range(256):
        value = index
        bits = 8
        while bits:
            value = (value >> 1) ^ (<uint32_t>0xd8018001 if value & 1 else 0)
            bits -= 1
        table[index] = value


cdef uint32_t _edc(const unsigned char* data, Py_ssize_t size, uint32_t value, const uint32_t* table) noexcept nogil:
    cdef Py_ssize_t index
    for index in range(size):
        value = (value >> 8) ^ table[(value ^ data[index]) & 0xff]
    return value


cdef void _write_edc(unsigned char* dest, uint32_t value) noexcept nogil:
    dest[0] = <unsigned char>value
    dest[1] = <unsigned char>(value >> 8)
    dest[2] = <unsigned char>(value >> 16)
    dest[3] = <unsigned char>(value >> 24)


cdef void _make_ecc_tables(unsigned char* forward, unsigned char* backward) noexcept nogil:
    cdef unsigned int index
    cdef unsigned char product
    for index in range(256):
        product = <unsigned char>((index << 1) ^ (0x11d if index & 0x80 else 0))
        forward[index] = product
        backward[index ^ product] = <unsigned char>index


cdef void _parity(const unsigned char* data, unsigned char* dest,
                  int major_count, int minor_count, int major_mult, int minor_inc,
                  const unsigned char* forward, const unsigned char* backward) noexcept nogil:
    # ECMA-130 Annex A. Each column has two parity bytes.
    cdef int size = major_count * minor_count
    cdef int major, remaining, index
    cdef unsigned char a, b, value
    for major in range(major_count):
        index = (major >> 1) * major_mult + (major & 1)
        a = b = 0
        remaining = minor_count
        while remaining:
            value = data[index]
            a = forward[a ^ value]
            b ^= value
            index += minor_inc
            if index >= size:
                index -= size
            remaining -= 1
        a = backward[forward[a] ^ b]
        dest[major] = a
        dest[major + major_count] = <unsigned char>(a ^ b)


cdef uint32_t _decode_sectors(int kind, const unsigned char* payload, Py_ssize_t sectors, size_t input_width,
                              unsigned char* dest, size_t output_width, uint32_t checksum,
                              const uint32_t* edc_table) noexcept nogil:
    cdef unsigned char sector[2352]
    cdef unsigned char forward[256]
    cdef unsigned char backward[256]
    cdef unsigned char* data = &sector[0] if kind == 1 else &sector[0x10]
    cdef size_t end = 0x14 + input_width

    if kind != 3:
        _make_ecc_tables(forward, backward)

    while sectors:
        if kind == 1:
            sector[0] = sector[0xb] = 0
            memset(sector + 1, 0xff, 10)
            memcpy(sector + 0xc, payload, 3)
            sector[0xf] = 1
            memcpy(sector + 0x10, payload + 3, 2048)
            _write_edc(sector + 0x810, _edc(sector, 0x810, 0, edc_table))
            memset(sector + 0x814, 0, 8)
        else:
            # Mode 2 parity assumes a zero header. ECM omits the sync and header from the decoded output.
            memset(sector + 0xc, 0, 4)
            memcpy(sector + 0x10, payload, 4)
            memcpy(sector + 0x14, payload, input_width)
            _write_edc(sector + end, _edc(sector + 0x10, <Py_ssize_t>(end - 0x10), 0, edc_table))

        if kind != 3:
            _parity(sector + 0xc, sector + 0x81c, 86, 24, 2, 86, forward, backward)
            _parity(sector + 0xc, sector + 0x8c8, 52, 43, 86, 88, forward, backward)

        memcpy(dest, data, output_width)
        checksum = _edc(data, <Py_ssize_t>output_width, checksum, edc_table)
        payload += input_width
        dest += output_width
        sectors -= 1

    return checksum


def decode_batch(int kind, bytes payload not None, uint32_t checksum=0):
    '''Decode a batch of complete ECM v1 record elements and update the image EDC.

       The payload excludes the record header. Kind 0 passes through literal
       bytes. Kind 1 restores 2352-byte Mode 1 sectors. Kinds 2 and 3 restore
       2336-byte Mode 2 Form 1 and Form 2 sectors without sync or address bytes.
       Return the decoded bytes and the running checksum seeded by checksum.
       Raise ValueError for an unknown kind or an incomplete sector.'''
    cdef Py_ssize_t input_width, output_width, sectors
    cdef Py_ssize_t size = len(payload)
    cdef const unsigned char* source = <const unsigned char*>PyBytes_AsString(payload)
    cdef unsigned char* dest
    cdef uint32_t edc_table[256]
    cdef bytes result

    if kind < 0 or kind > 3:
        raise ValueError('Invalid ECM record kind')
    if not kind:
        with nogil:
            _make_edc_table(edc_table)
            checksum = _edc(source, size, checksum, edc_table)
        return payload, checksum

    if kind == 1:
        input_width, output_width = 2051, 2352
    elif kind == 2:
        input_width, output_width = 2052, 2336
    else:
        input_width, output_width = 2328, 2336

    if size % input_width:
        raise ValueError('Incomplete ECM sector')
    sectors = size // input_width
    if sectors > PY_SSIZE_T_MAX // output_width:
        raise OverflowError('Decoded ECM batch is too large')

    result = PyBytes_FromStringAndSize(NULL, sectors * output_width)
    dest = <unsigned char*>PyBytes_AsString(result)
    with nogil:
        _make_edc_table(edc_table)
        checksum = _decode_sectors(kind, source, sectors, <size_t>input_width, dest, <size_t>output_width, checksum, edc_table)
    return result, checksum
