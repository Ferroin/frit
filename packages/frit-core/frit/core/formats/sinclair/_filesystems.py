# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only filesystems on Spectrum disk and Microdrive images.'''

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ...rom.base import ROMFSImage
from ...rom.fs.filesystem import _Extent, _FilesystemFile, _Stream
from ...util import le_int, read_bounded

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from typing import ClassVar, Self

    from ...rom.base import ROMFSDir, ROMFSFile
    from ...types.file import ROBinary


@dataclass(frozen=True, slots=True, kw_only=True)
class _Entry:
    name: bytes
    extents: tuple[_Extent, ...]
    metadata: Mapping[str, object] = field(default_factory=frozendict)


def _name(raw: bytes) -> str:
    '''Escape bytes that cannot be used literally in a filesystem path.'''
    text = ''.join(chr(byte) if byte >= 32 and byte not in (37, 47, 92, 127) else f'%{byte:02X}'
                   for byte in raw.rstrip(b' \0'))
    return text.replace('.', '%2E') if text in ('.', '..') else text


class _SpectrumFile(_FilesystemFile['_SpectrumFS']):
    __slots__ = ()

    def __init__(self: Self, source: ROBinary, image: _SpectrumFS, entry: _Entry, name: str) -> None:
        super().__init__(source, image, entry.extents, name)
        self._stat_metadata.update(entry.metadata)


class _SpectrumFS(_Stream, ROMFSImage):
    __slots__ = ('_children',)
    FORMAT: ClassVar[str] = 'ZX Spectrum'

    def __init__(self: Self, source: ROBinary, name: str, entries: Iterable[_Entry], *, label: bytes = b'') -> None:
        size = source.seek(0, 2)
        super().__init__(source, (_Extent(start=0, size=size),), _name(label))
        self._stat_metadata['filesystem'] = name
        children: dict[str, ROMFSDir | ROMFSFile] = {}
        for entry in entries:
            stem = _name(entry.name)
            if not stem:
                continue
            filename = stem
            suffix = 2
            while filename in children:
                filename = f'{stem}~{suffix}'
                suffix += 1
            children[filename] = _SpectrumFile(source, self, entry, filename)
        self._children = frozendict(children)

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children


def _at(source: ROBinary, offset: int, size: int) -> bytes:
    source.seek(offset)
    return read_bounded(source, size)


def _trim(extents: list[_Extent], start: int, size: int) -> tuple[_Extent, ...]:
    '''Take the byte range within a sequence of ordinary source extents.'''
    result = []
    for extent in extents:
        if start >= extent.size:
            start -= extent.size
            continue
        if not size:
            break
        assert extent.start is not None
        count = min(size, extent.size - start)
        result.append(_Extent(start=extent.start + start, size=count))
        start = 0
        size -= count
    if size:
        raise ValueError('Filesystem allocation is shorter than the file length')
    return tuple(result)


def _trdos_file(entry: bytes, start: int, available: int) -> _Entry | None:
    sectors = entry[13]
    kind = entry[8:9]
    # For BASIC files the words encode program and variable boundaries. Keep the full recorded
    # sectors, which may include an auto-start trailer. CODE and DATA lengths are byte counts.
    capacity = sectors * 256
    if start > available or capacity > available - start:
        return None
    length = le_int(entry, 11) if kind in (b'C', b'D', b'#') else capacity
    if length > capacity:
        return None
    return _Entry(name=entry[:8].rstrip(b' \0') + b'.' + kind, extents=(_Extent(start=start, size=length),),
                  metadata={'file_type': kind.decode('latin-1'), 'directory_parameter': le_int(entry, 9),
                            'allocated_sectors': sectors})


def scl(source: ROBinary) -> ROMFSImage:
    '''Expose the entries and contiguous data of an SCL file catalog.'''
    count = _at(source, 8, 1)[0]
    catalog = read_bounded(source, count * 14)
    start = 9 + len(catalog)
    end = source.seek(0, 2) - 4
    entries = []
    for offset in range(0, len(catalog), 14):
        record = catalog[offset:offset + 14]
        if child := _trdos_file(record, start, end):
            entries.append(child)
        start += record[13] * 256
    return _SpectrumFS(source, 'TR-DOS', entries)


