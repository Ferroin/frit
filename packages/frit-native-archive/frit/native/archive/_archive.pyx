# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: BSD-2-Clause

# cython: language_level=3, freethreading_compatible=False, subinterpreters_compatible=own_gil

'''Read-only libarchive bindings for frit.

   All archive data is pulled through Python-level read and seek calls on
   a binary stream, so the same code path serves files on disk and virtual
   streams such as tracks of a disc image. The GIL is released while
   libarchive runs, and reacquired only for those calls, with the thread
   state that released it.

   A reader is not safe for concurrent use. Overlapping calls on a single
   reader are detected and raise RuntimeError instead of corrupting the
   state of libarchive, which relies on the GIL: the module is therefore
   not marked as compatible with free-threaded builds.

   State that the linked libraries initialize lazily, without
   synchronization, on first use is initialized once per process, in a call
   that every execution of the module waits for, before anything else can
   use them. The module can therefore be imported into several interpreters
   of one process, including subinterpreters with a GIL of their own.'''

# Builtins are not called directly, as Cython keeps them in C globals shared by every interpreter importing the module,
# which then call the builtins of whichever interpreter imported it last.
import io
import os

from types import MappingProxyType

from stat import S_IFDIR, S_IFLNK, S_IFREG

# Only functions that are part of the Limited API may be used, which excludes the macro forms of these.
from cpython.bytes cimport PyBytes_AsString, PyBytes_FromStringAndSize, PyBytes_Size
from cpython.pystate cimport PyThreadState
from libc.errno cimport EIO


cdef extern from 'Python.h':
    # The thread state is saved and restored explicitly, rather than with `with nogil` and `with gil`, so that the
    # callbacks reacquire the GIL with the thread state of the interpreter that released it.
    PyThreadState *PyEval_SaveThread()
    void PyEval_RestoreThread(PyThreadState *)


cdef extern from '_archive_prepare.h' nogil:
    void frit_native_archive_prepare()


cdef extern from '_archive_locale.h' nogil:
    ctypedef struct frit_native_archive_locale:
        pass
    void frit_native_archive_locale_prepare()
    void frit_native_archive_locale_enter(frit_native_archive_locale *)
    void frit_native_archive_locale_leave(const frit_native_archive_locale *)


cdef extern from 'archive.h' nogil:
    ctypedef long long la_int64_t
    ctypedef Py_ssize_t la_ssize_t

    cdef struct archive:
        pass

    cdef struct archive_entry:
        pass

    const int ARCHIVE_EOF
    const int ARCHIVE_OK
    const int ARCHIVE_WARN
    const int ARCHIVE_FATAL

    const char *archive_version_string()
    const char *archive_bzlib_version()
    const char *archive_liblzma_version()
    const char *archive_libzstd_version()
    const char *archive_zlib_version()

    archive *archive_read_new()
    int archive_read_free(archive *)

    int archive_read_support_filter_bzip2(archive *)
    int archive_read_support_filter_compress(archive *)
    int archive_read_support_filter_gzip(archive *)
    int archive_read_support_filter_lzma(archive *)
    int archive_read_support_filter_xz(archive *)
    int archive_read_support_filter_zstd(archive *)

    int archive_read_support_format_7zip(archive *)
    int archive_read_support_format_ar(archive *)
    int archive_read_support_format_cab(archive *)
    int archive_read_support_format_cpio(archive *)
    int archive_read_support_format_iso9660(archive *)
    int archive_read_support_format_lha(archive *)
    int archive_read_support_format_rar(archive *)
    int archive_read_support_format_rar5(archive *)
    int archive_read_support_format_tar(archive *)
    int archive_read_support_format_warc(archive *)
    int archive_read_support_format_zip(archive *)

    int archive_read_set_callback_data(archive *, void *)
    int archive_read_open1(archive *)

    int archive_read_next_header(archive *, archive_entry **)
    la_ssize_t archive_read_data(archive *, void *, size_t)

    int archive_errno(archive *)
    const char *archive_error_string(archive *)
    void archive_set_error(archive *, int, const char *, ...)


