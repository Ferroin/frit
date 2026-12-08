# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-3-Clause

# cython: language_level=3, freethreading_compatible=True, subinterpreters_compatible=own_gil

'''Streaming compressors for the deterministic ZIP formats used by frit.

   Each compressor produces a single stream from successive calls to
   compress(), which is completed by finish(). The GIL is released while
   the native libraries run.

   A compressor is not safe for concurrent use. Overlapping calls on a
   single compressor are detected and raise RuntimeError instead of
   corrupting the state of the native library. The detection holds a
   critical section on the compressor, so it does not rely on the GIL,
   and the module is compatible with free-threaded builds.

   The module can be imported into several interpreters of one process,
   including subinterpreters with a GIL of their own.'''

# Only functions that are part of the Limited API may be used, which excludes the macro forms of these.
cimport cython

from cpython.bytes cimport PyBytes_AsString, PyBytes_FromStringAndSize, PyBytes_Size
from libc.stdlib cimport free, malloc


cdef extern from 'zlib.h' nogil:
    # The input is only declared as const by zlib when ZLIB_CONST is defined, but it is never modified.
    ctypedef struct z_stream:
        unsigned char *next_in
        unsigned int avail_in
        unsigned char *next_out
        unsigned int avail_out
        void *zalloc
        void *zfree
        void *opaque

    const int Z_OK
    const int Z_STREAM_END
    const int Z_BUF_ERROR
    const int Z_MEM_ERROR
    const int Z_NO_FLUSH
    const int Z_FINISH
    const int Z_DEFLATED
    const int Z_DEFAULT_STRATEGY

    const char *zlibVersion()
    int deflateInit2(z_stream *, int, int, int, int, int)
    int deflate(z_stream *, int)
    int deflateEnd(z_stream *)


cdef extern from 'zstd.h' nogil:
    ctypedef struct ZSTD_CCtx:
        pass

    ctypedef struct ZSTD_inBuffer:
        const void *src
        size_t size
        size_t pos

    ctypedef struct ZSTD_outBuffer:
        void *dst
        size_t size
        size_t pos

    ctypedef enum ZSTD_cParameter:
        ZSTD_c_compressionLevel
        ZSTD_c_nbWorkers

    ctypedef enum ZSTD_EndDirective:
        ZSTD_e_continue
        ZSTD_e_flush
        ZSTD_e_end

    const char *ZSTD_versionString()
    int ZSTD_minCLevel()
    int ZSTD_maxCLevel()
    ZSTD_CCtx *ZSTD_createCCtx()
    size_t ZSTD_freeCCtx(ZSTD_CCtx *)
    size_t ZSTD_CCtx_setParameter(ZSTD_CCtx *, ZSTD_cParameter, int)
    size_t ZSTD_compressStream2(ZSTD_CCtx *, ZSTD_outBuffer *, ZSTD_inBuffer *, ZSTD_EndDirective)
    size_t ZSTD_CStreamOutSize()
    unsigned int ZSTD_isError(size_t)
    const char *ZSTD_getErrorName(size_t)


# Window size for raw deflate streams without a zlib header or trailer, and the default memory level of zlib.
DEF _RAW_DEFLATE_WBITS = -15
DEF _DEFLATE_MEM_LEVEL = 8
# The size of the output buffer used for each call to deflate().
DEF _DEFLATE_CHUNK = 0x10000
# zlib counts input in an unsigned int, so larger inputs are passed in parts of at most this size.
DEF _DEFLATE_MAX_INPUT = 0x40000000

ZLIB_VERSION = zlibVersion().decode('ascii')
ZSTD_VERSION = ZSTD_versionString().decode('ascii')


class CompressionError(RuntimeError):
    '''An error reported by zlib or zstd.'''
    __slots__ = ()


cdef bytes _checked_bytes(object data):
    if not isinstance(data, bytes):
        raise TypeError(f'a bytes object is required, not {type(data).__name__}')
    return <bytes>data


