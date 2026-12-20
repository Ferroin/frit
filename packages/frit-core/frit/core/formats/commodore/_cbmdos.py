# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only access to Commodore DOS filesystems on sector images.

   This follows the D64, D71, D81, D80, and D82 chapters of the VICE file
   formats specification. A disk is a sequence of 256-byte sectors grouped
   into tracks numbered from 1, whose sector counts depend on the drive. The
   header sector holds the disk name, ID, and DOS type, and the directory is a
   chain of sectors holding eight 32-byte entries each. Files are chains of
   sectors whose first two bytes link to the next sector, or for the last
   sector hold 0 and the index of its last used byte. Native partitions of
   CMD drives also hold subdirectories, whose directory entries have type 6
   and link to a header sector laid out like the header of the partition,
   which links in turn to the directory of the subdirectory.'''

import re

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ...rom.base import ROMFSImage
from ...rom.fs._filesystem import _Directory, _Extent, _FilesystemFile, _Stream

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import ClassVar, Final, Self

    from ...rom.base import ROMFSDir, ROMFSFile
    from ...types.file import ROBinary

SECTOR_SIZE: Final = 0x100

#: Names of the file types in the low bits of the directory entry type byte. Type 5 is a 1581 partition.
FILE_TYPES: Final = ('DEL', 'SEQ', 'PRG', 'USR', 'REL', 'CBM')

#: Type of the directory entries of subdirectories in native partitions of CMD drives.
DIR_TYPE: Final = 6

#: Name of the drive of the native partitions of CMD drives, the only disks with subdirectories.
NATIVE_DRIVE: Final = 'CMD native'

_ENTRY_SIZE: Final = 0x20
_NAME_SIZE: Final = 0x10
_PAD: Final = 0xa0
_DOS_TYPE: Final = re.compile(rb'[0-9][A-Z]')


def _zones(*zones: tuple[int, int]) -> tuple[int, ...]:
    '''Expand (track count, sectors per track) zones into the sector counts of each track.'''
    return tuple(sectors for count, sectors in zones for _ in range(count))


@dataclass(frozen=True, slots=True, kw_only=True)
class Geometry:
    '''Layout of a Commodore DOS disk.

       `tracks` holds the number of sectors of each track starting with
       track 1. `header` is the track and sector holding the disk name, ID,
       and DOS type at the given offsets, and `directory` the first sector of
       the directory.'''
    drive: str
    tracks: tuple[int, ...]
    header: tuple[int, int]
    name_offset: int
    id_offset: int
    dos_type_offset: int
    directory: tuple[int, int]
    _starts: tuple[int, ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self: Self) -> None:
        starts = [0]
        for sectors in self.tracks:
            starts.append(starts[-1] + sectors)
        object.__setattr__(self, '_starts', tuple(starts))

    @property
    def sectors(self: Self) -> int:
        '''Total number of sectors on the disk.'''
        return self._starts[-1]

    @property
    def size(self: Self) -> int:
        '''Size of the sector data of the disk in bytes.'''
        return self.sectors * SECTOR_SIZE

    def valid(self: Self, track: int, sector: int) -> bool:
        '''Return whether the track and sector exist on the disk.'''
        return 1 <= track <= len(self.tracks) and 0 <= sector < self.tracks[track - 1]

    def index(self: Self, track: int, sector: int) -> int:
        '''Return the linear index of a sector, raising ValueError for sectors not on the disk.'''
        if not self.valid(track, sector):
            raise ValueError(f'Track {track} sector {sector} is not on a {self.drive} disk')
        return self._starts[track - 1] + sector

    def offset(self: Self, track: int, sector: int) -> int:
        '''Return the byte offset of a sector in the sector data.'''
        return self.index(track, sector) * SECTOR_SIZE


_D64_ZONES: Final = ((17, 21), (7, 19), (6, 18), (5, 17))
_D80_ZONES: Final = ((39, 29), (14, 27), (11, 25), (13, 23))


def _1541(tracks: int) -> Geometry:
    return Geometry(
        drive='1541', tracks=_zones(*_D64_ZONES, (tracks - 35, 17)), header=(18, 0),
        name_offset=0x90, id_offset=0xa2, dos_type_offset=0xa5, directory=(18, 1),
    )


#: Geometry of 35, 40, and 42 track 1541 disks.
D64_35: Final = _1541(35)
D64_40: Final = _1541(40)
D64_42: Final = _1541(42)

#: Geometry of double-sided 1571 disks.
D71: Final = Geometry(
    drive='1571', tracks=_zones(*_D64_ZONES, *_D64_ZONES), header=(18, 0),
    name_offset=0x90, id_offset=0xa2, dos_type_offset=0xa5, directory=(18, 1),
)

def _1581(tracks: int) -> Geometry:
    return Geometry(
        drive='1581', tracks=_zones((tracks, 40)), header=(40, 0),
        name_offset=0x04, id_offset=0x16, dos_type_offset=0x19, directory=(40, 3),
    )


#: Geometry of standard 80 track 1581 disks, and of the extended 81, 82, and 83 track disks supported by VICE.
D81: Final = _1581(80)
D81_81: Final = _1581(81)
D81_82: Final = _1581(82)
D81_83: Final = _1581(83)

#: Geometry of single-sided 8050 disks.
D80: Final = Geometry(
    drive='8050', tracks=_zones(*_D80_ZONES), header=(39, 0),
    name_offset=0x06, id_offset=0x18, dos_type_offset=0x1b, directory=(39, 1),
)

#: Geometry of double-sided 8250 and SFD-1001 disks.
D82: Final = Geometry(
    drive='8250', tracks=_zones(*_D80_ZONES, *_D80_ZONES), header=(39, 0),
    name_offset=0x06, id_offset=0x18, dos_type_offset=0x1b, directory=(39, 1),
)


def name(raw: bytes) -> str:
    '''Turn a PETSCII name padded with $A0 into a path component, escaping bytes that cannot be used literally.'''
    raw = raw.split(bytes((_PAD,)), 1)[0]
    text = ''.join(chr(byte) if 32 <= byte < 127 and byte not in (37, 47, 92) else f'%{byte:02X}' for byte in raw)
    return text.replace('.', '%2E') if text in ('.', '..') else text


def _read(source: ROBinary, offset: int, size: int) -> bytes:
    source.seek(offset)
    data = source.read(size)
    if len(data) != size:
        raise ValueError('Truncated Commodore DOS image')
    return data


def _chain(source: ROBinary, base: int, geometry: Geometry, track: int, sector: int) -> Iterator[tuple[int, bytes]]:
    '''Follow a sector chain, yielding the offset and contents of each sector.

       Raises ValueError for links to sectors not on the disk and for loops.'''
    seen: set[int] = set()
    while True:
        index = geometry.index(track, sector)
        if index in seen:
            raise ValueError(f'Sector chain loops back to track {track} sector {sector}')
        seen.add(index)
        offset = base + index * SECTOR_SIZE
        data = _read(source, offset, SECTOR_SIZE)
        yield offset, data
        if not data[0]:
            return
        track, sector = data[0], data[1]


def _file_extents(source: ROBinary, base: int, geometry: Geometry, track: int, sector: int) -> tuple[_Extent, ...]:
    '''Return the extents of the data of a file stored as a sector chain.'''
    extents = []
    for offset, data in _chain(source, base, geometry, track, sector):
        used = SECTOR_SIZE - 2 if data[0] else max(0, data[1] - 1)
        if used:
            extents.append(_Extent(start=offset + 2, size=used))
    return tuple(extents)


def _directory(source: ROBinary, base: int, geometry: Geometry, first: tuple[int, int] | None = None) -> Iterator[bytes]:
    '''Yield the 32-byte entries of the directory starting at sector `first`, or the root directory by default.

       Raises ValueError if the chain of the directory is broken.'''
    for _offset, data in _chain(source, base, geometry, *(first or geometry.directory)):
        for start in range(0, SECTOR_SIZE, _ENTRY_SIZE):
            yield data[start:start + _ENTRY_SIZE]


def probe(source: ROBinary, geometry: Geometry, base: int = 0) -> bool:
    '''Return whether the image holds a Commodore DOS header with a plausible DOS type and a complete directory chain.'''
    try:
        header = _read(source, base + geometry.offset(*geometry.header), SECTOR_SIZE)
        if not _DOS_TYPE.fullmatch(header[geometry.dos_type_offset:geometry.dos_type_offset + 2]):
            return False
        for _entry in _directory(source, base, geometry):
            pass
    except ValueError:
        return False
    return True


def header_info(source: ROBinary, geometry: Geometry, base: int = 0) -> dict[str, str]:
    '''Return the disk name, ID, and DOS type from the header sector.'''
    header = _read(source, base + geometry.offset(*geometry.header), SECTOR_SIZE)
    return {
        'disk_name': name(header[geometry.name_offset:geometry.name_offset + _NAME_SIZE]),
        'disk_id': header[geometry.id_offset:geometry.id_offset + 2].decode('latin-1'),
        'dos_type': header[geometry.dos_type_offset:geometry.dos_type_offset + 2].decode('latin-1'),
    }


class _CBMFile(_FilesystemFile['CBMDOSImage']):
    __slots__ = ()

    def __init__(
        self: Self,
        source: ROBinary,
        image: CBMDOSImage,
        extents: tuple[_Extent, ...],
        filename: str,
        metadata: Mapping[str, object],
    ) -> None:
        super().__init__(source, image, extents, filename)
        self._stat_metadata.update(metadata)


type _Child = tuple[str, dict[str, object], tuple[_Extent, ...] | dict[str, ROMFSDir | ROMFSFile]]


class CBMDOSImage(_Stream, ROMFSImage):
    '''A Commodore DOS filesystem on sector data starting at `base` in `source`.

       Each directory entry that is in use becomes a file named after the
       entry with its file type as the extension. Subdirectories of native
       partitions of CMD drives become directories named after their entries.
       Files whose sector chains are broken and subdirectories whose header or
       directory chain is broken or loops back to a directory above them are
       left out.'''
    __slots__ = ('_children', '_geometry', '_info')
    FORMAT: ClassVar[str] = 'Commodore DOS'

    def __init__(self: Self, source: ROBinary, geometry: Geometry, base: int = 0) -> None:
        super().__init__(source, (_Extent(start=base, size=geometry.size),), '')
        self._geometry = geometry
        with self._source_lock:
            info = header_info(source, geometry, base)
            root = {geometry.index(*geometry.header)}
            children = self._build(source, base, tuple(_directory(source, base, geometry)), root)
        self._info = {'filesystem': f'CBM DOS ({geometry.drive})', **info}
        self._name = info['disk_name']
        self._stat_metadata.update(self._info)
        self._children = frozendict(children)

    def _build(
        self: Self,
        source: ROBinary,
        base: int,
        entries: tuple[bytes, ...],
        headers: frozenset[int] | set[int],
    ) -> dict[str, ROMFSDir | ROMFSFile]:
        '''Build the children of a directory from its entries.

           `headers` holds the indexes of the header sectors of the directory
           and those above it, which subdirectories must not link back to.'''
        children: dict[str, ROMFSDir | ROMFSFile] = {}
        for entry in entries:
            if not (child := self._entry(source, base, entry, headers)):
                continue
            stem, metadata, contents = child
            filename = stem
            suffix = 2
            while filename in children:
                filename = f'{stem}~{suffix}'
                suffix += 1
            if isinstance(contents, dict):
                directory = _Directory(self, iter(contents.items()), filename)
                directory._stat_metadata.update(metadata)
                children[filename] = directory
            else:
                children[filename] = _CBMFile(source, self, contents, filename, metadata)
        return children

    def _entry(self: Self, source: ROBinary, base: int, entry: bytes, headers: frozenset[int] | set[int]) -> _Child | None:
        kind = entry[2]
        if not kind:
            return None
        track, sector = entry[3], entry[4]
        blocks = int.from_bytes(entry[0x1e:0x20], 'little')
        metadata: dict[str, object] = {
            'closed': bool(kind & 0x80),
            'locked': bool(kind & 0x40),
            'blocks': blocks,
        }
        stem = name(entry[5:5 + _NAME_SIZE])
        if kind & 0x07 == DIR_TYPE and self._geometry.drive == NATIVE_DRIVE:
            children = self._subdirectory(source, base, track, sector, headers)
            return None if children is None else (stem, {'file_type': 'DIR', **metadata}, children)
        type_name = FILE_TYPES[kind & 0x07] if kind & 0x07 < len(FILE_TYPES) else f'{kind & 0x0f:X}'
        try:
            if type_name == 'CBM':
                # 1581 partitions are contiguous runs of sectors rather than chains.
                start = self._geometry.index(track, sector)
                if start + blocks > self._geometry.sectors:
                    return None
                extents: tuple[_Extent, ...] = (_Extent(start=base + start * SECTOR_SIZE, size=blocks * SECTOR_SIZE),)
            else:
                extents = _file_extents(source, base, self._geometry, track, sector)
        except ValueError:
            return None
        metadata = {'file_type': type_name, **metadata}
        if type_name == 'REL':
            metadata['record_length'] = entry[0x17]
        return f'{stem}.{type_name.lower()}', metadata, extents

    def _subdirectory(
        self: Self,
        source: ROBinary,
        base: int,
        track: int,
        sector: int,
        headers: frozenset[int] | set[int],
    ) -> dict[str, ROMFSDir | ROMFSFile] | None:
        '''Build the children of the subdirectory whose header is at `track` and `sector`, or return None if it is broken.'''
        try:
            index = self._geometry.index(track, sector)
            if index in headers:
                return None
            header = _read(source, base + index * SECTOR_SIZE, SECTOR_SIZE)
            entries = tuple(_directory(source, base, self._geometry, (header[0], header[1])))
        except ValueError:
            return None
        return self._build(source, base, entries, frozenset((*headers, index)))

    @property
    def disk_info(self: Self) -> Mapping[str, str]:
        '''The filesystem name and the disk name, ID, and DOS type from the header sector.'''
        return frozendict(self._info)

    @property
    def geometry(self: Self) -> Geometry:
        '''The layout of the disk.'''
        return self._geometry

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children
