# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: LGPL-2.1-or-later

# cython: freethreading_compatible=True

'''Python stream adapters for the official 7-Zip archive engine.

   Each call keeps its native state to itself, and the engine's global
   tables are set up when the module is loaded, so the module is
   compatible with free-threaded builds. Writes use one thread unless an
   `mt` property is passed. Streams
   passed to a call MUST NOT be used by anything else while it runs.'''

import builtins
import importlib
import operator
import os

from cpython.bytes cimport PyBytes_AsString, PyBytes_FromStringAndSize
from libc.stdint cimport UINT32_MAX, UINT64_MAX, int64_t, uint8_t, uint32_t, uint64_t
from libc.stdlib cimport calloc, free
from libc.string cimport memcpy

Member = importlib.import_module('frit.native.7z._metadata').Member


cdef extern from '_seven_zip_bridge.h' nogil:
    ctypedef struct frit_native_seven_zip_io:
        void *context
        int (*read)(void *, uint32_t, void *, uint32_t, uint32_t *) noexcept nogil
        int (*seek)(void *, uint32_t, int64_t, unsigned int, uint64_t *) noexcept nogil
        int (*write)(void *, uint32_t, const void *, uint32_t) noexcept nogil
        int (*truncate)(void *, uint64_t) noexcept nogil
        const char *volume_name
        int (*open_volume)(void *, const char *, uint32_t *) noexcept nogil
        int (*check_size)(void *, uint64_t) noexcept nogil

    ctypedef struct frit_native_seven_zip_member:
        const char *name
        uint64_t size
        uint32_t crc
        uint32_t attributes
        uint64_t times[3]
        unsigned int flags

    ctypedef struct frit_native_seven_zip_property:
        const char *name
        const char *value
        uint32_t number
        unsigned int kind

    ctypedef int (*frit_native_seven_zip_visit)(void *, const frit_native_seven_zip_member *) noexcept nogil

    enum:
        FRIT_NATIVE_SEVEN_ZIP_FORMAT_7Z
        FRIT_NATIVE_SEVEN_ZIP_FORMAT_ARJ
        FRIT_NATIVE_SEVEN_ZIP_FORMAT_CAB
        FRIT_NATIVE_SEVEN_ZIP_FORMAT_XAR
        FRIT_NATIVE_SEVEN_ZIP_PROPERTY_STRING
        FRIT_NATIVE_SEVEN_ZIP_PROPERTY_NUMBER
        FRIT_NATIVE_SEVEN_ZIP_PROPERTY_BOOL
        FRIT_NATIVE_SEVEN_ZIP_DIRECTORY
        FRIT_NATIVE_SEVEN_ZIP_CRC
        FRIT_NATIVE_SEVEN_ZIP_ATTRIBUTES
        FRIT_NATIVE_SEVEN_ZIP_CTIME
        FRIT_NATIVE_SEVEN_ZIP_ATIME
        FRIT_NATIVE_SEVEN_ZIP_MTIME
        FRIT_NATIVE_SEVEN_ZIP_ANTI
        FRIT_NATIVE_SEVEN_ZIP_OK
        FRIT_NATIVE_SEVEN_ZIP_ERROR
        FRIT_NATIVE_SEVEN_ZIP_CRC_ERROR
        FRIT_NATIVE_SEVEN_ZIP_MEMORY_ERROR

    int frit_native_seven_zip_list(const frit_native_seven_zip_io *, uint8_t, const char *, frit_native_seven_zip_visit)
    int frit_native_seven_zip_extract(const frit_native_seven_zip_io *, uint8_t, const char *, const uint32_t *, uint32_t)
    int frit_native_seven_zip_write(
        const frit_native_seven_zip_io *, const char *, const frit_native_seven_zip_member *, uint32_t,
        const frit_native_seven_zip_property *, uint32_t,
    )


class ArchiveError(OSError):
    '''The 7-Zip engine could not complete the requested operation.'''


class ChecksumError(ArchiveError):
    '''A decoded archive member failed checksum verification.'''


ArchiveError.__module__ = ChecksumError.__module__ = 'frit.native.7z._seven_zip'


