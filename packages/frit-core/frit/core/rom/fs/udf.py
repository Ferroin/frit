# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only Universal Disk Format images, revisions 1.00 through 2.50.

   UDFImage mirrors ISO9660Image: the input is a read-only seekable binary stream,
   name is the logical volume label, and children are lazy, case-sensitive, cached
   mappings. The caller owns the stream. Files expose their main data stream;
   symbolic links expose their recorded path components without following them.
   Physical, virtual (VAT), and metadata partitions are supported. Sparable builds
   raise NotImplementedError. Cooked sectors are required, without raw CD framing.
'''

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
lazy from binascii import crc_hqx

from ._filesystem import _Children, _Directory, _DirectoryReader, _Extent, _FilesystemFile, _Stream
from ..base import ROMFSDir, ROMFSFile, ROMFSImage
lazy from ._timestamps import udf_timestamp
lazy from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import ClassVar, Self

    from ...types.file import ROBinary


def _uint(data: bytes, offset: int, width: int = 4) -> int:
    if offset < 0 or offset + width > len(data):
        raise ValueError('Truncated UDF field')
    return int.from_bytes(data[offset:offset + width], 'little')


def _tag(data: bytes, location: int | None = None) -> int:
    if len(data) < 0x10 or _uint(data, 2, 2) not in (2, 3):
        raise ValueError('Invalid UDF descriptor tag')
    if (sum(data[:0x4]) + sum(data[0x5:0x10])) & 0xff != data[0x4]:
        raise ValueError('Invalid UDF tag checksum')
    length = _uint(data, 0xa, 2)
    if length + 0x10 > len(data) or crc_hqx(data[0x10:0x10 + length], 0) != _uint(data, 8, 2):
        raise ValueError('Invalid UDF descriptor CRC')
    if location is not None and _uint(data, 0xc) != location:
        raise ValueError('Invalid UDF descriptor location')
    return _uint(data, 0, 2)


def _unicode(data: bytes) -> str:
    if not data:
        return ''
    if data[0] == 8:
        return data[1:].decode('latin-1')
    if data[0] == 16:
        return data[1:].decode('utf-16-be')
    raise ValueError('Invalid UDF compressed Unicode identifier')


def _dstring(data: bytes) -> str:
    length = data[-1]
    if length >= len(data):
        raise ValueError('Invalid UDF d-string length')
    return _unicode(data[:length])


def _slice(extents: tuple[_Extent, ...], offset: int, size: int) -> tuple[_Extent, ...]:
    result = []
    for extent in extents:
        if not size:
            break
        if offset >= extent.size:
            offset -= extent.size
            continue
        count = min(size, extent.size - offset)
        start = None if extent.start is None else extent.start + offset
        data = None if extent.data is None else extent.data[offset:offset + count]
        result.append(_Extent(start=start, size=count, data=data))
        size -= count
        offset = 0
    if size:
        raise ValueError('UDF allocation is shorter than its information length')
    return tuple(result)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Partition:
    start: int
    blocks: int
    table: bytes | None = None
    metadata: tuple[_Extent, ...] | None = None
    mirror: tuple[_Extent, ...] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class _Entry:
    file_type: int
    extents: tuple[_Extent, ...]
    metadata: dict[str, object]


class UDFFile(_FilesystemFile['UDFImage']):
    '''An independently seekable view of a UDF file's main data stream.'''
    __slots__ = ()

    FORMAT: ClassVar[str] = 'UDF'

    def __init__(self: Self, image: UDFImage, extents: tuple[_Extent, ...], name: str) -> None:
        super().__init__(image._source, image, extents, name)


class UDFDirectory(_Directory['UDFImage']):
    '''A UDF directory with incrementally scanned and cached children.

       `ancestors` holds the file entry locations of this directory and
       every directory above it, so that a directory referring back to
       one of them is detected when it is reached.'''
    __slots__ = ()

    def __init__(
        self: Self, image: UDFImage, extents: tuple[_Extent, ...], name: str, ancestors: frozenset[tuple[int, int]],
    ) -> None:
        super().__init__(image, image._children(extents, ancestors), name)


