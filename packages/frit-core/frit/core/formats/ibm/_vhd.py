# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Logical disk access for fixed, dynamic and differencing VHD images.'''

import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy from urllib.parse import unquote, urlsplit

from ._qcow2 import _at, _backing_data, _open_part
from ...rom.base import ROMFile
from ...rom.fs._filesystem import _Extent, _Stream
from ...types.exceptions import InvalidPath
lazy from ...util import file_size

if TYPE_CHECKING:
    from pathlib import Path
    from typing import ClassVar, Final, Self

    from ...rom.base import ROMPart
    from ...types.file import ROBinary

VHD_MAGIC: Final = b'conectix'
_SECTOR: Final = 512
_VERSION: Final = 0x10000
_UNALLOCATED: Final = 0xffff_ffff
_FIXED: Final = 2
_DYNAMIC: Final = 3
_DIFFERENCING: Final = 4
_U32: Final = struct.Struct('>I')
_LOCATOR: Final = struct.Struct('>4sIIIQ')
_SPARSE_HEADER: Final = struct.Struct('>8sQQIIII16s')


@dataclass(frozen=True, slots=True)
class _SparseLayout:
    table_offset: int
    metadata_end: int
    block_size: int
    bitmap_size: int
    parent_id: bytes
    parent_paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class VHDLayout:
    footer_offset: int
    guest_size: int
    disk_type: int
    identifier: bytes
    sparse: _SparseLayout | None


def _valid_checksum(data: bytes, offset: int) -> bool:
    field = data[offset:offset + 4]
    checksum = ~(sum(data) - sum(field)) & 0xffff_ffff
    return checksum == int.from_bytes(field, 'big')


def _parent_paths(source: ROBinary, header: bytes, limit: int) -> tuple[str, ...]:
    relative: list[str] = []
    absolute: list[str] = []
    for offset in range(0x240, 0x300, _LOCATOR.size):
        platform, space, length, _reserved, location = _LOCATOR.unpack_from(header, offset)
        if platform not in (b'W2ru', b'W2ku', b'MacX') or not 1 <= length <= min(space * _SECTOR, 65536):
            continue
        if location % _SECTOR or location < _SECTOR or location + length > limit:
            continue
        data = _at(source, location, length, limit)
        if platform == b'MacX':
            url = urlsplit(data.decode('utf-8', errors='replace').split('\0', 1)[0])
            if url.scheme == 'file' and url.netloc in ('', 'localhost') and url.path:
                absolute.append(unquote(url.path))
            continue
        if length % 2:
            continue
        name = data.decode('utf-16-le', errors='surrogatepass').split('\0', 1)[0].replace('\\', '/')
        if name:
            (relative if platform == b'W2ru' else absolute).append(name)
    recorded = header[0x40:0x240].decode('utf-16-be', errors='surrogatepass').split('\0', 1)[0].replace('\\', '/')
    fallback = (recorded.rsplit('/', 1)[-1],) if recorded else ()
    return tuple(dict.fromkeys((*relative, *absolute, *fallback)))


