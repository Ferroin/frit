# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-3-Clause

# cython: language_level=3, freethreading_compatible=False, subinterpreters_compatible=own_gil

'''Read-only libchdr bindings for frit.

   All file data is pulled through Python-level read and seek calls on a
   binary stream, so the same code path serves files on disk and virtual
   streams. The GIL is released while libchdr runs, and reacquired only
   for those calls, with the thread state that released it.

   Each libchdr handle keeps its own position in the source, and seeks to
   it before every read while holding a lock that is shared by all handles
   of all readers reading the same source object. Several handles can
   therefore read one source, which read_hunks() uses to decode hunks on
   several threads at once, and several readers can share one source.
   Other uses of a source shared with a reader are not synchronized with
   it, and MUST NOT overlap with calls on the reader.

   A reader is not safe for concurrent use. Overlapping calls on a single
   reader, or on readers that share a parent, are detected and raise
   RuntimeError instead of corrupting the state of libchdr, which relies
   on the GIL: the module is therefore not marked as compatible with
   free-threaded builds.

   State that the linked libraries initialize lazily, without
   synchronization, on first use is initialized once per process, in a call
   that every execution of the module waits for, before anything else can
   use them. The module can therefore be imported into several interpreters
   of one process, including subinterpreters with a GIL of their own.'''

# Builtins are not called directly, as Cython keeps them in C globals shared by every interpreter importing the module,
# which then call the builtins of whichever interpreter imported it last.
import io
import operator
import os

cimport cython

from concurrent.futures import ThreadPoolExecutor, wait
from threading import Lock, RLock
from weakref import WeakValueDictionary

# Only functions that are part of the Limited API may be used, which excludes the macro forms of these.
from cpython.bytes cimport PyBytes_AsString, PyBytes_FromStringAndSize, PyBytes_Size
from cpython.pystate cimport PyThreadState
from libc.stdint cimport int32_t, int64_t, uint8_t, uint16_t, uint32_t, uint64_t
from libc.stdio cimport SEEK_SET
from libc.stdlib cimport free, malloc
from libc.string cimport memcpy


cdef extern from *:
    const char *FRIT_LIBCHDR_VERSION


cdef extern from 'Python.h':
    # The thread state is saved and restored explicitly, rather than with `with nogil` and `with gil`, so that the
    # callbacks reacquire the GIL with the thread state of the interpreter and thread that released it.
    PyThreadState *PyEval_SaveThread()
    void PyEval_RestoreThread(PyThreadState *)


# The callbacks are not declared nogil, as they reacquire the GIL themselves before performing any Python operation.
cdef extern from 'libchdr/chd.h':
    ctypedef struct core_file_callbacks:
        uint64_t (*fsize)(void *) noexcept
        size_t (*fread)(void *, size_t, size_t, void *) noexcept
        int (*fclose)(void *) noexcept
        int (*fseek)(void *, int64_t, int) noexcept


cdef extern from 'libchdr/chd.h' nogil:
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

    void chd_close(chd_file *)
    const char *chd_error_string(chd_error)
    const chd_header *chd_get_header(chd_file *)
    chd_error chd_read(chd_file *, uint32_t, void *)

cdef extern from '_chd_libchdr.h' nogil:
    chd_error frit_native_chd_open_shared(
        const core_file_callbacks *, const void *, int, chd_file *, const chd_file *, chd_file **,
    )
    uint32_t frit_native_chd_hunk_span(const chd_file *, uint32_t, uint64_t *)

cdef extern from '_chd_prepare.h' nogil:
    void frit_native_chd_prepare()


frit_native_chd_prepare()

# The codecs for compressed hunks that the linked libchdr can decode.
CODECS = frozenset({'cdfl', 'cdlz', 'cdzl', 'cdzs', 'flac', 'huff', 'lzma', 'zlib', 'zstd'})
LIBCHDR_VERSION = FRIT_LIBCHDR_VERSION.decode('ascii')


cdef enum:
    # Marks a hunk without an expected checksum in the checksum array of a batch read.
    _NO_CHECKSUM = -1
    _MAX_BUFFER_BYTES = 4 * 1024 * 1024
    _MAX_DECODE_THREADS = 4


class ChdError(OSError):
    '''An error reported by libchdr.

       The error number is the libchdr error code, which is not an
       operating system error number.'''
    __slots__ = ()


ctypedef struct _Tables:
    # Table for CRC-16/CCITT-FALSE (polynomial 0x1021, initial value 0xffff), as used for the hunks of version 5 CHDs.
    uint16_t crc16[256]
    # ECMA-130 Annex A GF(2^8) P and Q parity tables for CD-ROM sector verification.
    uint8_t gf_forward[256]
    uint8_t gf_backward[256]
    uint8_t p_mul_a[24][256]
    uint8_t p_mul_b[24][256]
    uint8_t q_mul_a[43][256]
    uint8_t q_mul_b[43][256]


cdef void _init_crc16(_Tables *tables) noexcept:
    cdef uint32_t value
    cdef int index, bits

    for index in range(256):
        value = index << 8
        bits = 8
        while bits:
            value = ((value << 1) ^ 0x1021) if value & 0x8000 else value << 1
            bits -= 1
        tables.crc16[index] = value & 0xffff


cdef uint8_t _gf_mul(const _Tables *tables, uint8_t a, uint8_t b) noexcept:
    cdef uint8_t result = 0

    while b:
        if b & 1:
            result ^= a
        a = tables.gf_forward[a]
        b >>= 1
    return result


cdef void _init_ecc_tables(_Tables *tables) noexcept:
    cdef int i, term, minor
    cdef uint8_t a, first

    for i in range(256):
        tables.gf_forward[i] = <uint8_t>(((i << 1) ^ (0x11d if i & 0x80 else 0)) & 0xff)
    for i in range(256):
        tables.gf_backward[i ^ tables.gf_forward[i]] = <uint8_t>i
    for term in range(24):
        a = 0
        for minor in range(24):
            a = tables.gf_forward[a ^ (1 if minor == term else 0)]
        first = tables.gf_backward[tables.gf_forward[a] ^ 1]
        for i in range(256):
            tables.p_mul_a[term][i] = _gf_mul(tables, first, <uint8_t>i)
            tables.p_mul_b[term][i] = _gf_mul(tables, first ^ 1, <uint8_t>i)
    for term in range(43):
        a = 0
        for minor in range(43):
            a = tables.gf_forward[a ^ (1 if minor == term else 0)]
        first = tables.gf_backward[tables.gf_forward[a] ^ 1]
        for i in range(256):
            tables.q_mul_a[term][i] = _gf_mul(tables, first, <uint8_t>i)
            tables.q_mul_b[term][i] = _gf_mul(tables, first ^ 1, <uint8_t>i)


