# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-3-Clause

# cython: language_level=3, freethreading_compatible=False

'''Read-only libchdr bindings for frit.

   All file data is pulled through Python-level read and seek calls on a
   binary stream, so the same code path serves files on disk and virtual
   streams. The GIL is released while libchdr runs, and reacquired only
   for those calls.

   A reader is not safe for concurrent use. Overlapping calls on a single
   reader, or on readers that share a parent, are detected and raise
   RuntimeError instead of corrupting the state of libchdr, which relies
   on the GIL: the module is therefore not marked as compatible with
   free-threaded builds.'''

import os

# Only functions that are part of the Limited API may be used, which excludes the macro forms of these.
from cpython.bytes cimport PyBytes_AsString, PyBytes_FromStringAndSize, PyBytes_Size
from libc.stdint cimport int64_t, uint32_t, uint64_t
from libc.string cimport memcpy


cdef extern from *:
    const char *FRIT_LIBCHDR_VERSION


cdef extern from 'libchdr/chd.h' nogil:
    ctypedef struct core_file_callbacks:
        uint64_t (*fsize)(void *) noexcept
        size_t (*fread)(void *, size_t, size_t, void *) noexcept
        int (*fclose)(void *) noexcept
        int (*fseek)(void *, int64_t, int) noexcept

    ctypedef struct chd_file:
        pass

    ctypedef struct chd_header:
        uint32_t version
        uint32_t hunkbytes
        uint32_t totalhunks
        uint64_t logicalbytes
        uint32_t unitbytes

    ctypedef int chd_error

    const chd_error CHDERR_NONE
    const int CHD_OPEN_READ

    chd_error chd_open_core_file_callbacks(const core_file_callbacks *, const void *, int, chd_file *, chd_file **)
    void chd_close(chd_file *)
    const char *chd_error_string(chd_error)
    const chd_header *chd_get_header(chd_file *)
    chd_error chd_read(chd_file *, uint32_t, void *)


# The codecs for compressed hunks that the linked libchdr can decode.
CODECS = frozenset({'cdfl', 'cdlz', 'cdzl', 'cdzs', 'flac', 'huff', 'lzma', 'zlib', 'zstd'})
LIBCHDR_VERSION = FRIT_LIBCHDR_VERSION.decode('ascii')


class ChdError(OSError):
    '''An error reported by libchdr.

       The error number is the libchdr error code, which is not an
       operating system error number.'''
    __slots__ = ()


cdef uint64_t _size_callback(void *data) noexcept with gil:
    cdef ChdReader reader = <ChdReader>data

    try:
        return reader._source.seek(0, os.SEEK_END)
    except BaseException as exc:
        reader._pending = exc
        return <uint64_t>-1


cdef size_t _read_callback(void *buffer, size_t size, size_t count, void *data) noexcept with gil:
    cdef ChdReader reader = <ChdReader>data
    cdef size_t wanted = size * count
    cdef size_t done = 0
    cdef Py_ssize_t length

    try:
        # As for fread(), a short read is only acceptable at the end of the source.
        while done < wanted:
            chunk = reader._source.read(wanted - done)
            if not isinstance(chunk, bytes):
                raise TypeError(f'CHD source read() returned {type(chunk).__name__} instead of bytes')
            length = PyBytes_Size(chunk)
            if length == 0:
                break
            if <size_t>length > wanted - done:
                raise ValueError('CHD source read() returned more data than requested')
            memcpy(<char *>buffer + done, PyBytes_AsString(chunk), length)
            done += length
        return done // size if size else 0
    except BaseException as exc:
        reader._pending = exc
        return 0


cdef int _seek_callback(void *data, int64_t offset, int whence) noexcept with gil:
    cdef ChdReader reader = <ChdReader>data

    try:
        # The SEEK_* values used by libchdr are those of the C library, which match the Python ones.
        reader._source.seek(offset, whence)
        return 0
    except BaseException as exc:
        reader._pending = exc
        return -1


cdef int _close_callback(void *data) noexcept nogil:
    # The source is owned and closed by the reader object, not by libchdr.
    return 0


cdef core_file_callbacks _CALLBACKS
_CALLBACKS.fsize = _size_callback
_CALLBACKS.fread = _read_callback
_CALLBACKS.fclose = _close_callback
_CALLBACKS.fseek = _seek_callback


cdef chd_file *_open(ChdReader reader, chd_error *result):
    '''Open the CHD file of a reader, along with a private copy of the state of each of its parents.

       libchdr makes a parent part of the file opened with it, and closes
       it together with that file, even if opening fails. Each reader
       therefore needs parents of its own, which are opened from the
       sources of the parent readers and MUST NOT be closed separately.'''
    cdef chd_file *parent = NULL
    cdef chd_file *handle = NULL

    if reader._parent is not None:
        parent = _open(reader._parent, result)
        if parent is NULL:
            return NULL
    with nogil:
        result[0] = chd_open_core_file_callbacks(&_CALLBACKS, <void *>reader, CHD_OPEN_READ, parent, &handle)
    return handle


