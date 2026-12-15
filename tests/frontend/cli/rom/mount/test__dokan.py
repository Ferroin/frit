# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the Dokany 2.x bindings, calling the callbacks through ctypes as the library would.

   The library itself is only available on Windows, so it is replaced with a
   stand-in that records calls.'''

import ctypes
import logging

from typing import TYPE_CHECKING, cast
lazy from types import SimpleNamespace

import pytest

import frit.frontend.cli.rom.mount._dokan as dokan

lazy from frit.frontend.cli.rom.mount._tree import MountTree
lazy from tests.core.rom.fs.helpers import LINKED_TREE, MemoryFile, MemoryImage

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

    from frit.core.rom.base import ROM

FILE_OPEN: Final = 1
FILE_OPEN_IF: Final = 3
PTR: Final = ctypes.sizeof(ctypes.c_void_p)
CREATED: Final = '1970-01-01T00:00:05+00:00'


@pytest.fixture
def callbacks() -> dokan.DokanCallbacks:
    image = MemoryImage({**LINKED_TREE, 'Upper': b'upper', 'bad:name': b'', 'long': {'x' * 260: b'', 'y' * 259: b'yy'}})
    image._children['meta'] = MemoryFile(image, 'meta', b'm' * 5, metadata={'created': CREATED})
    tree = MountTree(cast('ROM', {'fs0': image}), symlinks='resolve', default_time=10 ** 9, unsafe=dokan.UNSAFE_CHARACTERS, casefold=True)
    return dokan.DokanCallbacks(tree, name='image.rom', size=(5 << 32) + 7, serial=0x1_2345_6789)


def create(callbacks: dokan.DokanCallbacks, name: str, disposition: int = FILE_OPEN, options: int = 0) -> tuple[int, dokan.DokanFileInfo]:
    info = dokan.DokanFileInfo()
    status = callbacks.operations.ZwCreateFile(name, None, 0, 0, 0, disposition, options, ctypes.byref(info))
    return status, info


def test_layout() -> None:
    '''Structures MUST match the layout of dokan.h on the running platform.'''
    assert [(name, getattr(dokan.DokanOptions, name).offset) for name, _ in dokan.DokanOptions._fields_] == [
        ('Version', 0), ('SingleThread', 2), ('Options', 4), ('GlobalContext', 8), ('MountPoint', 16), ('UNCName', 16 + PTR),
        ('Timeout', 16 + 2 * PTR), ('AllocationUnitSize', 20 + 2 * PTR), ('SectorSize', 24 + 2 * PTR),
        ('VolumeSecurityDescriptorLength', 28 + 2 * PTR), ('VolumeSecurityDescriptor', 32 + 2 * PTR),
    ]
    assert [(name, getattr(dokan.DokanFileInfo, name).offset) for name, _ in dokan.DokanFileInfo._fields_] == [
        ('Context', 0), ('DokanContext', 8), ('DokanOptions', 16), ('ProcessingContext', 16 + PTR), ('ProcessId', 16 + 2 * PTR),
        ('IsDirectory', 20 + 2 * PTR), ('DeletePending', 21 + 2 * PTR), ('PagingIo', 22 + 2 * PTR), ('SynchronousIo', 23 + 2 * PTR),
        ('Nocache', 24 + 2 * PTR), ('WriteToEndOfFile', 25 + 2 * PTR),
    ]
    assert ctypes.sizeof(dokan.ByHandleFileInformation) == 52
    assert dokan.Win32FindData.cFileName.offset == 44
    assert [name for name, _ in dokan.DokanOperationsStruct._fields_] == [
        'ZwCreateFile', 'Cleanup', 'CloseFile', 'ReadFile', 'WriteFile', 'FlushFileBuffers', 'GetFileInformation', 'FindFiles',
        'FindFilesWithPattern', 'SetFileAttributes', 'SetFileTime', 'DeleteFile', 'DeleteDirectory', 'MoveFile', 'SetEndOfFile',
        'SetAllocationSize', 'LockFile', 'UnlockFile', 'GetDiskFreeSpace', 'GetVolumeInformation', 'Mounted', 'Unmounted',
        'GetFileSecurity', 'SetFileSecurity', 'FindStreams',
    ]


def test_unimplemented(callbacks: dokan.DokanCallbacks) -> None:
    '''Callbacks that would modify the volume MUST be left NULL, so that the library rejects them.'''
    for name in ('WriteFile', 'FlushFileBuffers', 'FindFilesWithPattern', 'SetFileAttributes', 'SetFileTime', 'DeleteFile',
                 'DeleteDirectory', 'MoveFile', 'SetEndOfFile', 'SetAllocationSize', 'LockFile', 'UnlockFile', 'Mounted', 'Unmounted',
                 'GetFileSecurity', 'SetFileSecurity', 'FindStreams'):
        assert not getattr(callbacks.operations, name)


@pytest.mark.parametrize('value, expected', (
    (0, 116_444_736_000_000_000), (-11_644_473_600_000_000_000, 0), (-(10 ** 30), 0), (10 ** 30, (1 << 64) - 1), (150, 116_444_736_000_000_001),
))
def test_filetime(value: int, expected: int) -> None:
    '''Timestamps MUST be converted to 100-nanosecond intervals since 1601, clamped to the representable range.'''
    result = dokan.filetime(value)
    assert result.dwHighDateTime << 32 | result.dwLowDateTime == expected


def test_ntstatus() -> None:
    '''Failure codes MUST be passed to the library as signed values.'''
    assert dokan.STATUS_OBJECT_NAME_NOT_FOUND == 0xc000_0034 - (1 << 32)
    assert dokan._ntstatus(0x102) == 0x102


@pytest.mark.parametrize('name, disposition, options, status, directory', (
    ('\\', FILE_OPEN, 0, dokan.STATUS_SUCCESS, 1),
    ('\\fs0\\dir', FILE_OPEN, dokan.FILE_DIRECTORY_FILE, dokan.STATUS_SUCCESS, 1),
    ('\\FS0\\DIRLINK', FILE_OPEN_IF, 0, dokan.STATUS_OBJECT_NAME_COLLISION, 1),
    ('\\fs0\\dir', FILE_OPEN, dokan.FILE_NON_DIRECTORY_FILE, dokan.STATUS_FILE_IS_A_DIRECTORY, 0),
    ('\\fs0\\rel', FILE_OPEN, dokan.FILE_DIRECTORY_FILE, dokan.STATUS_NOT_A_DIRECTORY, 0),
    ('\\fs0\\rel', dokan.FILE_CREATE, 0, dokan.STATUS_OBJECT_NAME_COLLISION, 0),
    ('\\fs0\\rel', dokan.FILE_SUPERSEDE, 0, dokan.STATUS_MEDIA_WRITE_PROTECTED, 0),
    ('\\fs0\\rel', dokan.FILE_OVERWRITE, 0, dokan.STATUS_MEDIA_WRITE_PROTECTED, 0),
    ('\\fs0\\rel', dokan.FILE_OVERWRITE_IF, 0, dokan.STATUS_MEDIA_WRITE_PROTECTED, 0),
    ('\\fs0\\missing', FILE_OPEN, 0, dokan.STATUS_OBJECT_NAME_NOT_FOUND, 0),
    ('\\fs0\\dangling', FILE_OPEN, 0, dokan.STATUS_OBJECT_NAME_NOT_FOUND, 0),
    ('\\fs0\\bad:name', FILE_OPEN, 0, dokan.STATUS_OBJECT_NAME_NOT_FOUND, 0),
    ('\\fs0\\missing', dokan.FILE_CREATE, 0, dokan.STATUS_MEDIA_WRITE_PROTECTED, 0),
    ('\\fs0\\missing', FILE_OPEN_IF, 0, dokan.STATUS_MEDIA_WRITE_PROTECTED, 0),
    ('\\fs0\\rel\\x', FILE_OPEN, 0, dokan.STATUS_OBJECT_PATH_NOT_FOUND, 0),
))
def test_create_file(callbacks: dokan.DokanCallbacks, name: str, disposition: int, options: int, status: int, directory: int) -> None:
    '''Existing entries MUST be opened, matching names ignoring case, and creating or replacing entries MUST be rejected.'''
    result, info = create(callbacks, name, disposition, options)
    assert (result, info.IsDirectory) == (status, directory)
    assert not info.Context


def test_read_file(callbacks: dokan.DokanCallbacks) -> None:
    '''Opened files MUST be readable at any offset until they are closed.'''
    status, info = create(callbacks, '\\fs0\\chain')
    assert status == dokan.STATUS_SUCCESS and info.Context and not info.IsDirectory
    buffer = ctypes.create_string_buffer(8)
    read = ctypes.c_uint32(99)
    assert callbacks.operations.ReadFile('\\fs0\\chain', buffer, 8, ctypes.byref(read), 1, ctypes.byref(info)) == dokan.STATUS_SUCCESS
    assert buffer.raw[:read.value] == b'ata'
    assert callbacks.operations.ReadFile('\\fs0\\chain', buffer, 8, ctypes.byref(read), 9, ctypes.byref(info)) == dokan.STATUS_SUCCESS
    assert read.value == 0
    callbacks.operations.Cleanup('\\fs0\\chain', ctypes.byref(info))
    context = info.Context
    callbacks.operations.CloseFile('\\fs0\\chain', ctypes.byref(info))
    assert not info.Context
    callbacks.operations.CloseFile('\\fs0\\chain', ctypes.byref(info))
    status = callbacks.operations.ReadFile('\\fs0\\chain', buffer, 8, ctypes.byref(read), 0, ctypes.byref(info))
    assert status == dokan.STATUS_INVALID_HANDLE
    info.Context = context
    status = callbacks.operations.ReadFile('\\fs0\\chain', buffer, 8, ctypes.byref(read), 0, ctypes.byref(info))
    assert status == dokan.STATUS_INTERNAL_ERROR


def test_failure_logged(callbacks: dokan.DokanCallbacks, caplog: pytest.LogCaptureFixture) -> None:
    '''Exceptions MUST be logged and reported as failures instead of propagating into the library.'''
    def fail() -> int:
        raise RuntimeError('boom')

    with caplog.at_level(logging.ERROR):
        assert dokan.DokanCallbacks._guard(fail, None) is None
        assert dokan.DokanCallbacks._guard(fail, dokan.STATUS_INTERNAL_ERROR) == dokan.STATUS_INTERNAL_ERROR
    assert 'Dokany callback fail failed' in caplog.text


@pytest.mark.parametrize('name, attributes, size, created', (
    ('\\fs0\\meta', dokan.FILE_ATTRIBUTE_READONLY, 5, 5 * 10 ** 9),
    ('\\fs0\\dirlink', dokan.FILE_ATTRIBUTE_DIRECTORY, 0, 10 ** 9),
))
def test_get_file_information(callbacks: dokan.DokanCallbacks, name: str, attributes: int, size: int, created: int) -> None:
    '''File information MUST give the attributes, size, and timestamps of entries.'''
    result = dokan.ByHandleFileInformation()
    status = callbacks.operations.GetFileInformation(name, ctypes.byref(result), ctypes.byref(dokan.DokanFileInfo()))
    assert status == dokan.STATUS_SUCCESS
    assert (result.dwFileAttributes, result.nFileSizeHigh, result.nFileSizeLow, result.nNumberOfLinks) == (attributes, 0, size, 1)
    assert result.dwVolumeSerialNumber == 0x2345_6789
    for field, value in (('ftCreationTime', created), ('ftLastAccessTime', 10 ** 9), ('ftLastWriteTime', 10 ** 9)):
        time = getattr(result, field)
        assert time.dwHighDateTime << 32 | time.dwLowDateTime == value // 100 + 116_444_736_000_000_000


@pytest.mark.parametrize('name', ('\\missing', '\\fs0\\rel\\x'))
def test_get_file_information_missing(callbacks: dokan.DokanCallbacks, name: str) -> None:
    '''Missing entries MUST be reported as not found.'''
    status = callbacks.operations.GetFileInformation(name, ctypes.byref(dokan.ByHandleFileInformation()), ctypes.byref(dokan.DokanFileInfo()))
    assert status == dokan.STATUS_OBJECT_NAME_NOT_FOUND


def find(callbacks: dokan.DokanCallbacks, name: str) -> tuple[int, list[tuple[str, int, int]]]:
    found: list[tuple[str, int, int]] = []
    info = dokan.DokanFileInfo()

    def fill(data: ctypes._Pointer[dokan.Win32FindData], fill_info: ctypes._Pointer[dokan.DokanFileInfo]) -> int:
        assert ctypes.addressof(fill_info.contents) == ctypes.addressof(info)
        entry = data.contents
        found.append((entry.cFileName, entry.dwFileAttributes, entry.nFileSizeHigh << 32 | entry.nFileSizeLow))
        return 0

    callback: Callable[..., int] = dokan.FILL_FIND_DATA(fill)
    return callbacks.operations.FindFiles(name, callback, ctypes.byref(info)), found


def test_find_files(callbacks: dokan.DokanCallbacks) -> None:
    '''Listings MUST include every visible entry that Windows can represent, without dot entries.'''
    status, found = find(callbacks, '\\fs0')
    assert status == dokan.STATUS_SUCCESS
    directory, readonly = dokan.FILE_ATTRIBUTE_DIRECTORY, dokan.FILE_ATTRIBUTE_READONLY
    assert found == [
        ('dir', directory, 0), ('rel', readonly, 4), ('dirlink', directory, 0), ('chain', readonly, 4), ('root', directory, 0),
        ('Upper', readonly, 5), ('bad_name', readonly, 0), ('long', directory, 0), ('meta', readonly, 5),
    ]
    assert find(callbacks, '\\fs0\\long') == (dokan.STATUS_SUCCESS, [('x' * 255, readonly, 0), ('y' * 255, readonly, 2)])


@pytest.mark.parametrize('name, status', (('\\missing', dokan.STATUS_OBJECT_NAME_NOT_FOUND), ('\\fs0\\rel', dokan.STATUS_NOT_A_DIRECTORY)))
def test_find_files_errors(callbacks: dokan.DokanCallbacks, name: str, status: int) -> None:
    '''Listing missing entries or files MUST fail.'''
    assert find(callbacks, name) == (status, [])


def test_find_files_skips_overlong_utf16_name(callbacks: dokan.DokanCallbacks, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Entries whose UTF-16LE name reaches MAX_PATH MUST be hidden from directory listings.'''
    overlong = 'a' * dokan.MAX_PATH
    monkeypatch.setattr(type(callbacks._tree), 'entries', lambda _self, _stack: ((overlong, ()),))
    assert find(callbacks, '\\fs0') == (dokan.STATUS_SUCCESS, [])