# The callbacks are not declared nogil, as they reacquire the GIL themselves before performing any Python operation.
cdef extern from 'archive.h':
    ctypedef la_ssize_t archive_read_callback(archive *, void *, const void **) noexcept
    ctypedef la_int64_t archive_seek_callback(archive *, void *, la_int64_t, int) noexcept

    int archive_read_set_read_callback(archive *, archive_read_callback *) nogil
    int archive_read_set_seek_callback(archive *, archive_seek_callback *) nogil


cdef extern from 'archive_entry.h' nogil:
    const char *archive_entry_pathname(archive_entry *)
    const char *archive_entry_pathname_utf8(archive_entry *)
    const char *archive_entry_symlink(archive_entry *)
    const char *archive_entry_symlink_utf8(archive_entry *)
    unsigned int archive_entry_mode(archive_entry *)
    la_int64_t archive_entry_size(archive_entry *)
    int archive_entry_size_is_set(archive_entry *)
    # Declared as time_t, which is narrower than this on some platforms.
    la_int64_t archive_entry_mtime(archive_entry *)
    long archive_entry_mtime_nsec(archive_entry *)
    int archive_entry_mtime_is_set(archive_entry *)


ctypedef int (*_Support)(archive *) noexcept nogil

# Size of the pieces in which an entry is read when no size limit is given.
DEF _READ_ALL_CHUNK = 0x10_0000

frit_native_archive_prepare()
frit_native_archive_locale_prepare()

# Mask selecting the file type bits of a mode.
DEF _S_IFMT = 0o170000

# The supported filters and formats. Filters that libarchive can only provide
# by running an external program, and formats that depend on libraries not
# linked into the extension, are intentionally left out.
FILTERS = frozenset({'bzip2', 'compress', 'gzip', 'lzma', 'xz', 'zstd'})
FORMATS = frozenset({'7zip', 'ar', 'cab', 'cpio', 'iso9660', 'lha', 'rar', 'rar5', 'tar', 'warc', 'zip'})


cdef object _version(const char *version):
    return None if version is NULL else version.decode('ascii')


# The versions of the compression libraries that libarchive was built with. A library that is missing from a
# build maps to None, in which case libarchive cannot handle the corresponding data itself.
LIBRARY_VERSIONS = MappingProxyType({
    'bzlib': _version(archive_bzlib_version()),
    'liblzma': _version(archive_liblzma_version()),
    'libzstd': _version(archive_libzstd_version()),
    'zlib': _version(archive_zlib_version()),
})
LIBARCHIVE_VERSION = archive_version_string().decode('ascii').removeprefix('libarchive ')


class ArchiveError(OSError):
    '''An error reported by libarchive.

       The error number is the one recorded by libarchive, which is not
       necessarily a valid operating system error number.'''
    __slots__ = ()


cdef _Support _filter(str name) except? NULL:
    if name == 'bzip2':
        return archive_read_support_filter_bzip2
    if name == 'compress':
        return archive_read_support_filter_compress
    if name == 'gzip':
        return archive_read_support_filter_gzip
    if name == 'lzma':
        return archive_read_support_filter_lzma
    if name == 'xz':
        return archive_read_support_filter_xz
    if name == 'zstd':
        return archive_read_support_filter_zstd
    raise ValueError(f'Unsupported libarchive filter: {name!r}')


cdef _Support _format(str name) except? NULL:
    if name == '7zip':
        return archive_read_support_format_7zip
    if name == 'ar':
        return archive_read_support_format_ar
    if name == 'cab':
        return archive_read_support_format_cab
    if name == 'cpio':
        return archive_read_support_format_cpio
    if name == 'iso9660':
        return archive_read_support_format_iso9660
    if name == 'lha':
        return archive_read_support_format_lha
    if name == 'rar':
        return archive_read_support_format_rar
    if name == 'rar5':
        return archive_read_support_format_rar5
    if name == 'tar':
        return archive_read_support_format_tar
    if name == 'warc':
        return archive_read_support_format_warc
    if name == 'zip':
        return archive_read_support_format_zip
    raise ValueError(f'Unsupported libarchive format: {name!r}')


