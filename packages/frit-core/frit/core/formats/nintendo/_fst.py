# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only filesystems from the file tables of GameCube discs and Wii partitions.'''

import struct

from typing import TYPE_CHECKING

from ...rom.base import ROMFSImage
from ...rom.fs._filesystem import _Children, _Directory, _Extent, _FilesystemFile, _Stream
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final, Self

    from ...rom.base import ROMFSDir, ROMFSFile
    from ...types.file import ROBinary


_ENTRY: Final = struct.Struct('>III')


class _DiscFilesystem(_Stream, ROMFSImage):
    '''A file table whose entries refer to byte offsets or, on Wii, four-byte words.'''
    __slots__ = ('__children',)

    def __init__(self: Self, source: ROBinary, offset: int, length: int, *, file_shift: int, encoding: str) -> None:
        table_name = 'Wii FST' if file_shift else 'GameCube FST'
        with stream_lock(source):
            size = source.seek(0, 2)
            if length < _ENTRY.size or offset + length > size:
                raise ValueError(f'Truncated {table_name}')
            source.seek(offset)
            data = source.read(length)

        if len(data) != length:
            raise ValueError(f'Truncated {table_name}')

        super().__init__(source, (_Extent(start=0, size=size),), '/')
        root_type, _, entry_count = _ENTRY.unpack_from(data)
        names_offset = entry_count * _ENTRY.size
        if not root_type >> 24:
            raise ValueError(f'Invalid {table_name} root entry')
        if entry_count == 0 or names_offset > length:
            raise ValueError(f'Invalid {table_name} entry count')

        # Directory entries give the exclusive end index of their subtree.
        records: list[tuple[str, ROMFSDir | ROMFSFile]] = []
        directories: list[tuple[int, str, list[tuple[str, ROMFSDir | ROMFSFile]]]] = []
        end = entry_count
        for index in range(1, entry_count + 1):
            while index == end and directories:
                children = records
                end, name, records = directories.pop()
                records.append((name, _Directory(self, iter(children), name)))
            if index == entry_count:
                break

            flags, start, entry_size = _ENTRY.unpack_from(data, index * _ENTRY.size)
            name_start = names_offset + (flags & 0xFFFFFF)
            name_end = data.find(b'\0', name_start)
            if name_end <= name_start:
                raise ValueError(f'Invalid filename in {table_name}')
            name = data[name_start:name_end].decode(encoding, 'replace')
            if flags >> 24:
                if not index < entry_size <= end:
                    raise ValueError(f'Invalid directory range in {table_name}')
                directories.append((end, name, records))
                end, records = entry_size, []
            else:
                start <<= file_shift
                if entry_size and start + entry_size > size:
                    raise ValueError(f'File extends beyond the end of {table_name}')
                part = _FilesystemFile(source, self, (_Extent(start=start, size=entry_size),), name)
                records.append((name, part))

        self.__children = _Children(iter(records))

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self.__children