def trd(source: ROBinary) -> ROMFSImage:
    '''Expose files in a TR-DOS disk, including sector-aligned trimmed dumps.'''
    size = source.seek(0, 2)
    catalog = _at(source, 0, 2304)
    if catalog[0x8e7] != 0x10 or catalog[0x8e3] not in range(0x16, 0x1a):
        raise ValueError('No TR-DOS volume descriptor')
    entries = []
    for offset in range(0, 2048, 16):
        record = catalog[offset:offset + 16]
        if not record[0]:
            break
        if record[0] == 1 or record[14] >= 16 or not record[15]:
            continue
        start = (record[15] * 16 + record[14]) * 256
        if entry := _trdos_file(record, start, size):
            entries.append(entry)
    return _SpectrumFS(source, 'TR-DOS', entries, label=catalog[0x8f5:0x8fd])


def _mgt_entries(source: ROBinary, address: Callable[[int, int], int], slots: int) -> Iterator[_Entry]:
    for slot in range(slots):
        sector, half = divmod(slot, 2)
        track, index = divmod(sector, 10)
        record = _at(source, address(track, index + 1) + half * 256, 256)
        if not record[1]:
            break
        kind = record[0] & 31
        if kind not in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 16, 17, 18, 19, 20, 22, 23):
            continue
        count = int.from_bytes(record[11:13], 'big')
        first = record[13], record[14]
        if not 0 < count <= 1560:
            continue
        extents: list[_Extent] = []
        visited = set()
        try:
            for _ in range(count):
                if first in visited or first[0] < slots // 20:
                    raise ValueError('Invalid MGT sector link')
                visited.add(first)
                start = address(*first)
                extents.append(_Extent(start=start, size=510))
                next_track, next_sector = _at(source, start + 510, 2)
                first = next_track, next_sector
            if first != (0, 0):
                continue
            length, prefix = _mgt_length(record, kind, count)
            extents_for_file = _trim(extents, prefix, length)
        except ValueError:
            continue
        yield _Entry(name=record[1:11], extents=extents_for_file,
                     metadata={'file_type': kind, 'protected': bool(record[0] & 64), 'hidden': bool(record[0] & 128)})


def _mgt_length(record: bytes, kind: int, count: int) -> tuple[int, int]:
    if kind in (1, 2, 3, 4, 7, 10, 13):
        size = le_int(record, 212)
        if kind in (10, 13):
            size += record[210] * 65536
        return size, 9
    if kind in (5, 9):
        return (49152 if kind == 5 else 131073), 0
    if kind in (16, 17, 18, 19, 20):
        return (record[239] & 31) * 16384 + (le_int(record, 240) & 0x7fff), 9
    return count * 510, 0


def mgt(source: ROBinary, *, sequential: bool = False, offset: int = 0) -> ROMFSImage:
    '''Expose plain +D/DISCiPLE and SAMDOS catalogs and chained files.'''
    def address(track: int, sector: int) -> int:
        side, cylinder = divmod(track, 128)
        if side >= 2 or cylinder >= 80 or not 1 <= sector <= 10:
            raise ValueError('Invalid MGT sector address')
        physical = side * 80 + cylinder if sequential else cylinder * 2 + side
        return offset + (physical * 10 + sector - 1) * 512

    first = _at(source, offset, 256)
    if first == b'\xe5' * 256:
        raise ValueError('No MGT catalog')
    return _SpectrumFS(source, 'MGT', _mgt_entries(source, address, 80))


def sad(source: ROBinary) -> ROMFSImage:
    '''Mount the filesystem on an 800 KiB SAD image in sequential side order.'''
    if _at(source, 18, 4) != b'\x02\x50\x0a\x08':
        raise ValueError('Unsupported SAD filesystem geometry')
    return mgt(source, sequential=True, offset=22)


def _mdos_link(fat: bytes, sector: int) -> int:
    page, index = divmod(sector, 341)
    offset = page * 512 + index * 3 // 2
    word = le_int(fat, offset)
    return word >> 4 if index % 2 else word & 0xfff