def test_get_disk_free_space(callbacks: dokan.DokanCallbacks) -> None:
    '''The volume MUST be as large as the ROM, with no free space.'''
    values = [ctypes.c_uint64(1), ctypes.c_uint64(1), ctypes.c_uint64(1)]
    status = callbacks.operations.GetDiskFreeSpace(*map(ctypes.byref, values), ctypes.byref(dokan.DokanFileInfo()))
    assert status == dokan.STATUS_SUCCESS
    assert [value.value for value in values] == [0, (5 << 32) + 7, 0]


@pytest.mark.parametrize('size, label', ((32, 'image.rom'), (4, 'ima'), (0, '')))
def test_get_volume_information(callbacks: dokan.DokanCallbacks, size: int, label: str) -> None:
    '''The volume MUST be labeled with the name of the ROM, truncated to fit, and described as read-only.'''
    name = ctypes.create_string_buffer(b'\xff' * 64, 64)
    filesystem = ctypes.create_string_buffer(b'\xff' * 64, 64)
    serial, length, flags = ctypes.c_uint32(), ctypes.c_uint32(), ctypes.c_uint32()
    status = callbacks.operations.GetVolumeInformation(
        name, size, ctypes.byref(serial), ctypes.byref(length), ctypes.byref(flags), filesystem, 32, ctypes.byref(dokan.DokanFileInfo()),
    )
    assert status == dokan.STATUS_SUCCESS
    if size:
        assert name.raw.decode('utf-16-le').split('\0')[0] == label
    else:
        assert name.raw == b'\xff' * 64
    assert filesystem.raw.decode('utf-16-le').split('\0')[0] == 'FRIT'
    assert (serial.value, length.value) == (0x2345_6789, 259)
    assert flags.value == dokan.FILE_CASE_PRESERVED_NAMES | dokan.FILE_UNICODE_ON_DISK | dokan.FILE_READ_ONLY_VOLUME


