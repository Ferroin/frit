# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-3-Clause

# cython: language_level=3, freethreading_compatible=False

'''Read-only libchdr bindings for frit.

   All file data is pulled through Python-level read and seek calls on a
   binary stream, so the same code path serves files on disk and virtual
   streams. The GIL is released while libchdr runs, and reacquired only
   for those calls.

   Each libchdr handle keeps its own position in the source, and seeks to
   it before every read while holding a lock that is shared by all handles
   reading the same source. Several handles can therefore read one source,
   which read_hunks() uses to decode hunks on several threads at once.

   A reader is not safe for concurrent use. Overlapping calls on a single
   reader, or on readers that share a parent, are detected and raise
   RuntimeError instead of corrupting the state of libchdr, which relies
   on the GIL: the module is therefore not marked as compatible with
   free-threaded builds.'''

import operator
import os

from concurrent.futures import ThreadPoolExecutor, wait
from threading import RLock

# Only functions that are part of the Limited API may be used, which excludes the macro forms of these.
from cpython.bytes cimport PyBytes_AsString, PyBytes_FromStringAndSize, PyBytes_Size
from libc.stdint cimport int32_t, int64_t, uint8_t, uint16_t, uint32_t, uint64_t
from libc.stdlib cimport free, malloc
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


cdef enum:
    # Marks a hunk without an expected checksum in the checksum array of a batch read.
    _NO_CHECKSUM = -1


class ChdError(OSError):
    '''An error reported by libchdr.

       The error number is the libchdr error code, which is not an
       operating system error number.'''
    __slots__ = ()


# Table for CRC-16/CCITT-FALSE (polynomial 0x1021, initial value 0xffff), as used for the hunks of version 5 CHDs.
cdef uint16_t _CRC16_TABLE[256]


cdef void _init_crc16() noexcept:
    cdef uint32_t value
    cdef int index, bits

    for index in range(256):
        value = index << 8
        bits = 8
        while bits:
            value = ((value << 1) ^ 0x1021) if value & 0x8000 else value << 1
            bits -= 1
        _CRC16_TABLE[index] = value & 0xffff


_init_crc16()


cdef inline uint16_t _crc16(const uint8_t *data, size_t length, uint16_t crc=0xffff) noexcept nogil:
    cdef size_t index

    for index in range(length):
        crc = <uint16_t>((crc << 8) ^ _CRC16_TABLE[((crc >> 8) ^ data[index]) & 0xff])
    return crc


cdef bytes _as_bytes(data):
    # Buffers are copied into bytes objects, as the buffer protocol is not part of the Limited API of every supported version.
    return data if isinstance(data, bytes) else bytes(data)


def crc16(data, /):
    '''Return the CRC-16/CCITT-FALSE of a bytes-like object, as binascii.crc_hqx(data, 0xffff) does.'''
    cdef bytes source = _as_bytes(data)
    cdef const uint8_t *buffer = <const uint8_t *>PyBytes_AsString(source)
    cdef size_t length = PyBytes_Size(source)
    cdef uint16_t result

    with nogil:
        result = _crc16(buffer, length)
    return result


cdef class _Stream:
    '''The position of one libchdr handle in a source shared with other handles.'''
    cdef object source
    cdef object lock
    cdef int64_t position
    cdef object pending

    def __cinit__(self, source, lock):
        self.source = source
        self.lock = lock
        self.position = 0
        self.pending = None


cdef uint64_t _size_callback(void *data) noexcept with gil:
    cdef _Stream stream = <_Stream>data

    try:
        with stream.lock:
            return stream.source.seek(0, os.SEEK_END)
    except BaseException as exc:
        stream.pending = exc
        return <uint64_t>-1


cdef size_t _read_callback(void *buffer, size_t size, size_t count, void *data) noexcept with gil:
    cdef _Stream stream = <_Stream>data
    cdef size_t wanted = size * count
    cdef size_t done = 0
    cdef Py_ssize_t length

    try:
        with stream.lock:
            stream.source.seek(stream.position, os.SEEK_SET)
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
        stream.position += done
        return done // size if size else 0
    except BaseException as exc:
        stream.pending = exc
        return 0


