# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: ISC

# cython: freethreading_compatible=True

'''Streaming reads from lhasa archives.

   Each call opens the archive and keeps its native state to itself, and
   the parts of lhasa that are used keep no mutable global state, so the
   module is compatible with free-threaded builds.'''

import builtins
import io

from cpython.bytes cimport PyBytes_AsStringAndSize, PyBytes_FromStringAndSize
from libc.limits cimport INT_MAX
from libc.stdint cimport uint8_t, uint16_t, uint64_t
from libc.string cimport memcpy, strcmp


cdef extern from 'lha_input_stream.h' nogil:
    ctypedef struct LHAInputStream:
        pass

    ctypedef struct LHAInputStreamType:
        int (*read)(void *, void *, size_t) noexcept nogil
        int (*skip)(void *, size_t) noexcept nogil
        void (*close)(void *) noexcept nogil

    LHAInputStream *lha_input_stream_new(const LHAInputStreamType *, void *)
    void lha_input_stream_free(LHAInputStream *)


cdef extern from 'lha_file_header.h' nogil:
    enum:
        LHA_OS_TYPE_MACOS

    ctypedef struct LHAFileHeader:
        char *path
        char *filename
        uint8_t os_type
        char compress_method[6]
        uint64_t length
        uint16_t crc


cdef extern from 'lha_decoder.h' nogil:
    ctypedef struct LHADecoder:
        pass

    size_t lha_decoder_read(LHADecoder *, uint8_t *, size_t)
    uint64_t lha_decoder_get_length(LHADecoder *)
    uint16_t lha_decoder_get_crc(LHADecoder *)
    void lha_decoder_free(LHADecoder *)


cdef extern from 'macbinary.h' nogil:
    LHADecoder *lha_macbinary_passthrough(LHADecoder *, LHAFileHeader *)


cdef extern from 'lha_basic_reader.h' nogil:
    ctypedef struct LHABasicReader:
        pass

    LHABasicReader *lha_basic_reader_new(LHAInputStream *)
    void lha_basic_reader_free(LHABasicReader *)
    LHAFileHeader *lha_basic_reader_next_file(LHABasicReader *)
    LHADecoder *lha_basic_reader_decode(LHABasicReader *)


class ArchiveError(OSError):
    '''An unreadable archive, member, or checksum.'''


cdef class _Reader:
    cdef object source
    cdef object failure
    cdef uint64_t end
    cdef LHAInputStreamType callbacks
    cdef LHAInputStream *stream
    cdef LHABasicReader *reader

    def __cinit__(self, source):
        self.source = source
        self.end = source.seek(0, 2)
        source.seek(0)
        self.callbacks.read = _read
        self.callbacks.skip = _skip
        self.stream = lha_input_stream_new(&self.callbacks, <void *>self)
        if self.stream == NULL:
            raise MemoryError
        self.reader = lha_basic_reader_new(self.stream)
        if self.reader == NULL:
            raise MemoryError

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def __dealloc__(self):
        self.close()

    cdef void close(self) noexcept:
        if self.reader != NULL:
            lha_basic_reader_free(self.reader)
            self.reader = NULL
        if self.stream != NULL:
            lha_input_stream_free(self.stream)
            self.stream = NULL

    cdef void check(self) except *:
        if self.failure is not None:
            raise self.failure

    cdef LHAFileHeader *next_header(self) except? NULL:
        cdef LHAFileHeader *entry
        with nogil:
            entry = lha_basic_reader_next_file(self.reader)
        self.check()
        return entry

    cdef void extract(self, LHAFileHeader *entry, object target, object limit, object check_size) except *:
        cdef LHADecoder *decoder
        cdef LHADecoder *payload
        cdef uint8_t buffer[65536]
        cdef size_t count
        cdef uint64_t total = 0

        if check_size is not None:
            check_size(entry.length)
        if strcmp(entry.compress_method, '-lhd-') == 0:
            return

        with nogil:
            decoder = lha_basic_reader_decode(self.reader)
        if decoder == NULL:
            raise ArchiveError('Unsupported LHA compression method')

        payload = decoder
        try:
            if entry.os_type == LHA_OS_TYPE_MACOS:
                with nogil:
                    payload = lha_macbinary_passthrough(decoder, entry)
                self.check()
                if payload == NULL:
                    raise ArchiveError('Could not read MacBinary member')

            while True:
                with nogil:
                    count = lha_decoder_read(payload, buffer, sizeof(buffer))
                self.check()
                if count == 0:
                    break
                if check_size is not None:
                    total += count
                    check_size(total)
                if limit is not None:
                    count = builtins.min(count, limit)
                    limit -= count
                if count and target.write(PyBytes_FromStringAndSize(<char *>buffer, count)) != count:
                    raise OSError('Short write while extracting LHA member')
            if lha_decoder_get_length(decoder) != entry.length or lha_decoder_get_crc(decoder) != entry.crc:
                raise ArchiveError('LHA member failed integrity verification')
        finally:
            if payload != NULL and payload != decoder:
                lha_decoder_free(payload)
            lha_decoder_free(decoder)


