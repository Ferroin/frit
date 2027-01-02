# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for Sinclair ZX Spectrum disks, tapes, snapshots, and screen dumps.'''

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import partial, reduce
from operator import xor
from typing import TYPE_CHECKING
from zlib import crc32, decompressobj, error as ZlibError
lazy import re

from ..platform import Platform
from ...rom.base import ROM, FileSizeConstraint, ROMFSImage, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM
from ...rom.fs.cpm import CPMGeometry, CPMImage
from ...rom.fs.fat import FATImage
from ...rom.fs.filesystem import _Extent, _FilesystemFile, _Stream
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.exceptions import BadHeader
from ...rom.magnetic.base import MagneticMedia
from ...rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFMHeader, read_mfm_track_sectors
from ...rom.magnetic.disk.td0 import open_td0, td0_info
from ...rom.magnetic.disk.td0_convert import td0_converter
from ...rom.magnetic.tape.csw import CSW_MAGIC, csw, inspect_csw
from ...rom.magnetic.tape.tzx import TZX_MAGIC, _title, inspect_tzx, tzx
from ...rom.validated import ValidatedImage
from ...types.format import PRIORITY_EXTENSION, PRIORITY_HEURISTIC
from ...util import iter_chunks, le_int, new_output, preserve_stream_position, read_bounded, skip_bounded
lazy from ...rom.magnetic.disk.mfm import decode_mfm_sectors, track_reader
lazy from ...rom.magnetic.disk.td0_convert import td0_from_fdi, td0_from_image, td0_from_mfm, td0_from_mfm_tracks, td0_track_from_mfm

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from pathlib import Path
    from typing import Any, ClassVar, Final, Self

    from ...rom.base import ROMFSDir, ROMFSFile
    from ...rom.magnetic.disk.td0 import TD0Disk
    from ...types.file import ROBinary
    from ...types.info import InfoDict


# Logical sector views of FDI, TeleDisk and UDI floppy images.

type _SectorMap = dict[tuple[int, int, int], _Extent]


def _mount(source: ROBinary, sectors: _SectorMap) -> ROMFSImage:
    '''Arrange sectors in the logical order required by a recognized filesystem.'''
    if not sectors:
        raise ValueError('No readable sectors')
    cylinders = 1 + max(key[0] for key in sectors)
    sides = 1 + max(key[1] for key in sectors)
    if cylinders > 86 or sides > 2:
        raise ValueError('Unsupported floppy geometry')

    for count, size, sequential, parser in (
        (16, 256, False, trd),
        (18, 256, True, opus),
        (9, 512, False, mdos),
        (10, 512, False, mgt),
    ):
        if count == 10 and (cylinders, sides) != (80, 2):
            continue
        first = min((key[2] for key, extent in sectors.items() if key[:2] == (0, 0) and extent.size == size), default=-1)
        if first not in (0, 1):
            continue
        tracks = sorted(((cyl, side) for cyl in range(cylinders) for side in range(sides)),
                        key=(lambda key: key[::-1]) if sequential else None)
        extents = [sectors.get((cyl, side, number)) for cyl, side in tracks for number in range(first, first + count)]
        if any(extent is None or extent.size != size for extent in extents):
            continue
        view = _Stream(source, tuple(extent for extent in extents if extent is not None), '')
        try:
            if count == 18:
                return opus(view, fallback=False)
            return parser(view)
        except ValueError:
            continue
    raise ValueError('No recognized filesystem in the sector image')


def fdi(source: ROBinary) -> ROMFSImage:
    '''Mount a standard filesystem from the FDI track and sector table.'''
    source.seek(0)
    header = read_bounded(source, 14)
    cylinders, sides, data_start = le_int(header, 4), le_int(header, 6), le_int(header, 10)
    source.seek(14 + le_int(header, 12))
    sectors: _SectorMap = {}
    for cylinder in range(cylinders):
        for side in range(sides):
            track = read_bounded(source, 7)
            start = data_start + le_int(track, 0, 4)
            for _ in range(track[6]):
                record = read_bounded(source, 7)
                sectors.setdefault((cylinder, side, record[2]), _Extent(start=start + le_int(record, 5), size=128 << record[3]))
    return _mount(source, sectors)


def _td0_sector(data: bytes, expected: int) -> bytes:
    match data[0]:
        case 0:
            result = data[1:]
        case 1:
            if len(data) != 5 or le_int(data, 1) * 2 != expected:
                raise ValueError('Invalid TeleDisk repeated sector')
            result = data[3:5] * le_int(data, 1)
        case 2:
            output = bytearray()
            pos = 1
            while pos < len(data):
                if pos + 2 > len(data):
                    raise ValueError('Truncated TeleDisk sector run')
                code, count = data[pos:pos + 2]
                if code > 13:
                    raise ValueError('Invalid TeleDisk pattern size')
                width = 1 << code if code else count
                pos += 2
                end = pos + width
                copies = count if code else 1
                if end > len(data) or len(output) + width * copies > expected:
                    raise ValueError('Invalid TeleDisk sector run')
                output.extend(data[pos:end] * copies)
                pos = end
            result = bytes(output)
        case _:
            raise ValueError('Unsupported TeleDisk sector encoding')
    if len(result) != expected:
        raise ValueError('Wrong TeleDisk sector length')
    return result


def td0(source: ROBinary) -> ROMFSImage:
    '''Mount a filesystem from a single-volume TeleDisk image.'''
    source = open_td0(source)
    source.seek(0)
    header = read_bounded(source, 12)
    if header[:2] != b'TD' or header[2]:
        raise ValueError('Unsupported TeleDisk volume')
    if header[7] & 0x80:
        comment = read_bounded(source, 10)
        source.seek(le_int(comment, 2), 1)
    sectors: _SectorMap = {}
    while (count := read_bounded(source, 1)[0]) != 255:
        cylinder, head, _ = read_bounded(source, 3)
        side = head & 1
        for _ in range(count):
            record = read_bounded(source, 6)
            if record[3] > 6 or record[4] & 0x30:
                continue
            length = le_int(read_bounded(source, 2), 0)
            offset = source.tell()
            encoded = read_bounded(source, length)
            key = cylinder, side, record[2]
            size = 128 << record[3]
            if key in sectors or record[4] & 2:
                continue
            if encoded[0] == 0 and length == size + 1:
                sectors[key] = _Extent(start=offset + 1, size=size)
            else:
                sectors[key] = _Extent(start=None, size=size, data=_td0_sector(encoded, size))
    return _mount(source, sectors)