class UDFImage(_Stream, ROMFSImage):
    '''A UDF filesystem over an arbitrary read-only seekable binary stream.

       Malformed metadata raises ValueError. Unsupported revisions, partition types,
       and non-UDF allocation strategies raise NotImplementedError. Descriptor tag
       checksums and CRCs are validated. Backup anchors, reserve descriptor sequences,
       and metadata mirror file entries are used when their primary copies are invalid.
    '''
    __slots__ = ('_block_size', '_maps', '_revision', '_children_map', '_entry_cache')

    FORMAT: ClassVar[str] = 'UDF'

    def __init__(self: Self, file: ROBinary) -> None:
        size = file_size(file)
        super().__init__(file, (_Extent(start=0, size=size),), '')
        self._maps: tuple[_Partition, ...] = ()
        self._entry_cache: dict[tuple[int, int], _Entry] = {}
        logical, partitions = self._volume()
        self._revision = _uint(logical, 0xf0, 2)
        self._check_revision(self._revision)
        if logical[0xd9:0xf0].rstrip(b'\x00') != b'*OSTA UDF Compliant':
            raise ValueError('Logical volume is not OSTA UDF compliant')
        self._name = _dstring(logical[0x54:0xd4])
        self._partition_maps(logical, partitions)
        self._check_integrity(logical[0x1b0:0x1b8])
        root = self._fileset(logical[0xf8:0x108])
        entry = self._entry(*root)
        if entry.file_type != 4:
            raise ValueError('UDF root is not a directory')
        self._children_map = _Children(self._children(entry.extents, frozenset({root})))
        self._stat_metadata.update(entry.metadata, size=sum(extent.size for extent in entry.extents))

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map

    @staticmethod
    def _check_revision(revision: int) -> None:
        if revision not in (0x100, 0x101, 0x102, 0x150, 0x200, 0x201, 0x250):
            raise NotImplementedError(f'Unsupported UDF revision: {revision:04x}')

    def _physical_descriptor(self: Self, block: int, data: bytes | None = None) -> bytes:
        '''Read the descriptor in a physical block, starting from `data` when it already holds the block.'''
        if data is None:
            data = self._at(block * self._block_size, self._block_size)
        length = _uint(data, 0xa, 2) + 0x10
        if length > len(data):
            data = self._at(block * self._block_size, length)
        _tag(data, block)
        return data

    def _anchor_candidates(self: Self) -> tuple[tuple[int, int], ...]:
        '''The block sizes and blocks that may hold an anchor, in the order they are checked.'''
        candidates: list[tuple[int, int]] = []
        for block_size in (0x800, 0x200, 0x400, 0x1000, 0x2000, 0x4000, 0x8000):
            last = self.size // block_size - 1
            candidates.extend(
                (block_size, block) for block in dict.fromkeys((256, last - 256, last))
                if block >= 0 and (block + 1) * block_size <= self.size
            )
        return tuple(candidates)

    def _read_ahead(self: Self, regions: list[tuple[int, int]]) -> dict[tuple[int, int], bytes | None]:
        '''Read the given sorted (offset, size) regions in a single forward pass.

           Overlapping regions are read as one span, so that no read starts
           before the end of the one made before it. Regions that cannot be
           read map to None.'''
        ret: dict[tuple[int, int], bytes | None] = {}
        index = 0
        while index < len(regions):
            start, end = regions[index][0], sum(regions[index])
            last = index + 1
            while last < len(regions) and regions[last][0] < end:
                end = max(end, sum(regions[last]))
                last += 1
            try:
                span = self._at(start, end - start)
            except ValueError:
                # Part of the span cannot be read, so each region is read on its own, as it would have been anyway.
                for region in regions[index:last]:
                    try:
                        ret[region] = self._at(*region)
                    except ValueError:
                        ret[region] = None
            else:
                for offset, size in regions[index:last]:
                    ret[offset, size] = span[offset - start:offset - start + size]
            index = last
        return ret

    def _volume(self: Self) -> tuple[bytes, dict[int, bytes]]:
        candidates = self._anchor_candidates()
        # The candidates are checked in a fixed order that alternates between the start and the end of the image.
        # Reading them in that order would seek backwards whenever a candidate lies before one already read, which
        # for streams that decompress their data on the fly decompresses it again from the start. The first time
        # that would happen, every candidate not yet read is read instead, in ascending order, and kept for later.
        cache: dict[tuple[int, int], bytes | None] = {}
        furthest = -1

        def read(key: tuple[int, int]) -> bytes | None:
            try:
                return self._at(*key)
            except ValueError:
                return None

        for index, (block_size, block) in enumerate(candidates):
            self._block_size = block_size
            key = (block * block_size, block_size)
            if key not in cache:
                if key[0] < furthest:
                    cache.update(self._read_ahead(sorted({(later * size, size) for size, later in candidates[index:]} - cache.keys())))
                else:
                    cache[key] = read(key)
                    furthest = key[0]
            if (data := cache[key]) is None:
                continue
            try:
                anchor = self._physical_descriptor(block, data)
                if _tag(anchor) != 2:
                    continue
            except ValueError:
                continue
            for offset in (0x10, 0x18):
                try:
                    logical, partitions = self._sequence(_uint(anchor, offset + 4), _uint(anchor, offset))
                    if _uint(logical, 0xd4) != block_size:
                        raise ValueError('UDF logical and physical block sizes differ')
                    return logical, partitions
                except ValueError:
                    continue
        raise ValueError('No valid UDF anchor and volume descriptor sequence')

    def _sequence(self: Self, block: int, length: int) -> tuple[bytes, dict[int, bytes]]:
        pending = [(block, length)]
        seen: set[int] = set()
        logical = b''
        partitions: dict[int, bytes] = {}
        while pending:
            start, count = pending.pop()
            position = start
            end = start + count // self._block_size
            while position < end:
                if position in seen:
                    raise ValueError('Cyclic UDF volume descriptor sequence')
                seen.add(position)
                descriptor = self._physical_descriptor(position)
                kind = _tag(descriptor)
                if kind == 8:
                    break
                if kind == 3:
                    pending.append((_uint(descriptor, 0x18), _uint(descriptor, 0x14)))
                    break
                if kind == 6 and (not logical or _uint(descriptor, 0x10) >= _uint(logical, 0x10)):
                    logical = descriptor
                elif kind == 5:
                    number = _uint(descriptor, 0x16, 2)
                    if number not in partitions or _uint(descriptor, 0x10) >= _uint(partitions[number], 0x10):
                        partitions[number] = descriptor
                position += (len(descriptor) + self._block_size - 1) // self._block_size
        if not logical or not partitions:
            raise ValueError('Missing UDF logical volume or partition descriptor')
        return logical, partitions

    def _partition_maps(self: Self, logical: bytes, partitions: dict[int, bytes]) -> None:
        length = _uint(logical, 0x108)
        count = _uint(logical, 0x10c)
        table = logical[0x1b8:0x1b8 + length]
        if len(table) != length:
            raise ValueError('Truncated UDF partition map table')
        offset = 0
        maps = []
        descriptors = []
        for _ in range(count):
            if offset + 2 > length:
                raise ValueError('Truncated UDF partition map')
            kind, size = table[offset:offset + 2]
            data = table[offset:offset + size]
            if len(data) != size or (kind, size) not in ((1, 6), (2, 0x40)):
                raise ValueError('Invalid UDF partition map')
            number_offset = 4 if kind == 1 else 0x26
            number = _uint(data, number_offset, 2)
            if number not in partitions:
                raise ValueError('UDF partition map references a missing partition')
            if _uint(data, number_offset - 2, 2) != 1:
                raise ValueError('Multi-volume UDF images require another volume')
            partition = partitions[number]
            maps.append(_Partition(start=_uint(partition, 0xbc), blocks=_uint(partition, 0xc0)))
            descriptors.append(data)
            offset += size
        if offset != length or not maps:
            raise ValueError('Inconsistent UDF partition map count')
        self._maps = tuple(maps)
        for index, data in enumerate(descriptors):
            if data[0] == 1:
                continue
            identifier = data[5:0x1c].rstrip(b'\x00')
            if identifier == b'*UDF Sparable Partition':
                raise NotImplementedError('Sparable UDF builds are not supported')
            if identifier == b'*UDF Virtual Partition':
                mapping = self._vat(index, _uint(data, 0x1c, 2))
            elif identifier == b'*UDF Metadata Partition':
                mapping = self._metadata(index, data)
            else:
                raise NotImplementedError(f'Unsupported UDF partition type: {identifier!r}')
            self._maps = (*self._maps[:index], mapping, *self._maps[index + 1:])
            self._entry_cache.clear()

    def _mapped(self: Self, reference: int, block: int, size: int, *, mirror: bool = False) -> tuple[_Extent, ...]:
        if reference >= len(self._maps) or reference < 0:
            raise ValueError('Invalid UDF partition reference')
        partition = self._maps[reference]
        if block < 0 or size < 0:
            raise ValueError('Invalid UDF logical extent')
        if partition.metadata is not None:
            metadata = partition.mirror if mirror and partition.mirror is not None else partition.metadata
            return _slice(metadata, block * self._block_size, size)
        if partition.table is not None:
            extents = []
            while size:
                physical = _uint(partition.table, block * 4)
                count = min(size, self._block_size)
                if physical == 0xffff_ffff or physical >= partition.blocks:
                    raise ValueError('Unallocated UDF virtual block')
                start = (partition.start + physical) * self._block_size
                if start + count > self.size:
                    raise ValueError('UDF virtual block outside image')
                extents.append(_Extent(start=start, size=count))
                size -= count
                block += 1
            return tuple(extents)
        start = (partition.start + block) * self._block_size
        if block * self._block_size + size > partition.blocks * self._block_size or start + size > self.size:
            raise ValueError('UDF extent outside partition or image')
        return (_Extent(start=start, size=size),)

    def _logical(self: Self, reference: int, block: int, size: int, *, mirror: bool = False) -> bytes:
        return _Stream(self._source, self._mapped(reference, block, size, mirror=mirror), '').read()

    def _descriptor(self: Self, reference: int, block: int) -> bytes:
        try:
            data = self._logical(reference, block, self._block_size)
            _tag(data, block)
        except ValueError:
            if reference >= len(self._maps) or self._maps[reference].mirror is None:
                raise
            data = self._logical(reference, block, self._block_size, mirror=True)
            _tag(data, block)
        return data

    def _vat(self: Self, reference: int, revision: int) -> _Partition:
        partition = self._maps[reference]
        last = min(self.size // self._block_size, partition.start + partition.blocks)
        for absolute in range(last - 1, partition.start - 1, -1):
            header = self._at(absolute * self._block_size, 0x24)
            if _uint(header, 0, 2) not in (261, 266) or header[0x1b] not in (0, 248):
                continue
            try:
                entry = self._entry(reference, absolute - partition.start)
                data = _Stream(self._source, entry.extents, '').read()
                if revision < 0x200:
                    if len(data) < 0x24 or data[-0x23:-0xc].rstrip(b'\x00') != b'*UDF Virtual Alloc Tbl':
                        continue
                    table = data[:-0x24]
                else:
                    header_length = _uint(data, 0, 2)
                    if header_length < 0x98 or header_length != 0x98 + _uint(data, 2, 2) or header_length > len(data):
                        raise ValueError('Invalid UDF VAT header length')
                    self._check_revision(_uint(data, 0x90, 2))
                    self._name = _dstring(data[4:0x84])
                    table = data[header_length:]
                if not table or len(table) % 4:
                    raise ValueError('Invalid UDF VAT entries')
                return replace(partition, table=table)
            except ValueError:
                continue
        raise ValueError('Missing UDF virtual allocation table')

    def _metadata(self: Self, reference: int, descriptor: bytes) -> _Partition:
        partition = self._maps[reference]
        extents = None
        mirror = None
        for offset, file_type in ((0x28, 250), (0x2c, 251)):
            block = _uint(descriptor, offset)
            if block == 0xffff_ffff:
                continue
            try:
                entry = self._entry(reference, block)
                if entry.file_type != file_type:
                    raise ValueError('Invalid UDF metadata file type')
                if offset == 0x28:
                    extents = entry.extents
                else:
                    mirror = entry.extents
            except ValueError:
                continue
        if extents is None:
            extents = mirror
        if extents is None:
            raise ValueError('Missing UDF metadata file and mirror')
        return replace(partition, metadata=extents, mirror=mirror)

    def _check_integrity(self: Self, extent: bytes) -> None:
        block, length = _uint(extent, 4), _uint(extent, 0)
        seen: set[int] = set()
        while length:
            if length < self._block_size or length % self._block_size:
                raise ValueError('Invalid UDF integrity extent length')
            if block in seen:
                raise ValueError('Cyclic UDF integrity sequence')
            seen.add(block)
            descriptor = self._physical_descriptor(block)
            if _tag(descriptor) == 8:
                break
            if _tag(descriptor) != 9:
                raise ValueError('Invalid UDF logical volume integrity descriptor')
            count = _uint(descriptor, 0x48)
            implementation = 0x50 + count * 8
            if _uint(descriptor, 0x4c) >= 0x2e:
                minimum = _uint(descriptor, implementation + 0x28, 2)
                if minimum:  # Revision 1.00/1.01 predate this implementation-use field.
                    self._check_revision(minimum)
            next_length = _uint(descriptor, 0x20)
            if next_length:
                length, block = next_length, _uint(descriptor, 0x24)
            else:
                length -= self._block_size
                block += 1

    @staticmethod
    def _address(data: bytes, offset: int = 0) -> tuple[int, int]:
        if _uint(data, offset) >> 30 or not _uint(data, offset):
            raise ValueError('Invalid UDF descriptor extent')
        return _uint(data, offset + 8, 2), _uint(data, offset + 4)

    def _fileset(self: Self, address: bytes) -> tuple[int, int]:
        seen: set[tuple[int, int]] = set()
        root = None
        while _uint(address, 0):
            reference, block = self._address(address)
            if (reference, block) in seen:
                raise ValueError('Cyclic UDF file set sequence')
            seen.add((reference, block))
            descriptor = self._descriptor(reference, block)
            if _tag(descriptor) != 256:
                raise ValueError('Missing UDF file set descriptor')
            root = self._address(descriptor, 0x190)
            address = descriptor[0x1c0:0x1d0]
        if root is None:
            raise ValueError('Missing UDF root directory')
        return root

    def _entry(self: Self, reference: int, block: int) -> _Entry:
        key = reference, block
        with self._source_lock:
            if key in self._entry_cache:
                return self._entry_cache[key]
            seen: set[tuple[int, int]] = set()
            while True:
                if (reference, block) in seen:
                    raise ValueError('Cyclic UDF ICB chain')
                seen.add((reference, block))
                descriptor = self._descriptor(reference, block)
                kind = _tag(descriptor)
                if kind == 259:
                    reference, block = self._address(descriptor, 0x24)
                    continue
                if kind not in (261, 266):
                    raise ValueError('Invalid UDF file entry')
                strategy = _uint(descriptor, 0x14, 2)
                if strategy not in (4, 4096):
                    raise NotImplementedError(f'Unsupported UDF ICB strategy: {strategy}')
                if strategy == 4096:
                    try:
                        indirect = self._descriptor(reference, block + 1)
                        if _tag(indirect) == 259:
                            reference, block = self._address(indirect, 0x24)
                            continue
                    except ValueError:
                        pass  # An unrecorded indirect entry terminates strategy 4096.
                break
            metadata: dict[str, object] = {
                'uid': _uint(descriptor, 0x24), 'gid': _uint(descriptor, 0x28), 'permissions': _uint(descriptor, 0x2c),
                'link_count': _uint(descriptor, 0x30, 2), 'file_type': descriptor[0x1b],
                'unique_id': _uint(descriptor, 0xa0 if kind == 261 else 0xc8, 8),
            }
            offsets = (('accessed', 0x48), ('modified', 0x54), ('changed', 0x60)) if kind == 261 else (
                ('accessed', 0x50), ('modified', 0x5c), ('created', 0x68), ('changed', 0x74),
            )
            for name, offset in offsets:
                timestamp = udf_timestamp(descriptor[offset:offset + 0xc])
                if timestamp is not None:
                    metadata[name] = timestamp
            entry = _Entry(file_type=descriptor[0x1b], extents=self._allocations(descriptor, reference), metadata=metadata)
            self._entry_cache[key] = entry
            return entry

    def _allocations(self: Self, entry: bytes, reference: int) -> tuple[_Extent, ...]:
        base = 0xb0 if _tag(entry) == 261 else 0xd8
        attributes = _uint(entry, base - 8)
        length = _uint(entry, base - 4)
        size = _uint(entry, 0x38, 8)
        start = base + attributes
        if start + length > len(entry):
            raise ValueError('Truncated UDF allocation descriptors')
        descriptors = entry[start:start + length]
        kind = _uint(entry, 0x22, 2) & 7
        if kind == 3:
            if size > len(descriptors):
                raise ValueError('Truncated UDF embedded file')
            return (_Extent(start=0, size=size, data=descriptors[:size]),)
        if kind not in (0, 1):
            raise ValueError('Invalid UDF allocation descriptor type')
        width = 8 if kind == 0 else 0x10
        extents: list[_Extent] = []
        seen: set[tuple[int, int]] = set()
        while True:
            if len(descriptors) % width:
                raise ValueError('Invalid UDF allocation descriptor length')
            continuation = None
            for offset in range(0, len(descriptors), width):
                raw_length = _uint(descriptors, offset)
                state, count = raw_length >> 30, raw_length & 0x3fff_ffff
                block = _uint(descriptors, offset + 4)
                target = reference if kind == 0 else _uint(descriptors, offset + 8, 2)
                if not count:
                    continue
                if state == 3:
                    continuation = target, block
                    if continuation in seen:
                        raise ValueError('Cyclic UDF allocation chain')
                    seen.add(continuation)
                    allocation = self._descriptor(target, block)
                    if _tag(allocation) != 258:
                        raise ValueError('Invalid UDF allocation continuation')
                    length = _uint(allocation, 0x14)
                    if 0x18 + length > len(allocation):
                        raise ValueError('Truncated UDF allocation continuation')
                    descriptors = allocation[0x18:0x18 + length]
                    reference = target
                    break
                if state in (1, 2):
                    extents.append(_Extent(start=None, size=count))
                else:
                    extents.extend(self._mapped(target, block, count))
            if continuation is None:
                break
        return _slice(tuple(extents), 0, size)

    def _children(
        self: Self, extents: tuple[_Extent, ...], ancestors: frozenset[tuple[int, int]],
    ) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        stream = _DirectoryReader(_Stream(self._source, extents, ''))
        while stream.tell() < stream.size:
            header = stream.read(0x26)
            if len(header) != 0x26:
                raise ValueError('Truncated UDF file identifier descriptor')
            implementation = _uint(header, 0x24, 2)
            name_length = header[0x13]
            length = (0x26 + implementation + name_length + 3) & ~3
            data = header + stream.read(length - 0x26)
            if len(data) != length or _tag(data) != 257:
                raise ValueError('Invalid UDF file identifier descriptor')
            flags = data[0x12]
            if flags & 0xc:  # Deleted entries and parent links are not children.
                continue
            name = _unicode(data[0x26 + implementation:0x26 + implementation + name_length])
            if not name:
                raise ValueError('Empty UDF file identifier')
            address = self._address(data, 0x14)
            entry = self._entry(*address)
            if bool(flags & 2) != (entry.file_type == 4):
                raise ValueError('Inconsistent UDF directory flag')
            if entry.file_type == 4:
                if address in ancestors:
                    raise ValueError('UDF directory refers to itself or an ancestor')
                child = UDFDirectory(self, entry.extents, name, ancestors | {address})
                child._stat_metadata.update(entry.metadata, size=sum(extent.size for extent in entry.extents))
                yield name, child
            else:
                file = UDFFile(self, entry.extents, name)
                file._stat_metadata.update(entry.metadata)
                yield name, file