cdef object _text(const char *utf8, const char *raw):
    '''Decode a string attribute of an entry, or return None if it is not set.

       libarchive can only provide UTF-8 when it is able to convert the
       recorded name, so the unconverted bytes are used as a fallback.'''
    if utf8 is not NULL:
        return utf8.decode('utf-8', 'surrogateescape')
    if raw is not NULL:
        return os.fsdecode(<bytes>raw)
    return None


cdef class Entry:
    '''An immutable snapshot of the metadata of one archive entry.

       Entries are created by ArchiveReader and remain valid after the
       reader moves on or is closed.'''
    cdef readonly Py_ssize_t index
    cdef readonly str pathname
    cdef readonly object size
    cdef readonly unsigned int mode
    cdef readonly object mtime_ns
    cdef readonly object symlink_target

    def __init__(self):
        raise TypeError('Entry objects are only created by ArchiveReader')

    def __repr__(self):
        return f'<Entry {self.index}: {self.pathname!r}>'

    @property
    def is_file(self):
        '''Whether the entry is a regular file.'''
        return self.mode & _S_IFMT == S_IFREG

    @property
    def is_dir(self):
        '''Whether the entry is a directory.'''
        return self.mode & _S_IFMT == S_IFDIR

    @property
    def is_symlink(self):
        '''Whether the entry is a symbolic link.'''
        return self.mode & _S_IFMT == S_IFLNK


cdef Entry _entry(archive_entry *raw, Py_ssize_t index):
    cdef Entry entry = Entry.__new__(Entry)
    cdef object seconds
    pathname = _text(archive_entry_pathname_utf8(raw), archive_entry_pathname(raw))

    entry.index = index
    entry.pathname = '' if pathname is None else pathname
    entry.size = archive_entry_size(raw) if archive_entry_size_is_set(raw) else None
    entry.mode = archive_entry_mode(raw)
    entry.mtime_ns = None
    if archive_entry_mtime_is_set(raw):
        # The C type of the seconds may be only 32 bits wide, so the arithmetic MUST be done on Python integers.
        seconds = archive_entry_mtime(raw)
        entry.mtime_ns = seconds * 1_000_000_000 + archive_entry_mtime_nsec(raw)
    entry.symlink_target = _text(archive_entry_symlink_utf8(raw), archive_entry_symlink(raw))

    return entry


cdef bint _matches(Entry entry, object key):
    return entry.index == key if isinstance(key, int) else entry.pathname == key


ctypedef struct _Callback:
    # The reader the callbacks are made for, which is borrowed, and the thread state that released the GIL around the
    # libarchive call making them, which is NULL while the GIL is held.
    void *reader
    PyThreadState *thread_state


cdef inline void _release(_Callback *callback) noexcept:
    '''Release the GIL, which MUST be held, saving the thread state in the callback data.'''
    callback.thread_state = PyEval_SaveThread()


cdef inline bint _reacquire(_Callback *callback) noexcept:
    '''Reacquire the GIL with the thread state saved by _release(), and return whether it was released.

       libarchive does not make callbacks from calls made while holding
       the GIL, but this keeps them working if it ever does.'''
    cdef PyThreadState *state = callback.thread_state

    if state is NULL:
        return False
    callback.thread_state = NULL
    PyEval_RestoreThread(state)
    return True