@cython.final
cdef class _TableStore:
    '''The lookup tables of the module.

       They are kept in an object of the module instead of in C globals,
       which would be shared by every interpreter importing the module and
       rewritten by each of them. Code using the tables without the GIL
       MUST hold a reference to the object while doing so.'''
    cdef _Tables tables

    def __cinit__(self):
        _init_crc16(&self.tables)
        _init_ecc_tables(&self.tables)


_TABLE_STORE = _TableStore()


cdef _TableStore _table_store():
    return _TABLE_STORE


cdef inline uint16_t _crc16(const _Tables *tables, const uint8_t *data, size_t length, uint16_t crc=0xffff) noexcept nogil:
    cdef size_t index

    for index in range(length):
        crc = <uint16_t>((crc << 8) ^ tables.crc16[((crc >> 8) ^ data[index]) & 0xff])
    return crc


cdef bytes _as_bytes(data):
    # Buffers are copied into bytes objects, as the buffer protocol is not part of the Limited API of every supported version.
    return data if isinstance(data, bytes) else bytes(data)


def crc16(data, /):
    '''Return the CRC-16/CCITT-FALSE of a bytes-like object, as binascii.crc_hqx(data, 0xffff) does.'''
    cdef bytes source = _as_bytes(data)
    cdef const uint8_t *buffer = <const uint8_t *>PyBytes_AsString(source)
    cdef size_t length = PyBytes_Size(source)
    cdef _TableStore store = _table_store()
    cdef uint16_t result

    with nogil:
        result = _crc16(&store.tables, buffer, length)
    return result


# The locks of the sources of all readers, keyed by the identity of the source. The identity cannot be reused while
# the lock exists, as every reader and stream holding the lock also holds the source.
_SOURCE_LOCKS = WeakValueDictionary()
_SOURCE_LOCKS_LOCK = Lock()


cdef object _source_lock(object source):
    '''Return the lock shared by all readers of a source object, which is created when it has none yet.'''
    # The address of the source is its identity, as id() returns, which is not called for the reason given above.
    cdef size_t identity = <size_t><void *>source

    with _SOURCE_LOCKS_LOCK:
        lock = _SOURCE_LOCKS.get(identity)
        if lock is None:
            lock = RLock()
            _SOURCE_LOCKS[identity] = lock
        return lock


ctypedef struct _BatchBuffer:
    uint64_t start
    size_t size
    const char *data


ctypedef struct _Callback:
    # The stream the callbacks are made for, which is borrowed, and the location of the thread state that released
    # the GIL around the libchdr call making them, which belongs to the handle of the stream and is NULL while the GIL
    # is held.
    void *stream
    PyThreadState **thread_state
    int64_t position
    const _BatchBuffer *buffers
    Py_ssize_t buffer_count


cdef inline void _release(PyThreadState **thread_state) noexcept:
    '''Release the GIL, which MUST be held, saving the thread state at the given location.'''
    thread_state[0] = PyEval_SaveThread()


cdef inline bint _reacquire(PyThreadState **thread_state) noexcept:
    '''Reacquire the GIL with the thread state saved by _release(), and return whether it was released.

       libchdr closes files while the GIL is held, which does not call
       back into Python, but this keeps any callback made then working.'''
    cdef PyThreadState *state = thread_state[0]

    if state is NULL:
        return False
    thread_state[0] = NULL
    PyEval_RestoreThread(state)
    return True


cdef class _Stream:
    '''The position of one libchdr handle in a source shared with other handles.'''
    cdef object source
    cdef object lock
    cdef object pending
    cdef _Callback callback

    def __cinit__(self, source, lock):
        self.source = source
        self.lock = lock
        self.pending = None
        self.callback.stream = <void *>self
        self.callback.thread_state = NULL


cdef uint64_t _size(void *data) noexcept:
    cdef _Stream stream = <_Stream>data

    try:
        with stream.lock:
            return stream.source.seek(0, os.SEEK_END)
    except BaseException as exc:
        stream.pending = exc
        return <uint64_t>-1


cdef size_t _read(void *buffer, size_t size, size_t count, void *data) noexcept:
    cdef _Stream stream = <_Stream>data
    cdef size_t wanted = size * count
    cdef size_t done = 0
    cdef Py_ssize_t length

    try:
        with stream.lock:
            stream.source.seek(stream.callback.position, os.SEEK_SET)
            # As for fread(), a short read is only acceptable at the end of the source.
            while done < wanted:
                chunk = stream.source.read(wanted - done)
                if not isinstance(chunk, bytes):
                    raise TypeError(f'CHD source read() returned {type(chunk).__name__} instead of bytes')
                length = PyBytes_Size(chunk)
                if length == 0:
                    break
                if <size_t>length > wanted - done:
                    raise ValueError('CHD source read() returned more data than requested')
                memcpy(<char *>buffer + done, PyBytes_AsString(chunk), length)
                done += length
        stream.callback.position += done
        return done // size if size else 0
    except BaseException as exc:
        stream.pending = exc
        return 0


cdef int _seek(void *data, int64_t offset, int whence) noexcept:
    cdef _Stream stream = <_Stream>data
    position = None

    try:
        # The SEEK_* values used by libchdr are those of the C library, which match the Python ones.
        if whence == os.SEEK_SET:
            position = offset
        elif whence == os.SEEK_CUR:
            position = stream.callback.position + offset
        else:
            with stream.lock:
                position = stream.source.seek(offset, whence)
        if position < 0:
            raise ValueError('Negative seek position in CHD source')
        stream.callback.position = position
        return 0
    except BaseException as exc:
        stream.pending = exc
        return -1


# The callbacks are called without the GIL, and MUST NOT perform any Python operation before reacquiring it. They
# therefore only hand the stream on as a plain pointer to the functions doing the work.
cdef uint64_t _size_callback(void *data) noexcept:
    cdef _Callback *callback = <_Callback *>data
    cdef bint released = _reacquire(callback.thread_state)
    cdef uint64_t result = _size(callback.stream)

    if released:
        _release(callback.thread_state)
    return result


cdef size_t _read_callback(void *buffer, size_t size, size_t count, void *data) noexcept:
    cdef _Callback *callback = <_Callback *>data
    cdef Py_ssize_t first = 0
    cdef Py_ssize_t limit = callback.buffer_count
    cdef Py_ssize_t mid
    cdef uint64_t position = <uint64_t>callback.position
    cdef uint64_t skip
    cdef const _BatchBuffer *span
    cdef size_t wanted
    cdef bint released
    cdef size_t result

    # Buffered hunks can be fetched without reacquiring the GIL or locking the source.
    if limit and size and count <= (<size_t>-1) // size:
        wanted = size * count
        while first < limit:
            mid = first + (limit - first) // 2
            span = &callback.buffers[mid]
            if position < span.start:
                limit = mid
            else:
                skip = position - span.start
                if skip >= span.size:
                    first = mid + 1
                elif wanted <= span.size - skip:
                    memcpy(buffer, span.data + skip, wanted)
                    callback.position += wanted
                    return count
                else:
                    break

    released = _reacquire(callback.thread_state)
    result = _read(buffer, size, count, callback.stream)

    if released:
        _release(callback.thread_state)
    return result