cdef class _Streams:
    cdef object archive
    cdef object inputs
    cdef object outputs
    cdef list members
    cdef object error
    cdef object open_volume
    cdef object check_size
    cdef bytes volume_name
    cdef frit_native_seven_zip_io io

    def __cinit__(self, archive, inputs=None, outputs=None):
        self.archive = archive
        self.inputs = inputs
        self.outputs = outputs
        self.members = []
        self.io.context = <void *>self
        self.io.read = _read
        self.io.seek = _seek
        self.io.write = _write
        self.io.truncate = _truncate

    cdef void set_volumes(self, str volume_name, object open_volume) except *:
        if open_volume is not None:
            self.volume_name = _encode(volume_name)
            self.open_volume = open_volume
            self.inputs = []
            self.io.volume_name = PyBytes_AsString(self.volume_name)
            self.io.open_volume = _open_volume

    cdef void check(self, int result, str operation, str archive_type='7z') except *:
        if self.error is not None:
            raise self.error
        if result == FRIT_NATIVE_SEVEN_ZIP_MEMORY_ERROR:
            raise MemoryError
        if result != FRIT_NATIVE_SEVEN_ZIP_OK:
            label = '7-Zip' if archive_type == '7z' else archive_type.upper()
            if result == FRIT_NATIVE_SEVEN_ZIP_CRC_ERROR:
                checksum = 'checksum' if archive_type == 'xar' else 'CRC'
                raise ChecksumError(f'{label} member {checksum} failed')
            raise ArchiveError(f'Could not {operation} {label} archive')


cdef class _WriteSource:
    cdef object source
    cdef str name
    cdef uint64_t remaining
    cdef bint checked_end

    def __init__(self, object source, str name, uint64_t size):
        self.source = source
        self.name = name
        self.remaining = size

    cdef void check_end(self) except *:
        if self.remaining:
            raise OSError(f'7-Zip member {self.name!r} ended before its declared size')
        if not self.checked_end:
            if self.source.read(1):
                raise OSError(f'7-Zip member {self.name!r} exceeds its declared size')
            self.checked_end = True

    def read(self, uint32_t size):
        cdef bytes data
        if not size:
            return b''
        if not self.remaining:
            self.check_end()
            return b''
        size = min(size, self.remaining)
        data = self.source.read(size)
        if not data:
            raise OSError(f'7-Zip member {self.name!r} ended before its declared size')
        if len(data) > size:
            raise OSError(f'7-Zip member {self.name!r} returned more bytes than requested')
        self.remaining -= <uint64_t>len(data)
        return data


cdef int _read(void *context, uint32_t index, void *buffer, uint32_t size, uint32_t *count) noexcept with gil:
    cdef _Streams streams
    cdef bytes data
    streams = <_Streams>context
    try:
        source = streams.archive if index == UINT32_MAX else streams.inputs[index]
        data = source.read(size)
        if len(data) > size:
            raise OSError('Source returned more bytes than requested')
        memcpy(buffer, PyBytes_AsString(data), len(data))
        count[0] = <uint32_t>len(data)
        return 0
    except BaseException as error:
        streams.error = error
        return -1


cdef int _seek(void *context, uint32_t index, int64_t offset, unsigned int whence, uint64_t *position) noexcept with gil:
    cdef _Streams streams
    streams = <_Streams>context
    try:
        source = streams.archive if index == UINT32_MAX else streams.inputs[index]
        position[0] = source.seek(offset, whence)
        return 0
    except BaseException as error:
        streams.error = error
        return -1


cdef int _open_volume(void *context, const char *name, uint32_t *index) noexcept with gil:
    cdef _Streams streams
    streams = <_Streams>context
    try:
        index[0] = <uint32_t>len(streams.inputs)
        streams.inputs.append(streams.open_volume(name.decode('utf-8')))
        return 0
    except BaseException as error:
        streams.error = error
        return -1


cdef int _write(void *context, uint32_t index, const void *buffer, uint32_t size) noexcept with gil:
    cdef _Streams streams
    streams = <_Streams>context
    try:
        target = streams.archive if index == UINT32_MAX else streams.outputs[index]
        if target.write(PyBytes_FromStringAndSize(<const char *>buffer, size)) != size:
            raise OSError('Short write while processing 7-Zip archive')
        return 0
    except BaseException as error:
        streams.error = error
        return -1


cdef int _truncate(void *context, uint64_t size) noexcept with gil:
    cdef _Streams streams
    streams = <_Streams>context
    try:
        streams.archive.truncate(size)
        return 0
    except BaseException as error:
        streams.error = error
        return -1