cdef la_ssize_t _read(void *data, const void **buffer) noexcept:
    cdef ArchiveReader reader = <ArchiveReader>data

    try:
        chunk = reader._source.read(reader._block_size)
        if not isinstance(chunk, bytes):
            raise TypeError(f'Archive source read() returned {type(chunk).__name__} instead of bytes')
        # libarchive uses the block until the next callback, so it MUST be kept alive.
        reader._chunk = chunk
        buffer[0] = PyBytes_AsString(chunk)
        return PyBytes_Size(chunk)
    except BaseException as exc:
        reader._pending = exc
        archive_set_error(reader._handle, EIO, '%s', <const char *>'Reading from the archive source failed')
        return ARCHIVE_FATAL


cdef la_int64_t _seek(void *data, la_int64_t offset, int whence) noexcept:
    cdef ArchiveReader reader = <ArchiveReader>data

    try:
        # The SEEK_* values used by libarchive are those of the C library, which match the Python ones.
        return reader._source.seek(offset, whence)
    except BaseException as exc:
        reader._pending = exc
        archive_set_error(reader._handle, EIO, '%s', <const char *>'Seeking in the archive source failed')
        return ARCHIVE_FATAL


# The callbacks are called without the GIL, and MUST NOT perform any Python operation before reacquiring it. They
# therefore only hand the reader on as a plain pointer to the functions doing the work.
cdef la_ssize_t _read_callback(archive *handle, void *data, const void **buffer) noexcept:
    cdef _Callback *callback = <_Callback *>data
    cdef bint released = _reacquire(callback)
    cdef la_ssize_t result = _read(callback.reader, buffer)

    if released:
        _release(callback)
    return result


cdef la_int64_t _seek_callback(archive *handle, void *data, la_int64_t offset, int whence) noexcept:
    cdef _Callback *callback = <_Callback *>data
    cdef bint released = _reacquire(callback)
    cdef la_int64_t result = _seek(callback.reader, offset, whence)

    if released:
        _release(callback)
    return result


