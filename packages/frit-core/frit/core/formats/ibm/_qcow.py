# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''QCOW version 1 headers and logical disk data.'''

import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import zlib

from ._qcow2 import QCOW_MAGIC, _at, _backing_data, _name
from ...rom.fs._filesystem import _Extent, _Stream
lazy from ._qcow2 import _open_backing
lazy from ...util import file_size

if TYPE_CHECKING:
    from pathlib import Path
    from typing import ClassVar, Final, Self

    from ...rom.base import ROMPart
    from ...types.file import ROBinary

_HEADER: Final = struct.Struct('>4sIQIIQBBHIQ')
_U64: Final = struct.Struct('>Q')
_COMPRESSED: Final = 1 << 63


@dataclass(frozen=True, slots=True)
class QCOWLayout:
    host_size: int
    guest_size: int
    cluster_bits: int
    l2_bits: int
    l1_offset: int
    encryption: int
    backing_name: str | None

    @property
    def cluster_size(self: Self) -> int:
        return 1 << self.cluster_bits


def read_layout(source: ROBinary) -> QCOWLayout:
    '''Read the QCOW v1 header without opening the guest disk.'''
    host_size = file_size(source)
    (signature, version, backing_offset, backing_length, _mtime, guest_size, bits,
     l2_bits, _padding, encryption, l1_offset) = _HEADER.unpack(_at(source, 0, _HEADER.size, host_size))
    if signature != QCOW_MAGIC or version != 1 or not 9 <= bits <= 16 or not 6 <= l2_bits <= 13 or guest_size < 2:
        raise ValueError('Invalid QCOW signature, version, or disk geometry')
    l1_span = 1 << (bits + l2_bits)
    l1_size = -(-guest_size // l1_span) * _U64.size
    if l1_offset < _HEADER.size or l1_offset % 8 or l1_offset + l1_size > host_size:
        raise ValueError('Invalid QCOW L1 table extent')

    backing = None
    if backing_offset:
        if backing_offset < _HEADER.size or not 1 <= backing_length <= 1023:
            raise ValueError('Invalid QCOW backing file name extent')
        backing = _name(_at(source, backing_offset, backing_length, host_size))
    return QCOWLayout(host_size, guest_size, bits, l2_bits, l1_offset, encryption, backing)


class QCOWDisk(_Stream):
    '''Seekable view of an unencrypted QCOW v1 guest disk.'''

    __slots__ = ('_layout', '_parent', '_table', '_compressed')
    FORMAT: ClassVar[str] = 'QCOW'

    def __init__(self: Self, source: ROBinary, layout: QCOWLayout, parent: ROMPart | None) -> None:
        super().__init__(source, (_Extent(start=0, size=layout.guest_size),), 'Logical disk')
        self._layout, self._parent = layout, parent
        self._table: tuple[int, bytes] = (0, b'')
        self._compressed: tuple[int, bytes] = (0, b'')

    def _unpack_cluster(self: Self, descriptor: int) -> bytes:
        if self._compressed[0] != descriptor:
            layout = self._layout
            shift = 63 - layout.cluster_bits
            start = descriptor & ((1 << shift) - 1)
            count = (descriptor & (_COMPRESSED - 1)) >> shift
            if start < _HEADER.size or count == 0:
                raise ValueError('Invalid compressed QCOW cluster extent')
            block = _at(self._source, start, count, layout.host_size)
            try:
                data = zlib.decompressobj(-zlib.MAX_WBITS).decompress(block, layout.cluster_size + 1)
            except zlib.error as error:
                raise ValueError('Invalid compressed QCOW cluster') from error
            if len(data) != layout.cluster_size:
                raise ValueError('Invalid expanded QCOW cluster size')
            self._compressed = (descriptor, data)
        return self._compressed[1]

    def _read_extent(self: Self, extent: _Extent, offset: int, count: int) -> bytes:
        layout = self._layout
        cluster = layout.cluster_size
        guest_cluster, within = divmod(offset, cluster)
        count = min(count, cluster - within)
        entries = 1 << layout.l2_bits
        l1, l2 = divmod(guest_cluster, entries)
        table_offset = _U64.unpack(_at(self._source, layout.l1_offset + _U64.size * l1, _U64.size, layout.host_size))[0]
        if not table_offset:
            return _backing_data(self._parent, offset, count)
        if table_offset < _HEADER.size or table_offset % cluster:
            raise ValueError('Invalid QCOW L2 table offset')
        if self._table[0] != table_offset:
            self._table = (table_offset, _at(self._source, table_offset, entries * _U64.size, layout.host_size))
        descriptor = _U64.unpack_from(self._table[1], l2 * _U64.size)[0]
        if descriptor & _COMPRESSED:
            return self._unpack_cluster(descriptor)[within:within + count]
        if not descriptor:
            return _backing_data(self._parent, offset, count)
        if descriptor < _HEADER.size or descriptor % cluster:
            raise ValueError('Invalid QCOW data cluster offset')
        return _at(self._source, descriptor + within, count, layout.host_size)


def open_disk(
    source: ROBinary, layout: QCOWLayout, path: Path, *, ancestors: frozenset[Path] = frozenset(),
) -> QCOWDisk:
    '''Open the guest disk, following local backing images when present.'''
    if layout.encryption:
        raise ValueError('Encrypted QCOW disk payloads are unsupported')
    resolved = path.resolve()
    if resolved in ancestors or len(ancestors) >= 64:
        raise ValueError('QCOW backing chain is cyclic or too deep')
    parent = None
    if layout.backing_name is not None:
        parent = _open_backing(path.parent / layout.backing_name, None, ancestors | {resolved})
    return QCOWDisk(source, layout, parent)
