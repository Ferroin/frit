# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''QCOW2 headers and read-only access to the active guest disk.'''

import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import zlib

lazy from compression.zstd import ZstdDecompressor, ZstdError

from ...rom.base import ROMFile
from ...rom.fs._filesystem import _Extent, _Stream
lazy from ._qcow import open_disk as open_qcow, read_layout as read_qcow
lazy from ._vhd import VHD_MAGIC, open_disk as open_vhd, read_layout as read_vhd
lazy from ...file import open_file
lazy from ...util import file_size, preserve_stream_position

if TYPE_CHECKING:
    from pathlib import Path
    from typing import BinaryIO, ClassVar, Final, Self

    from ...rom.base import ROMPart
    from ...types.file import ROBinary

QCOW_MAGIC: Final = b'QFI\xfb'
_HEADER: Final = struct.Struct('>4sIQIIQIIQQIIQ')
_V3_HEADER: Final = struct.Struct('>QQQII')
_EXTENSION: Final = struct.Struct('>II')
_U64: Final = struct.Struct('>Q')

_EXTERNAL_DATA: Final = 1 << 2
_OTHER_COMPRESSION: Final = 1 << 3
_EXTENDED_L2: Final = 1 << 4
_OFFSET_MASK: Final = 0x00ff_ffff_ffff_fe00
_COMPRESSED: Final = 1 << 62
_COPIED: Final = 1 << 63
_ZERO: Final = 1


def _at(source: ROBinary, offset: int, size: int, limit: int) -> bytes:
    if offset < 0 or size < 0 or offset + size > limit:
        raise ValueError('Disk extent exceeds its source')
    with preserve_stream_position(source):
        source.seek(offset)
        data = source.read(size)
    if len(data) != size:
        raise ValueError('Truncated disk extent')
    return data


def _name(raw: bytes) -> str:
    if not raw or b'\0' in raw:
        raise ValueError('Invalid QCOW2 file name')
    return raw.decode('utf-8', errors='surrogateescape')


@dataclass(frozen=True, slots=True)
class QCOW2Layout:
    version: int
    host_size: int
    cluster_bits: int
    guest_size: int
    encryption: int
    l1_offset: int
    refcount_offset: int
    refcount_clusters: int
    snapshots: int
    incompatible: int
    compression: int
    backing_name: str | None
    backing_format: str | None
    data_name: str | None

    @property
    def cluster_size(self: Self) -> int:
        return 1 << self.cluster_bits

    @property
    def l2_entry_size(self: Self) -> int:
        return 16 if self.incompatible & _EXTENDED_L2 else 8


