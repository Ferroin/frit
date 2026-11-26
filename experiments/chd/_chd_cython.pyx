# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later
# cython: language_level=3

from cpython.bytes cimport PyBytes_AS_STRING, PyBytes_FromStringAndSize
from libc.limits cimport LLONG_MAX
from libc.stdint cimport uint8_t, uint16_t, uint32_t
from libc.stdlib cimport free, malloc
from posix.types cimport off_t

cdef extern from 'codecs.h' nogil:
    cdef enum chd_codec:
        CHD_ZLIB
        CHD_AVHU
    int chd_decode(chd_codec codec, const uint8_t *source, size_t size, uint8_t *dest, size_t length)
    size_t chd_encode(chd_codec codec, const uint8_t *source, size_t size, uint8_t *dest, size_t capacity)

cdef extern from 'hunk.h' nogil:
    int chd_pread(int fd, uint8_t *dest, size_t size, off_t offset)
    uint16_t chd_crc16(const uint8_t *source, size_t size)
    uint32_t chd_crc32(const uint8_t *source, size_t size)


def read_hunk(
    int fd, long long offset, Py_ssize_t length, Py_ssize_t hunk_bytes,
    int codec, int checksum_type, uint32_t checksum,
):
    '''Read, decompress and validate a stored hunk.'''
    if (offset < 0 or length <= 0 or hunk_bytes <= 0 or (codec < 0 and length != hunk_bytes)
            or length > LLONG_MAX - offset or codec > CHD_AVHU):
        raise ValueError('invalid hunk location, length or codec')
    cdef bytes result = PyBytes_FromStringAndSize(NULL, hunk_bytes)
    cdef uint8_t *output = <uint8_t *>PyBytes_AS_STRING(result)
    cdef uint8_t *source = output if codec < 0 else <uint8_t *>malloc(length)
    cdef int status
    cdef uint32_t actual = checksum
    if source == NULL:
        raise MemoryError
    try:
        with nogil:
            status = chd_pread(fd, source, length, <off_t>offset)
            if status == 0 and codec >= 0:
                status = chd_decode(<chd_codec>codec, source, length, output, hunk_bytes)
            if status == 0 and checksum_type == 1:
                actual = chd_crc16(output, hunk_bytes)
            elif status == 0 and checksum_type == 2:
                actual = chd_crc32(output, hunk_bytes)
        if status != 0 or actual != checksum:
            raise ValueError('could not read, decode or verify CHD hunk')
        return result
    finally:
        if codec >= 0:
            free(source)


def compress_hunk(bytes data, tuple codecs):
    '''Choose the smallest stored form for a hunk.'''
    cdef Py_ssize_t count = len(codecs)
    cdef Py_ssize_t size = len(data)
    cdef chd_codec tags[4]
    cdef int tag, index, code = 4
    if count > 4 or size <= 0:
        raise ValueError('invalid hunk length or codec count')
    for index in range(count):
        tag = codecs[index]
        if tag < CHD_ZLIB or tag > CHD_AVHU:
            raise ValueError('invalid CHD codec')
        tags[index] = <chd_codec>tag
    cdef uint8_t *scratch = <uint8_t *>malloc(size)
    cdef uint8_t *best = <uint8_t *>malloc(size)
    cdef uint8_t *previous
    cdef const uint8_t *source = <const uint8_t *>PyBytes_AS_STRING(data)
    cdef size_t written, length = size
    cdef uint16_t checksum
    if scratch == NULL or best == NULL:
        free(scratch)
        free(best)
        raise MemoryError
    try:
        with nogil:
            checksum = chd_crc16(source, size)
            for index in range(count):
                written = chd_encode(tags[index], source, size, scratch, length - 1)
                if written != 0 and written < length:
                    previous = best
                    best = scratch
                    scratch = previous
                    length = written
                    code = index
        payload = data if code == 4 else PyBytes_FromStringAndSize(<const char *>best, length)
        return code, payload, checksum
    finally:
        free(scratch)
        free(best)