def _mfm_sectors(track: bytes, clocks: bytes) -> Iterator[tuple[int, int, int]]:
    '''Yield the sector ID, data offset and size of ordinary MFM sectors.'''
    sync = b'\xa1\xa1\xa1'
    position = 0
    sector_id = size = 0
    while (mark := track.find(sync, position)) >= 0 and mark + 4 <= len(track):
        position = mark + 3
        if not all(clocks[index // 8] & (1 << (index % 8)) for index in range(mark, mark + 3)):
            continue
        tag = track[position]
        position += 1
        if tag == 0xfe and position + 6 <= len(track):
            sector_id = track[position + 2]
            code = track[position + 3]
            size = 128 << code if code <= 6 else 0
            position += 6
        elif tag in (0xf8, 0xfb) and size and position + size + 2 <= len(track):
            yield sector_id, position, size
            position += size + 2
            size = 0


def _udi_tracks(source: ROBinary) -> Iterator[tuple[int, int, bytes, bytes, int | None]]:
    '''Yield the cylinder, side, data, clock marks, and offset of the data of UDI tracks, which is None for compressed tracks.'''
    source.seek(0)
    header = read_bounded(source, 16)
    source.seek(le_int(header, 12, 4), 1)
    for cylinder in range(header[9] + 1):
        for side in range(header[10] + 1):
            kind = read_bounded(source, 1)[0]
            length = le_int(read_bounded(source, 2), 0)
            offset = source.tell()
            compressed = kind == 0xf0
            if compressed:
                kind = read_bounded(source, 1)[0]
                encoded_length = length + 1
                length = le_int(read_bounded(source, 2), 0)
            if kind != 0:
                raise ValueError('Unsupported UDI track encoding')
            clock_bytes = (length + 7) // 8
            if compressed:
                decoder = decompressobj()
                try:
                    decoded = decoder.decompress(read_bounded(source, encoded_length), length + clock_bytes + 1)
                except ZlibError as error:
                    raise ValueError('Invalid UDI compressed track') from error
                if not decoder.eof or len(decoded) != length + clock_bytes:
                    raise ValueError('Wrong UDI decompressed track length')
                track, clocks = decoded[:length], decoded[length:]
            else:
                track = read_bounded(source, length)
                clocks = read_bounded(source, clock_bytes)
            yield cylinder, side, track, clocks, None if compressed else offset


def udi(source: ROBinary) -> ROMFSImage:
    '''Mount a filesystem from UDI tracks with standard MFM sector address marks.'''
    sectors: _SectorMap = {}
    for cylinder, side, track, clocks, offset in _udi_tracks(source):
        for sector, start, size in _mfm_sectors(track, clocks):
            extent = (_Extent(start=None, size=size, data=track[start:start + size]) if offset is None
                      else _Extent(start=offset + start, size=size))
            sectors.setdefault((cylinder, side, sector), extent)
    return _mount(source, sectors)


def mfm(source: ROBinary) -> ROMFSImage:
    '''Mount a ZX Spectrum filesystem from an HxC MFM bitstream image.'''
    try:
        header = MFMHeader(source)
    except BadHeader as exc:
        raise ValueError(str(exc)) from exc
    sectors: _SectorMap = {}
    for (cylinder, side), (offset, length) in header.track_table.items():
        for sec_id, data in read_mfm_track_sectors(source, offset, length).items():
            sectors.setdefault((cylinder, side, sec_id), _Extent(start=None, size=len(data), data=data))
    return _mount(source, sectors)

# Filesystems in IDEDOS partitions of Spectrum HDF hard disks.

def hdf(source: ROBinary) -> tuple[ROMFSImage, ...]:
    '''Mount supported partitions in table order on native and halved-sector HDF images.'''
    end = source.seek(0, 2)
    header = _at(source, 0, 128)
    disk = le_int(header, 9)
    sector_size = 256 if header[8] & 1 else 512
    track_size = le_int(header, 34) * sector_size
    table = disk
    for offset in (disk, disk + track_size):
        if offset + 64 <= end:
            system = _at(source, offset, 64)
            if system[:17] == b'PLUSIDEDOS      \x01':
                table = offset
                break
    else:
        return ()

    cylinders = le_int(system, 32)
    heads = system[34]
    sectors = system[35]
    if not cylinders or not heads or not sectors:
        return ()
    track_size = sectors * sector_size
    table_tracks = (le_int(system, 20) * heads + system[22]) - (le_int(system, 17) * heads + system[19]) + 1
    count = le_int(system, 38) + 1
    if table_tracks <= 0 or count * 64 > min(table_tracks * track_size, end - table):
        return ()
    source.seek(table)
    directory = read_bounded(source, count * 64)
    filesystems: list[ROMFSImage] = []
    for index in range(1, count):
        entry = directory[index * 64:(index + 1) * 64]
        kind = entry[16]
        if kind not in (3, 0x10, 0x30, 0x31):
            continue
        first_cylinder = le_int(entry, 17)
        last_cylinder = le_int(entry, 20)
        if first_cylinder >= cylinders or last_cylinder >= cylinders or entry[19] >= heads or entry[22] >= heads:
            continue
        first = first_cylinder * heads + entry[19]
        last = last_cylinder * heads + entry[22]
        start = disk + first * track_size
        length = (last + 1 - first) * track_size
        if kind in (0x30, 0x31):
            shift = entry[27] * sector_size
            start += shift
            length = (le_int(entry, 23, 4) + 1) * 512
        if length <= 0 or start + length > end:
            continue
        partition = _Stream(source, (_Extent(start=start, size=length),), '')
        try:
            if kind == 3:
                filesystems.append(_plus3dos(partition, entry))
            elif kind == 0x10:
                filesystems.append(FATImage(partition))
            elif kind == 0x30:
                filesystems.append(trd(partition))
            elif length == 819200:
                filesystems.append(mgt(partition))
        except ValueError:
            continue
    return tuple(filesystems)


def _plus3dos(partition: _Stream, entry: bytes) -> CPMImage:
    shift = entry[34]
    if not 3 <= shift <= 7:
        raise ValueError('Unsupported +3DOS allocation block size')
    block_size = 128 << shift
    blocks = le_int(entry, 37) + 1
    directory_size = (le_int(entry, 39) + 1) * 32
    if blocks * block_size > partition.size:
        raise ValueError('+3DOS allocation exceeds its IDEDOS partition')
    geometry = CPMGeometry(name='+3DOS', tracks=blocks, sectors=1, sector_size=block_size, block_size=block_size,
                           directory_blocks=(directory_size + block_size - 1) // block_size)
    return CPMImage(partition, geometry, name=_name(entry[:16]))

# Read-only filesystems on Spectrum disk and Microdrive images.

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

# Structure and metadata of Sinclair ZX Spectrum disk and Microdrive images.

MGT_SIZE: Final = 80 * 2 * 10 * 512
SAD_MAGIC: Final = b"Aley's disk backup"
HDF_MAGIC: Final = b'RS-IDE\x1a'
MDR_SECTOR_SIZE: Final = 543
_TRD_GEOMETRY: Final = {0x16: (80, 2), 0x17: (40, 2), 0x18: (80, 1), 0x19: (40, 1)}


def _geometry(tracks: int, sides: int, sectors: int, sector_size: int) -> InfoDict:
    return {'tracks': tracks, 'sides': sides, 'sectors_per_track': sectors, 'sector_size': sector_size}


def scl_info(source: ROBinary, size: int) -> InfoDict:
    '''Read the SCL catalog and validate its additive checksum.'''
    header = read_bounded(source, 9)
    if header[:8] != b'SINCLAIR' or header[8] > 128:
        raise ValueError('Invalid SCL header')
    entries = [read_bounded(source, 14) for _ in range(header[8])]
    remaining = sum(entry[13] for entry in entries) * 256
    if source.tell() + remaining + 4 != size:
        raise ValueError('SCL catalog and image size disagree')
    checksum = sum(header) + sum(map(sum, entries))
    while remaining:
        count = min(65536, remaining)
        checksum += sum(read_bounded(source, count))
        remaining -= count
    if checksum & 0xffffffff != le_int(read_bounded(source, 4), 0, 4):
        raise ValueError('Invalid SCL checksum')
    return {'file_count': len(entries), 'file_names': tuple(_trdos_name(entry) for entry in entries)}


def _trdos_name(entry: bytes) -> str:
    return entry[:8].decode('latin-1').rstrip(' \0') + '.' + chr(entry[8])


def trd_info(source: ROBinary, size: int) -> InfoDict:
    '''Read the TR-DOS directory and disk information sector.'''
    directory = read_bounded(source, 0x800)
    volume = read_bounded(source, 0x100)
    geometry = _TRD_GEOMETRY.get(volume[0xe3])
    if geometry is None or volume[0xe7] != 0x10:
        raise ValueError('Missing TR-DOS volume descriptor')
    tracks, sides = geometry
    if size % 256 or size > tracks * sides * 4096:
        raise ValueError('TRD size does not fit its volume geometry')
    entries = []
    for offset in range(0, len(directory), 16):
        entry = directory[offset:offset + 16]
        if not entry[0]:
            break
        if entry[0] != 1:
            entries.append(_trdos_name(entry))
    return _geometry(tracks, sides, 16, 256) | {'volume_name': volume[0xf5:0xfd].decode('latin-1').rstrip(' \0'),
                                               'file_names': tuple(entries), 'free_sectors': le_int(volume, 0xe5)}


def mgt_info(source: ROBinary, size: int) -> InfoDict:
    '''Read the geometry of an alternating-sides +D/DISCiPLE dump.'''
    if size != MGT_SIZE:
        raise ValueError('Invalid MGT disk size')
    return _geometry(80, 2, 10, 512) | {'track_order': 'alternating sides'}


def img_info(source: ROBinary, size: int) -> InfoDict:
    '''Read the geometry of a sequential-sides +D/DISCiPLE dump.'''
    if size != MGT_SIZE:
        raise ValueError('Invalid IMG disk size')
    return _geometry(80, 2, 10, 512) | {'track_order': 'sequential sides'}


def opd_info(source: ROBinary, size: int) -> InfoDict:
    '''Read the geometry of a single- or double-sided Opus Discovery dump.'''
    if size not in (184320, 368640):
        raise ValueError('Invalid Opus Discovery disk size')
    return _geometry(40, size // 184320, 18, 256) | {'track_order': 'sequential sides'}


def _didaktik(source: ROBinary, size: int, tracks: int) -> InfoDict:
    if size != tracks * 2 * 9 * 512:
        raise ValueError('Invalid Didaktik disk size')
    boot_sector = read_bounded(source, 512)
    metadata = _geometry(tracks, 2, 9, 512)
    if boot_sector[204:208] == b'SDOS':
        metadata['volume_name'] = boot_sector[192:202].decode('latin-1').rstrip(' \0')
    return metadata


def d40_info(source: ROBinary, size: int) -> InfoDict:
    '''Read the geometry and optional MDOS volume name of a 40-track disk.'''
    return _didaktik(source, size, 40)


def d80_info(source: ROBinary, size: int) -> InfoDict:
    '''Read the geometry and optional MDOS volume name of an 80-track disk.'''
    return _didaktik(source, size, 80)


def fdi_info(source: ROBinary, size: int) -> InfoDict:
    '''Read the FDI variable-length track and sector tables.'''
    header = read_bounded(source, 14)
    tracks, sides, description, data_start, extra = (le_int(header, offset) for offset in range(4, 14, 2))
    table_start = 14 + extra
    table_end = description or data_start
    if header[:3] != b'FDI' or header[3] > 1 or not tracks or not sides or not table_start <= table_end <= data_start <= size:
        raise ValueError('Invalid FDI geometry or offsets')
    if tracks * sides * 7 > table_end - table_start:
        raise ValueError('Truncated FDI track table')
    source.seek(table_start)
    sector_count = 0
    for _ in range(tracks * sides):
        track = read_bounded(source, 7)
        count = track[6]
        if source.tell() + count * 7 > table_end:
            raise ValueError('Truncated FDI sector table')
        track_start = data_start + le_int(track, 0, 4)
        for _ in range(count):
            sector = read_bounded(source, 7)
            if sector[3] > 7 or track_start + le_int(sector, 5) + (128 << sector[3]) > size:
                raise ValueError('FDI sector extends past the image')
        sector_count += count
    text = ''
    if description:
        source.seek(description)
        text = read_bounded(source, data_start - description).split(b'\0', 1)[0].decode('latin-1')
    return {'tracks': tracks, 'sides': sides, 'sectors': sector_count, 'description': text, 'write_protected': bool(header[3])}


_UDI_MASKS: Final = {0: 1, 1: 1, 2: 2, 0x80: 2, 0x81: 2, 0x82: 3}


def udi_info(source: ROBinary, size: int) -> InfoDict:
    '''Read UDI geometry, track framing and trailing CRC.'''
    header = read_bounded(source, 16)
    end = size - 4
    if header[:4] != b'UDI!' or le_int(header, 4, 4) != end or header[8] not in (0, 1) or header[10] > 1:
        raise ValueError('Invalid UDI header')
    skip_bounded(source, le_int(header, 12, 4), end)
    tracks, sides = header[9] + 1, header[10] + 1
    track_types = set()
    physical_tracks = 0
    while source.tell() < end:
        kind = read_bounded(source, 1)[0]
        length = le_int(read_bounded(source, 2), 0)
        track_types.add(kind)
        if kind in _UDI_MASKS:
            payload = length + _UDI_MASKS[kind] * ((length + 7) // 8)
        elif kind == 0x83:
            aligned = length & ~7
            payload = 2 + ((length & 7) + 1) * (aligned + aligned // 8)
        elif kind == 0xe0:
            payload = length * 9
        elif kind == 0xf0:
            payload = 4 + length
        else:
            raise ValueError('Unknown UDI track type')
        skip_bounded(source, payload, end)
        if kind != 0x83:
            physical_tracks += 1
    if physical_tracks != tracks * sides:
        raise ValueError('UDI track count does not match its geometry')
    checksum = le_int(read_bounded(source, 4), 0, 4)
    source.seek(0)
    calculated = 0xffffffff
    remaining = end
    while remaining:
        count = min(65536, remaining)
        calculated = crc32(read_bounded(source, count), calculated)
        remaining -= count
    return {'version': f'1.{header[8]}', 'tracks': tracks, 'sides': sides, 'track_types': tuple(sorted(track_types)),
            'checksum_valid': checksum == calculated}


def sad_info(source: ROBinary, size: int) -> InfoDict:
    '''Read Aley Keprt’s SAD header and check its raw sector geometry.'''
    header = read_bounded(source, 22)
    sides, tracks, sectors, units = header[18:]
    sector_size = units * 64
    if header[:18] != SAD_MAGIC or not all((sides, tracks, sectors, units)) or size != 22 + sides * tracks * sectors * sector_size:
        raise ValueError('Invalid SAD header or disk geometry')
    return _geometry(tracks, sides, sectors, sector_size)


def mfm_info(source: ROBinary, size: int) -> InfoDict:
    '''Read an HxC MFM floppy header and track table.'''
    del size
    try:
        header = MFMHeader(source)
    except BadHeader as exc:
        raise ValueError(str(exc)) from exc
    return {'tracks': header.tracks, 'sides': header.sides, 'rpm': header.rpm}


def hdf_info(source: ROBinary, size: int) -> InfoDict:
    '''Read the Ramsoft IDE header and stored sector geometry.'''
    header = read_bounded(source, 128)
    revision = header[7]
    offset = le_int(header, 9)
    sector_size = 256 if header[8] & 1 else 512
    if header[:7] != HDF_MAGIC or revision not in (0x10, 0x11):
        raise ValueError('Invalid HDF signature or revision')
    minimum_offset = 128 if revision == 0x10 else 534
    if not minimum_offset <= offset <= size or (size - offset) % sector_size:
        raise ValueError('Invalid HDF data offset or sector count')
    return {'version': f'1.{revision & 15}', 'data_offset': offset, 'sector_size': sector_size,
            'sectors': (size - offset) // sector_size, 'cylinders': le_int(header, 24),
            'heads': le_int(header, 28), 'sectors_per_track': le_int(header, 34)}


def mdr_info(source: ROBinary, size: int) -> InfoDict:
    '''Read Microdrive sector descriptors and the optional write-protect byte.'''
    sectors, remainder = divmod(size, MDR_SECTOR_SIZE)
    if remainder == 2:
        source.seek(size - 1)
        if read_bounded(source, 1) == b'\0':
            remainder = 1
        source.seek(0)
    if not 10 <= sectors <= 254 or remainder > 1:
        raise ValueError('Invalid MDR cartridge length')
    labels = set()
    for _ in range(sectors):
        header = read_bounded(source, 15)
        if header[0] & 1 and 1 <= header[1] <= 254:
            labels.add(header[4:14].decode('latin-1').rstrip(' \0'))
        skip_bounded(source, MDR_SECTOR_SIZE - 15, size)
    protected = bool(read_bounded(source, 1)[0]) if remainder else False
    return {'sectors': sectors, 'write_protected': protected, 'cartridge_labels': tuple(sorted(labels - {''}))}

# Structure and metadata of Sinclair ZX Spectrum tape images.

Z80EM_MAGIC: Final = b'\0' * 48 + b'Raw tape sample\0'


def tap_blocks(source: ROBinary, size: int, variant: str) -> Iterator[bytes]:
    '''Yield standard TAP blocks, restoring the flag to derived parity where needed.'''
    while source.tell() < size:
        length = le_int(read_bounded(source, 2), 0)
        if variant != 'tap':
            length += 1 if variant == 'sta' else 2
        if length < (1 if variant == 'sta' else 2):
            raise ValueError('Invalid Spectrum tape block length')
        block = read_bounded(source, length)
        if variant == 'sta':
            block += bytes((reduce(xor, block, 0),))
        elif variant == 'spc':
            block = block[:-1] + bytes((block[-1] ^ block[0],))
        yield block


def tap(source: ROBinary, size: int, *, variant: str = 'tap') -> InfoDict:
    '''Inspect ROM-loader block boundaries, parity, and program names.'''
    blocks = 0
    bad_parity = 0
    titles = []
    for block in tap_blocks(source, size, variant):
        blocks += 1
        bad_parity += bool(reduce(xor, block, 0))
        if title := _title(block):
            titles.append(title)
    if not blocks:
        raise ValueError('Empty Spectrum tape image')
    return {'blocks': blocks, 'bad_parity_blocks': bad_parity, 'program_names': tuple(titles)}


def spc(source: ROBinary, size: int) -> InfoDict:
    '''Inspect SPC tape blocks with payload-only parity.'''
    return tap(source, size, variant='spc')


def sta(source: ROBinary, size: int) -> InfoDict:
    '''Inspect STA tape blocks with omitted parity.'''
    return tap(source, size, variant='sta')


def ltp(source: ROBinary, size: int) -> InfoDict:
    '''Inspect LTP tape blocks with ordinary Spectrum parity.'''
    return tap(source, size, variant='ltp')


def warajevo(source: ROBinary, size: int) -> InfoDict:
    '''Follow the Warajevo record chain, including its terminal link record.'''
    end = 0xffffffff
    header = read_bounded(source, 12)
    if le_int(header, 8, 4) != end:
        raise ValueError('Invalid Warajevo signature')
    offset = le_int(header, 0, 4)
    if offset == end and size != 12:
        raise ValueError('Unexpected data after empty Warajevo header')
    visited: set[int] = set()
    blocks = 0
    while offset != end:
        if offset in visited or not 12 <= offset <= size - 8:
            raise ValueError('Invalid Warajevo block pointer')
        visited.add(offset)
        source.seek(offset + 4)
        following = le_int(read_bounded(source, 4), 0, 4)
        if following != end:
            length = le_int(read_bounded(source, 2), 0)
            if length < 0xfffe:
                skip_bounded(source, length + 1, size)
            else:
                read_bounded(source, 1)
            blocks += 1
        offset = following
    return {'blocks': blocks}


def pzx(source: ROBinary, size: int) -> InfoDict:
    '''Read the PZX version and title and check declared chunk boundaries.'''
    records = iter_chunks(source, size)
    first = next(records, None)
    if first is None or first[0] != b'PZXT' or first[1] < 2:
        raise ValueError('Missing PZX header chunk')
    version = read_bounded(source, 2)
    if version[0] != 1:
        raise ValueError('Unsupported PZX major version')
    title = ''
    if first[1] > 2:
        title = read_bounded(source, min(first[1] - 2, 4096)).split(b'\0', 1)[0].decode('latin-1')
    blocks = 0
    for tag, length in records:
        blocks += 1
        if tag == b'DATA':
            if length < 8:
                raise ValueError('Truncated PZX data block')
            header = read_bounded(source, 8)
            bits = le_int(header, 0, 4) & 0x7fffffff
            if 8 + 2 * (header[6] + header[7]) + (bits + 7) // 8 > length:
                raise ValueError('Invalid PZX data block length')
        elif (tag == b'PULS' and length % 2) or (tag == b'PAUS' and length < 4) or (tag == b'STOP' and length < 2):
            raise ValueError('Invalid PZX block length')
    return {'version': f'{version[0]}.{version[1]}', 'title': title, 'blocks': blocks}


def z80em(source: ROBinary, size: int) -> InfoDict:
    '''Read the Z80Em raw pulse recording header.'''
    if read_bounded(source, 64) != Z80EM_MAGIC:
        raise ValueError('Missing Z80Em raw tape signature')
    return {'pulse_bytes': size - 64}

# Structure and metadata of Sinclair ZX Spectrum snapshots.

def sna(source: ROBinary, size: int) -> InfoDict:
    '''Read the registers and check 48K or banked 128K RAM geometry.'''
    header = read_bounded(source, 27)
    stack_pointer = le_int(header, 23)
    interrupt_mode = header[25]
    border = header[26]
    if interrupt_mode > 2 or border > 7:
        raise ValueError('Invalid SNA register values')
    if size == 27 + 0xc000:
        if not 0x4000 <= stack_pointer < 0xffff:
            raise ValueError('SNA program counter lies outside saved RAM')
        source.seek(27 + stack_pointer - 0x4000)
        pc = le_int(read_bounded(source, 2), 0)
        ram = 48
    else:
        source.seek(27 + 0xc000)
        paging = read_bounded(source, 4)
        pc = le_int(paging, 0)
        bank = paging[2] & 7
        if size != 31 + (9 if bank in (2, 5) else 8) * 0x4000:
            raise ValueError('SNA RAM banks do not match its paging register')
        ram = 128
    return {'program_counter': pc, 'stack_pointer': stack_pointer, 'border': border, 'ram_kib': ram}


def snp(source: ROBinary, size: int) -> InfoDict:
    '''Read the 31-byte register trailer of the 48K RAM dump.'''
    source.seek(0xc000)
    header = read_bounded(source, 31)
    if size != 0xc01f or header[20] > 2:
        raise ValueError('Invalid SNP snapshot')
    return {'program_counter': le_int(header, 10), 'stack_pointer': le_int(header, 12), 'border': header[2] & 7, 'ram_kib': 48}


def sp(source: ROBinary, size: int) -> InfoDict:
    '''Read a signed SP snapshot and its saved RAM range.'''
    header = read_bounded(source, 38)
    length = le_int(header, 2)
    start = le_int(header, 4)
    if header[:2] != b'SP' or not length or not 0x4000 <= start <= 0x10000 - length or size != 38 + length:
        raise ValueError('Invalid SP RAM range')
    return {'program_counter': le_int(header, 30), 'stack_pointer': le_int(header, 28), 'ram_start': start,
            'ram_bytes': length, 'border': header[34] & 7}


def _z80_rle_size(data: bytes) -> int:
    '''Measure Z80 ED ED count/value RLE without expanding it.'''
    position = 0
    size = 0
    while (marker := data.find(b'\xed\xed', position)) != -1:
        if marker + 4 > len(data) or not data[marker + 2]:
            raise ValueError('Invalid Z80 RLE run')
        size += marker - position + data[marker + 2]
        position = marker + 4
    return size + len(data) - position


def _slt_directory(source: ROBinary, size: int) -> int:
    '''Validate the directory and total extent of SLT level data.'''
    total = 0
    records = 0
    while True:
        entry = read_bounded(source, 8)
        if le_int(entry, 0) == 0:
            break
        total += le_int(entry, 4, 4)
        records += 1
    if source.tell() + total != size:
        raise ValueError('Invalid SLT directory length')
    return records


def z80(source: ROBinary, size: int, *, require_slt: bool = False) -> InfoDict:
    '''Read a Z80 snapshot and distinguish its SLT extension at a page boundary.'''
    header = read_bounded(source, 30)
    pc = le_int(header, 6)
    metadata: InfoDict = {'stack_pointer': le_int(header, 8), 'border': (header[12] >> 1) & 7}
    if pc:
        if require_slt:
            raise ValueError('SLT requires an extended Z80 header')
        if header[12] != 0xff and header[12] & 0x20:
            if size > 30 + 0xc000 * 4 + 4:
                raise ValueError('Invalid Z80 compressed RAM length')
            ram = read_bounded(source, size - 30)
            if not ram.endswith(b'\x00\xed\xed\x00') or _z80_rle_size(ram[:-4]) != 0xc000:
                raise ValueError('Invalid Z80 compressed RAM')
        elif size != 30 + 0xc000:
            raise ValueError('Invalid Z80 RAM size')
        return metadata | {'program_counter': pc, 'version': 1, 'ram_kib': 48}

    length = le_int(read_bounded(source, 2), 0)
    if length not in (23, 54, 55):
        raise ValueError('Unknown Z80 extended header')
    extended = read_bounded(source, length)
    pages: set[int] = set()
    records: int | None = None
    while source.tell() < size:
        page = read_bounded(source, 3)
        if page == b'\0\0\0':
            if read_bounded(source, 3) != b'SLT' or not require_slt:
                raise ValueError('Unexpected Z80 extension')
            records = _slt_directory(source, size)
            break
        length = le_int(page, 0)
        if not length or page[2] in pages:
            raise ValueError('Invalid Z80 RAM page')
        pages.add(page[2])
        if length == 0xffff:
            skip_bounded(source, 0x4000, size)
        elif _z80_rle_size(read_bounded(source, length)) != 0x4000:
            raise ValueError('Invalid Z80 compressed page length')
    if not pages or require_slt != (records is not None):
        raise ValueError('Snapshot is missing its RAM pages or SLT directory')
    metadata |= {'program_counter': le_int(extended, 0), 'version': 2 if len(extended) == 23 else 3,
                 'machine_id': extended[2], 'ram_pages': tuple(sorted(pages))}
    if records is not None:
        metadata['level_records'] = records
    return metadata


def slt(source: ROBinary, size: int) -> InfoDict:
    '''Read a Z80 snapshot with an SLT directory.'''
    return z80(source, size, require_slt=True)


def szx(source: ROBinary, size: int) -> InfoDict:
    '''Read the ZX-State header and identify register and RAM chunks.'''
    header = read_bounded(source, 8)
    if header[:4] != b'ZXST' or header[4] != 1:
        raise ValueError('Unsupported ZX-State header')
    metadata: InfoDict = {'version': f'{header[4]}.{header[5]}', 'machine_id': header[6], 'flags': header[7]}
    pages = []
    for tag, length in iter_chunks(source, size):
        if tag == b'Z80R':
            if length < 29:
                raise ValueError('Truncated ZX-State register chunk')
            registers = read_bounded(source, 29)
            metadata |= {'program_counter': le_int(registers, 22), 'stack_pointer': le_int(registers, 20)}
        elif tag == b'RAMP':
            if length < 3:
                raise ValueError('Truncated ZX-State RAM chunk')
            pages.append(read_bounded(source, 3)[2])
    metadata['ram_pages'] = tuple(sorted(pages))
    return metadata


def zxs(source: ROBinary, size: int) -> InfoDict:
    '''Read the RIFF SNAP header and identify machine-state and RAM chunks.'''
    header = read_bounded(source, 12)
    if header[:4] != b'RIFF' or header[8:] != b'SNAP' or le_int(header, 4, 4) != size - 8:
        raise ValueError('Invalid ZXS RIFF header')
    identifiers = tuple(tag.decode('ascii', errors='replace') for tag, _ in iter_chunks(source, size, aligned=True))
    if 'fmt ' not in identifiers:
        raise ValueError('ZXS snapshot is missing its format chunk')
    return {'chunks': identifiers}


def _aliases(suffix: str) -> frozenset[str]:
    return frozenset({f'zx-spectrum-{suffix}', f'spectrum-{suffix}'})


class _SpectrumImage(ValidatedImage, base=True):
    '''Apply the upstream hashes used by Spectrum software images.'''

    __slots__ = ()

    _allow_missing_signature = True

    def __init_subclass__(cls: type[_SpectrumImage], **kwargs: Any) -> None:
        super().__init_subclass__(ra_hash=RAFullMD5, lr_crc=LibRetroCRC, **kwargs)


def _convert_tape(source: ROM, target: Path, *, variant: str) -> None:
    '''Convert standard Spectrum tape blocks between TAP, SPC, STA and LTP.'''
    data = source['patched']
    original = source.META.id.removeprefix('sinclair-zx-spectrum-')
    with new_output(target) as output, preserve_stream_position(data):
        data.seek(0)
        for block in tap_blocks(data, data.size, original):
            length = len(block) if variant == 'tap' else len(block) - 2
            if length > 0xffff:
                raise ValueError('Spectrum tape block is too large for TAP')
            if variant == 'sta':
                if reduce(xor, block, 0):
                    raise ValueError('STA cannot preserve invalid tape parity')
                block = block[:-1]
            elif variant == 'spc':
                block = block[:-1] + bytes((block[-1] ^ block[0],))
            output.write(length.to_bytes(2, 'little'))
            output.write(block)


def _tape_converter(variant: str) -> ROMConverter:
    return ROMConverter({
        f'sinclair-zx-spectrum-{original}': partial(_convert_tape, variant=variant)
        for original in ('tap', 'spc', 'sta', 'ltp') if original != variant
    })


def _reorder_tracks(source: ROM, target: Path) -> None:
    '''Translate between alternating and sequential +D/DISCiPLE track order.'''
    data = source['patched']
    to_sequential = source.META.id == 'sinclair-zx-spectrum-mgt'
    with new_output(target) as output, preserve_stream_position(data):
        for index in range(160):
            if to_sequential:
                track = 2 * (index % 80) + index // 80
            else:
                track = 80 * (index % 2) + index // 2
            data.seek(track * 5120)
            output.write(read_bounded(data, 5120))


class SCL(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Beta 128 / TR-DOS Disk Image (SCL)',
    id='sinclair-zx-spectrum-scl',
    aliases=_aliases('scl'),
    file_extensions=frozenset({'.scl'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=('Floppy Disk',),
    file_size=FileSizeConstraint(minimum=13),
):
    '''Sinclair ZX Spectrum beta 128 / tr-dos disk image in SCL format.'''

    __slots__ = ()
    _reader = staticmethod(scl_info)
    _filesystem_reader = staticmethod(scl)
    _signatures = ((0, b'SINCLAIR'),)


class TRD(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Beta 128 / TR-DOS Disk Image (TRD)',
    id='sinclair-zx-spectrum-trd',
    aliases=_aliases('trd'),
    file_extensions=frozenset({'.trd'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=('Floppy Disk',),
    file_size=FileSizeConstraint(minimum=2304, maximum=655360),
    priority=PRIORITY_HEURISTIC,
):
    '''Sinclair ZX Spectrum beta 128 / tr-dos disk image in TRD format.'''

    __slots__ = ()
    _reader = staticmethod(trd_info)
    _filesystem_reader = staticmethod(trd)


class MGT(
    _SpectrumImage,
    name='Sinclair ZX Spectrum +D / DISCiPLE Disk Image (MGT)',
    id='sinclair-zx-spectrum-mgt',
    aliases=_aliases('mgt'),
    file_extensions=frozenset({'.mgt'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=819200, maximum=819200),
    priority=PRIORITY_EXTENSION,
    converter=ROMConverter({'sinclair-zx-spectrum-img': _reorder_tracks}),
):
    '''Sinclair ZX Spectrum +d / disciple disk image in MGT format.'''

    __slots__ = ()
    _reader = staticmethod(mgt_info)
    _filesystem_reader = staticmethod(mgt)
    _extension_only = True


class IMG(
    _SpectrumImage,
    name='Sinclair ZX Spectrum +D / DISCiPLE Disk Image (IMG)',
    id='sinclair-zx-spectrum-img',
    aliases=_aliases('img'),
    file_extensions=frozenset({'.img'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=819200, maximum=819200),
    priority=PRIORITY_EXTENSION,
    converter=ROMConverter({'sinclair-zx-spectrum-mgt': _reorder_tracks}),
):
    '''Sinclair ZX Spectrum +d / disciple disk image in IMG format.'''

    __slots__ = ()
    _reader = staticmethod(img_info)
    _filesystem_reader = staticmethod(partial(mgt, sequential=True))
    _extension_only = True


class OPD(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Opus Discovery Disk Image (OPD)',
    id='sinclair-zx-spectrum-opd',
    aliases=_aliases('opd'),
    file_extensions=frozenset({'.opd', '.opu'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=184320, maximum=368640),
    priority=PRIORITY_EXTENSION,
):
    '''Sinclair ZX Spectrum opus discovery disk image in OPD format.'''

    __slots__ = ()
    _reader = staticmethod(opd_info)
    _filesystem_reader = staticmethod(opus)
    _extension_only = True


class D40(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Didaktik Disk Image (D40)',
    id='sinclair-zx-spectrum-d40',
    aliases=_aliases('d40'),
    file_extensions=frozenset({'.d40'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=368640, maximum=368640),
    priority=PRIORITY_EXTENSION,
):
    '''Sinclair ZX Spectrum didaktik disk image in D40 format.'''

    __slots__ = ()
    _reader = staticmethod(d40_info)
    _filesystem_reader = staticmethod(mdos)
    _extension_only = True


class D80(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Didaktik Disk Image (D80)',
    id='sinclair-zx-spectrum-d80',
    aliases=_aliases('d80'),
    file_extensions=frozenset({'.d80'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=737280, maximum=737280),
    priority=PRIORITY_EXTENSION,
):
    '''Sinclair ZX Spectrum didaktik disk image in D80 format.'''

    __slots__ = ()
    _reader = staticmethod(d80_info)
    _filesystem_reader = staticmethod(mdos)
    _extension_only = True


class FDI(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Disk Image (FDI)',
    id='sinclair-zx-spectrum-fdi',
    aliases=_aliases('fdi'),
    file_extensions=frozenset({'.fdi'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=('Floppy Disk',),
    file_size=FileSizeConstraint(minimum=21),
):
    '''Sinclair ZX Spectrum disk image in FDI format.'''

    __slots__ = ()
    _reader = staticmethod(fdi_info)
    _filesystem_reader = staticmethod(fdi)
    _signatures = ((0, b'FDI'),)


class UDI(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Disk Image (UDI)',
    id='sinclair-zx-spectrum-udi',
    aliases=_aliases('udi'),
    file_extensions=frozenset({'.udi'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=('Floppy Disk',),
    file_size=FileSizeConstraint(minimum=23),
):
    '''Sinclair ZX Spectrum disk image in UDI format.'''

    __slots__ = ()
    _reader = staticmethod(udi_info)
    _filesystem_reader = staticmethod(udi)
    _signatures = ((0, b'UDI!'),)


class SAD(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Disk Image (SAD)',
    id='sinclair-zx-spectrum-sad',
    aliases=_aliases('sad'),
    file_extensions=frozenset({'.sad'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=86),
):
    '''Sinclair ZX Spectrum disk image in SAD format.'''

    __slots__ = ()
    _reader = staticmethod(sad_info)
    _filesystem_reader = staticmethod(sad)
    _signatures = ((0, SAD_MAGIC),)


def _image_to_td0(rom: ROM, *, cylinders: int, sectors: int, sequential: bool = False) -> TD0Disk:
    return td0_from_image(rom['patched'], cylinders=cylinders, sides=2, sectors=sectors, sector_size=512, sequential=sequential)


def _fdi_to_td0(rom: ROM) -> TD0Disk:
    return td0_from_fdi(rom['patched'])


def _trd_to_td0(rom: ROM) -> TD0Disk:
    source = rom['patched']
    tracks, sides = _TRD_GEOMETRY[_at(source, 0x8e3, 1)[0]]
    # TR-DOS records side 0 in the IDs of all sectors.
    return td0_from_image(source, cylinders=tracks, sides=sides, sectors=16, sector_size=256, record_side=False)


def _opd_to_td0(rom: ROM) -> TD0Disk:
    source = rom['patched']
    return td0_from_image(
        source, cylinders=40, sides=source.size // 184320, sectors=18, sector_size=256, first=0, sequential=True,
    )


def _sad_to_td0(rom: ROM) -> TD0Disk:
    source = rom['patched']
    sides, tracks, sectors, units = _at(source, 18, 4)
    if sides > 2 or units not in (2, 4, 8, 16):
        raise ValueError('TeleDisk images cannot represent the geometry of the SAD image')
    return td0_from_image(
        source, cylinders=tracks, sides=sides, sectors=sectors, sector_size=units * 64, offset=22, sequential=True,
    )


def _udi_to_td0(rom: ROM) -> TD0Disk:
    tracks = []
    for cylinder, side, track, clocks, _offset in _udi_tracks(rom['patched']):
        marks = [
            match.end() for match in re.finditer(b'\xa1\xa1\xa1', track)
            if all(clocks[index // 8] & (1 << (index % 8)) for index in range(*match.span()))
        ]
        tracks.append(td0_track_from_mfm(
            cylinder, side, decode_mfm_sectors(marks, track_reader(track)),
        ))
    return td0_from_mfm_tracks(tracks, sides=1 + max(track.head for track in tracks))


def _mfm_to_td0(rom: ROM) -> TD0Disk:
    return td0_from_mfm(rom['patched'])


class TD0(
    _SpectrumImage,
    name='Sinclair ZX Spectrum TeleDisk Disk Image (TD0)',
    id='sinclair-zx-spectrum-td0',
    aliases=_aliases('td0'),
    file_extensions=frozenset({'.td0'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=('Floppy Disk',),
    file_size=FileSizeConstraint(minimum=13),
    converter=td0_converter({
        'sinclair-zx-spectrum-d40': partial(_image_to_td0, cylinders=40, sectors=9),
        'sinclair-zx-spectrum-d80': partial(_image_to_td0, cylinders=80, sectors=9),
        'sinclair-zx-spectrum-fdi': _fdi_to_td0,
        'sinclair-zx-spectrum-img': partial(_image_to_td0, cylinders=80, sectors=10, sequential=True),
        'sinclair-zx-spectrum-mfm': _mfm_to_td0,
        'sinclair-zx-spectrum-mgt': partial(_image_to_td0, cylinders=80, sectors=10),
        'sinclair-zx-spectrum-opd': _opd_to_td0,
        'sinclair-zx-spectrum-sad': _sad_to_td0,
        'sinclair-zx-spectrum-trd': _trd_to_td0,
        'sinclair-zx-spectrum-udi': _udi_to_td0,
    }, td0),
):
    '''Sinclair ZX Spectrum teledisk disk image in TD0 format.'''

    __slots__ = ()
    _reader = staticmethod(td0_info)
    _filesystem_reader = staticmethod(td0)
    _signatures = ((0, b'TD'), (0, b'td'))

    @classmethod
    def _match_image(cls: type[TD0], source: ROBinary, size: int) -> bool:
        td0_info(source, size)
        try:
            td0(source)
        except ValueError:
            return False
        return True


class MFM(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Floppy Disk Image (HxC MFM)',
    id='sinclair-zx-spectrum-mfm',
    aliases=_aliases('mfm'),
    file_extensions=frozenset({'.mfm'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=('Floppy Disk',),
    file_size=FileSizeConstraint(minimum=MFM_HEADER_SIZE),
):
    '''Sinclair ZX Spectrum floppy disk image in HxC MFM format.'''

    __slots__ = ()
    _reader = staticmethod(mfm_info)
    _filesystem_reader = staticmethod(mfm)
    _signatures = ((0, b'HXCMFM\x00'),)

    @classmethod
    def _match_image(cls: type[MFM], source: ROBinary, size: int) -> bool:
        mfm_info(source, size)
        try:
            mfm(source)
        except ValueError:
            return False
        return True


class HDF(
    _SpectrumImage,
    name='Sinclair ZX Spectrum IDE Hard Disk Image (HDF)',
    id='sinclair-zx-spectrum-hdf',
    aliases=_aliases('hdf'),
    file_extensions=frozenset({'.hdf'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.HARD_DISK,),
    file_size=FileSizeConstraint(minimum=128),
):
    '''Sinclair ZX Spectrum ide hard disk image in HDF format.'''

    __slots__ = ()
    _reader = staticmethod(hdf_info)
    _filesystem_reader = staticmethod(hdf)
    _signatures = ((0, HDF_MAGIC),)


class MDR(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Microdrive Cartridge Image (MDR)',
    id='sinclair-zx-spectrum-mdr',
    aliases=_aliases('mdr'),
    file_extensions=frozenset({'.mdr'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=('Microdrive Cartridge',),
    file_size=FileSizeConstraint(minimum=5430, maximum=137924),
    priority=PRIORITY_EXTENSION,
):
    '''Sinclair ZX Spectrum microdrive cartridge image in MDR format.'''

    __slots__ = ()
    _reader = staticmethod(mdr_info)
    _filesystem_reader = staticmethod(mdr)
    _extension_only = True


class TAP(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (TAP)',
    id='sinclair-zx-spectrum-tap',
    aliases=_aliases('tap'),
    file_extensions=frozenset({'.tap'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=4),
    priority=PRIORITY_HEURISTIC,
    converter=_tape_converter('tap'),
):
    '''Sinclair ZX Spectrum cassette image in TAP format.'''

    __slots__ = ()
    _reader = staticmethod(tap)


class WarajevoTAP(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (Warajevo TAP)',
    id='sinclair-zx-spectrum-warajevo-tap',
    aliases=_aliases('warajevo-tap'),
    file_extensions=frozenset({'.tap'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=12),
):
    '''Sinclair ZX Spectrum cassette image in WarajevoTAP format.'''

    __slots__ = ()
    _reader = staticmethod(warajevo)
    _signatures = ((8, b'\xff' * 4),)


class TZX(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (TZX)',
    id='sinclair-zx-spectrum-tzx',
    aliases=_aliases('tzx'),
    file_extensions=frozenset({'.tzx'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=10),
):
    '''Sinclair ZX Spectrum cassette image in TZX format.'''

    __slots__ = ()
    _reader = staticmethod(tzx)
    _signatures = ((0, TZX_MAGIC),)


    @classmethod
    def _match_image(cls: type[TZX], source: ROBinary, size: int) -> bool:
        return inspect_tzx(source, size)[1]


class PZX(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (PZX)',
    id='sinclair-zx-spectrum-pzx',
    aliases=_aliases('pzx'),
    file_extensions=frozenset({'.pzx'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=10),
):
    '''Sinclair ZX Spectrum cassette image in PZX format.'''

    __slots__ = ()
    _reader = staticmethod(pzx)
    _signatures = ((0, b'PZXT'),)


class CSW(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (CSW)',
    id='sinclair-zx-spectrum-csw',
    aliases=_aliases('csw'),
    file_extensions=frozenset({'.csw'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=32),
):
    '''Sinclair ZX Spectrum cassette image in CSW format.'''

    __slots__ = ()
    _reader = staticmethod(csw)
    _signatures = ((0, CSW_MAGIC),)

    @classmethod
    def _match_image(cls: type[CSW], source: ROBinary, size: int) -> bool:
        return inspect_csw(source, size)[1]


class SPC(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (SPC)',
    id='sinclair-zx-spectrum-spc',
    aliases=_aliases('spc'),
    file_extensions=frozenset({'.spc'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=4),
    priority=PRIORITY_HEURISTIC,
    converter=_tape_converter('spc'),
):
    '''Sinclair ZX Spectrum cassette image in SPC format.'''

    __slots__ = ()
    _reader = staticmethod(spc)


class STA(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (STA)',
    id='sinclair-zx-spectrum-sta',
    aliases=_aliases('sta'),
    file_extensions=frozenset({'.sta'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=3),
    priority=PRIORITY_HEURISTIC,
    converter=_tape_converter('sta'),
):
    '''Sinclair ZX Spectrum cassette image in STA format.'''

    __slots__ = ()
    _reader = staticmethod(sta)


class LTP(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (LTP)',
    id='sinclair-zx-spectrum-ltp',
    aliases=_aliases('ltp'),
    file_extensions=frozenset({'.ltp'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=4),
    priority=PRIORITY_HEURISTIC,
    converter=_tape_converter('ltp'),
):
    '''Sinclair ZX Spectrum cassette image in LTP format.'''

    __slots__ = ()
    _reader = staticmethod(ltp)


class Z80Em(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Cassette Image (Z80Em)',
    id='sinclair-zx-spectrum-z80em-tap',
    aliases=_aliases('z80em-tap'),
    file_extensions=frozenset({'.raw'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=64),
):
    '''Sinclair ZX Spectrum cassette image in Z80Em format.'''

    __slots__ = ()
    _reader = staticmethod(z80em)
    _signatures = ((0, Z80EM_MAGIC),)


class SNA(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Snapshot (SNA)',
    id='sinclair-zx-spectrum-sna',
    aliases=_aliases('sna'),
    file_extensions=frozenset({'.sna'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=49179, maximum=147487),
    priority=PRIORITY_HEURISTIC,
):
    '''Sinclair ZX Spectrum snapshot in SNA format.'''

    __slots__ = ()
    _reader = staticmethod(sna)


class Z80(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Snapshot (Z80)',
    id='sinclair-zx-spectrum-z80',
    aliases=_aliases('z80'),
    file_extensions=frozenset({'.z80'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=36),
    priority=PRIORITY_HEURISTIC,
):
    '''Sinclair ZX Spectrum snapshot in Z80 format.'''

    __slots__ = ()
    _reader = staticmethod(z80)


class SZX(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Snapshot (SZX)',
    id='sinclair-zx-spectrum-szx',
    aliases=_aliases('szx'),
    file_extensions=frozenset({'.szx'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=8),
):
    '''Sinclair ZX Spectrum snapshot in SZX format.'''

    __slots__ = ()
    _reader = staticmethod(szx)
    _signatures = ((0, b'ZXST'),)


class SLT(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Multi-Load Snapshot (SLT)',
    id='sinclair-zx-spectrum-slt',
    aliases=_aliases('slt'),
    file_extensions=frozenset({'.slt', '.z80'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=67),
    priority=PRIORITY_HEURISTIC,
):
    '''Sinclair ZX Spectrum multi-load snapshot in SLT format.'''

    __slots__ = ()
    _reader = staticmethod(slt)


class SP(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Snapshot (SP)',
    id='sinclair-zx-spectrum-sp',
    aliases=_aliases('sp'),
    file_extensions=frozenset({'.sp'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=39, maximum=49190),
):
    '''Sinclair ZX Spectrum snapshot in SP format.'''

    __slots__ = ()
    _reader = staticmethod(sp)
    _signatures = ((0, b'SP'),)


class SNP(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Snapshot (SNP)',
    id='sinclair-zx-spectrum-snp',
    aliases=_aliases('snp'),
    file_extensions=frozenset({'.snp'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=49183, maximum=49183),
    priority=PRIORITY_HEURISTIC,
):
    '''Sinclair ZX Spectrum snapshot in SNP format.'''

    __slots__ = ()
    _reader = staticmethod(snp)


class ZXS(
    _SpectrumImage,
    name='Sinclair ZX Spectrum Snapshot (ZXS)',
    id='sinclair-zx-spectrum-zxs',
    aliases=_aliases('zxs'),
    file_extensions=frozenset({'.zxs'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=20),
):
    '''Sinclair ZX Spectrum snapshot in ZXS format.'''

    __slots__ = ()
    _reader = staticmethod(zxs)
    _signatures = ((8, b'SNAP'),)


class SCR(
    FlatROM,
    name='Sinclair ZX Spectrum Screen Dump (SCR)',
    id='sinclair-zx-spectrum-scr',
    aliases=_aliases('scr'),
    file_extensions=frozenset({'.scr'}),
    platform=Platform.SINCLAIR_ZX_SPECTRUM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=6912, maximum=6912),
    priority=PRIORITY_EXTENSION,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Sinclair ZX Spectrum screen bitmap and colour attributes.'''

    __slots__ = ()


FORMATS: Final = (
    SCR,
    SCL,
    TRD,
    MGT,
    IMG,
    OPD,
    D40,
    D80,
    FDI,
    UDI,
    SAD,
    TD0,
    MFM,
    HDF,
    MDR,
    TAP,
    WarajevoTAP,
    TZX,
    PZX,
    CSW,
    SPC,
    STA,
    LTP,
    Z80Em,
    SNA,
    Z80,
    SZX,
    SLT,
    SP,
    SNP,
    ZXS,
)