def read_layout(source: ROBinary) -> QCOW2Layout:
    '''Read and validate the QCOW2 container metadata.'''
    host_size = file_size(source)
    (magic, version, backing_offset, backing_length, bits, size, encryption, l1_size, l1_offset,
     refcount_offset, refcount_count, snapshots, snapshot_offset) = _HEADER.unpack(_at(source, 0, _HEADER.size, host_size))
    if magic != QCOW_MAGIC or version not in (2, 3) or not 9 <= bits <= 21:
        raise ValueError('Invalid QCOW2 signature, version, or cluster size')
    cluster = 1 << bits

    header_size, incompatible, compression = _HEADER.size, 0, 0
    if version == 3:
        incompatible, _compatible, _autoclear, refcount_order, header_size = _V3_HEADER.unpack(
            _at(source, _HEADER.size, _V3_HEADER.size, host_size),
        )
        if refcount_order > 6 or not 104 <= header_size <= cluster or header_size % 8:
            raise ValueError('Invalid QCOW2 v3 header length or refcount order')
        if header_size > 104:
            compression = _at(source, 104, 1, host_size)[0]

    entry_size = 16 if incompatible & _EXTENDED_L2 else 8
    l1_span = cluster * (cluster // entry_size)
    if (
        (incompatible & _EXTENDED_L2 and bits < 14)
        or l1_size * l1_span < size
        or l1_size * 8 > 32 * 1024 * 1024
        or (l1_size and (l1_offset < cluster or l1_offset % cluster or l1_offset + l1_size * 8 > host_size))
        or (refcount_count and (refcount_offset < cluster or refcount_offset % cluster
                               or refcount_offset + refcount_count * cluster > host_size))
        or (snapshots and (snapshot_offset < cluster or snapshot_offset % cluster or snapshot_offset >= host_size))
    ):
        raise ValueError('Invalid QCOW2 allocation table geometry')

    backing_name = None
    if backing_offset:
        if not 1 <= backing_length <= 1023 or not header_size <= backing_offset <= cluster - backing_length:
            raise ValueError('Invalid QCOW2 backing file name extent')
        backing_name = _name(_at(source, backing_offset, backing_length, host_size))

    extensions_end = backing_offset or min(cluster, host_size)
    extensions = _at(source, header_size, extensions_end - header_size, host_size)
    backing_format, data_name = None, None
    position = 0
    while position + _EXTENSION.size <= len(extensions):
        kind, length = _EXTENSION.unpack_from(extensions, position)
        if not kind:
            break
        position += _EXTENSION.size
        if position + length > len(extensions):
            raise ValueError('Invalid QCOW2 header extension extent')
        if kind in (0xe2792aca, 0x44415441):
            value = _name(extensions[position:position + length])
            if kind == 0xe2792aca:
                backing_format = value
            else:
                data_name = value
        position += (length + 7) & ~7

    return QCOW2Layout(
        version, host_size, bits, size, encryption, l1_offset, refcount_offset, refcount_count,
        snapshots, incompatible, compression, backing_name, backing_format, data_name,
    )


class QCOW2Disk(_Stream):
    '''Seekable stream of guest sectors for an unencrypted QCOW2 image.'''

    __slots__ = ('_layout', '_backing', '_external', '_l2', '_compressed')
    FORMAT: ClassVar[str] = 'QCOW2'

    def __init__(
        self: Self, source: ROBinary, layout: QCOW2Layout, backing: ROMPart | None, external: ROMPart | None,
    ) -> None:
        super().__init__(source, (_Extent(start=0, size=layout.guest_size),), 'Logical disk')
        self._layout = layout
        self._backing = backing
        self._external = external
        self._l2: tuple[int, bytes] = (0, b'')
        self._compressed: tuple[int, bytes] = (0, b'')

    def _decompress(self: Self, descriptor: int) -> bytes:
        if self._compressed[0] == descriptor:
            return self._compressed[1]
        layout = self._layout
        shift = 62 - (layout.cluster_bits - 8)
        offset = descriptor & ((1 << shift) - 1)
        sector_count = ((descriptor & (_COMPRESSED - 1)) >> shift) + 1
        if offset < layout.cluster_size or offset >> 56:
            raise ValueError('Invalid compressed QCOW2 cluster offset')
        size = min(sector_count * 512 - offset % 512, layout.host_size - offset)
        compressed = _at(self._source, offset, size, layout.host_size)
        try:
            if layout.compression:
                data = ZstdDecompressor().decompress(compressed, layout.cluster_size + 1)
            else:
                data = zlib.decompressobj(-zlib.MAX_WBITS).decompress(compressed, layout.cluster_size + 1)
        except (zlib.error, ZstdError) as error:
            raise ValueError('Invalid compressed QCOW2 cluster') from error
        if len(data) != layout.cluster_size:
            raise ValueError('Invalid expanded QCOW2 cluster size')
        self._compressed = (descriptor, data)
        return data

    def _read_extent(self: Self, extent: _Extent, offset: int, count: int) -> bytes:
        layout = self._layout
        cluster = layout.cluster_size
        guest_cluster, within = divmod(offset, cluster)
        count = min(count, cluster - within)
        l1, l2 = divmod(guest_cluster, cluster // layout.l2_entry_size)
        address = _U64.unpack(_at(self._source, layout.l1_offset + 8 * l1, 8, layout.host_size))[0]
        l2_offset = address & _OFFSET_MASK
        if address & ~(_OFFSET_MASK | _COPIED) or l2_offset % cluster:
            raise ValueError('Invalid QCOW2 L2 table offset')
        if not l2_offset:
            return _backing_data(self._backing, offset, count)
        if self._l2[0] != l2_offset:
            self._l2 = (l2_offset, _at(self._source, l2_offset, cluster, layout.host_size))
        table = self._l2[1]
        entry = l2 * layout.l2_entry_size
        descriptor = _U64.unpack_from(table, entry)[0]
        if descriptor & _COMPRESSED:
            if self._external is not None:
                raise ValueError('External QCOW2 clusters cannot be compressed')
            return self._decompress(descriptor)[within:within + count]

        host = descriptor & _OFFSET_MASK
        if descriptor & ~(_OFFSET_MASK | _COPIED | _ZERO) or host % cluster:
            raise ValueError('Invalid QCOW2 data cluster offset')
        allocated = bool(host or (self._external is not None and descriptor & _COPIED))
        if layout.l2_entry_size == 16:
            bitmap = _U64.unpack_from(table, entry + 8)[0]
            subcluster, relative = divmod(within, cluster // 32)
            count = min(count, cluster // 32 - relative)
            data_bit, zero_bit = 1 << subcluster, 1 << (subcluster + 32)
            if descriptor & _ZERO or (bitmap & data_bit and (not allocated or bitmap & zero_bit)):
                raise ValueError('Invalid QCOW2 subcluster allocation')
            if bitmap & zero_bit:
                return bytes(count)
            allocated = bool(bitmap & data_bit)
        elif descriptor & _ZERO:
            if layout.version == 2:
                raise ValueError('Unexpected zero descriptor in QCOW2 v2 image')
            return bytes(count)
        if not allocated:
            return _backing_data(self._backing, offset, count)
        if self._external is not None:
            if host != guest_cluster * cluster:
                raise ValueError('Invalid QCOW2 external data offset')
            return _at(self._external, host + within, count, self._external.size)
        return _at(self._source, host + within, count, layout.host_size)


def _backing_data(backing: ROMPart | None, offset: int, count: int) -> bytes:
    if backing is None or offset >= backing.size:
        return bytes(count)
    occupied = min(count, backing.size - offset)
    return _at(backing, offset, occupied, backing.size) + bytes(count - occupied)


def _open_part(path: Path) -> ROMFile:
    return ROMFile(file=open_file(path).file, name=path.name)


def _open_backing(path: Path, format_id: str | None, ancestors: frozenset[Path]) -> ROMPart:
    part = _open_part(path)
    if format_id is None:
        signature = _at(part, 0, min(part.size, 8), part.size)
        if signature[:4] == QCOW_MAGIC:
            format_id = 'qcow' if signature[4:] == b'\0\0\0\x01' else 'qcow2'
        else:
            footer_offset = part.size - (511 if part.size % 512 == 511 else 512)
            footer = _at(part, footer_offset, 8, part.size) if footer_offset >= 0 else b''
            format_id = 'vpc' if footer == VHD_MAGIC else 'raw'
    if format_id == 'raw':
        return part
    if format_id == 'qcow':
        return open_qcow(part, read_qcow(part), path, ancestors=ancestors)
    if format_id == 'qcow2':
        return open_disk(part, read_layout(part), path, ancestors=ancestors)
    if format_id in ('vpc', 'vhd'):
        return open_vhd(part, read_vhd(part), path, ancestors=ancestors)
    raise ValueError(f'Unsupported QCOW backing format {format_id!r}')


def open_disk(
    source: ROBinary, layout: QCOW2Layout, path: Path, *,
    data_file: Path | None = None, ancestors: frozenset[Path] = frozenset(),
) -> QCOW2Disk:
    '''Open a QCOW2 disk and the local files named by its header.'''
    if layout.encryption:
        raise ValueError('Encrypted QCOW2 disk payloads are unsupported')
    if layout.incompatible & ~(_EXTERNAL_DATA | _OTHER_COMPRESSION | _EXTENDED_L2):
        raise ValueError('QCOW2 image has unsupported incompatible features')
    if layout.compression != bool(layout.incompatible & _OTHER_COMPRESSION):
        raise ValueError('Unsupported QCOW2 compression type')
    resolved = path.resolve()
    if resolved in ancestors or len(ancestors) >= 64:
        raise ValueError('QCOW2 backing chain is cyclic or too deep')
    ancestors = ancestors | {resolved}

    external = None
    if layout.incompatible & _EXTERNAL_DATA:
        if data_file is None and layout.data_name is None:
            raise ValueError('QCOW2 external data file is required')
        external = _open_part(path.parent / (data_file or layout.data_name or ''))

    backing = None
    if layout.backing_name is not None:
        backing = _open_backing(path.parent / layout.backing_name, layout.backing_format, ancestors)

    return QCOW2Disk(source, layout, backing, external)


def write_disk(source: ROMPart, target: BinaryIO) -> None:
    '''Write a standalone QCOW2 v3 image with 64 KiB clusters and 16-bit refcounts.'''
    bits = 16
    cluster = 1 << bits
    table_entries = cluster // _U64.size
    guest_clusters = -(-source.size // cluster)
    l1_entries = -(-guest_clusters // table_entries)
    if l1_entries * _U64.size > 32 * 1024 * 1024:
        raise ValueError('Disk is too large for a QCOW2 image with 64 KiB clusters')
    l1 = bytearray(l1_entries * _U64.size)
    allocated = 1 + -(-len(l1) // cluster)
    with preserve_stream_position(source):
        source.seek(0)
        for l1_index in range(l1_entries):
            l2_offset = 0
            table = bytearray(cluster)
            guest_start = l1_index * table_entries
            for l2_index in range(min(table_entries, guest_clusters - guest_start)):
                count = min(cluster, source.size - (guest_start + l2_index) * cluster)
                data = source.read(count)
                if len(data) != count:
                    raise ValueError('Truncated source disk')
                if data.count(0) == count:
                    continue
                if not l2_offset:
                    l2_offset = allocated * cluster
                    allocated += 1
                host_offset = allocated * cluster
                allocated += 1
                target.seek(host_offset)
                target.write(data.ljust(cluster, b'\0'))
                _U64.pack_into(table, l2_index * _U64.size, _COPIED | host_offset)
            if l2_offset:
                target.seek(l2_offset)
                target.write(table)
                _U64.pack_into(l1, l1_index * _U64.size, _COPIED | l2_offset)

    # Refcounts cover every allocated cluster, including their own table and blocks.
    table_clusters, refcount_blocks = 0, 0
    refs_per_block = cluster // 2
    while True:
        count = allocated + table_clusters + refcount_blocks
        blocks = -(-count // refs_per_block)
        tables = -(-blocks // table_entries)
        if (tables, blocks) == (table_clusters, refcount_blocks):
            break
        table_clusters, refcount_blocks = tables, blocks

    refcount_offset = allocated * cluster
    first_refcount_block = allocated + table_clusters
    target.seek(refcount_offset)
    refs = b''.join(_U64.pack((first_refcount_block + index) * cluster) for index in range(refcount_blocks))
    target.write(refs.ljust(table_clusters * cluster, b'\0'))
    for index in range(refcount_blocks):
        entries = min(refs_per_block, count - index * refs_per_block)
        target.write((b'\x00\x01' * entries).ljust(cluster, b'\0'))

    target.seek(cluster)
    target.write(l1)
    target.seek(0)
    target.write(_HEADER.pack(
        QCOW_MAGIC, 3, 0, 0, bits, source.size, 0, l1_entries, cluster,
        refcount_offset, table_clusters, 0, 0,
    ))
    target.write(_V3_HEADER.pack(0, 0, 0, 4, _HEADER.size + _V3_HEADER.size))