def test_get_volume_information_null(callbacks: dokan.DokanCallbacks) -> None:
    '''NULL buffers MUST be skipped.'''
    values = [ctypes.c_uint32(), ctypes.c_uint32(), ctypes.c_uint32()]
    status = callbacks.operations.GetVolumeInformation(None, 10, *map(ctypes.byref, values), None, 10, ctypes.byref(dokan.DokanFileInfo()))
    assert status == dokan.STATUS_SUCCESS


class Library:
    '''A stand-in for the Dokany library that records calls.'''
    __slots__ = ('calls', 'status', 'waits')

    def __init__(self: Library, status: int = 0, waits: tuple[int | type[BaseException], ...] = (dokan.WAIT_TIMEOUT, 0)) -> None:
        self.calls: list[tuple[object, ...]] = []
        self.status = status
        self.waits = list(waits)

    def DokanInit(self: Library) -> None:
        self.calls.append(('init',))

    def DokanShutdown(self: Library) -> None:
        self.calls.append(('shutdown',))

    def DokanCreateFileSystem(self: Library, options: object, operations: object, handle: object) -> int:
        # The arguments are references made by ctypes.byref(), which hold the objects they refer to.
        result = getattr(options, '_obj')
        self.calls.append(('create', result.Version, result.SingleThread, result.Options, result.MountPoint))
        getattr(handle, '_obj').value = 42
        return self.status

    def DokanWaitForFileSystemClosed(self: Library, handle: ctypes.c_void_p, timeout: int) -> int:
        self.calls.append(('wait', handle.value, timeout))
        result = self.waits.pop(0)
        if not isinstance(result, int):
            raise result
        return result

    def DokanRemoveMountPoint(self: Library, mountpoint: str) -> int:
        self.calls.append(('remove', mountpoint))
        return 1

    def DokanCloseHandle(self: Library, handle: ctypes.c_void_p) -> None:
        self.calls.append(('close', handle.value))