cdef int _seek_callback(void *data, int64_t offset, int whence) noexcept:
    cdef _Callback *callback = <_Callback *>data
    cdef bint released
    cdef int result

    if whence == SEEK_SET and offset >= 0:
        callback.position = offset
        return 0
    released = _reacquire(callback.thread_state)
    result = _seek(callback.stream, offset, whence)

    if released:
        _release(callback.thread_state)
    return result


cdef int _close_callback(void *data) noexcept nogil:
    # The source is owned and closed by the reader object, not by libchdr.
    return 0


cdef class _Handle:
    '''A libchdr handle for a reader, along with private handles for each of its parents.

       libchdr makes a parent part of the file opened with it, and closes
       it together with that file, even if opening fails. Each handle
       therefore needs parents of its own, which are opened from the
       sources of the parent readers and MUST NOT be closed separately.

       `streams` holds the stream of this handle followed by those of its
       parents, which have to outlive the handle.'''
    cdef chd_file *chd
    cdef list streams
    # libchdr keeps a pointer to the callbacks, which are therefore kept here rather than in a C global shared by all
    # interpreters, and outlive the files opened with them.
    cdef core_file_callbacks callbacks
    # The thread state that released the GIL around the libchdr call in progress on this handle, if any.
    cdef PyThreadState *thread_state

    def __cinit__(self):
        self.callbacks.fsize = _size_callback
        self.callbacks.fread = _read_callback
        self.callbacks.fclose = _close_callback
        self.callbacks.fseek = _seek_callback

    def __dealloc__(self):
        self.close()

    cdef void close(self) noexcept:
        # This also releases the private handles of the parents.
        if self.chd is not NULL:
            chd_close(self.chd)
            self.chd = NULL

    cdef object take_pending(self):
        '''Return and clear the first exception raised by a source of this handle.'''
        cdef _Stream stream, other

        for stream in self.streams:
            pending = stream.pending
            if pending is not None:
                for other in self.streams:
                    other.pending = None
                return pending
        return None


cdef chd_file *_open_chd(ChdReader reader, _Handle owner, chd_error *result):
    cdef chd_file *parent = NULL
    cdef chd_file *handle = NULL
    cdef const chd_file *map_owner = NULL
    cdef _Stream stream = _Stream(reader._source, reader._lock)

    if reader._parent is not None:
        parent = _open_chd(reader._parent, owner, result)
        if parent is NULL:
            return NULL
    owner.streams.insert(0, stream)
    stream.callback.thread_state = &owner.thread_state
    if reader._handle is not None:
        map_owner = reader._handle.chd
    _release(&owner.thread_state)
    result[0] = frit_native_chd_open_shared(
        &owner.callbacks, <void *>&stream.callback, CHD_OPEN_READ, parent, map_owner, &handle,
    )
    _reacquire(&owner.thread_state)
    return handle


cdef _Handle _open_handle(ChdReader reader):
    '''Open a new handle for a reader, raising the exception of a source or ChdError on failure.'''
    cdef _Handle handle = _Handle()
    cdef chd_error result = CHDERR_NONE

    handle.streams = []
    handle.chd = _open_chd(reader, handle, &result)
    pending = handle.take_pending()
    if handle.chd is NULL or pending is not None:
        # The file is only handed back on success, in which case a failure of a source still invalidates it.
        handle.close()
        if pending is not None:
            raise pending
        raise ChdError(result, chd_error_string(result).decode('ascii', 'replace'))
    return handle