cdef class ChdReader:
    '''A reader for the hunks of a CHD file.

       `source` is either a path, which is opened and owned by the reader,
       or a seekable binary stream with read() and seek() methods, which
       remains owned by the caller.

       `parent` is the reader for the parent of a CHD that has one. Its
       source is used to read hunks the CHD does not store itself, so it
       MUST remain open for as long as this reader is used.

       read_hunk() returns the decompressed contents of a single hunk.
       libchdr verifies the checksum of each hunk it decodes.

       Errors reported by libchdr raise ChdError. This includes files
       that are not CHD files, CHD versions and codecs libchdr does not
       support, and a missing or mismatched parent. Exceptions raised by
       the source itself are propagated unchanged.'''
    cdef chd_file *_handle
    cdef object _source
    cdef bint _owned
    cdef ChdReader _parent
    cdef object _pending
    cdef bint _busy
    cdef bint _closed
    cdef readonly int version
    cdef readonly Py_ssize_t hunk_bytes
    cdef readonly Py_ssize_t hunk_count
    cdef readonly object logical_bytes
    cdef readonly Py_ssize_t unit_bytes

    def __cinit__(self, source, /, *, ChdReader parent=None):
        cdef chd_error result = CHDERR_NONE
        cdef const chd_header *header

        self._closed = True
        self._owned = isinstance(source, (str, bytes, os.PathLike))
        self._source = open(source, 'rb') if self._owned else source
        self._parent = parent
        try:
            self._acquire()
            try:
                self._handle = _open(self, &result)
                if self._handle is NULL or self._take_pending() is not None:
                    # The file is only handed back on success, in which case a failure of a source still invalidates it.
                    self._free()
                    self._fail(result)
            finally:
                self._release()
        except BaseException:
            self._parent = None
            if self._owned:
                self._source.close()
            raise
        header = chd_get_header(self._handle)
        self.version = header.version
        self.hunk_bytes = header.hunkbytes
        self.hunk_count = header.totalhunks
        self.logical_bytes = header.logicalbytes
        self.unit_bytes = header.unitbytes
        self._closed = False

    def __dealloc__(self):
        self._free()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    cdef void _free(self) noexcept:
        # This also releases the private state of the parents.
        if self._handle is not NULL:
            chd_close(self._handle)
            self._handle = NULL

    cdef object _take_pending(self):
        '''Return and clear the first exception raised by the source of this reader or of one of its parents.'''
        cdef ChdReader reader = self

        while reader is not None:
            pending = reader._pending
            if pending is not None:
                reader._pending = None
                self._pending = pending
                return pending
            reader = reader._parent
        return None

    cdef int _fail(self, chd_error result) except -1:
        '''Raise the exception for a failed libchdr call.

           An exception raised by the source of this reader or of one of
           its parents takes precedence, and is raised
           even if libchdr reported success, so that exceptions such as
           KeyboardInterrupt are never lost.'''
        pending = self._take_pending()
        if pending is not None:
            self._pending = None
            raise pending
        raise ChdError(result, chd_error_string(result).decode('ascii', 'replace'))

    cdef int _acquire(self) except -1:
        '''Mark the reader and its parents, which libchdr reads from directly, as in use.'''
        cdef ChdReader reader = self

        while reader is not None:
            if reader._busy:
                raise RuntimeError('ChdReader is already in use, possibly by another thread')
            if reader is not self and reader._closed:
                raise ValueError('I/O operation on CHD with a closed parent')
            reader = reader._parent
        reader = self
        while reader is not None:
            reader._busy = True
            reader._pending = None
            reader = reader._parent
        return 0

    cdef void _release(self) noexcept:
        cdef ChdReader reader = self

        while reader is not None:
            reader._busy = False
            reader = reader._parent

    @property
    def closed(self):
        '''Whether the reader has been closed.'''
        return self._closed

    @property
    def parent(self):
        '''The reader for the parent CHD, or None if there is none.'''
        return self._parent

    def read_hunk(self, index, /):
        '''Return the decompressed contents of the hunk with the given index.

           IndexError is raised if there is no such hunk.'''
        cdef bytes data
        cdef char *buffer
        cdef uint32_t number
        cdef chd_error result

        if self._closed:
            raise ValueError('I/O operation on closed CHD')
        if not 0 <= index < self.hunk_count:
            raise IndexError('CHD hunk index out of range')
        number = index
        data = PyBytes_FromStringAndSize(NULL, self.hunk_bytes)
        buffer = PyBytes_AsString(data)
        self._acquire()
        try:
            with nogil:
                result = chd_read(self._handle, number, buffer)
            if result != CHDERR_NONE or self._take_pending() is not None:
                self._fail(result)
        finally:
            self._release()
        return data

    def close(self):
        '''Release the libchdr state, and close the source if the reader opened it.

           Readers using this one as their parent cannot be used after it is closed.'''
        if self._busy:
            raise RuntimeError('ChdReader is already in use, possibly by another thread')
        if self._closed:
            return
        self._closed = True
        self._free()
        if self._owned:
            self._source.close()