def mount(monkeypatch: pytest.MonkeyPatch, library: Library) -> None:
    monkeypatch.setattr(dokan, 'load_library', lambda: library)
    dokan.mount(MountTree(cast('ROM', {}), symlinks='resolve', default_time=0), 'M:\\', name='x', size=0, serial=0)


def test_mount(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Mounting MUST request a write-protected, single-threaded Dokany 2 volume and wait until it is unmounted.'''
    library = Library()
    mount(monkeypatch, library)
    assert library.calls == [
        ('init',), ('create', 200, 1, dokan.DOKAN_OPTION_WRITE_PROTECT, 'M:\\'), ('wait', 42, 500), ('wait', 42, 500), ('close', 42),
        ('shutdown',),
    ]


def test_mount_interrupted(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Interrupting the process MUST unmount the volume and wait for it to close.'''
    library = Library(waits=(KeyboardInterrupt, 0))
    mount(monkeypatch, library)
    assert library.calls == [
        ('init',), ('create', 200, 1, dokan.DOKAN_OPTION_WRITE_PROTECT, 'M:\\'), ('wait', 42, 500), ('remove', 'M:\\'),
        ('wait', 42, dokan.INFINITE), ('close', 42), ('shutdown',),
    ]


@pytest.mark.parametrize('status, message', ((-5, 'Cannot assign a drive letter'), (-99, 'Dokany error -99')))
def test_mount_failure(monkeypatch: pytest.MonkeyPatch, status: int, message: str) -> None:
    '''Mount failures MUST raise RuntimeError with a description, after shutting the library down.'''
    library = Library(status=status)
    with pytest.raises(RuntimeError, match=message):
        mount(monkeypatch, library)
    assert library.calls[-1] == ('shutdown',)
    assert not [call for call in library.calls if call[0] == 'wait']


def test_load_library(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The Dokany 2 library MUST be loaded with the prototypes of the functions used.'''
    names: list[str] = []
    functions = ('DokanInit', 'DokanShutdown', 'DokanCreateFileSystem', 'DokanWaitForFileSystemClosed', 'DokanRemoveMountPoint',
                 'DokanCloseHandle')

    def load(name: str) -> SimpleNamespace:
        names.append(name)
        return SimpleNamespace(**{function: SimpleNamespace() for function in functions})

    monkeypatch.delattr(ctypes, 'WinDLL', raising=False)
    monkeypatch.setattr(ctypes, 'CDLL', load)
    library = dokan.load_library()
    assert names == ['dokan2.dll']
    assert library.DokanCreateFileSystem.restype is ctypes.c_int
    assert library.DokanWaitForFileSystemClosed.argtypes == (ctypes.c_void_p, ctypes.c_uint32)
    assert library.DokanRemoveMountPoint.argtypes == (ctypes.c_wchar_p,)
    assert library.DokanInit.restype is library.DokanShutdown.restype is library.DokanCloseHandle.restype is None


def test_load_library_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A missing library MUST raise OSError.'''
    def missing(name: str) -> None:
        raise FileNotFoundError(name)

    monkeypatch.delattr(ctypes, 'WinDLL', raising=False)
    monkeypatch.setattr(ctypes, 'CDLL', missing)
    with pytest.raises(OSError):
        dokan.load_library()