cdef class ChdReader:
    '''A reader for the hunks of a CHD file.

       `source` is either a path, which is opened and owned by the reader,
       or a seekable binary stream with read() and seek() methods, which
       remains owned by the caller. The position of the stream is not
       preserved. A stream MAY be shared by several readers, which
       synchronize their use of it.

       `parent` is the reader for the parent of a CHD that has one. Its
       source is used to read hunks the CHD does not store itself, so it
       MUST remain open for as long as this reader is used.

       read_hunk() returns the decompressed contents of a single hunk, and
       read_hunks() those of several hunks, which it can decode on several
       threads at once. libchdr verifies the checksum of each hunk it
       decodes.

       Errors reported by libchdr raise ChdError. This includes files
       that are not CHD files, CHD versions and codecs libchdr does not
       support, and a missing or mismatched parent. Exceptions raised by
       the source itself are propagated unchanged.'''
    cdef _Handle _handle
    cdef list _workers
    cdef object _executor
    cdef Py_ssize_t _executor_size
    cdef object _source
    cdef object _lock
    cdef bint _owned
    cdef ChdReader _parent
    cdef bint _busy
    cdef bint _closed
    # State of the batch read in progress, shared by the threads working on it.
    cdef list _batch_indices
    cdef list _batch_results
    cdef int32_t *_batch_checksums
    cdef Py_ssize_t _batch_next
    cdef object _batch_error
    cdef list _batch_data
    cdef _BatchBuffer *_batch_buffers
    cdef Py_ssize_t _batch_buffer_count
    cdef readonly int version
    cdef readonly Py_ssize_t hunk_bytes
    cdef readonly Py_ssize_t hunk_count
    cdef readonly object logical_bytes
    cdef readonly Py_ssize_t unit_bytes

    def __cinit__(self, source, /, *, ChdReader parent=None):
        cdef const chd_header *header

        self._closed = True
        self._workers = []
        self._owned = isinstance(source, (str, bytes, os.PathLike))
        self._source = io.open(source, 'rb') if self._owned else source
        self._lock = _source_lock(self._source)
        self._parent = parent
        # The reader is only open while the handle is, and nothing else can use it before construction is complete.
        self._closed = False
        try:
            self._acquire()
            try:
                self._handle = _open_handle(self)
            finally:
                self._release()
        except BaseException:
            self._closed = True
            self._parent = None
            if self._owned:
                self._source.close()
            raise
        header = chd_get_header(self._handle.chd)
        self.version = header.version
        self.hunk_bytes = header.hunkbytes
        self.hunk_count = header.totalhunks
        self.logical_bytes = header.logicalbytes
        self.unit_bytes = header.unitbytes

    def __dealloc__(self):
        # The handles release their libchdr state themselves.
        free(self._batch_checksums)
        free(self._batch_buffers)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    cdef int _acquire(self) except -1:
        '''Mark the reader and its parents, which libchdr reads from directly, as in use.

           The reader itself is checked here as well as before the arguments
           of a call are processed, as processing them can run arbitrary
           code that closes it.'''
        cdef ChdReader reader = self

        while reader is not None:
            if reader._busy:
                raise RuntimeError('ChdReader is already in use, possibly by another thread')
            if reader._closed:
                raise ValueError('I/O operation on closed CHD' if reader is self else 'I/O operation on CHD with a closed parent')
            reader = reader._parent
        reader = self
        while reader is not None:
            reader._busy = True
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

    cdef int _check_index(self, index) except -1:
        if not 0 <= index < self.hunk_count:
            raise IndexError('CHD hunk index out of range')
        return 0

    def read_hunk(self, index, /):
        '''Return the decompressed contents of the hunk with the given index.

           IndexError is raised if there is no such hunk.'''
        cdef bytes data
        cdef char *buffer
        cdef uint32_t number
        cdef chd_error result

        if self._closed:
            raise ValueError('I/O operation on closed CHD')
        self._check_index(index)
        number = index
        data = PyBytes_FromStringAndSize(NULL, self.hunk_bytes)
        buffer = PyBytes_AsString(data)
        self._acquire()
        try:
            _release(&self._handle.thread_state)
            result = chd_read(self._handle.chd, number, buffer)
            _reacquire(&self._handle.thread_state)
            pending = self._handle.take_pending()
            if pending is not None:
                raise pending
            if result != CHDERR_NONE:
                raise ChdError(result, chd_error_string(result).decode('ascii', 'replace'))
        finally:
            self._release()
        return data

    def read_hunks(self, indices, /, *, checksums=None, threads=1):
        '''Return the decompressed contents of the hunks with the given indices, in the same order.

           Hunks are decoded on up to `threads` threads at once, capped at
           four including the calling thread. Each additional thread uses a
           libchdr handle of its own, opened when first needed and kept until
           the reader is closed. All handles share the original hunk map,
           and adjacent stored hunks are prefetched together before decoding.

           `checksums`, if given, holds an expected CRC-16/CCITT-FALSE of
           the contents of each hunk, or None for hunks that have none.

           Instead of raising ChdError, the result holds None for hunks
           that libchdr cannot decode and for hunks that do not match their
           checksum. IndexError is raised if there is no hunk with one of
           the indices, and ValueError if `threads` is less than one or
           there is not one checksum for each hunk.'''
        cdef Py_ssize_t count, index, workers
        cdef list futures = []

        if self._closed:
            raise ValueError('I/O operation on closed CHD')
        indices = [operator.index(index) for index in indices]
        for index in indices:
            self._check_index(index)
        count = len(indices)
        if checksums is not None:
            checksums = list(checksums)
            if len(checksums) != count:
                raise ValueError('There must be one checksum for each CHD hunk')
            for checksum in checksums:
                if checksum is not None and not 0 <= checksum <= 0xffff:
                    raise ValueError('CHD hunk checksum out of range')
        if threads < 1:
            raise ValueError('The number of threads must be at least one')
        workers = min(threads, count, _MAX_DECODE_THREADS) - 1
        self._acquire()
        try:
            self._batch_checksums = <int32_t *>malloc(max(count, 1) * sizeof(int32_t))
            if self._batch_checksums is NULL:
                raise MemoryError
            for index in range(count):
                checksum = None if checksums is None else checksums[index]
                self._batch_checksums[index] = _NO_CHECKSUM if checksum is None else checksum
            self._batch_indices = indices
            self._batch_results = [None] * count
            self._batch_next = 0
            self._batch_error = None
            if count > 1:
                self._buffer_batch()
            while len(self._workers) < workers:
                self._workers.append(None)
            try:
                if workers > 0:
                    if self._executor is None or self._executor_size < workers:
                        if self._executor is not None:
                            self._executor.shutdown()
                        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix='frit-chd')
                        self._executor_size = workers
                    for index in range(workers):
                        futures.append(self._executor.submit(_run_worker, self, index))
                self._work(self._handle)
            except BaseException as exc:
                self._fail_batch(exc)
            finally:
                self._wait(futures)
            if self._batch_error is not None:
                raise self._batch_error
            return self._batch_results
        finally:
            self._batch_error = None
            self._batch_indices = None
            self._batch_results = None
            free(self._batch_checksums)
            self._batch_checksums = NULL
            free(self._batch_buffers)
            self._batch_buffers = NULL
            self._batch_buffer_count = 0
            self._batch_data = None
            self._release()

    cdef void _buffer_batch(self) except *:
        '''Read adjacent stored hunks together into immutable buffers shared by the workers.'''
        cdef _Stream stream = self._handle.streams[0]
        cdef uint32_t number, length
        cdef uint64_t offset = 0
        cdef uint64_t start, end, last
        cdef size_t size, received
        cdef bytes data
        cdef char *target
        cdef _BatchBuffer *span
        cdef list ranges = []
        cdef list merged = []

        for number in self._batch_indices:
            length = frit_native_chd_hunk_span(self._handle.chd, number, &offset)
            if 0 < length <= _MAX_BUFFER_BYTES and offset <= 0x7fffffffffffffff - length:
                ranges.append((offset, offset + length))
        if not ranges:
            return
        ranges.sort()
        start, end = ranges[0]
        for offset, last in ranges:
            if offset <= end and last - start <= _MAX_BUFFER_BYTES:
                if last > end:
                    end = last
            else:
                merged.append((start, end))
                start, end = offset, last
        merged.append((start, end))

        self._batch_data = []
        self._batch_buffers = <_BatchBuffer *>malloc(len(merged) * sizeof(_BatchBuffer))
        if self._batch_buffers is NULL:
            raise MemoryError
        with stream.lock:
            for start, end in merged:
                size = <size_t>(end - start)
                data = PyBytes_FromStringAndSize(NULL, size)
                target = PyBytes_AsString(data)
                stream.callback.position = <int64_t>start
                received = _read(target, 1, size, <void *>stream)
                pending = self._handle.take_pending()
                if pending is not None:
                    raise pending
                if received:
                    self._batch_data.append(data)
                    span = &self._batch_buffers[self._batch_buffer_count]
                    span.start = start
                    span.size = received
                    span.data = target
                    self._batch_buffer_count += 1

    cdef void _wait(self, list futures) noexcept:
        '''Wait for all threads working on a batch read, even if waiting is interrupted.'''
        while futures:
            try:
                wait(futures)
                return
            except BaseException as exc:
                # Make the other threads stop early, and raise the interruption once they have.
                self._batch_next = len(self._batch_indices)
                if self._batch_error is None:
                    self._batch_error = exc

    cdef void _work_on_worker(self, Py_ssize_t slot) noexcept:
        '''Work on the batch read in progress with the handle of the given worker, opening it first if necessary.'''
        cdef _Handle handle

        try:
            handle = self._workers[slot]
            if handle is None:
                if self._batch_next >= len(self._batch_indices):
                    return
                handle = _open_handle(self)
                self._workers[slot] = handle
        except ChdError:
            # The other threads can still complete the batch.
            return
        except BaseException as exc:
            self._fail_batch(exc)
            return
        self._work(handle)

    cdef void _fail_batch(self, exc) noexcept:
        self._batch_next = len(self._batch_indices)
        if self._batch_error is None:
            self._batch_error = exc

    cdef void _work(self, _Handle handle) noexcept:
        '''Decode hunks of the batch read in progress until none are left.

           The GIL serializes taking the next hunk from the batch.'''
        cdef Py_ssize_t position
        cdef uint32_t number
        cdef int32_t expected
        cdef chd_error result
        cdef bytes data
        cdef char *buffer
        cdef size_t length = self.hunk_bytes
        cdef bint valid
        cdef _TableStore store
        cdef _Stream stream = handle.streams[0]

        stream.callback.buffers = self._batch_buffers
        stream.callback.buffer_count = self._batch_buffer_count
        try:
            store = _table_store()
            while self._batch_next < len(self._batch_indices):
                position = self._batch_next
                self._batch_next += 1
                number = self._batch_indices[position]
                expected = self._batch_checksums[position]
                data = PyBytes_FromStringAndSize(NULL, length)
                buffer = PyBytes_AsString(data)
                _release(&handle.thread_state)
                result = chd_read(handle.chd, number, buffer)
                valid = result == CHDERR_NONE and (expected == _NO_CHECKSUM or _crc16(&store.tables, <uint8_t *>buffer, length) == expected)
                _reacquire(&handle.thread_state)
                pending = handle.take_pending()
                if pending is not None:
                    self._fail_batch(pending)
                    return
                if valid:
                    self._batch_results[position] = data
        except BaseException as exc:
            self._fail_batch(exc)
        finally:
            stream.callback.buffers = NULL
            stream.callback.buffer_count = 0

    def close(self):
        '''Release the libchdr state, and close the source if the reader opened it.

           Readers using this one as their parent cannot be used after it is closed.'''
        if self._busy:
            raise RuntimeError('ChdReader is already in use, possibly by another thread')
        if self._closed:
            return
        self._closed = True
        if self._executor is not None:
            self._executor.shutdown()
            self._executor = None
            self._executor_size = 0
        for handle in self._workers:
            if handle is not None:
                (<_Handle>handle).close()
        self._workers = []
        self._handle.close()
        if self._owned:
            self._source.close()