cdef int _seek_callback(void *data, int64_t offset, int whence) noexcept with gil:
    cdef _Stream stream = <_Stream>data
    position = None

    try:
        # The SEEK_* values used by libchdr are those of the C library, which match the Python ones.
        if whence == os.SEEK_SET:
            position = offset
        elif whence == os.SEEK_CUR:
            position = stream.position + offset
        else:
            with stream.lock:
                position = stream.source.seek(offset, whence)
        if position < 0:
            raise ValueError('Negative seek position in CHD source')
        stream.position = position
        return 0
    except BaseException as exc:
        stream.pending = exc
        return -1


cdef int _close_callback(void *data) noexcept nogil:
    # The source is owned and closed by the reader object, not by libchdr.
    return 0


cdef core_file_callbacks _CALLBACKS
_CALLBACKS.fsize = _size_callback
_CALLBACKS.fread = _read_callback
_CALLBACKS.fclose = _close_callback
_CALLBACKS.fseek = _seek_callback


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


cdef chd_file *_open_chd(ChdReader reader, list streams, chd_error *result):
    cdef chd_file *parent = NULL
    cdef chd_file *handle = NULL
    cdef _Stream stream = _Stream(reader._source, reader._lock)

    if reader._parent is not None:
        parent = _open_chd(reader._parent, streams, result)
        if parent is NULL:
            return NULL
    streams.insert(0, stream)
    with nogil:
        result[0] = chd_open_core_file_callbacks(&_CALLBACKS, <void *>stream, CHD_OPEN_READ, parent, &handle)
    return handle


cdef _Handle _open_handle(ChdReader reader):
    '''Open a new handle for a reader, raising the exception of a source or ChdError on failure.'''
    cdef _Handle handle = _Handle()
    cdef chd_error result = CHDERR_NONE

    handle.streams = []
    handle.chd = _open_chd(reader, handle.streams, &result)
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
       preserved.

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
        self._source = open(source, 'rb') if self._owned else source
        self._lock = RLock()
        self._parent = parent
        try:
            self._acquire()
            try:
                self._handle = _open_handle(self)
            finally:
                self._release()
        except BaseException:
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
        self._closed = False

    def __dealloc__(self):
        # The handles release their libchdr state themselves.
        free(self._batch_checksums)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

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
            with nogil:
                result = chd_read(self._handle.chd, number, buffer)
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

           Hunks are decoded on up to `threads` threads at once, including
           the calling one. Each additional thread uses a libchdr handle of
           its own, which is opened when it is first needed and kept until
           the reader is closed. Opening one decodes the hunk map of the
           CHD again, and the handle holds a copy of it.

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
        workers = min(threads, count) - 1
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
            while len(self._workers) < workers:
                self._workers.append(None)
            if workers > 0:
                if self._executor is None or self._executor_size < workers:
                    if self._executor is not None:
                        self._executor.shutdown()
                    self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix='frit-chd')
                    self._executor_size = workers
                for index in range(workers):
                    futures.append(self._executor.submit(_run_worker, self, index))
            try:
                self._work(self._handle)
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
            self._release()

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

        try:
            while self._batch_next < len(self._batch_indices):
                position = self._batch_next
                self._batch_next += 1
                number = self._batch_indices[position]
                expected = self._batch_checksums[position]
                data = PyBytes_FromStringAndSize(NULL, length)
                buffer = PyBytes_AsString(data)
                with nogil:
                    result = chd_read(handle.chd, number, buffer)
                    valid = result == CHDERR_NONE and (expected == _NO_CHECKSUM or _crc16(<uint8_t *>buffer, length) == expected)
                pending = handle.take_pending()
                if pending is not None:
                    self._fail_batch(pending)
                    return
                if valid:
                    self._batch_results[position] = data
        except BaseException as exc:
            self._fail_batch(exc)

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
            map_crc = _crc16(raw, 12, map_crc)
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