cdef class _Compressor:
    '''State shared by the compressors: whether they are in use, finished, or closed.

       The flags are only read or changed in a critical section on the
       compressor. While a call holds the compressor, only that call
       changes its native state and whether it has finished.'''
    cdef bint _busy
    cdef bint _finished
    cdef bint _closed

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    @property
    def closed(self):
        '''Whether the compressor has been closed.'''
        with cython.critical_section(self):
            return self._closed

    cdef int _acquire(self) except -1:
        with cython.critical_section(self):
            if self._busy:
                raise RuntimeError('Compressor is already in use, possibly by another thread')
            if self._closed:
                raise ValueError('Compressor is closed')
            if self._finished:
                raise ValueError('Compressor has already finished its stream')
            self._busy = True
        return 0

    cdef void _release(self) noexcept:
        with cython.critical_section(self):
            self._busy = False

    cdef void _free(self) noexcept:
        pass

    def close(self):
        '''Release the native state. A stream that has not been finished is discarded.'''
        with cython.critical_section(self):
            if self._busy:
                raise RuntimeError('Compressor is already in use, possibly by another thread')
            self._closed = True
            self._free()


@cython.final
cdef class DeflateCompressor(_Compressor):
    '''A compressor for raw deflate streams, as stored in ZIP archives.

       The stream has no zlib header or trailer, and is produced by zlib
       with the given compression level, its default memory level of 8,
       and its default strategy.

       Errors reported by zlib raise CompressionError, and MemoryError if
       zlib runs out of memory.'''
    cdef z_stream _stream
    cdef bint _initialized

    def __cinit__(self, int level=9):
        cdef int result

        with nogil:
            result = deflateInit2(&self._stream, level, Z_DEFLATED, _RAW_DEFLATE_WBITS, _DEFLATE_MEM_LEVEL, Z_DEFAULT_STRATEGY)
        if result == Z_MEM_ERROR:
            raise MemoryError('zlib could not allocate the deflate state')
        if result != Z_OK:
            raise CompressionError(f'zlib could not initialize deflate (error {result})')
        self._initialized = True

    def __dealloc__(self):
        self._free()

    cdef void _free(self) noexcept:
        if self._initialized:
            deflateEnd(&self._stream)
            self._initialized = False

    cdef bytes _run(self, bytes data, int flush):
        '''Pass all of data through deflate() with the given flush mode and return its output.'''
        cdef unsigned char *source = <unsigned char *>PyBytes_AsString(data)
        cdef size_t remaining = PyBytes_Size(data)
        cdef unsigned char *buffer = <unsigned char *>malloc(_DEFLATE_CHUNK)
        cdef unsigned int part
        cdef int result = Z_OK
        cdef bint done = False

        if buffer is NULL:
            raise MemoryError()
        chunks = []
        try:
            while not done:
                part = <unsigned int>min(remaining, _DEFLATE_MAX_INPUT)
                self._stream.next_in = source
                self._stream.avail_in = part
                self._stream.next_out = buffer
                self._stream.avail_out = _DEFLATE_CHUNK
                with nogil:
                    result = deflate(&self._stream, flush if part == remaining else Z_NO_FLUSH)
                source += part - self._stream.avail_in
                remaining -= part - self._stream.avail_in
                if result != Z_OK and result != Z_STREAM_END and result != Z_BUF_ERROR:
                    raise CompressionError(f'zlib deflate failed (error {result})')
                if self._stream.avail_out != _DEFLATE_CHUNK:
                    chunks.append(PyBytes_FromStringAndSize(<char *>buffer, _DEFLATE_CHUNK - self._stream.avail_out))
                # Without finishing, the input is consumed once deflate() leaves room in the output buffer.
                done = result == Z_STREAM_END if flush == Z_FINISH else (remaining == 0 and self._stream.avail_out != 0)
        finally:
            self._stream.next_in = NULL
            self._stream.avail_in = 0
            free(buffer)
        return b''.join(chunks)

    def compress(self, data, /):
        '''Compress data, returning whatever output is ready.'''
        cdef bytes source = _checked_bytes(data)

        self._acquire()
        try:
            return self._run(source, Z_NO_FLUSH)
        finally:
            self._release()

    def finish(self):
        '''Complete the stream, returning the remaining output.'''
        self._acquire()
        try:
            ret = self._run(b'', Z_FINISH)
            self._finished = True
            return ret
        finally:
            self._release()