def _run_worker(ChdReader reader, Py_ssize_t slot):
    '''Work on the batch read in progress on a reader from a thread of its executor.'''
    reader._work_on_worker(slot)


def extract_frames(data, Py_ssize_t frame_size, Py_ssize_t offset, Py_ssize_t size, /):
    '''Return the `size` bytes at `offset` within each frame of `frame_size` bytes in a bytes-like object, joined together.

       This removes, for example, the subcode from the frames of a CD.
       ValueError is raised if the part does not fit within a frame, or
       the data does not consist of whole frames.'''
    cdef bytes source = _as_bytes(data)
    cdef const char *input = PyBytes_AsString(source)
    cdef Py_ssize_t length = PyBytes_Size(source)
    cdef Py_ssize_t frames, frame
    cdef bytes result
    cdef char *output

    if frame_size <= 0 or offset < 0 or size < 0 or offset + size > frame_size:
        raise ValueError('Invalid frame layout')
    if length % frame_size:
        raise ValueError('Data does not consist of whole frames')
    frames = length // frame_size
    result = PyBytes_FromStringAndSize(NULL, frames * size)
    output = PyBytes_AsString(result)
    with nogil:
        for frame in range(frames):
            memcpy(output + frame * size, input + frame * frame_size + offset, size)
    return result


cdef enum:
    # Compression types used in compressed version 5 hunk maps. Types up to _V5_PARENT are also those of the expanded map.
    _V5_CODEC_3 = 3
    _V5_NONE = 4
    _V5_SELF = 5
    _V5_PARENT = 6
    _V5_RLE_SMALL = 7
    _V5_RLE_LARGE = 8
    _V5_SELF_0 = 9
    _V5_SELF_1 = 10
    _V5_PARENT_SELF = 11
    _V5_PARENT_0 = 12
    _V5_PARENT_1 = 13
    # Size of the alphabet and longest code of the Huffman code of the map.
    _MAP_CODES = 16
    _MAP_CODE_BITS = 8


ctypedef struct _BitReader:
    const uint8_t *data
    size_t length
    uint64_t position


cdef inline uint64_t _read_bits(_BitReader *bits, int count) noexcept nogil:
    '''Consume `count` bits, at most 32, reading zero bits past the end of the data as MAME does.'''
    cdef uint64_t value = 0
    cdef uint64_t start = bits.position >> 3
    cdef int index

    if count == 0:
        return 0
    for index in range(5):
        value = (value << 8) | (bits.data[start + index] if start + index < bits.length else 0)
    value = (value >> (40 - (bits.position & 7) - count)) & ((<uint64_t>1 << count) - 1)
    bits.position += count
    return value


cdef int _build_huffman(uint8_t *lengths, uint8_t *symbol_table, uint8_t *length_table) except -1:
    '''Build the decoding tables of a MAME Huffman tree, in which longer codes take the numerically smaller values.'''
    cdef uint64_t histogram[33]
    cdef uint64_t start = 0, total, following, code, count, first, index
    cdef int length, symbol

    for length in range(33):
        histogram[length] = 0
    for symbol in range(_MAP_CODES):
        if lengths[symbol] > _MAP_CODE_BITS:
            raise ValueError('Huffman code length exceeds maximum')
        histogram[lengths[symbol]] += 1
    for length in range(32, 0, -1):
        total = start + histogram[length]
        following = total >> 1
        if length != 1 and following * 2 != total:
            raise ValueError('Invalid Huffman tree')
        histogram[length] = start
        start = following
    for symbol in range(1 << _MAP_CODE_BITS):
        symbol_table[symbol] = 0
        length_table[symbol] = 0
    for symbol in range(_MAP_CODES):
        length = lengths[symbol]
        if not length:
            continue
        code = histogram[length]
        histogram[length] += 1
        count = <uint64_t>1 << (_MAP_CODE_BITS - length)
        first = code * count
        if first + count > (1 << _MAP_CODE_BITS):
            raise ValueError('Invalid Huffman tree')
        for index in range(first, first + count):
            symbol_table[index] = symbol
            length_table[index] = length
    return 0


cdef int _decode_symbol(_BitReader *bits, const uint8_t *symbol_table, const uint8_t *length_table) except -1:
    cdef uint64_t saved = bits.position
    cdef uint64_t index = _read_bits(bits, _MAP_CODE_BITS)

    if not length_table[index]:
        raise ValueError('Invalid Huffman code')
    bits.position = saved + length_table[index]
    return symbol_table[index]


