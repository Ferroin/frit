# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only access to the files on MSX cassette images in CAS format.

   A CAS image is a sequence of blocks, each of which starts with the 8-byte block
   header 1F A6 DE BA CC 13 7D 74 at an offset that is a multiple of 8, standing in
   for the leader tone and sync of a block on tape. A block holds everything up to
   the next block header or the end of the image, including padding.

   A file header block holds 10 identical type bytes followed by a 6-character name:
   D0 for a binary (BLOAD) file, D3 for a tokenized BASIC (CLOAD) file, and EA for an
   ASCII (LOAD/OPEN) file. The file data follows in the next block. Binary files start
   with their start, end, and execution addresses, and are truncated to the length
   these give when it fits the block. ASCII files continue through as many blocks as
   needed until one holds an end-of-file byte (1A), at which they are truncated.

   Files are named after their header, with trailing spaces removed. Names that are
   empty or repeated get `~N` appended, where N is the number of the file. Blocks
   that are not part of a file, such as those of custom loaders, are exposed as
   files named `BLOCK~N`, where N is the number of the block.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.fs._filesystem',
    'frit.core.rom.base',
    'frit.core.types.frozen',
    'typing',
)

from typing import TYPE_CHECKING

from ...rom.base import ROMFSImage
from ...rom.fs._filesystem import _Extent, _FilesystemFile, _Stream
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import ClassVar, Final, Self

    from ...rom.base import ROMFSDir, ROMFSFile
    from ...types.file import ROBinary

BLOCK_HEADER: Final = b'\x1f\xa6\xde\xba\xcc\x13\x7d\x74'

FILE_TYPES: Final = frozendict({
    0xd0: 'Binary',
    0xd3: 'BASIC',
    0xea: 'ASCII',
})


class CASFile(_FilesystemFile['CASImage']):
    '''A file on a CAS image.'''
    __slots__ = ('_file_type', '_addresses')

    FORMAT: ClassVar[str] = 'CAS'

    def __init__(self: Self, image: CASImage, extents: tuple[_Extent, ...], name: str, file_type: str,
                 addresses: tuple[int, int, int] | None = None) -> None:
        super().__init__(image._source, image, extents, name)
        self._file_type = file_type
        self._addresses = addresses
        self._stat_metadata.update(file_type=file_type, addresses=None if addresses is None else list(addresses))

    @property
    def file_type(self: Self) -> str:
        '''The file type: ‘Binary’, ‘BASIC’, ‘ASCII’, or ‘Block’ for blocks that are not part of a file.'''
        return self._file_type

    @property
    def addresses(self: Self) -> tuple[int, int, int] | None:
        '''The start, end, and execution addresses of a binary file, or None for other files.'''
        return self._addresses


class CASImage(_Stream, ROMFSImage):
    '''The files on a CAS image, read from a seekable binary stream.

       Raises ValueError if the stream does not start with a block header.'''
    __slots__ = ('_blocks', '_children_map')

    FORMAT: ClassVar[str] = 'CAS'

    def __init__(self: Self, source: ROBinary) -> None:
        size = source.seek(0, 2)
        super().__init__(source, (_Extent(start=0, size=size),), '')
        source.seek(0)
        data = source.read(size)
        if not data.startswith(BLOCK_HEADER):
            raise ValueError('Missing CAS block header')
        starts = []
        position = 0
        while position >= 0:
            if position % 8 == 0:
                starts.append(position)
            position = data.find(BLOCK_HEADER, position + 1)
        self._blocks = tuple(
            (start + 8, end - start - 8) for start, end in zip(starts, (*starts[1:], size))
        )
        self._children_map = self._scan(data)

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map

    @property
    def blocks(self: Self) -> tuple[tuple[int, int], ...]:
        '''The offset and size of the contents of each block.'''
        return self._blocks

    def _scan(self: Self, data: bytes) -> frozendict[str, ROMFSDir | ROMFSFile]:
        children: dict[str, ROMFSDir | ROMFSFile] = {}
        index = 0
        files = 0

        def add(name: str, extents: tuple[_Extent, ...], file_type: str, addresses: tuple[int, int, int] | None = None) -> None:
            if not name or name in children:
                name = f'{name}~{files}'
            children[name] = CASFile(self, extents, name, file_type, addresses)

        while index < len(self._blocks):
            start, size = self._blocks[index]
            block = data[start:start + size]
            marker = block[0] if block else None
            if size >= 0x10 and marker in FILE_TYPES and block[:10] == bytes((marker,)) * 10 and index + 1 < len(self._blocks):
                files += 1
                name = block[10:0x10].decode('latin-1').rstrip(' \0')
                file_type = FILE_TYPES[marker]
                index += 1
                if file_type == 'ASCII':
                    extents = []
                    while index < len(self._blocks):
                        start, size = self._blocks[index]
                        end = data.find(b'\x1a', start, start + size)
                        extents.append(_Extent(start=start, size=size if end < 0 else end - start))
                        index += 1
                        if end >= 0:
                            break
                    add(name, tuple(extents), file_type)
                    continue
                start, size = self._blocks[index]
                addresses = None
                if file_type == 'Binary' and size >= 6:
                    addresses = (
                        int.from_bytes(data[start:start + 2], 'little'),
                        int.from_bytes(data[start + 2:start + 4], 'little'),
                        int.from_bytes(data[start + 4:start + 6], 'little'),
                    )
                    length = addresses[1] - addresses[0] + 7
                    if 6 < length <= size:
                        size = length
                add(name, (_Extent(start=start, size=size),), file_type, addresses)
            else:
                children[f'BLOCK~{index}'] = CASFile(self, (_Extent(start=start, size=size),), f'BLOCK~{index}', 'Block')
            index += 1
        return frozendict(children)