cdef int _visit(void *context, const frit_native_seven_zip_member *member) noexcept with gil:
    cdef _Streams streams
    streams = <_Streams>context
    try:
        streams.members.append(Member(
            name=member.name.decode('utf-8', 'surrogatepass').replace(os.sep, '/'),
            size=member.size,
            directory=member.flags & FRIT_NATIVE_SEVEN_ZIP_DIRECTORY != 0,
            anti=member.flags & FRIT_NATIVE_SEVEN_ZIP_ANTI != 0,
            crc32=member.crc if member.flags & FRIT_NATIVE_SEVEN_ZIP_CRC else None,
            attributes=member.attributes if member.flags & FRIT_NATIVE_SEVEN_ZIP_ATTRIBUTES else None,
            ctime=member.times[0] if member.flags & FRIT_NATIVE_SEVEN_ZIP_CTIME else None,
            atime=member.times[1] if member.flags & FRIT_NATIVE_SEVEN_ZIP_ATIME else None,
            mtime=member.times[2] if member.flags & FRIT_NATIVE_SEVEN_ZIP_MTIME else None,
        ))
        return 0
    except BaseException as error:
        streams.error = error
        return -1


cdef bytes _encode(str value):
    if '\0' in value:
        raise ValueError('7-Zip strings cannot contain NUL')
    return value.encode('utf-8', 'surrogatepass')


cdef const char *_optional_string(bytes value) noexcept:
    if value is None:
        return NULL
    return PyBytes_AsString(value)


cdef uint8_t _format_id(str archive_type) except *:
    if archive_type == '7z':
        return FRIT_NATIVE_SEVEN_ZIP_FORMAT_7Z
    if archive_type == 'arj':
        return FRIT_NATIVE_SEVEN_ZIP_FORMAT_ARJ
    if archive_type == 'cab':
        return FRIT_NATIVE_SEVEN_ZIP_FORMAT_CAB
    if archive_type == 'xar':
        return FRIT_NATIVE_SEVEN_ZIP_FORMAT_XAR
    raise ValueError(f'Unknown archive type: {archive_type}')


def members(source, /, *, password=None, archive_type='7z', volume_name='', open_volume=None):
    '''List archive items in native order. The seekable source is used exclusively.

       When supplied, open_volume receives sibling names and returns streams
       that the caller must keep open until this function returns.'''
    cdef uint8_t format_id = _format_id(archive_type)
    cdef bytes secret = None if password is None else _encode(password)
    cdef const char *password_ptr = _optional_string(secret)
    cdef _Streams streams = _Streams(source)
    cdef int result
    streams.set_volumes(volume_name, open_volume)
    source.seek(0)
    with nogil:
        result = frit_native_seven_zip_list(&streams.io, format_id, password_ptr, _visit)
    streams.check(result, 'list', archive_type)
    return builtins.tuple(streams.members)


cdef object _member_index(object index):
    index = operator.index(index)
    # UINT32_MAX is the bridge's archive-stream sentinel.
    if index < 0 or index >= UINT32_MAX:
        raise IndexError(f'7-Zip member index out of range: {index}')
    return index


cdef object _unsigned_field(object value, object maximum, str field):
    value = operator.index(value)
    if value < 0 or value > maximum:
        raise ValueError(f'7-Zip {field} out of range: {value}')
    return value


cdef int _check_size(void *context, uint64_t size) noexcept nogil:
    with gil:
        streams = <_Streams>context
        try:
            streams.check_size(size)
            return 0
        except BaseException as error:
            streams.error = error
            return -1


def extract(source, targets, /, *, password=None, archive_type='7z', volume_name='', open_volume=None, check_size=None):
    '''Extract selected indices to writable streams and verify each decoded member.

       The source and target streams are used exclusively during this call.
       The caller owns any sibling streams returned by open_volume.
    '''
    cdef uint8_t format_id = _format_id(archive_type)
    cdef bytes secret = None if password is None else _encode(password)
    cdef const char *password_ptr = _optional_string(secret)
    cdef dict outputs = {_member_index(index): target for index, target in builtins.dict(targets).items()}
    cdef _Streams streams = _Streams(source, outputs=outputs)
    cdef uint32_t count = _unsigned_field(len(outputs), UINT32_MAX, 'extraction count')
    cdef uint32_t *indices
    cdef uint32_t position = 0
    cdef int result
    if count == 0:
        return
    if check_size is not None:
        streams.check_size = check_size
        streams.io.check_size = _check_size
    streams.set_volumes(volume_name, open_volume)
    indices = <uint32_t *>calloc(count, sizeof(uint32_t))
    if indices == NULL:
        raise MemoryError
    try:
        for index in builtins.sorted(streams.outputs):
            indices[position] = index
            position += 1
        source.seek(0)
        with nogil:
            result = frit_native_seven_zip_extract(&streams.io, format_id, password_ptr, indices, count)
        streams.check(result, 'extract from', archive_type)
    finally:
        free(indices)