cdef inline void _put_be(uint8_t *output, uint64_t value, int size) noexcept nogil:
    cdef int index

    for index in range(size):
        output[index] = (value >> (8 * (size - 1 - index))) & 0xff


def decode_map_v5(data, Py_ssize_t hunk_count, Py_ssize_t hunk_bytes, Py_ssize_t unit_bytes, Py_ssize_t codec_count, /):
    '''Decode the compressed hunk map of a version 5 CHD, as MAME does.

       `data` holds the 16-byte map header followed by the compressed
       map. The map is returned as it is kept in memory by MAME, as four
       memoryviews holding the compression type (format 'B'), length ('I'),
       offset ('Q'), and CRC-16 ('H') of each hunk. The compression type is
       a codec index from 0 to 3, 4 for uncompressed hunks, 5 for
       references to another hunk, whose index is the offset, and 6 for
       references to the parent, whose offset is given in units.

       ValueError is raised for invalid or corrupt maps. None is returned
       for maps whose field widths or values do not fit the 24-bit lengths
       and 48-bit offsets of the expanded map, which MAME cannot use.'''
    cdef bytes source = _as_bytes(data)
    cdef _BitReader bits
    cdef uint8_t lengths[_MAP_CODES]
    cdef uint8_t symbol_table[1 << _MAP_CODE_BITS]
    cdef uint8_t length_table[1 << _MAP_CODE_BITS]
    cdef uint8_t *codes
    cdef uint8_t raw[12]
    cdef const uint8_t *header
    cdef uint64_t offset, entry_offset, entry_length, crc, last_self = 0, last_parent = 0, repeat = 0
    cdef uint64_t units_per_hunk, limit = <uint64_t>1 << 48
    cdef Py_ssize_t index
    cdef int length_bits, self_bits, parent_bits, value, code, stored, last = 0
    cdef uint16_t map_crc = 0xffff
    cdef _TableStore store = _table_store()
    cdef bytes types, lengths_column, offsets_column, crcs_column
    cdef uint8_t *types_out
    cdef uint32_t *lengths_out
    cdef uint64_t *offsets_out
    cdef uint16_t *crcs_out

    if hunk_count < 0 or hunk_bytes <= 0 or unit_bytes <= 0 or hunk_bytes % unit_bytes or codec_count < 0:
        raise ValueError('Invalid CHD map layout')
    bits.data = <const uint8_t *>PyBytes_AsString(source)
    bits.length = PyBytes_Size(source)
    if bits.length < 0x10:
        raise ValueError('Truncated CHD map header')
    header = bits.data
    length_bits = header[12]
    self_bits = header[13]
    parent_bits = header[14]
    if length_bits > 24 or self_bits > 32 or parent_bits > 32:
        return None
    offset = 0
    for index in range(4, 10):
        offset = (offset << 8) | header[index]
    units_per_hunk = hunk_bytes // unit_bytes
    bits.position = 0x10 * 8

    # The code lengths of the Huffman tree are stored with simple run-length encoding.
    index = 0
    while index < _MAP_CODES:
        value = _read_bits(&bits, 4)
        if value == 1:
            value = _read_bits(&bits, 4)
            if value != 1:
                repeat = _read_bits(&bits, 4) + 3
                if index + repeat > _MAP_CODES:
                    raise ValueError('Huffman tree run exceeds alphabet')
                for _ in range(repeat):
                    lengths[index] = value
                    index += 1
                continue
        lengths[index] = value
        index += 1
    _build_huffman(lengths, symbol_table, length_table)

    codes = <uint8_t *>malloc(max(hunk_count, 1))
    if codes is NULL:
        raise MemoryError
    try:
        repeat = 0
        for index in range(hunk_count):
            if repeat:
                repeat -= 1
            else:
                value = _decode_symbol(&bits, symbol_table, length_table)
                if value == _V5_RLE_SMALL:
                    repeat = 2 + _decode_symbol(&bits, symbol_table, length_table)
                elif value == _V5_RLE_LARGE:
                    repeat = 2 + 16 + (_decode_symbol(&bits, symbol_table, length_table) << 4)
                    repeat += _decode_symbol(&bits, symbol_table, length_table)
                else:
                    last = value
            codes[index] = last

        types = PyBytes_FromStringAndSize(NULL, hunk_count)
        lengths_column = PyBytes_FromStringAndSize(NULL, hunk_count * sizeof(uint32_t))
        offsets_column = PyBytes_FromStringAndSize(NULL, hunk_count * sizeof(uint64_t))
        crcs_column = PyBytes_FromStringAndSize(NULL, hunk_count * sizeof(uint16_t))
        types_out = <uint8_t *>PyBytes_AsString(types)
        lengths_out = <uint32_t *>PyBytes_AsString(lengths_column)
        offsets_out = <uint64_t *>PyBytes_AsString(offsets_column)
        crcs_out = <uint16_t *>PyBytes_AsString(crcs_column)
        for index in range(hunk_count):
            code = codes[index]
            entry_offset = 0
            entry_length = 0
            crc = 0
            if code <= _V5_NONE:
                entry_length = hunk_bytes if code == _V5_NONE else _read_bits(&bits, length_bits)
                entry_offset = offset
                offset += entry_length
                crc = _read_bits(&bits, 16)
                stored = code
            elif code == _V5_SELF:
                entry_offset = last_self = _read_bits(&bits, self_bits)
                stored = _V5_SELF
            elif code == _V5_SELF_0 or code == _V5_SELF_1:
                last_self += code == _V5_SELF_1
                entry_offset = last_self
                stored = _V5_SELF
            elif code == _V5_PARENT:
                entry_offset = last_parent = _read_bits(&bits, parent_bits)
                stored = _V5_PARENT
            elif code == _V5_PARENT_SELF:
                if <uint64_t>index > limit // units_per_hunk:
                    return None
                entry_offset = last_parent = index * units_per_hunk
                stored = _V5_PARENT
            elif code == _V5_PARENT_0 or code == _V5_PARENT_1:
                last_parent += units_per_hunk if code == _V5_PARENT_1 else 0
                entry_offset = last_parent
                stored = _V5_PARENT
            else:
                raise ValueError(f'Invalid CHD map entry type: {code}')
            if entry_length >= (1 << 24) or entry_offset >= limit or offset >= limit:
                return None
            # The map checksum covers MAME's 12-byte in-memory map entries.
            raw[0] = stored
            _put_be(raw + 1, entry_length, 3)
            _put_be(raw + 4, entry_offset, 6)
            _put_be(raw + 10, crc, 2)
            map_crc = _crc16(&store.tables, raw, 12, map_crc)
            if code <= _V5_CODEC_3 and code >= codec_count:
                raise ValueError('CHD map references an undefined codec')
            types_out[index] = stored
            lengths_out[index] = entry_length
            offsets_out[index] = entry_offset
            crcs_out[index] = crc
    finally:
        free(codes)
    if bits.position > bits.length * 8 or map_crc != ((header[10] << 8) | header[11]):
        raise ValueError('Corrupt CHD map')
    return memoryview(types), memoryview(lengths_column).cast('I'), memoryview(offsets_column).cast('Q'), memoryview(crcs_column).cast('H')


