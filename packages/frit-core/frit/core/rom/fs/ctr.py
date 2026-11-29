# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only ExeFS and IVFC RomFS filesystems in Nintendo 3DS NCCH partitions.

   On-disc fields and IVFC level placement follow the ExeFS and RomFS readers in
   https://github.com/ihaveamac/pyctr. ExeFS file data is returned as stored.
'''

from struct import Struct
from typing import TYPE_CHECKING

from ._filesystem import _Children, _Directory, _Extent, _FilesystemFile, _Stream
from ..base import ROMFSImage
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import ClassVar, Final, Self

    from ..base import ROMFSDir, ROMFSFile
    from ...types.file import ROBinary


_EXEFS_HEADER_SIZE: Final = 0x200
_EXEFS_ENTRY: Final = Struct('<8sII')
_IVFC_HEADER_SIZE: Final = 0x60
_IVFC_MAGIC: Final = b'IVFC\x00\x00\x01\x00'
_LV3_HEADER: Final = Struct('<10I')
_DIRECTORY: Final = Struct('<6I')
_FILE: Final = Struct('<IIQQII')
_END: Final = 0xffff_ffff


def _filename(name: str) -> str:
    if not name or name in ('.', '..') or any(character in name for character in '\0/\\:'):
        raise ValueError('Invalid 3DS filesystem name')
    return name


class _CTRImage(_Stream, ROMFSImage):
    __slots__ = ('_children_map',)
    _children_map: _Children

    def __init__(self: Self, source: ROBinary, name: str) -> None:
        with stream_lock(source):
            size = source.seek(0, 2)
        super().__init__(source, (_Extent(start=0, size=size),), name)

    def _read_at(self: Self, start: int, size: int) -> bytes:
        if start + size > self.size:
            raise ValueError(f'Structure extends past the end of {self.FORMAT}')
        with self._source_lock:
            self._source.seek(start)
            data = self._source.read(size)
        if len(data) != size:
            raise ValueError(f'Truncated {self.FORMAT} structure')
        return data

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map

    @property
    def fs_image(self: Self) -> Self:
        return self


class ExeFSImage(_CTRImage):
    '''A flat ExeFS section with up to ten file entries.'''

    __slots__ = ()

    FORMAT: ClassVar[str] = 'ExeFS'

    def __init__(self: Self, source: ROBinary, *, name: str = 'ExeFS') -> None:
        super().__init__(source, name)
        header = self._read_at(0, _EXEFS_HEADER_SIZE)
        records: list[tuple[str, ROMFSFile]] = []
        names: set[str] = set()
        for raw_name, offset, size in _EXEFS_ENTRY.iter_unpack(header[:10 * _EXEFS_ENTRY.size]):
            if not any(raw_name) and not offset and not size:
                continue
            filename = _filename(raw_name.rstrip(b'\0').decode('ascii'))
            start = _EXEFS_HEADER_SIZE + offset
            if offset % _EXEFS_HEADER_SIZE or start + size > self.size or filename in names:
                raise ValueError('Invalid ExeFS file entry')
            names.add(filename)
            records.append((filename, _FilesystemFile(source, self, (_Extent(start=start, size=size),), filename)))
        self._children_map = _Children(iter(records))


class CTRRomFSImage(_CTRImage):
    '''An IVFC-wrapped 3DS RomFS section with lazily read directories.'''

    __slots__ = ('_dirs', '_files', '_data_offset', '_level_end')

    FORMAT: ClassVar[str] = 'RomFS'

    def __init__(self: Self, source: ROBinary, *, name: str = 'RomFS') -> None:
        super().__init__(source, name)
        header = self._read_at(0, _IVFC_HEADER_SIZE)
        if not header.startswith(_IVFC_MAGIC):
            raise ValueError('Expected an IVFC RomFS header')
        master_size = int.from_bytes(header[8:12], 'little')
        level_size = int.from_bytes(header[0x44:0x4c], 'little')
        shift = int.from_bytes(header[0x4c:0x50], 'little')
        if shift >= self.size.bit_length():
            raise ValueError('Invalid RomFS level block size')
        block_size = 1 << shift
        level_start = (_IVFC_HEADER_SIZE + master_size + block_size - 1) & -block_size
        self._level_end = level_start + level_size
        if level_size < _LV3_HEADER.size or self._level_end > self.size:
            raise ValueError('RomFS level extends past the section')

        lv3 = _LV3_HEADER.unpack(self._read_at(level_start, _LV3_HEADER.size))
        header_size, data_offset = lv3[0], lv3[-1]
        previous_end = header_size
        for offset, length in zip(lv3[1:-1:2], lv3[2:-1:2], strict=True):
            if offset < previous_end or offset + length > data_offset:
                raise ValueError('Overlapping RomFS metadata regions')
            previous_end = offset + length
        if header_size != _LV3_HEADER.size or data_offset < header_size or data_offset > level_size:
            raise ValueError('Invalid RomFS level header')
        self._dirs = (level_start + lv3[3], lv3[4])
        self._files = (level_start + lv3[7], lv3[8])
        self._data_offset = level_start + data_offset
        _, sibling, directory, file, _, name_size = self._record(self._dirs, 0, _DIRECTORY)
        if sibling != _END or name_size:
            raise ValueError('Invalid RomFS root entry')
        self._children_map = _Children(self._entries(0, directory, file))

    def _record(self: Self, table: tuple[int, int], offset: int, layout: Struct) -> tuple[int, ...]:
        start, size = table
        if offset % 4 or offset + layout.size > size:
            raise ValueError('RomFS record extends past its metadata table')
        return layout.unpack(self._read_at(start + offset, layout.size))

    def _record_name(self: Self, table: tuple[int, int], offset: int, size: int) -> str:
        start, table_size = table
        if size % 2 or offset + size > table_size:
            raise ValueError('Invalid RomFS filename extent')
        return _filename(self._read_at(start + offset, size).decode('utf-16-le'))

    def _entries(self: Self, parent: int, directory: int, file: int) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        seen: set[int] = set()
        while directory != _END:
            if not directory or directory in seen:
                raise ValueError('Cyclic RomFS directory link')
            seen.add(directory)
            owner, sibling, child, first_file, _, name_size = self._record(self._dirs, directory, _DIRECTORY)
            if owner != parent:
                raise ValueError('Invalid RomFS directory parent')
            name = self._record_name(self._dirs, directory + _DIRECTORY.size, name_size)
            yield name, _Directory(self, self._entries(directory, child, first_file), name)
            directory = sibling

        seen.clear()
        while file != _END:
            if file in seen:
                raise ValueError('Cyclic RomFS file link')
            seen.add(file)
            owner, sibling, offset, size, _, name_size = self._record(self._files, file, _FILE)
            start = self._data_offset + offset
            if owner != parent or start + size > self._level_end:
                raise ValueError('Invalid RomFS file entry')
            name = self._record_name(self._files, file + _FILE.size, name_size)
            yield name, _FilesystemFile(self._source, self, (_Extent(start=start, size=size),), name)
            file = sibling
