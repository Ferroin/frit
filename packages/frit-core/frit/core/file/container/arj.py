# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read ARJ archive files using the optional 7-Zip engine.

   Self-extracting ARJ archives are read by the read-only ARJSFX class.'''

from typing import TYPE_CHECKING, Final, cast
lazy from zlib import crc32

from ._seven_zip import _NATIVE, AVAILABLE, ReadOnlyNativeArchive
from ._sfx import SFXArchive
from ...types.format import PRIORITY_DIRECTORY
lazy from ._seven_zip import _Part
lazy from ._sfx import OffsetFile, archive_offset, find_archive
lazy from ...util import record_path_dependency

if TYPE_CHECKING:
    from collections.abc import Iterator
    from contextlib import AbstractContextManager
    from pathlib import Path

    from ...types.file import ROBinary

_SIGNATURE: Final = b'\x60\xea'
_CONTINUES: Final = 0x04
_CONTINUATION: Final = 0x08


def _header(source: ROBinary) -> bytes:
    prefix = source.read(4)
    if len(prefix) != 4 or not prefix.startswith(_SIGNATURE):
        raise OSError('Missing ARJ header')
    size = int.from_bytes(prefix[2:], 'little')
    if size == 0:
        return b''
    if not 30 <= size <= 2_600:
        raise OSError('Invalid ARJ header size')
    header = source.read(size)
    checksum = source.read(4)
    if len(header) != size or len(checksum) != 4 or crc32(header) != int.from_bytes(checksum, 'little'):
        raise OSError('Invalid ARJ header checksum')
    while True:
        extension = source.read(2)
        if len(extension) != 2:
            raise OSError('Missing ARJ extended header')
        size = int.from_bytes(extension, 'little')
        if size == 0:
            return header
        source.seek(size + 4, 1)


def _volumes(first: Path) -> Iterator[Path]:
    yield first
    extension = first.suffix.lower()
    # ARJ supports .arj followed by .a01 through .a99 and finally .a00.
    # A set can also begin at .a00, .a01, .000, or .001.
    if extension in ('.000', '.001'):
        extensions = (f'.{n:03d}' for n in range(int(extension[1:]) + 1, 1_000))
    else:
        extensions = (f'.a{n % 100:02d}' for n in range(2 if extension == '.a01' else 1, 100 if extension == '.a00' else 101))
    for ext in extensions:
        path = first.with_suffix(ext)
        record_path_dependency(path)
        if not path.is_file():
            path = first.with_suffix(ext.upper())
            record_path_dependency(path)
        yield path
    raise OSError('Too many ARJ volumes')


def _main_header(data: memoryview) -> bool:
    '''Check for an ARJ main header at the start of `data` as IsArc_Arj() in the 7-Zip ARJ handler does.

       Data that ends before the header size is known is not accepted. The
       header CRC is only checked when the whole header is present.'''
    if len(data) < 0x22 or data[:2] != _SIGNATURE:
        return False

    size = int.from_bytes(data[2:4], 'little')
    header = data[4:]

    # The first header byte is the size of the fixed part, which must be an archive (main) header, type 2.
    if not 30 <= size <= 2_600 or not 30 <= header[0] <= size or header[6] != 2 or header[28] > 8:
        return False

    return len(header) < size + 4 or crc32(header[:size]) == int.from_bytes(header[size:size + 4], 'little')


def _find_sfx(path: Path) -> int | None:
    '''Return the offset of the archive in a self-extracting ARJ archive, if one is found.

       The 7-Zip ARJ handler does not search for archives itself. Instead,
       like the 7-Zip archive opener, this tries to open an archive at each
       main header accepted by _main_header() within the first 8 MiB of the
       file, in order.'''
    if _NATIVE is None:
        return None

    for offset in find_archive(path, _SIGNATURE, _main_header):
        try:
            with OffsetFile(path, offset) as source:
                _NATIVE.members(source, archive_type='arj')
        except OSError:
            continue
        return offset

    return None


def _open_sfx(path: Path) -> AbstractContextManager[ROBinary]:
    # Later volumes are plain ARJ archives, for which the offset found is 0.
    if (offset := archive_offset(path, _find_sfx)) is None:
        raise OSError(f'No ARJ archive found in {path}')
    return cast('AbstractContextManager[ROBinary]', OffsetFile(path, offset))


class _ARJReader(ReadOnlyNativeArchive, base=True):
    '''Read ARJ archives, including those that span volumes.'''

    __slots__ = ()
    _ARCHIVE_TYPE = 'arj'
    _SIGNATURE = _SIGNATURE

    @classmethod
    def _catalog(cls: type[_ARJReader], path: Path, password: str | None) -> dict[str, tuple[_Part, ...]]:
        members: dict[str, tuple[_Part, ...]] = {}
        pending: list[_Part] = []
        size = 0
        for volume in _volumes(path):
            with cls._source(volume) as source:
                main = _header(source)
                if not main or main[6] != 2:
                    raise OSError('Invalid ARJ main header')
                entries = cls._entries(volume, password)
                for index, entry in enumerate(entries):
                    header = _header(source)
                    if not header:
                        raise OSError('Missing ARJ file header')
                    source.seek(int.from_bytes(header[0x0c:0x10], 'little'), 1)
                    name = entry.name.rstrip('/') + '/' if entry.directory else entry.name
                    flags = header[4]
                    if flags & _CONTINUATION:
                        offset = int.from_bytes(header[0x1e:0x22], 'little')
                        if not pending or index != 0 or pending[0][2].name != entry.name or header[0] < 34 or offset != size:
                            raise OSError(f'Invalid ARJ continuation for {name!r}')
                    elif pending:
                        raise OSError(f'Missing ARJ continuation before {name!r}')
                    pending.append((volume, index, entry))
                    size += entry.size
                    if flags & _CONTINUES:
                        if entry.directory or index != len(entries) - 1:
                            raise OSError(f'Invalid split ARJ member {name!r}')
                    else:
                        # Keep positions in volume order even if a later entry replaces a duplicate name.
                        members.pop(name, None)
                        members[name] = tuple(pending)
                        pending.clear()
                        size = 0
                if _header(source):
                    raise OSError('Unlisted ARJ file header')
            if not main[4] & _CONTINUES:
                break
            if not entries and pending:
                raise OSError('Missing ARJ continuation')
        if pending:
            raise OSError('Missing ARJ continuation')
        return members


class ARJ(
    _ARJReader,
    name='ARJ archive',
    id='arj',
    file_extensions=frozenset({'.arj', '.a00', '.a01', '.000', '.001'}),
    priority=PRIORITY_DIRECTORY,
):
    '''A read-only ARJ archive.'''

    __slots__ = ()

    @classmethod
    def _header_match(cls: type[ARJ], source: ROBinary) -> bool:
        header = _header(source)
        return bool(header) and 30 <= header[0] <= len(header) and header[6] == 2 and header[28] <= 8


class ARJSFX(
    SFXArchive, _ARJReader,
    name='self-extracting ARJ archive',
    id='arj-sfx',
    file_extensions=frozenset({'.exe'}),
    priority=PRIORITY_DIRECTORY,
):
    '''A read-only self-extracting ARJ archive.

       The file must start with a valid executable header, as described in
       frit.core.file.container._sfx, and the archive is found as described
       for _find_sfx(). Further volumes are separate files named as for
       other ARJ archives, such as `.a01` and `.a02`.'''

    __slots__ = ()
    _source = staticmethod(_open_sfx)

    @classmethod
    def _archive_match(cls: type[ARJSFX], path: Path) -> bool:
        try:
            if archive_offset(path, _find_sfx) is None:
                return False
            cls._catalog(path, None)
        except OSError:
            return False
        return True


FORMATS: Final = (ARJ, ARJSFX) if AVAILABLE else (ARJ,)