def write(target, entries, /, *, properties=None, password=None, sfx_stub=b''):
    '''Write a new archive to a seekable binary target.

       Each input stream starts at its member's first byte and is used
       exclusively during the call. Property names and values follow the
       official 7-Zip archive handler. The default thread count is one.
       Supply the bytes of a self-extracting module as sfx_stub to prepend it.
    '''
    cdef bytes secret = None if password is None else _encode(password)
    cdef const char *password_ptr = _optional_string(secret)
    cdef list entries_list = builtins.list(entries)
    cdef list names = []
    cdef list inputs = []
    cdef list settings
    cdef uint32_t count = _unsigned_field(len(entries_list), UINT32_MAX, 'member count')
    cdef uint32_t property_count = 0 if properties is None else _unsigned_field(len(properties), UINT32_MAX, 'property count')
    cdef frit_native_seven_zip_member *info = NULL
    cdef frit_native_seven_zip_property *options = NULL
    cdef uint32_t index
    cdef int result
    cdef _Streams streams = _Streams(target, inputs=inputs)
    try:
        if count:
            info = <frit_native_seven_zip_member *>calloc(count, sizeof(frit_native_seven_zip_member))
            if info == NULL:
                raise MemoryError
        if property_count:
            options = <frit_native_seven_zip_property *>calloc(property_count, sizeof(frit_native_seven_zip_property))
            if options == NULL:
                raise MemoryError

        for index, entry in builtins.enumerate(entries_list):
            member = entry.member
            name = _encode(member.name)
            if not name:
                raise ValueError('7-Zip member name cannot be empty')
            if member.directory or member.anti:
                if entry.source is not None or member.size != 0:
                    raise ValueError('A directory or anti-item cannot have a data stream')
            elif entry.source is None:
                raise ValueError('A file must have a data stream')
            names.append(name)
            info[index].name = PyBytes_AsString(name)
            info[index].size = _unsigned_field(member.size, UINT64_MAX, 'member size')
            inputs.append(None if entry.source is None else _WriteSource(entry.source, member.name, info[index].size))
            if member.directory:
                info[index].flags |= FRIT_NATIVE_SEVEN_ZIP_DIRECTORY
            if member.anti:
                info[index].flags |= FRIT_NATIVE_SEVEN_ZIP_ANTI
            if member.attributes is not None:
                info[index].attributes = _unsigned_field(member.attributes, UINT32_MAX, 'member attributes')
                info[index].flags |= FRIT_NATIVE_SEVEN_ZIP_ATTRIBUTES
            for time_index, value in builtins.enumerate((member.ctime, member.atime, member.mtime)):
                if value is not None:
                    info[index].times[time_index] = _unsigned_field(value, UINT64_MAX, 'member timestamp')
                    info[index].flags |= FRIT_NATIVE_SEVEN_ZIP_CTIME << time_index

        if property_count:
            # Snapshot the property mapping before passing pointers to the engine.
            settings = [(_encode(key), _encode(value) if builtins.isinstance(value, builtins.str) else value)
                        for key, value in properties.items()]
            if len(settings) != property_count:
                raise ValueError('7-Zip archive properties changed during write')
            for index, (key, value) in builtins.enumerate(settings):
                options[index].name = PyBytes_AsString(key)
                if builtins.isinstance(value, builtins.bytes):
                    options[index].kind = FRIT_NATIVE_SEVEN_ZIP_PROPERTY_STRING
                    options[index].value = PyBytes_AsString(value)
                elif builtins.isinstance(value, builtins.bool):
                    options[index].kind = FRIT_NATIVE_SEVEN_ZIP_PROPERTY_BOOL
                    options[index].number = value
                elif builtins.isinstance(value, builtins.int):
                    options[index].kind = FRIT_NATIVE_SEVEN_ZIP_PROPERTY_NUMBER
                    options[index].number = _unsigned_field(value, UINT32_MAX, 'property value')
                elif value is not None:
                    raise TypeError('Invalid 7-Zip property value')

        target.seek(0)
        target.truncate(0)
        if sfx_stub and target.write(sfx_stub) != len(sfx_stub):
            raise OSError('Short write while writing 7-Zip SFX stub')
        with nogil:
            result = frit_native_seven_zip_write(&streams.io, password_ptr, info, count, options, property_count)
        streams.check(result, 'write')
        for source in inputs:
            if source is not None:
                (<_WriteSource>source).check_end()
    finally:
        free(info)
        free(options)
