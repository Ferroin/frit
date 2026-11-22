# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ctypes bindings for the Dokany 2.x user-mode library, and mounting a `MountTree` with it on Windows.

   The structures and callbacks follow `dokan.h` from Dokany 2.x. Windows types
   are given fixed sizes so that the layouts are also correct when the bindings
   are loaded on other platforms, where they are tested with a stand-in for the
   library. Only the read-only subset of the callbacks is implemented; Dokany
   rejects the others, and the volume is mounted write-protected.'''

import ctypes
import logging

from typing import TYPE_CHECKING
lazy import functools

from ._tree import Kind

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

    from frit.core.rom.fs.access import Stack

    from ._tree import Attributes, MountTree

_LOGGER: Final = logging.getLogger(__name__)

# Callbacks use the stdcall convention, which only exists on Windows; other platforms use the C convention for testing.
_FUNCTYPE: Final = getattr(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE)

_BOOLEAN: Final = ctypes.c_uint8
_USHORT: Final = ctypes.c_uint16
_ULONG: Final = ctypes.c_uint32
_LONGLONG: Final = ctypes.c_int64
_ULONG64: Final = ctypes.c_uint64
_NTSTATUS: Final = ctypes.c_int32
_BOOL: Final = ctypes.c_int32
_LPCWSTR: Final = ctypes.c_wchar_p

#: The Dokany API version requested, the oldest 2.x release, without dots.
DOKAN_VERSION: Final = 200
DOKAN_OPTION_WRITE_PROTECT: Final = 1 << 3
VOLUME_SECURITY_DESCRIPTOR_MAX_SIZE: Final = 1024 * 16
DOKAN_SUCCESS: Final = 0
DOKAN_ERRORS: Final = frozendict({
    -1: 'General error', -2: 'Bad drive letter', -3: 'Cannot install the Dokany driver',
    -4: 'The Dokany driver did not start', -5: 'Cannot assign a drive letter or mount point',
    -6: 'The mount point is invalid', -7: 'The Dokany library and driver versions are incompatible',
})


def _ntstatus(value: int) -> int:
    '''Convert an NTSTATUS code, as written in Windows headers, to the signed value the library expects.'''
    return value - (1 << 32) if value >= 1 << 31 else value


STATUS_SUCCESS: Final = 0
STATUS_INVALID_HANDLE: Final = _ntstatus(0xc000_0008)
STATUS_OBJECT_NAME_NOT_FOUND: Final = _ntstatus(0xc000_0034)
STATUS_OBJECT_NAME_COLLISION: Final = _ntstatus(0xc000_0035)
STATUS_OBJECT_PATH_NOT_FOUND: Final = _ntstatus(0xc000_003a)
STATUS_MEDIA_WRITE_PROTECTED: Final = _ntstatus(0xc000_00a2)
STATUS_FILE_IS_A_DIRECTORY: Final = _ntstatus(0xc000_00ba)
STATUS_INTERNAL_ERROR: Final = _ntstatus(0xc000_00e5)
STATUS_NOT_A_DIRECTORY: Final = _ntstatus(0xc000_0103)

# Create dispositions and options from the kernel-mode interface (wdm.h).
FILE_SUPERSEDE: Final = 0
FILE_CREATE: Final = 2
FILE_OPEN_IF: Final = 3
FILE_OVERWRITE: Final = 4
FILE_OVERWRITE_IF: Final = 5
FILE_DIRECTORY_FILE: Final = 0x1
FILE_NON_DIRECTORY_FILE: Final = 0x40

FILE_ATTRIBUTE_READONLY: Final = 0x1
FILE_ATTRIBUTE_DIRECTORY: Final = 0x10
FILE_CASE_PRESERVED_NAMES: Final = 0x2
FILE_UNICODE_ON_DISK: Final = 0x4
FILE_READ_ONLY_VOLUME: Final = 0x8_0000

WAIT_TIMEOUT: Final = 0x102
INFINITE: Final = 0xffff_ffff
#: Milliseconds to wait for the filesystem to be unmounted before checking for interruption.
_POLL_INTERVAL: Final = 500

#: Maximum length of a name in WIN32_FIND_DATAW, in UTF-16 code units, including the terminator.
MAX_PATH: Final = 260
#: Offset of the Windows epoch (1601-01-01) from the Unix epoch, in 100-nanosecond intervals.
_FILETIME_EPOCH: Final = 116_444_736_000_000_000
#: Characters that cannot appear in Windows file names, which hides entries containing them.
UNSAFE_CHARACTERS: Final = '\\:*?"<>|'


class DokanOptions(ctypes.Structure):
    __slots__ = ()
    _fields_ = (
        ('Version', _USHORT),
        ('SingleThread', _BOOLEAN),
        ('Options', _ULONG),
        ('GlobalContext', _ULONG64),
        ('MountPoint', _LPCWSTR),
        ('UNCName', _LPCWSTR),
        ('Timeout', _ULONG),
        ('AllocationUnitSize', _ULONG),
        ('SectorSize', _ULONG),
        ('VolumeSecurityDescriptorLength', _ULONG),
        ('VolumeSecurityDescriptor', ctypes.c_char * VOLUME_SECURITY_DESCRIPTOR_MAX_SIZE),
    )


class DokanFileInfo(ctypes.Structure):
    __slots__ = ()
    _fields_ = (
        ('Context', _ULONG64),
        ('DokanContext', _ULONG64),
        ('DokanOptions', ctypes.POINTER(DokanOptions)),
        ('ProcessingContext', ctypes.c_void_p),
        ('ProcessId', _ULONG),
        ('IsDirectory', ctypes.c_uint8),
        ('DeletePending', ctypes.c_uint8),
        ('PagingIo', ctypes.c_uint8),
        ('SynchronousIo', ctypes.c_uint8),
        ('Nocache', ctypes.c_uint8),
        ('WriteToEndOfFile', ctypes.c_uint8),
    )


class FileTime(ctypes.Structure):
    __slots__ = ()
    _fields_ = (('dwLowDateTime', _ULONG), ('dwHighDateTime', _ULONG))


class ByHandleFileInformation(ctypes.Structure):
    __slots__ = ()
    _fields_ = (
        ('dwFileAttributes', _ULONG),
        ('ftCreationTime', FileTime),
        ('ftLastAccessTime', FileTime),
        ('ftLastWriteTime', FileTime),
        ('dwVolumeSerialNumber', _ULONG),
        ('nFileSizeHigh', _ULONG),
        ('nFileSizeLow', _ULONG),
        ('nNumberOfLinks', _ULONG),
        ('nFileIndexHigh', _ULONG),
        ('nFileIndexLow', _ULONG),
    )


class Win32FindData(ctypes.Structure):
    __slots__ = ()
    _fields_ = (
        ('dwFileAttributes', _ULONG),
        ('ftCreationTime', FileTime),
        ('ftLastAccessTime', FileTime),
        ('ftLastWriteTime', FileTime),
        ('nFileSizeHigh', _ULONG),
        ('nFileSizeLow', _ULONG),
        ('dwReserved0', _ULONG),
        ('dwReserved1', _ULONG),
        ('cFileName', ctypes.c_wchar * MAX_PATH),
        ('cAlternateFileName', ctypes.c_wchar * 14),
    )


_PINFO: Final = ctypes.POINTER(DokanFileInfo)
_PULONG: Final = ctypes.POINTER(_ULONG)
_PULONG64: Final = ctypes.POINTER(_ULONG64)
_PFILETIME: Final = ctypes.POINTER(FileTime)

FILL_FIND_DATA: Final = _FUNCTYPE(ctypes.c_int, ctypes.POINTER(Win32FindData), _PINFO)

# Callback prototypes, in the order of the members of DOKAN_OPERATIONS.
_PROTOTYPES: Final = (
    ('ZwCreateFile', _FUNCTYPE(_NTSTATUS, _LPCWSTR, ctypes.c_void_p, _ULONG, _ULONG, _ULONG, _ULONG, _ULONG, _PINFO)),
    ('Cleanup', _FUNCTYPE(None, _LPCWSTR, _PINFO)),
    ('CloseFile', _FUNCTYPE(None, _LPCWSTR, _PINFO)),
    ('ReadFile', _FUNCTYPE(_NTSTATUS, _LPCWSTR, ctypes.c_void_p, _ULONG, _PULONG, _LONGLONG, _PINFO)),
    ('WriteFile', _FUNCTYPE(_NTSTATUS, _LPCWSTR, ctypes.c_void_p, _ULONG, _PULONG, _LONGLONG, _PINFO)),
    ('FlushFileBuffers', _FUNCTYPE(_NTSTATUS, _LPCWSTR, _PINFO)),
    ('GetFileInformation', _FUNCTYPE(_NTSTATUS, _LPCWSTR, ctypes.POINTER(ByHandleFileInformation), _PINFO)),
    ('FindFiles', _FUNCTYPE(_NTSTATUS, _LPCWSTR, FILL_FIND_DATA, _PINFO)),
    ('FindFilesWithPattern', _FUNCTYPE(_NTSTATUS, _LPCWSTR, _LPCWSTR, FILL_FIND_DATA, _PINFO)),
    ('SetFileAttributes', _FUNCTYPE(_NTSTATUS, _LPCWSTR, _ULONG, _PINFO)),
    ('SetFileTime', _FUNCTYPE(_NTSTATUS, _LPCWSTR, _PFILETIME, _PFILETIME, _PFILETIME, _PINFO)),
    ('DeleteFile', _FUNCTYPE(_NTSTATUS, _LPCWSTR, _PINFO)),
    ('DeleteDirectory', _FUNCTYPE(_NTSTATUS, _LPCWSTR, _PINFO)),
    ('MoveFile', _FUNCTYPE(_NTSTATUS, _LPCWSTR, _LPCWSTR, _BOOL, _PINFO)),
    ('SetEndOfFile', _FUNCTYPE(_NTSTATUS, _LPCWSTR, _LONGLONG, _PINFO)),
    ('SetAllocationSize', _FUNCTYPE(_NTSTATUS, _LPCWSTR, _LONGLONG, _PINFO)),
    ('LockFile', _FUNCTYPE(_NTSTATUS, _LPCWSTR, _LONGLONG, _LONGLONG, _PINFO)),
    ('UnlockFile', _FUNCTYPE(_NTSTATUS, _LPCWSTR, _LONGLONG, _LONGLONG, _PINFO)),
    ('GetDiskFreeSpace', _FUNCTYPE(_NTSTATUS, _PULONG64, _PULONG64, _PULONG64, _PINFO)),
    ('GetVolumeInformation', _FUNCTYPE(_NTSTATUS, ctypes.c_void_p, _ULONG, _PULONG, _PULONG, _PULONG, ctypes.c_void_p, _ULONG,
                                       _PINFO)),
    ('Mounted', _FUNCTYPE(_NTSTATUS, _LPCWSTR, _PINFO)),
    ('Unmounted', _FUNCTYPE(_NTSTATUS, _PINFO)),
    ('GetFileSecurity', _FUNCTYPE(_NTSTATUS, _LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, _ULONG, _PULONG, _PINFO)),
    ('SetFileSecurity', _FUNCTYPE(_NTSTATUS, _LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, _ULONG, _PINFO)),
    ('FindStreams', _FUNCTYPE(_NTSTATUS, _LPCWSTR, ctypes.c_void_p, ctypes.c_void_p, _PINFO)),
)

#: Callbacks that return nothing.
_VOID_CALLBACKS: Final = frozenset({'Cleanup', 'CloseFile'})


class DokanOperationsStruct(ctypes.Structure):
    __slots__ = ()
    _fields_ = _PROTOTYPES


def filetime(value: int) -> FileTime:
    '''Convert nanoseconds since the Unix epoch to a FILETIME, clamped to the range it can represent.'''
    ticks = min(max(value // 100 + _FILETIME_EPOCH, 0), (1 << 64) - 1)
    return FileTime(ticks & 0xffff_ffff, ticks >> 32)


def _write_string(buffer: int | None, size: int, value: str) -> None:
    '''Write `value` as a terminated UTF-16 string to a buffer of `size` code units, truncating it to fit.'''
    if not buffer or size <= 0:
        return
    data = value.encode('utf-16-le', 'replace')[:(size - 1) * 2] + b'\0\0'
    ctypes.memmove(buffer, data, len(data))


class DokanCallbacks:
    '''Dokany callbacks presenting a `MountTree` read-only.

       Each callback catches every exception, as an exception cannot propagate
       through the library, and reports it as a failure. Opened files keep their
       handle from the tree in the `Context` of their DOKAN_FILE_INFO.'''
    __slots__ = ('_tree', '_name', '_size', '_serial', 'operations')

    def __init__(self: Self, tree: MountTree, *, name: str, size: int, serial: int) -> None:
        self._tree = tree
        self._name = name
        self._size = size
        self._serial = serial & 0xffff_ffff
        prototypes = dict(_PROTOTYPES)
        callbacks: dict[str, Callable[..., int | None]] = {
            'ZwCreateFile': self.create_file, 'Cleanup': self.cleanup, 'CloseFile': self.close_file,
            'ReadFile': self.read_file, 'GetFileInformation': self.get_file_information, 'FindFiles': self.find_files,
            'GetDiskFreeSpace': self.get_disk_free_space, 'GetVolumeInformation': self.get_volume_information,
        }
        #: The operations to pass to the library. Unset members are NULL, which the library rejects.
        self.operations = DokanOperationsStruct(**{
            name: prototypes[name](functools.partial(self._guard, callback, None if name in _VOID_CALLBACKS else STATUS_INTERNAL_ERROR))
            for name, callback in callbacks.items()
        })

    @staticmethod
    def _guard(callback: Callable[..., int | None], failure: int | None, *args: object) -> int | None:
        try:
            return callback(*args)
        except Exception:
            _LOGGER.exception('Dokany callback %s failed', callback.__name__)
            return failure

    def _lookup(self: Self, name: str) -> Stack:
        return self._tree.lookup([component for component in name.split('\\') if component])

    def create_file(
        self: Self, name: str, _security: int | None, _access: int, _attributes: int, _share: int, disposition: int, options: int,
        info: ctypes._Pointer[DokanFileInfo],
    ) -> int:
        '''Open an existing file or directory, rejecting attempts to create or replace one.'''
        try:
            stack = self._lookup(name)
        except FileNotFoundError:
            if disposition in (FILE_SUPERSEDE, FILE_CREATE, FILE_OPEN_IF, FILE_OVERWRITE_IF):
                return STATUS_MEDIA_WRITE_PROTECTED
            return STATUS_OBJECT_NAME_NOT_FOUND
        except NotADirectoryError:
            return STATUS_OBJECT_PATH_NOT_FOUND
        if disposition == FILE_CREATE:
            return STATUS_OBJECT_NAME_COLLISION
        if disposition in (FILE_SUPERSEDE, FILE_OVERWRITE, FILE_OVERWRITE_IF):
            return STATUS_MEDIA_WRITE_PROTECTED
        if self._tree.kind(stack) is Kind.DIRECTORY:
            if options & FILE_NON_DIRECTORY_FILE:
                return STATUS_FILE_IS_A_DIRECTORY
            info.contents.IsDirectory = 1
        else:
            if options & FILE_DIRECTORY_FILE:
                return STATUS_NOT_A_DIRECTORY
            info.contents.IsDirectory = 0
            info.contents.Context = self._tree.open(stack)
        # The library reports this as success, with the existing file opened, for dispositions that may create one.
        return STATUS_OBJECT_NAME_COLLISION if disposition == FILE_OPEN_IF else STATUS_SUCCESS

    def cleanup(self: Self, _name: str, _info: ctypes._Pointer[DokanFileInfo]) -> None:
        '''Handle the last handle to a file being closed. Nothing is written, so there is nothing to do.'''

    def close_file(self: Self, _name: str, info: ctypes._Pointer[DokanFileInfo]) -> None:
        '''Release the handle of a file when the library is done with it.'''
        if info.contents.Context:
            self._tree.release(info.contents.Context)
            info.contents.Context = 0

    def read_file(
        self: Self, _name: str, buffer: int, length: int, read: ctypes._Pointer[ctypes.c_uint32], offset: int,
        info: ctypes._Pointer[DokanFileInfo],
    ) -> int:
        '''Read up to `length` bytes at `offset` into `buffer`, storing the number of bytes read in `read`.'''
        if not info.contents.Context:
            return STATUS_INVALID_HANDLE
        data = self._tree.read(info.contents.Context, max(offset, 0), length)
        ctypes.memmove(buffer, data, len(data))
        read[0] = len(data)
        return STATUS_SUCCESS

    @staticmethod
    def _file_attributes(attributes: Attributes) -> int:
        return FILE_ATTRIBUTE_DIRECTORY if attributes.kind is Kind.DIRECTORY else FILE_ATTRIBUTE_READONLY

    def get_file_information(
        self: Self, name: str, buffer: ctypes._Pointer[ByHandleFileInformation], _info: ctypes._Pointer[DokanFileInfo],
    ) -> int:
        '''Describe a file or directory.'''
        try:
            attributes = self._tree.attributes(self._lookup(name))
        except (FileNotFoundError, NotADirectoryError):
            return STATUS_OBJECT_NAME_NOT_FOUND
        result = buffer.contents
        result.dwFileAttributes = self._file_attributes(attributes)
        result.ftCreationTime = filetime(attributes.modified if attributes.created is None else attributes.created)
        result.ftLastAccessTime = filetime(attributes.accessed)
        result.ftLastWriteTime = filetime(attributes.modified)
        result.dwVolumeSerialNumber = self._serial
        result.nFileSizeHigh = attributes.size >> 32
        result.nFileSizeLow = attributes.size & 0xffff_ffff
        result.nNumberOfLinks = 1
        return STATUS_SUCCESS

    def find_files(self: Self, name: str, fill: Callable[..., int], info: ctypes._Pointer[DokanFileInfo]) -> int:
        '''List the entries of a directory. The library adds `.` and `..`, and filters the results by pattern.'''
        try:
            stack = self._lookup(name)
            entries = tuple(self._tree.entries(stack))
        except FileNotFoundError:
            return STATUS_OBJECT_NAME_NOT_FOUND
        except NotADirectoryError:
            return STATUS_NOT_A_DIRECTORY
        for entry_name, child in entries:
            if len(entry_name.encode('utf-16-le', 'surrogatepass')) // 2 >= MAX_PATH:
                _LOGGER.debug('Hiding ROM entry with a name too long for Windows: %r', entry_name)
                continue
            attributes = self._tree.attributes(child)
            data = Win32FindData(
                dwFileAttributes=self._file_attributes(attributes),
                ftCreationTime=filetime(attributes.modified if attributes.created is None else attributes.created),
                ftLastAccessTime=filetime(attributes.accessed), ftLastWriteTime=filetime(attributes.modified),
                nFileSizeHigh=attributes.size >> 32, nFileSizeLow=attributes.size & 0xffff_ffff, cFileName=entry_name,
            )
            fill(ctypes.byref(data), info)
        return STATUS_SUCCESS

    def get_disk_free_space(
        self: Self, available: ctypes._Pointer[ctypes.c_uint64], total: ctypes._Pointer[ctypes.c_uint64],
        free: ctypes._Pointer[ctypes.c_uint64], _info: ctypes._Pointer[DokanFileInfo],
    ) -> int:
        '''Report the size of the ROM as the size of the volume, with no free space.'''
        available[0] = 0
        total[0] = self._size
        free[0] = 0
        return STATUS_SUCCESS

    def get_volume_information(
        self: Self, name: int | None, name_size: int, serial: ctypes._Pointer[ctypes.c_uint32],
        component_length: ctypes._Pointer[ctypes.c_uint32], flags: ctypes._Pointer[ctypes.c_uint32], filesystem: int | None,
        filesystem_size: int, _info: ctypes._Pointer[DokanFileInfo],
    ) -> int:
        '''Describe the volume, which is labeled with the name of the ROM.'''
        _write_string(name, name_size, self._name)
        serial[0] = self._serial
        component_length[0] = MAX_PATH - 1
        flags[0] = FILE_CASE_PRESERVED_NAMES | FILE_UNICODE_ON_DISK | FILE_READ_ONLY_VOLUME
        _write_string(filesystem, filesystem_size, 'FRIT')
        return STATUS_SUCCESS


def load_library() -> ctypes.CDLL:
    '''Load the Dokany 2.x library, raising OSError if it is not installed.'''
    library = getattr(ctypes, 'WinDLL', ctypes.CDLL)('dokan2.dll')
    library.DokanInit.argtypes = ()
    library.DokanInit.restype = None
    library.DokanShutdown.argtypes = ()
    library.DokanShutdown.restype = None
    library.DokanCreateFileSystem.argtypes = (
        ctypes.POINTER(DokanOptions), ctypes.POINTER(DokanOperationsStruct), ctypes.POINTER(ctypes.c_void_p),
    )
    library.DokanCreateFileSystem.restype = ctypes.c_int
    library.DokanWaitForFileSystemClosed.argtypes = (ctypes.c_void_p, _ULONG)
    library.DokanWaitForFileSystemClosed.restype = _ULONG
    library.DokanRemoveMountPoint.argtypes = (_LPCWSTR,)
    library.DokanRemoveMountPoint.restype = _BOOL
    library.DokanCloseHandle.argtypes = (ctypes.c_void_p,)
    library.DokanCloseHandle.restype = None
    return library


def mount(tree: MountTree, mountpoint: str, *, name: str, size: int, serial: int) -> None:
    '''Mount `tree` read-only at `mountpoint`, a drive letter or an empty NTFS directory, until it is unmounted or interrupted.

       `name` labels the volume, and `size` is reported as its size. Requests are
       handled one at a time. Interrupting the process unmounts the volume.
       Raises OSError if Dokany is not installed, and RuntimeError if mounting fails.'''
    library = load_library()
    callbacks = DokanCallbacks(tree, name=name, size=size, serial=serial)
    options = DokanOptions(Version=DOKAN_VERSION, SingleThread=1, Options=DOKAN_OPTION_WRITE_PROTECT, MountPoint=mountpoint)
    handle = ctypes.c_void_p()
    library.DokanInit()
    try:
        status = library.DokanCreateFileSystem(ctypes.byref(options), ctypes.byref(callbacks.operations), ctypes.byref(handle))
        if status != DOKAN_SUCCESS:
            raise RuntimeError(DOKAN_ERRORS.get(status, f'Dokany error {status}'))
        try:
            # Waiting in short intervals lets the interpreter handle interruptions in between.
            while library.DokanWaitForFileSystemClosed(handle, _POLL_INTERVAL) == WAIT_TIMEOUT:
                pass
        except KeyboardInterrupt:
            library.DokanRemoveMountPoint(mountpoint)
            library.DokanWaitForFileSystemClosed(handle, INFINITE)
        finally:
            library.DokanCloseHandle(handle)
    finally:
        library.DokanShutdown()