def mdos(source: ROBinary) -> ROMFSImage:
    '''Expose MDOS files using its sector-indexed, sector-aligned 12-bit FAT.'''
    count = source.seek(0, 2) // 512
    boot = _at(source, 0, 512)
    if boot[204:208] != b'SDOS':
        raise ValueError('No MDOS volume signature')
    fat = read_bounded(source, 5 * 512)
    directory = _at(source, 7 * 512, 8 * 512)
    entries = []
    for offset in range(0, len(directory), 32):
        record = directory[offset:offset + 32]
        if record[:1] not in (b'P', b'B', b'N', b'C', b'S', b'Q'):
            continue
        length = le_int(record, 11) + record[21] * 65536
        sector = le_int(record, 17)
        extents: list[_Extent] = []
        visited = set()
        remaining = length
        while remaining and 15 <= sector < min(count, 1705) and sector not in visited:
            visited.add(sector)
            payload = min(512, remaining)
            remaining -= payload
            extents.append(_Extent(start=sector * 512, size=payload))
            sector = _mdos_link(fat, sector)
            if not remaining and sector != 0xe00 + payload % 512:
                break
        else:
            if not remaining:
                entries.append(_Entry(name=record[1:11].rstrip(b' \0') + b'.' + record[:1], extents=tuple(extents),
                                      metadata={'attributes': record[20], 'directory_parameter': le_int(record, 13)}))
    return _SpectrumFS(source, 'MDOS', entries, label=boot[192:202])


def opus(source: ROBinary, *, fallback: bool = True) -> ROMFSImage:
    '''Expose the Opus catalog and its contiguous file extents.'''
    size = source.seek(0, 2)
    boot = _at(source, 0, 5)
    sector_size = 128 << (boot[4] >> 6)
    sides = 2 if boot[4] & 16 else 1
    if boot[0] != 0x18 or boot[2] * boot[3] * sides * sector_size != size:
        if not fallback:
            raise ValueError('No Opus boot geometry')
        sector_size = 256
    blocks = size // sector_size - 1
    first = _at(source, sector_size, 16)
    catalog_size = le_int(first, 4) + 1
    if (not 0 < catalog_size < blocks or le_int(first, 2) & 0xfff or
            (le_int(first, 0) & 0xfff) + 1 != sector_size or not _name(first[6:16])):
        raise ValueError('Invalid Opus catalog descriptor')
    catalog = _at(source, sector_size, catalog_size * sector_size)
    entries = []
    for offset in range(16, len(catalog), 16):
        record = catalog[offset:offset + 16]
        start, end = le_int(record, 2) & 0xfff, le_int(record, 4)
        if end == 0xffff:
            break
        last_bytes = (le_int(record, 0) & 0xfff) + 1
        if not catalog_size <= start <= end < blocks or last_bytes > sector_size:
            continue
        length = (end - start) * sector_size + last_bytes
        entries.append(_Entry(name=record[6:16], extents=(_Extent(start=(start + 1) * sector_size, size=length),)))
    return _SpectrumFS(source, 'Opus Discovery', entries, label=first[6:16])


def mdr(source: ROBinary) -> ROMFSImage:
    '''Join Microdrive records by filename and record number until the EOF record.'''
    count = source.seek(0, 2) // 543
    records: dict[bytes, dict[int, tuple[bool, _Extent]]] = {}
    label = b''
    for sector in range(count):
        start = sector * 543
        header = _at(source, start, 30)
        if header[0] & 1 and 1 <= header[1] <= 254:
            label = label or header[4:14]
        flags = header[15]
        length = le_int(header, 17)
        if flags & 1 or (not flags & 2 and length != 512) or length > 512 or not _name(header[19:29]):
            continue
        name = header[19:29]
        records.setdefault(name, {}).setdefault(header[16], (bool(flags & 2), _Extent(start=start + 30, size=length)))
    if not label and not records:
        raise ValueError('No Microdrive records')
    entries = []
    for name, file_records in records.items():
        extents: list[_Extent] = []
        for index, (eof, extent) in sorted(file_records.items()):
            if index != len(extents):
                break
            extents.append(extent)
            if eof:
                entries.append(_Entry(name=name, extents=tuple(extents)))
                break
    return _SpectrumFS(source, 'Microdrive', entries, label=label)
