# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Support code for self-extracting archives.

   A self-extracting archive is an executable stub with an archive after
   it. Stubs differ between archivers and their versions, so a stub is
   only required to have a header that appears to be valid for one of the
   following executable formats, without regard to what program it is:

   - DOS MZ executables, including those with a PE, NE, LE, or LX header
     for Windows, OS/2, or a DOS extender;
   - ELF executables and shared objects;
   - Mach-O executables, including universal binaries.

   These are the formats that the 7-Zip archive opener treats as possible
   self-extractor stubs, other than TE images, which are only used for
   firmware.

   How the archive after the stub is found depends on the library reading
   it, and is described by each format.'''

import os
import struct

from abc import abstractmethod
from functools import lru_cache
from io import BufferedIOBase
from typing import TYPE_CHECKING, Final, Self

from ..node import Archive
lazy from ...types.format import FormatMatch
lazy from ...util import open_shared

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import BinaryIO

    from .. import FileObjectInfo

#: How far into a file the start of an archive is looked for, which is the default limit of the 7-Zip archive opener.
SCAN_LIMIT: Final = 1 << 23

#: How much of a file is read to check the headers of the executable formats, other than the PE header.
_HEADER_SIZE: Final = 0x1000

#: How much data past SCAN_LIMIT is read so that headers starting just before it can be checked.
_SCAN_MARGIN: Final = 0x1_0000

_DOS_HEADER: Final = struct.Struct('<2s5H')
_PE_HEADER: Final = struct.Struct('<4sHHIIIHHH')
_ELF_HEADERS: Final = frozendict({
    (1, 1): struct.Struct('<HHIIIIIHHH'),
    (1, 2): struct.Struct('>HHIIIIIHHH'),
    (2, 1): struct.Struct('<HHIQQQIHHH'),
    (2, 2): struct.Struct('>HHIQQQIHHH'),
})
_MACHO_MAGIC: Final = frozendict({
    b'\xfe\xed\xfa\xce': ('>', 28),
    b'\xce\xfa\xed\xfe': ('<', 28),
    b'\xfe\xed\xfa\xcf': ('>', 32),
    b'\xcf\xfa\xed\xfe': ('<', 32),
})
_FAT_MAGIC: Final = frozendict({
    b'\xca\xfe\xba\xbe': struct.Struct('>iiIII'),
    b'\xca\xfe\xba\xbf': struct.Struct('>iiQQII'),
})


def _pe_header(file: BinaryIO, offset: int, size: int) -> bool:
    '''Check the PE signature, COFF file header, and optional header magic at `offset`.'''
    file.seek(offset)
    header = file.read(_PE_HEADER.size)

    if len(header) != _PE_HEADER.size:
        return False

    _, _, sections, _, _, _, optional_size, _, magic = _PE_HEADER.unpack(header)
    # The PE32 and PE32+ optional headers have 96 and 112 bytes before their data directories.
    minimum = {0x010B: 0x60, 0x020B: 0x70}.get(magic)
    return (
        minimum is not None and 1 <= sections <= 96 and optional_size >= minimum
        and offset + 0x18 + optional_size + 0x28 * sections <= size
    )


def _mz_header(file: BinaryIO, header: bytes, size: int) -> bool:
    '''Check a DOS MZ header, or the new executable header it points to.'''
    if len(header) < 0x1C:
        return False

    _, last_page, pages, relocations, paragraphs, _ = _DOS_HEADER.unpack_from(header)
    relocation_offset = int.from_bytes(header[0x18:0x1A], 'little')

    if len(header) >= 0x40:
        offset = int.from_bytes(header[0x3C:0x40], 'little')

        if 0x40 <= offset <= size - 4:
            file.seek(offset)
            signature = file.read(4)

            if signature == b'PE\0\0':
                return _pe_header(file, offset, size)

            # The new executable header offset is only meaningful for these with a relocation table offset past it.
            if signature[:2] in (b'NE', b'LE', b'LX') and relocation_offset >= 0x40:
                return True

    image = pages * 0x200 - (0x200 - last_page if last_page else 0)
    header_size = paragraphs * 0x10
    return (
        last_page < 0x200 and pages > 0 and 0x1C <= header_size <= image <= size
        and (not relocations or 0x1C <= relocation_offset and relocation_offset + 4 * relocations <= header_size)
    )


def _elf_header(header: bytes, size: int) -> bool:
    '''Check the identification and file header of an ELF executable or shared object.'''
    if len(header) < 0x40 or header[4] not in (1, 2) or header[5] not in (1, 2) or header[6] != 1:
        return False

    kind, _, version, _, program_offset, _, _, header_size, entry_size, entries = _ELF_HEADERS[header[4], header[5]].unpack_from(
        header, 0x10,
    )
    expected = (0x34, 0x20) if header[4] == 1 else (0x40, 0x38)
    return (
        kind in (2, 3) and version == 1 and (header_size, entry_size) == expected and entries > 0
        and program_offset + entries * entry_size <= size
    )


def _macho_header(header: bytes, size: int) -> bool:
    '''Check the header of a Mach-O executable or universal binary.'''
    magic = header[:4]

    if (thin := _MACHO_MAGIC.get(magic)) is not None:
        order, header_size = thin

        if len(header) < header_size:
            return False

        _, _, kind, commands, commands_size, _ = struct.unpack_from(order + 'iiIIII', header, 4)
        # Only MH_EXECUTE files are executables.
        return bool(kind == 2 and commands > 0 and commands_size >= 8 * commands and header_size + commands_size <= size)

    if (layout := _FAT_MAGIC.get(magic)) is None:
        return False

    count = int.from_bytes(header[4:8], 'big')

    # Java class files share the magic number, with a major version of at least 45 where the count would be.
    if not 0 < count < 45 or len(header) < 8 + count * layout.size:
        return False

    end = 8 + count * layout.size

    for _, _, offset, length, *_ in layout.iter_unpack(header[8:end]):
        if offset < end or offset + length > size:
            return False

    return True


def is_executable(path: Path) -> bool:
    '''Indicate whether the file at `path` starts with a valid executable header.'''
    try:
        with open_shared(path) as file:
            size = file.seek(0, os.SEEK_END)
            file.seek(0)
            header = file.read(_HEADER_SIZE)

            if header[:2] in (b'MZ', b'ZM'):
                return _mz_header(file, header, size)
    except OSError:
        return False

    if header[:4] == b'\x7fELF':
        return _elf_header(header, size)

    return _macho_header(header, size)


def find_archive(path: Path, signature: bytes, check: Callable[[memoryview], bool], /) -> Iterator[int]:
    '''Yield each offset up to SCAN_LIMIT at which `signature` starts and `check` accepts the data there.

       `check` is passed the data from the offset to the end of what was
       read, which extends somewhat past SCAN_LIMIT.'''
    with open_shared(path) as file:
        data = file.read(SCAN_LIMIT + _SCAN_MARGIN)

    view = memoryview(data)
    offset = data.find(signature)

    while 0 <= offset <= SCAN_LIMIT:
        if check(view[offset:]):
            yield offset

        offset = data.find(signature, offset + 1)


@lru_cache(maxsize=0x40)
def _cached_offset(path: Path, _size: int, _mtime: int, _inode: int, locate: Callable[[Path], int | None], /) -> int | None:
    return locate(path)


def archive_offset(path: Path, locate: Callable[[Path], int | None], /) -> int | None:
    '''Return the offset `locate` finds for the archive in the file at `path`.

       Results are reused for as long as the size, modification time, and
       inode of the file are unchanged, so that the file is not scanned
       again for each member read from it. The cache is synchronized by
       functools.lru_cache(); concurrent calls for the same file may each
       call `locate`.'''
    stat = path.stat()
    return _cached_offset(path, stat.st_size, stat.st_mtime_ns, stat.st_ino, locate)


class OffsetFile(BufferedIOBase):
    '''Present the part of a file from `offset` onwards as a file of its own.

       Each instance has its own position and is used by only one reader
       at a time. Closing it closes the file it was opened with.'''

    __slots__ = ('_file', '_offset')

    def __init__(self: Self, path: Path, offset: int, /) -> None:
        self._file = open_shared(path)
        self._offset = offset

        try:
            self._file.seek(offset)
        except BaseException:
            self._file.close()
            raise

    @property
    def name(self: Self) -> str:
        return self._file.name

    def readable(self: Self) -> bool:
        return True

    def seekable(self: Self) -> bool:
        return True

    def read(self: Self, size: int | None = -1, /) -> bytes:
        return self._file.read(size)

    def seek(self: Self, offset: int, whence: int = os.SEEK_SET, /) -> int:
        match whence:
            case os.SEEK_SET:
                position = offset
            case os.SEEK_CUR:
                position = self.tell() + offset
            case os.SEEK_END:
                position = self._file.seek(0, os.SEEK_END) - self._offset + offset
            case _:
                raise ValueError(f'Invalid whence value: {whence}')

        if position < 0:
            raise ValueError(f'Negative seek position {position}')

        return self._file.seek(self._offset + position) - self._offset

    def tell(self: Self) -> int:
        return self._file.tell() - self._offset

    def close(self: Self) -> None:
        self._file.close()
        super().close()


class SFXArchive(Archive, base=True):
    '''Base class for self-extracting archive formats.

       A file only matches when it starts with a valid executable header,
       as checked by is_executable(), and _archive_match() finds an archive
       in it. A matching file extension alone is not a match, because most
       executables are not self-extracting archives.'''

    __slots__ = ()

    @classmethod
    def _match_format(
        cls: type[SFXArchive],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        match = super()._match_format(file, ignore_extensions=ignore_extensions)
        return FormatMatch.NO_MATCH if match is FormatMatch.EXTENSION_MATCH else match

    @classmethod
    def _structure_match(cls: type[SFXArchive], path: Path) -> bool:
        return is_executable(path) and cls._archive_match(path)

    @classmethod
    @abstractmethod
    def _archive_match(cls: type[SFXArchive], path: Path) -> bool:
        '''Indicate whether an archive of this format is found in the executable at `path`.'''