def _read_sparse(source: ROBinary, offset: int, limit: int, size: int, disk_type: int) -> _SparseLayout:
    if offset < _SECTOR or offset % _SECTOR:
        raise ValueError('Invalid VHD dynamic header offset')
    header = _at(source, offset, 1024, limit)
    signature, _next, table, version, entries, block, _checksum, parent = _SPARSE_HEADER.unpack_from(header)
    if signature != b'cxsparse' or version != _VERSION or not _valid_checksum(header, 0x24):
        raise ValueError('Invalid VHD dynamic header')
    metadata_end = table + -(-(entries * 4) // _SECTOR) * _SECTOR
    if (
        block < _SECTOR or block & (block - 1)
        or entries * block < size or table < offset + len(header)
        or table % _SECTOR or metadata_end > limit
    ):
        raise ValueError('Invalid VHD block allocation geometry')
    bitmap = -(-(block // _SECTOR) // (8 * _SECTOR)) * _SECTOR
    paths = _parent_paths(source, header, limit) if disk_type == _DIFFERENCING else ()
    return _SparseLayout(table, metadata_end, block, bitmap, parent, paths)


def read_layout(source: ROBinary) -> VHDLayout:
    '''Validate the VHD footer and optional dynamic disk header.'''
    host_size = file_size(source)
    footer_size = 511 if host_size % _SECTOR == 511 else _SECTOR
    footer_offset = host_size - footer_size
    footer = _at(source, footer_offset, footer_size, host_size)
    if footer[:8] != VHD_MAGIC or not _valid_checksum(footer, 0x40):
        raise ValueError('Invalid VHD footer signature or checksum')
    version, offset = struct.unpack_from('>IQ', footer, 0xc)
    size, disk_type = struct.unpack_from('>Q4xI', footer, 0x30)
    if version != _VERSION or not size or size % _SECTOR or disk_type not in (_FIXED, _DYNAMIC, _DIFFERENCING):
        raise ValueError('Invalid VHD version, type, or virtual size')
    sparse = None
    if disk_type == _FIXED:
        if size != footer_offset:
            raise ValueError('VHD fixed disk size does not match its footer')
    else:
        sparse = _read_sparse(source, offset, footer_offset, size, disk_type)
    return VHDLayout(footer_offset, size, disk_type, footer[0x44:0x54], sparse)


class _SparseDisk(_Stream):
    __slots__ = ('_layout', '_sparse', '_parent', '_bitmap')
    FORMAT: ClassVar[str] = 'VHD'

    def __init__(self: Self, source: ROBinary, layout: VHDLayout, sparse: _SparseLayout, parent: ROMPart | None) -> None:
        super().__init__(source, (_Extent(start=0, size=layout.guest_size),), 'Logical disk')
        self._layout, self._sparse, self._parent = layout, sparse, parent
        self._bitmap: tuple[int, bytes] = (0, b'')

    def _read_extent(self: Self, extent: _Extent, offset: int, count: int) -> bytes:
        layout, sparse = self._layout, self._sparse
        block, within = divmod(offset, sparse.block_size)
        count = min(count, sparse.block_size - within)
        entry = _U32.unpack(_at(self._source, sparse.table_offset + 4 * block, 4, layout.footer_offset))[0]
        if entry == _UNALLOCATED:
            return _backing_data(self._parent, offset, count)
        start = entry * _SECTOR
        if start < sparse.metadata_end or start + sparse.bitmap_size + sparse.block_size > layout.footer_offset:
            raise ValueError('Invalid VHD block extent')
        if self._bitmap[0] != start:
            self._bitmap = (start, _at(self._source, start, sparse.bitmap_size, layout.footer_offset))
        bitmap = self._bitmap[1]
        sector = within // _SECTOR
        allocated = bool(bitmap[sector // 8] & (0x80 >> (sector % 8)))
        end = within + count
        for next_sector in range(sector + 1, -(-end // _SECTOR)):
            if bool(bitmap[next_sector // 8] & (0x80 >> (next_sector % 8))) != allocated:
                count = next_sector * _SECTOR - within
                break
        if not allocated:
            return _backing_data(self._parent, offset, count)
        return _at(self._source, start + sparse.bitmap_size + within, count, layout.footer_offset)


def open_disk(
    source: ROBinary, layout: VHDLayout, path: Path, *, ancestors: frozenset[Path] = frozenset(),
) -> ROMPart:
    '''Open VHD guest sectors, validating any required differencing parent.'''
    resolved = path.resolve()
    if resolved in ancestors or len(ancestors) >= 64:
        raise ValueError('VHD parent chain is cyclic or too deep')
    sparse = layout.sparse
    if sparse is None:
        return ROMFile(file=source, name='Logical disk', size=layout.guest_size)
    parent = None
    if layout.disk_type == _DIFFERENCING:
        for name in sparse.parent_paths:
            parent_path = path.parent / name
            try:
                part = _open_part(parent_path)
                parent_layout = read_layout(part)
            except (InvalidPath, OSError, ValueError):
                continue
            if parent_layout.identifier == sparse.parent_id and parent_layout.guest_size == layout.guest_size:
                parent = open_disk(part, parent_layout, parent_path, ancestors=ancestors | {resolved})
                break
        if parent is None:
            raise ValueError('Cannot find a VHD parent with the recorded identifier and size')
    return _SparseDisk(source, layout, sparse, parent)