cdef int _read(void *context, void *buffer, size_t size) noexcept nogil:
    cdef char *data_buffer = NULL
    cdef Py_ssize_t count = 0

    with gil:
        reader = <_Reader>context
        try:
            data = reader.source.read(size)
            PyBytes_AsStringAndSize(data, &data_buffer, &count)
            if <size_t>count > size:
                raise OSError('Source returned more bytes than requested')
            if count > INT_MAX:
                raise OverflowError('Source read exceeds the lhasa callback return range')
            memcpy(buffer, data_buffer, <size_t>count)
            return <int>count
        except BaseException as error:
            reader.failure = error
            return -1


cdef int _skip(void *context, size_t size) noexcept nogil:
    with gil:
        reader = <_Reader>context
        try:
            position = reader.source.tell()
            if size > reader.end - position:
                raise ArchiveError('Truncated LHA member')
            reader.source.seek(size, 1)
            return 1
        except BaseException as error:
            reader.failure = error
            return 0


cdef str _name(LHAFileHeader *entry):
    cdef bytes path = b''
    cdef bytes filename = b''
    if entry.path != NULL:
        path = entry.path
    if entry.filename != NULL:
        filename = entry.filename
    return (path + filename).decode('utf-8', 'surrogateescape')


def is_archive(path, /):
    '''Check whether lhasa recognizes a member header in the file.'''
    cdef _Reader reader
    try:
        with io.open(path, 'rb') as source, _Reader(source) as reader:
            return reader.next_header() != NULL
    except OSError:
        return False


def members(path, /):
    '''List members in archive order, with trailing slashes on directories.'''
    cdef _Reader reader
    cdef LHAFileHeader *entry
    names = []
    with io.open(path, 'rb') as source, _Reader(source) as reader:
        entry = reader.next_header()
        if entry == NULL:
            raise ArchiveError('No LHA member header found')
        while entry != NULL:
            names.append(_name(entry))
            entry = reader.next_header()

    return builtins.tuple(names)


def extract(path, index, target, /, *, check_size=None):
    '''Write the indexed member to a binary stream and verify its checksum.'''
    cdef _Reader reader
    cdef LHAFileHeader *entry
    remaining = index
    if index < 0:
        raise IndexError(index)
    with io.open(path, 'rb') as source, _Reader(source) as reader:
        entry = reader.next_header()
        while entry != NULL:
            if remaining == 0:
                reader.extract(entry, target, None, check_size)
                return
            remaining -= 1
            entry = reader.next_header()
        raise IndexError(index)


def read_prefixes(path, indices, size, /, *, check_size=None):
    '''Read selected member prefixes and verify the complete members in one pass.'''
    cdef _Reader reader
    cdef LHAFileHeader *entry = NULL
    if size < 0:
        raise ValueError('Prefix size cannot be negative')
    if not indices:
        return {}
    result = {}
    ordinal = -1
    with io.open(path, 'rb') as source, _Reader(source) as reader:
        for index in builtins.sorted(builtins.set(indices)):
            if index < 0:
                raise IndexError(index)
            while ordinal < index:
                entry = reader.next_header()
                if entry == NULL:
                    raise IndexError(index)
                ordinal += 1
            with io.BytesIO() as output:
                reader.extract(entry, output, size, check_size)
                result[index] = output.getvalue()
    return result