cdef class ArchiveReader:
    '''A reader for the entries of an archive.

       `source` is either a path, which is opened and owned by the reader,
       or a seekable binary stream with read() and seek() methods, which
       remains owned by the caller. For a stream, the archive is expected
       to start at offset zero.

       `formats` and `filters` name the libarchive formats and filters to
       accept, out of FORMATS and FILTERS. All supported formats are
       accepted when `formats` is None, and no filters are accepted by
       default.

       Iterating over the reader yields each remaining Entry in archive
       order. read() returns data of the most recently returned entry.
       seek_entry() moves to an arbitrary entry, rereading the archive
       from the start when the entry cannot be reached by reading forward.

       Errors reported by libarchive raise ArchiveError. Exceptions raised
       by the source itself are propagated unchanged.'''
    cdef archive *_handle
    cdef object _source
    cdef bint _owned
    cdef tuple _formats
    cdef tuple _filters
    cdef Py_ssize_t _block_size
    cdef bytes _chunk
    cdef _Callback _callback
    cdef object _pending
    cdef Entry _current
    cdef Py_ssize_t _next_index
    cdef bint _touched
    cdef bint _eof
    cdef bint _busy
    cdef bint _closed

    def __cinit__(self, source, /, *, formats=None, filters=(), Py_ssize_t block_size=0x10000):
        self._closed = True
        self._callback.reader = <void *>self
        self._callback.thread_state = NULL
        self._formats = tuple(sorted(FORMATS if formats is None else frozenset(formats)))
        self._filters = tuple(sorted(frozenset(filters)))
        if not self._formats:
            raise ValueError('At least one libarchive format is required')
        for name in self._formats:
            _format(name)
        for name in self._filters:
            _filter(name)
        if block_size <= 0:
            raise ValueError('Block size must be at least 1')
        self._block_size = block_size
        self._owned = isinstance(source, (str, bytes, os.PathLike))
        self._source = io.open(source, 'rb', buffering=0) if self._owned else source
        self._closed = False
        try:
            self._open()
        except BaseException:
            self.close()
            raise

    def __dealloc__(self):
        if self._handle is not NULL:
            archive_read_free(self._handle)
            self._handle = NULL

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def __iter__(self):
        return self

    def __next__(self):
        entry = self.next_entry()
        if entry is None:
            raise StopIteration
        return entry

    cdef int _fail(self) except -1:
        '''Raise the exception for the most recent failure of a libarchive call.

           An exception raised by the source takes precedence, and is raised
           even if libarchive recovered from the failure it caused, so that
           exceptions such as KeyboardInterrupt are never lost.'''
        cdef const char *message

        pending = self._pending
        if pending is not None:
            self._pending = None
            raise pending
        message = archive_error_string(self._handle)
        raise ArchiveError(
            archive_errno(self._handle),
            'Unknown libarchive error' if message is NULL else message.decode('utf-8', 'replace'),
        )

    cdef int _acquire(self) except -1:
        '''Mark the reader as in use for the duration of a libarchive call.'''
        if self._closed:
            raise ValueError('I/O operation on closed archive')
        if self._busy:
            raise RuntimeError('ArchiveReader is already in use, possibly by another thread')
        self._busy = True
        self._pending = None
        return 0

    cdef int _check_handle(self) except -1:
        '''Raise if the archive could not be reopened by the most recent rewind.'''
        if self._handle is NULL:
            raise ValueError('Archive could not be reopened, rewind() it again before use')
        return 0

    cdef void _free(self) noexcept:
        if self._handle is not NULL:
            archive_read_free(self._handle)
            self._handle = NULL
        self._chunk = None
        self._current = None

    cdef int _open_locked(self) except -1:
        '''(Re)start reading the archive from the beginning of the source. Caller MUST hold _busy.'''
        cdef archive *handle
        cdef frit_native_archive_locale saved
        cdef int result

        self._free()
        self._next_index = 0
        self._touched = False
        self._eof = False
        self._source.seek(0)
        handle = archive_read_new()
        if handle is NULL:
            raise MemoryError
        self._handle = handle
        for name in self._filters:
            if _filter(name)(handle) < ARCHIVE_WARN:
                self._fail()
        for name in self._formats:
            if _format(name)(handle) < ARCHIVE_WARN:
                self._fail()
        archive_read_set_callback_data(handle, <void *>&self._callback)
        archive_read_set_read_callback(handle, _read_callback)
        archive_read_set_seek_callback(handle, _seek_callback)
        # libarchive can read the first header while opening the archive, and keeps the character encoding of the
        # locale it first sees for the names of its entries, so this MUST use the same locale as reading headers.
        frit_native_archive_locale_enter(&saved)
        try:
            _release(&self._callback)
            result = archive_read_open1(handle)
            _reacquire(&self._callback)
        finally:
            frit_native_archive_locale_leave(&saved)
        if result < ARCHIVE_WARN or self._pending is not None:
            self._fail()
        return 0

    cdef int _open(self) except -1:
        '''(Re)start reading the archive from the beginning of the source.'''
        # The reader is marked as in use before the handle is freed, as the source can run arbitrary code while
        # seeking, including code that tries to use the reader, and can release the GIL.
        self._acquire()
        try:
            return self._open_locked()
        finally:
            self._busy = False

    @property
    def closed(self):
        '''Whether the reader has been closed.'''
        return self._closed

    @property
    def entry(self):
        '''The entry whose data read() returns, or None before the first entry and after the last one.'''
        return self._current

    cdef Entry _next_entry_locked(self):
        '''Advance to the next entry and return it, or return None at the end of the archive. Caller MUST hold _busy.'''
        cdef archive_entry *raw = NULL
        cdef frit_native_archive_locale saved
        cdef int result

        self._check_handle()
        self._current = None
        # libarchive treats reading past the end of the archive as a fatal programming error.
        if self._eof:
            return None
        # libarchive drops the names of entries that it cannot convert to the character encoding of the locale,
        # so the names are read with a UTF-8 locale. This includes the source reading the archive meanwhile.
        frit_native_archive_locale_enter(&saved)
        try:
            _release(&self._callback)
            result = archive_read_next_header(self._handle, &raw)
            _reacquire(&self._callback)
            if result < ARCHIVE_WARN or self._pending is not None:
                self._fail()
            if result == ARCHIVE_EOF:
                self._eof = True
                return None
            self._current = _entry(raw, self._next_index)
        finally:
            frit_native_archive_locale_leave(&saved)
        self._next_index += 1
        self._touched = False
        return self._current

    def next_entry(self):
        '''Advance to the next entry and return it, or return None at the end of the archive.'''
        self._acquire()
        try:
            return self._next_entry_locked()
        finally:
            self._busy = False

    def seek_entry(self, key, /):
        '''Make the given entry current, with its data unread, and return it.

           `key` is the index of the entry, an Entry of this archive, or a
           path name. A path name selects the first matching entry found
           by searching forward from the current position and then from
           the start of the archive. KeyError is raised, and no entry is
           current, if there is no such entry.'''
        cdef Entry entry
        cdef Py_ssize_t start

        if isinstance(key, Entry):
            key = (<Entry>key).index
        elif not isinstance(key, (int, str)):
            raise TypeError(f'Archive entries are selected by index, name, or Entry, not {type(key).__name__}')

        self._acquire()
        try:
            entry = self._current
            if entry is not None and not self._touched and _matches(entry, key):
                return entry
            by_index = isinstance(key, int)
            if by_index and key < self._next_index:
                self._open_locked()
            start = self._next_index
            entry = self._next_entry_locked()
            while entry is not None:
                if _matches(entry, key):
                    return entry
                entry = self._next_entry_locked()
            if not by_index and start:
                self._open_locked()
                entry = self._next_entry_locked()
                while entry is not None and entry.index < start:
                    if _matches(entry, key):
                        return entry
                    entry = self._next_entry_locked()
            self._current = None
            raise KeyError(key)
        finally:
            self._busy = False

    cdef bytes _read(self, Py_ssize_t size):
        cdef bytes data = PyBytes_FromStringAndSize(NULL, size)
        cdef char *buffer = PyBytes_AsString(data)
        cdef la_ssize_t count

        _release(&self._callback)
        count = archive_read_data(self._handle, buffer, size)
        _reacquire(&self._callback)
        if count < 0 or self._pending is not None:
            self._fail()
        return data if count == size else data[:count]

    def read(self, Py_ssize_t size=-1, /):
        '''Read up to `size` bytes of the current entry, or all of the rest of it if `size` is negative.

           Fewer bytes than requested are only returned at the end of the
           entry. ValueError is raised if there is no current entry.'''
        self._acquire()
        try:
            self._check_handle()
            if self._current is None:
                raise ValueError('No current archive entry to read from')
            self._touched = True
            if size >= 0:
                return self._read(size)
            chunks = []
            chunk = self._read(_READ_ALL_CHUNK)
            while chunk:
                chunks.append(chunk)
                chunk = self._read(_READ_ALL_CHUNK)
            return b''.join(chunks)
        finally:
            self._busy = False

    def rewind(self):
        '''Start reading the archive again from its first entry.'''
        self._open()

    def close(self):
        '''Release the libarchive state, and close the source if the reader opened it.'''
        if self._busy:
            raise RuntimeError('ArchiveReader is already in use, possibly by another thread')
        if self._closed:
            return
        self._closed = True
        self._free()
        if self._owned:
            self._source.close()


def is_archive(source, /, *, formats=None, filters=()):
    '''Check whether `source` is an archive in one of the given formats.

       The arguments are those of ArchiveReader. Errors from the source
       itself, such as a missing file, are propagated.'''
    try:
        with ArchiveReader(source, formats=formats, filters=filters) as reader:
            reader.next_entry()
    except ArchiveError:
        return False
    return True