cdef bint _sector_ecc_valid(const _Tables *tables, const uint8_t *sector) noexcept nogil:
    '''Return whether a 2352-byte CD sector has a valid sync pattern and ECMA-130 P/Q parity.'''
    cdef uint8_t p_a[86]
    cdef uint8_t p_b[86]
    cdef uint8_t q_a[52]
    cdef uint8_t q_b[52]
    cdef int i, minor, major, start, idx
    cdef uint8_t mode = sector[0xf]
    cdef uint8_t val, even, odd

    # The sync pattern is a zero byte, ten 0xff bytes, and another zero byte.
    if sector[0] != 0 or sector[11] != 0:
        return False
    for i in range(1, 11):
        if sector[i] != 0xff:
            return False
    if mode != 1 and mode != 2:
        return False

    for i in range(86):
        p_a[i] = 0
        p_b[i] = 0
    for minor in range(24):
        start = 0xc + minor * 86
        for major in range(43):
            idx = start + major * 2
            even = 0 if (mode == 2 and idx < 0x10) else sector[idx]
            odd = 0 if (mode == 2 and idx + 1 < 0x10) else sector[idx + 1]
            p_a[major * 2] ^= tables.p_mul_a[minor][even]
            p_a[major * 2 + 1] ^= tables.p_mul_a[minor][odd]
            p_b[major * 2] ^= tables.p_mul_b[minor][even]
            p_b[major * 2 + 1] ^= tables.p_mul_b[minor][odd]
    for i in range(86):
        if p_a[i] != sector[0x81c + i] or p_b[i] != sector[0x872 + i]:
            return False

    for i in range(52):
        q_a[i] = 0
        q_b[i] = 0
    for minor in range(43):
        for major in range(52):
            idx = ((major >> 1) * 86 + (major & 1) + minor * 88) % 2236
            val = 0 if (mode == 2 and idx < 4) else sector[0xc + idx]
            q_a[major] ^= tables.q_mul_a[minor][val]
            q_b[major] ^= tables.q_mul_b[minor][val]
    for i in range(52):
        if q_a[i] != sector[0x8c8 + i] or q_b[i] != sector[0x8fc + i]:
            return False
    return True


def strip_cd_ecc(data, /):
    '''Verify and strip sync and P/Q parity from 2352-byte CD sectors.

       Returns `(stripped_sectors, ecc_bitmap)` where `ecc_bitmap` has one
       bit per sector (LSB-first within each byte), set when the sector
       matched the Mode 1 or Mode 2 sync pattern and ECMA-130 P/Q parity.'''
    cdef bytes source = _as_bytes(data)
    cdef Py_ssize_t length = PyBytes_Size(source)
    cdef Py_ssize_t frames, frame, ecc_bytes, i
    cdef const uint8_t *inp = <const uint8_t *>PyBytes_AsString(source)
    cdef bytes out_sectors, out_bitmap
    cdef uint8_t *sectors_ptr
    cdef uint8_t *bitmap_ptr
    cdef _TableStore store = _table_store()

    if length % 2352:
        raise ValueError('Data does not consist of whole 2352-byte CD sectors')
    frames = length // 2352
    ecc_bytes = (frames + 7) >> 3
    out_sectors = PyBytes_FromStringAndSize(<const char *>inp, length)
    out_bitmap = PyBytes_FromStringAndSize(NULL, ecc_bytes)
    sectors_ptr = <uint8_t *>PyBytes_AsString(out_sectors)
    bitmap_ptr = <uint8_t *>PyBytes_AsString(out_bitmap)
    with nogil:
        for i in range(ecc_bytes):
            bitmap_ptr[i] = 0
        for frame in range(frames):
            if _sector_ecc_valid(&store.tables, sectors_ptr + frame * 2352):
                bitmap_ptr[frame >> 3] |= 1 << (frame & 7)
                for i in range(12):
                    sectors_ptr[frame * 2352 + i] = 0
                for i in range(0x81c, 0x930):
                    sectors_ptr[frame * 2352 + i] = 0
    return out_sectors, out_bitmap


ctypedef struct _BitWriter:
    uint8_t *data
    size_t capacity
    size_t byte_pos
    uint64_t bit_buf
    int bit_count


cdef int _bw_init(_BitWriter *bw, size_t initial_cap) noexcept nogil:
    bw.data = <uint8_t *>malloc(initial_cap)
    if bw.data is NULL:
        return -1
    bw.capacity = initial_cap
    bw.byte_pos = 0
    bw.bit_buf = 0
    bw.bit_count = 0
    return 0


cdef int _bw_ensure(_BitWriter *bw, size_t extra) noexcept nogil:
    cdef uint8_t *new_data
    cdef size_t new_cap

    if bw.byte_pos + extra <= bw.capacity:
        return 0
    new_cap = bw.capacity * 2
    while new_cap < bw.byte_pos + extra:
        new_cap *= 2
    new_data = <uint8_t *>malloc(new_cap)
    if new_data is NULL:
        return -1
    memcpy(new_data, bw.data, bw.byte_pos)
    free(bw.data)
    bw.data = new_data
    bw.capacity = new_cap
    return 0


cdef inline int _bw_write(_BitWriter *bw, uint64_t value, int count) noexcept nogil:
    if count == 0:
        return 0
    bw.bit_buf = (bw.bit_buf << count) | (value & ((<uint64_t>1 << count) - 1))
    bw.bit_count += count
    while bw.bit_count >= 8:
        if _bw_ensure(bw, 1) < 0:
            return -1
        bw.bit_count -= 8
        bw.data[bw.byte_pos] = <uint8_t>((bw.bit_buf >> bw.bit_count) & 0xff)
        bw.byte_pos += 1
    return 0


cdef int _bw_flush(_BitWriter *bw) noexcept nogil:
    if bw.bit_count > 0:
        if _bw_ensure(bw, 1) < 0:
            return -1
        bw.data[bw.byte_pos] = <uint8_t>((bw.bit_buf << (8 - bw.bit_count)) & 0xff)
        bw.byte_pos += 1
        bw.bit_count = 0
    return 0