@cython.final
cdef class ZstdCompressor(_Compressor):
    '''A compressor for single zstd frames.

       Data is compressed with the given compression level and number of
       worker threads, leaving every other parameter at its default. With
       at least one worker, zstd compresses in its multithreaded mode,
       whose output does not depend on the number of workers but differs
       from that of the single threaded mode used with none.

       The input is passed to zstd as it arrives, and finish() flushes it
       before ending the frame, using an output buffer of
       ZSTD_CStreamOutSize() bytes for each call. The size of the content
       is therefore not recorded in the frame.

       Errors reported by zstd raise CompressionError.'''
    cdef ZSTD_CCtx *_context
    cdef readonly int level
    cdef readonly int workers

    def __cinit__(self, int level, *, int workers):
        cdef size_t result

        if not ZSTD_minCLevel() <= level <= ZSTD_maxCLevel():
            raise ValueError(f'zstd compression level must be between {ZSTD_minCLevel()} and {ZSTD_maxCLevel()}')
        if workers < 0:
            raise ValueError('The number of zstd workers must not be negative')
        self.level = level
        self.workers = workers
        self._context = ZSTD_createCCtx()
        if self._context is NULL:
            raise MemoryError('zstd could not allocate a compression context')
        result = ZSTD_CCtx_setParameter(self._context, ZSTD_c_compressionLevel, level)
        if not ZSTD_isError(result):
            result = ZSTD_CCtx_setParameter(self._context, ZSTD_c_nbWorkers, workers)
        if ZSTD_isError(result):
            self._free()
            raise CompressionError(ZSTD_getErrorName(result).decode('ascii', 'replace'))

    def __dealloc__(self):
        self._free()

    cdef void _free(self) noexcept:
        if self._context is not NULL:
            ZSTD_freeCCtx(self._context)
            self._context = NULL

    cdef int _run(self, ZSTD_inBuffer *source, ZSTD_EndDirective directive, list chunks) except -1:
        '''Call ZSTD_compressStream2() until it has consumed the input and, unless continuing, flushed its output.'''
        cdef size_t size = ZSTD_CStreamOutSize()
        cdef char *buffer = <char *>malloc(size)
        cdef ZSTD_outBuffer target
        cdef size_t result = 1

        if buffer is NULL:
            raise MemoryError()
        try:
            while source.pos < source.size or (directive != ZSTD_e_continue and result != 0):
                target.dst = buffer
                target.size = size
                target.pos = 0
                with nogil:
                    result = ZSTD_compressStream2(self._context, &target, source, directive)
                if ZSTD_isError(result):
                    raise CompressionError(ZSTD_getErrorName(result).decode('ascii', 'replace'))
                if target.pos:
                    chunks.append(PyBytes_FromStringAndSize(buffer, target.pos))
        finally:
            free(buffer)
        return 0

    def compress(self, data, /):
        '''Compress data, returning whatever output is ready.'''
        cdef bytes source = _checked_bytes(data)
        cdef ZSTD_inBuffer buffer

        buffer.src = PyBytes_AsString(source)
        buffer.size = PyBytes_Size(source)
        buffer.pos = 0
        chunks = []
        self._acquire()
        try:
            self._run(&buffer, ZSTD_e_continue, chunks)
        finally:
            self._release()
        return b''.join(chunks)

    def finish(self):
        '''Flush the pending input and end the frame, returning the remaining output.'''
        cdef ZSTD_inBuffer buffer

        buffer.src = NULL
        buffer.size = 0
        buffer.pos = 0
        chunks = []
        self._acquire()
        try:
            self._run(&buffer, ZSTD_e_flush, chunks)
            self._run(&buffer, ZSTD_e_end, chunks)
            self._finished = True
        finally:
            self._release()
        return b''.join(chunks)