cdef int _build_huff_lengths(const uint64_t *freqs, int num_codes, int max_bits, uint8_t *lengths) noexcept nogil:
    '''Compute length-limited canonical Huffman code lengths for `num_codes` <= 256.'''
    cdef uint64_t cur_freq[256]
    cdef uint64_t weight[512]
    cdef int parent[512]
    cdef int active[256]
    cdef int depth[512]
    cdef int n_active, i, j, min1, min2, next_node, max_d, root

    for i in range(num_codes):
        cur_freq[i] = freqs[i]
        lengths[i] = 0

    while True:
        n_active = 0
        for i in range(num_codes):
            if cur_freq[i] > 0:
                active[n_active] = i
                weight[i] = cur_freq[i]
                parent[i] = -1
                n_active += 1
        if n_active == 0:
            lengths[0] = 1
            return 0
        if n_active == 1:
            lengths[active[0]] = 1
            return 0

        # Build Huffman tree by repeatedly merging the two lowest-weight roots.
        next_node = num_codes
        for i in range(n_active):
            weight[num_codes + i] = 0
        # Maintain list of current root indices in `active[0..n_active-1]`.
        while n_active > 1:
            min1 = 0
            min2 = 1
            if weight[active[min2]] < weight[active[min1]]:
                min1, min2 = min2, min1
            for i in range(2, n_active):
                if weight[active[i]] < weight[active[min1]]:
                    min2 = min1
                    min1 = i
                elif weight[active[i]] < weight[active[min2]]:
                    min2 = i
            root = next_node
            next_node += 1
            weight[root] = weight[active[min1]] + weight[active[min2]]
            parent[active[min1]] = root
            parent[active[min2]] = root
            parent[root] = -1
            if min1 > min2:
                min1, min2 = min2, min1
            active[min1] = root
            active[min2] = active[n_active - 1]
            n_active -= 1

        max_d = 0
        for i in range(num_codes):
            if cur_freq[i] > 0:
                j = i
                root = 0
                while parent[j] != -1:
                    j = parent[j]
                    root += 1
                depth[i] = root
                if root > max_d:
                    max_d = root
            else:
                depth[i] = 0

        if max_d <= max_bits:
            for i in range(num_codes):
                lengths[i] = <uint8_t>depth[i]
            return 0

        # Scale frequencies down and retry so the tree stays within max_bits.
        for i in range(num_codes):
            if cur_freq[i] > 1:
                cur_freq[i] = (cur_freq[i] + 1) >> 1


cdef void _assign_canonical_codes(const uint8_t *lengths, int num_codes, uint32_t *codes) noexcept nogil:
    '''Assign MAME canonical Huffman codes (longer codes get numerically smaller values).'''
    cdef uint32_t histogram[33]
    cdef uint32_t start = 0, total, following
    cdef int length, sym

    for length in range(33):
        histogram[length] = 0
    for sym in range(num_codes):
        histogram[lengths[sym]] += 1
    for length in range(32, 0, -1):
        total = start + histogram[length]
        following = total >> 1
        histogram[length] = start
        start = following
    for sym in range(num_codes):
        length = lengths[sym]
        if length:
            codes[sym] = histogram[length]
            histogram[length] += 1
        else:
            codes[sym] = 0


def encode_huff(data, /):
    '''Encode a bytes-like object using MAME's canonical Huffman codec (`huff`).'''
    cdef bytes source = _as_bytes(data)
    cdef const uint8_t *inp = <const uint8_t *>PyBytes_AsString(source)
    cdef Py_ssize_t length = PyBytes_Size(source)
    cdef uint64_t freqs[256]
    cdef uint8_t lengths[256]
    cdef uint32_t codes[256]
    cdef uint64_t small_freqs[24]
    cdef uint8_t small_lengths[24]
    cdef uint32_t small_codes[24]
    cdef uint8_t rle_tokens[256]
    cdef int rle_extra_bits[256]
    cdef int rle_extra_vals[256]
    cdef int n_tokens = 0
    cdef Py_ssize_t i
    cdef int idx, last, run, start_nz, last_nz, tok
    cdef _BitWriter bw
    cdef bytes result
    cdef int err = 0

    if _bw_init(&bw, <size_t>(length + 512)) < 0:
        raise MemoryError
    try:
        with nogil:
            for idx in range(256):
                freqs[idx] = 0
            for i in range(length):
                freqs[inp[i]] += 1
            _build_huff_lengths(freqs, 256, 16, lengths)
            _assign_canonical_codes(lengths, 256, codes)

            # Export tree using MAME's Huffman-encoded RLE format (import_tree_huffman).
            for idx in range(24):
                small_freqs[idx] = 0
            last = 0
            idx = 0
            while idx < 256:
                if lengths[idx] == last:
                    run = 1
                    while idx + run < 256 and lengths[idx + run] == last and run < 255:
                        run += 1
                    if run >= 2:
                        rle_tokens[n_tokens] = 0
                        if run < 9:
                            rle_extra_bits[n_tokens] = 3
                            rle_extra_vals[n_tokens] = run - 2
                        else:
                            rle_extra_bits[n_tokens] = 11
                            rle_extra_vals[n_tokens] = (7 << 8) | (run - 9)
                        small_freqs[0] += 1
                        n_tokens += 1
                        idx += run
                        continue
                last = lengths[idx]
                tok = last + 1
                rle_tokens[n_tokens] = <uint8_t>tok
                rle_extra_bits[n_tokens] = 0
                rle_extra_vals[n_tokens] = 0
                small_freqs[tok] += 1
                n_tokens += 1
                idx += 1

            _build_huff_lengths(small_freqs, 24, 6, small_lengths)
            _assign_canonical_codes(small_lengths, 24, small_codes)

            start_nz = 24
            last_nz = 0
            for idx in range(1, 24):
                if small_lengths[idx]:
                    if start_nz == 24:
                        start_nz = idx
                    last_nz = idx
            if start_nz == 24:
                start_nz = 1
                last_nz = 0
            elif start_nz > 8:
                start_nz = 8

            err |= _bw_write(&bw, small_lengths[0], 3)
            err |= _bw_write(&bw, start_nz - 1, 3)
            for idx in range(start_nz, last_nz + 1):
                err |= _bw_write(&bw, small_lengths[idx], 3)
            if last_nz < 23:
                err |= _bw_write(&bw, 7, 3)

            for idx in range(n_tokens):
                tok = rle_tokens[idx]
                err |= _bw_write(&bw, small_codes[tok], small_lengths[tok])
                if rle_extra_bits[idx]:
                    err |= _bw_write(&bw, rle_extra_vals[idx], rle_extra_bits[idx])

            for i in range(length):
                tok = inp[i]
                if _bw_write(&bw, codes[tok], lengths[tok]) < 0:
                    err = -1
                    break
            if err == 0:
                err = _bw_flush(&bw)

        if err < 0:
            raise MemoryError
        result = PyBytes_FromStringAndSize(<const char *>bw.data, bw.byte_pos)
    finally:
        free(bw.data)
    return result
