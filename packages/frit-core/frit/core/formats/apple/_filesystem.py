# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only Apple DOS and ProDOS filesystems for Apple II disk images.

   DOS13Image and DOS33Image read streams of 256-byte sectors in DOS order.
   ProDOSImage reads a stream of 512-byte blocks in ProDOS order. `reorder()`
   presents a 16-sector 5.25-inch disk image in one order as a stream in the other.

   Malformed structures raise ValueError when they are visited. Loops in chains
   of catalog sectors, track/sector lists, and directory blocks are detected.

   Apple DOS files are exposed as the whole sectors listed in their track/sector
   lists, including the length or address prefixes that DOS stores in them, as
   DOS does not record the length of a file. Unallocated sectors in sparse files
   read as zeros. Catalog scanning stops at the first entry that was never used.

   ProDOS files are truncated to their end of file, and sparse blocks read as
   zeros. Only the data fork of extended (forked) files is exposed. Pascal areas
   are exposed as files holding all of their blocks. GS/OS lowercase flags are
   applied to file and volume names.'''

from typing import TYPE_CHECKING

from ...rom.base import ROMFSDir, ROMFSFile, ROMFSImage
from ...rom.fs._filesystem import _Children, _Directory, _Extent, _FilesystemFile, _Stream
lazy from ...rom.fs._timestamps import prodos_timestamps

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from typing import ClassVar, Final, Self

    from ...types.file import ROBinary

SECTOR_SIZE: Final = 0x100
BLOCK_SIZE: Final = 0x200
SECTORS_13: Final = 13
SECTORS: Final = 16
TRACK_SIZE: Final = SECTORS * SECTOR_SIZE

# DOS 3.3 logical sector holding each 256-byte half of the ProDOS blocks of a track,
# in ProDOS order. The mapping is its own inverse.
_PRODOS_TO_DOS: Final = (0x0, 0xe, 0xd, 0xc, 0xb, 0xa, 0x9, 0x8, 0x7, 0x6, 0x5, 0x4, 0x3, 0x2, 0x1, 0xf)

_VTOC_TRACK: Final = 0x11
_TS_PAIRS: Final = 0x7a
_CATALOG_ENTRIES: Final = 7
_CATALOG_ENTRY_SIZE: Final = 0x23

_DOS_FILE_TYPES: Final = (
    (0x40, 'B'),
    (0x20, 'A'),
    (0x10, 'R'),
    (0x08, 'S'),
    (0x04, 'B'),
    (0x02, 'A'),
    (0x01, 'I'),
)

_VOLUME_KEY_BLOCK: Final = 2
_ENTRY_LENGTH: Final = 0x27
_ENTRIES_PER_BLOCK: Final = 0x0d
_PRODOS_NAME_CHARACTERS: Final = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.')

_SEEDLING: Final = 1
_SAPLING: Final = 2
_TREE: Final = 3
_PASCAL: Final = 4
_EXTENDED: Final = 5
_SUBDIRECTORY: Final = 0xd
_SUBDIRECTORY_HEADER: Final = 0xe
_VOLUME_HEADER: Final = 0xf


def reorder(source: ROBinary, size: int, name: str = '') -> _Stream:
    '''Present a DOS-order image in ProDOS order, or a ProDOS-order image in DOS order.

       `size` must be a whole number of 16-sector tracks.'''
    if size % TRACK_SIZE:
        raise ValueError('Image is not a whole number of 16-sector tracks')
    extents = tuple(
        _Extent(start=track + _PRODOS_TO_DOS[sector] * SECTOR_SIZE, size=SECTOR_SIZE)
        for track in range(0, size, TRACK_SIZE)
        for sector in range(SECTORS)
    )
    return _Stream(source, extents, name)


def _stream_size(source: ROBinary) -> int:
    return source.seek(0, 2)


def dos33_catalog_sectors(source: ROBinary) -> int:
    '''Count the sectors of the DOS 3.3 catalog chain of a DOS-order stream, or return 0 if it is invalid.

       The VTOC and the first catalog sector lie at the same positions in DOS and
       ProDOS order, so the length of the rest of the chain is what distinguishes
       the two orders of a disk.'''
    try:
        return DOS33Image(source).catalog_sector_count()
    except ValueError:
        return 0


def probe_prodos(source: ROBinary) -> bool:
    '''Check whether a ProDOS-order stream holds a valid ProDOS volume directory header.'''
    try:
        ProDOSImage(source)
    except ValueError:
        return False
    return True


class DOS33File(_FilesystemFile['DOSImage']):
    '''A file in an Apple DOS filesystem.'''
    __slots__ = ('_file_type', '_locked')

    FORMAT: ClassVar[str] = 'Apple DOS'

    def __init__(self: Self, image: DOSImage, extents: tuple[_Extent, ...], name: str, flags: int) -> None:
        super().__init__(image._source, image, extents, name)
        self._locked = bool(flags & 0x80)
        self._file_type = next((t for bit, t in _DOS_FILE_TYPES if flags & bit), 'T')
        self._stat_metadata.update(file_type=self.file_type, locked=self.locked)

    @property
    def file_type(self: Self) -> str:
        '''The Apple DOS file type letter: T, I, A, B, S, or R.'''
        return self._file_type

    @property
    def locked(self: Self) -> bool:
        '''Whether the file is locked.'''
        return self._locked


class DOSImage(_Stream, ROMFSImage):
    '''An Apple DOS filesystem over a DOS-order stream of 256-byte sectors.

       Raises ValueError if the stream does not hold a valid VTOC on track 17, sector 0.'''
    __slots__ = ('_tracks', '_volume', '_release', '_catalog', '_children_map')

    FORMAT: ClassVar[str] = 'Apple DOS'
    _SECTORS_PER_TRACK: ClassVar[int]

    def __init__(self: Self, source: ROBinary) -> None:
        size = _stream_size(source)
        super().__init__(source, (_Extent(start=0, size=size),), '')
        track_size = self._SECTORS_PER_TRACK * SECTOR_SIZE
        if size < (_VTOC_TRACK + 1) * track_size:
            raise ValueError(f'Image too small for a {self.FORMAT} VTOC')
        vtoc = self._at(self._sector_offset(_VTOC_TRACK, 0), SECTOR_SIZE)
        self._tracks = vtoc[0x34]
        if (
            vtoc[0x27] != _TS_PAIRS or vtoc[0x35] != self._SECTORS_PER_TRACK
            or int.from_bytes(vtoc[0x36:0x38], 'little') != SECTOR_SIZE
            or not _VTOC_TRACK < self._tracks <= size // track_size
        ):
            raise ValueError(f'Invalid {self.FORMAT} VTOC')
        self._catalog = (vtoc[1], vtoc[2])
        self._check(*self._catalog)
        if not self._catalog[0]:
            raise ValueError(f'Invalid {self.FORMAT} catalog location')
        self._release = vtoc[3]
        self._volume = vtoc[6]
        self._children_map = _Children(self._entries())

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map

    @property
    def volume(self: Self) -> int:
        '''The volume number recorded in the VTOC.'''
        return self._volume

    @property
    def release(self: Self) -> int:
        '''The DOS release number recorded in the VTOC.'''
        return self._release

    @property
    def tracks(self: Self) -> int:
        '''The number of tracks recorded in the VTOC.'''
        return self._tracks

    def _check(self: Self, track: int, sector: int) -> None:
        if track >= self._tracks or sector >= self._SECTORS_PER_TRACK:
            raise ValueError(f'{self.FORMAT} sector outside image')

    def _sector_offset(self: Self, track: int, sector: int) -> int:
        return (track * self._SECTORS_PER_TRACK + sector) * SECTOR_SIZE

    def _sector(self: Self, track: int, sector: int) -> bytes:
        self._check(track, sector)
        return self._at(self._sector_offset(track, sector), SECTOR_SIZE)

    def _chain(self: Self, track: int, sector: int) -> Iterator[bytes]:
        '''Follow a chain of sectors linked by the track and sector numbers at offsets 1 and 2.'''
        seen: set[tuple[int, int]] = set()
        while track:
            if (track, sector) in seen:
                raise ValueError(f'{self.FORMAT} sector chain loops')
            seen.add((track, sector))
            data = self._sector(track, sector)
            yield data
            track, sector = data[1], data[2]

    def catalog_sector_count(self: Self) -> int:
        '''Count the catalog sectors, raising ValueError if a link is invalid.'''
        return sum(1 for _ in self._chain(*self._catalog))

    def _entries(self: Self) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        for catalog in self._chain(*self._catalog):
            for index in range(_CATALOG_ENTRIES):
                entry = catalog[0xb + index * _CATALOG_ENTRY_SIZE:0xb + (index + 1) * _CATALOG_ENTRY_SIZE]
                if not entry[0]:
                    return
                if entry[0] == 0xff:
                    continue
                name = bytes(c & 0x7f for c in entry[3:0x21]).decode('ascii').rstrip(' ')
                yield name, DOS33File(self, self._file_extents(entry[0], entry[1]), name, entry[2])

    def _file_extents(self: Self, track: int, sector: int) -> tuple[_Extent, ...]:
        pairs: list[tuple[int, int]] = []
        for ts_list in self._chain(track, sector):
            pairs.extend((ts_list[i], ts_list[i + 1]) for i in range(0xc, 0xc + _TS_PAIRS * 2, 2))
        while pairs and pairs[-1] == (0, 0):
            pairs.pop()
        extents = []
        for pair in pairs:
            if pair == (0, 0):
                extents.append(_Extent(start=None, size=SECTOR_SIZE))
            else:
                self._check(*pair)
                extents.append(_Extent(start=self._sector_offset(*pair), size=SECTOR_SIZE))
        return tuple(extents)


class DOS13Image(DOSImage):
    '''A 13-sector Apple DOS filesystem.'''
    __slots__ = ()

    FORMAT: ClassVar[str] = '13-sector Apple DOS'
    _SECTORS_PER_TRACK: ClassVar[int] = SECTORS_13


class DOS33Image(DOSImage):
    '''A 16-sector DOS 3.3 filesystem.'''
    __slots__ = ()

    FORMAT: ClassVar[str] = 'DOS 3.3'
    _SECTORS_PER_TRACK: ClassVar[int] = SECTORS


def _prodos_name(entry: bytes, flags: int) -> str:
    '''Decode a ProDOS name from a directory entry, applying GS/OS lowercase flags if bit 15 of `flags` is set.'''
    length = entry[0] & 0xf
    name = entry[1:1 + length].decode('ascii')
    if not length or name[0] not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' or not set(name) <= _PRODOS_NAME_CHARACTERS:
        raise ValueError('Invalid ProDOS name')
    if flags & 0x8000:
        name = ''.join(c.lower() if flags & (0x4000 >> i) else c for i, c in enumerate(name))
    return name


class ProDOSFile(_FilesystemFile['ProDOSImage']):
    '''A file in a ProDOS filesystem.'''
    __slots__ = ('_file_type', '_aux_type', '_access')

    FORMAT: ClassVar[str] = 'ProDOS'

    def __init__(self: Self, image: ProDOSImage, extents: tuple[_Extent, ...], name: str, entry: bytes) -> None:
        super().__init__(image._source, image, extents, name)
        self._file_type = entry[0x10]
        self._access = entry[0x1e]
        self._aux_type = int.from_bytes(entry[0x1f:0x21], 'little')
        self._stat_metadata.update(file_type=self.file_type, aux_type=self.aux_type, access=self.access)
        self._stat_metadata.update(prodos_timestamps(entry))

    @property
    def file_type(self: Self) -> int:
        '''The ProDOS file type.'''
        return self._file_type

    @property
    def aux_type(self: Self) -> int:
        '''The ProDOS auxiliary type.'''
        return self._aux_type

    @property
    def access(self: Self) -> int:
        '''The ProDOS access flags.'''
        return self._access


class ProDOSDirectory(_Directory['ProDOSImage']):
    '''A ProDOS subdirectory whose entries are read only when requested.'''
    __slots__ = ()

    def __init__(self: Self, image: ProDOSImage, key: int, name: str, ancestors: frozenset[int]) -> None:
        super().__init__(image, image._entries(key, _SUBDIRECTORY_HEADER, ancestors), name)


class ProDOSImage(_Stream, ROMFSImage):
    '''A ProDOS filesystem over a ProDOS-order stream of 512-byte blocks.

       Raises ValueError if the stream does not hold a valid volume directory header in block 2.'''
    __slots__ = ('_blocks', '_children_map')

    FORMAT: ClassVar[str] = 'ProDOS'

    def __init__(self: Self, source: ROBinary) -> None:
        size = _stream_size(source)
        super().__init__(source, (_Extent(start=0, size=size),), '')
        if size < (_VOLUME_KEY_BLOCK + 1) * BLOCK_SIZE:
            raise ValueError('Image too small for a ProDOS volume directory')
        key = self._at(_VOLUME_KEY_BLOCK * BLOCK_SIZE, BLOCK_SIZE)
        header = key[4:4 + _ENTRY_LENGTH]
        self._blocks = int.from_bytes(header[0x25:0x27], 'little')
        if (
            key[0:2] != b'\0\0' or header[0] >> 4 != _VOLUME_HEADER or header[0x1f] != _ENTRY_LENGTH
            or header[0x20] != _ENTRIES_PER_BLOCK or not _VOLUME_KEY_BLOCK < self._blocks <= size // BLOCK_SIZE
        ):
            raise ValueError('Invalid ProDOS volume directory header')
        self._name = _prodos_name(header, int.from_bytes(header[0x16:0x18], 'little'))
        created = prodos_timestamps(header).get('created')
        if created is not None:
            self._stat_metadata['created'] = created
        self._children_map = _Children(self._entries(_VOLUME_KEY_BLOCK, _VOLUME_HEADER, frozenset({_VOLUME_KEY_BLOCK})))

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map

    @property
    def blocks(self: Self) -> int:
        '''The number of blocks in the volume.'''
        return self._blocks

    def _block(self: Self, block: int) -> bytes:
        if block >= self._blocks:
            raise ValueError('ProDOS block outside volume')
        return self._at(block * BLOCK_SIZE, BLOCK_SIZE)

    def _entries(self: Self, key: int, header_type: int, ancestors: frozenset[int]) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        seen: set[int] = set()
        block = key
        while block:
            if block in seen:
                raise ValueError('ProDOS directory block chain loops')
            seen.add(block)
            data = self._block(block)
            first = 0
            if block == key:
                header = data[4:4 + _ENTRY_LENGTH]
                if header[0] >> 4 != header_type or header[0x1f] < _ENTRY_LENGTH or not header[0x20] \
                        or 4 + header[0x1f] * header[0x20] > BLOCK_SIZE:
                    raise ValueError('Invalid ProDOS directory header')
                length, count = header[0x1f], header[0x20]
                first = 1
            for index in range(first, count):
                entry = data[4 + index * length:4 + (index + 1) * length]
                storage = entry[0] >> 4
                if not storage:
                    continue
                name = _prodos_name(entry, int.from_bytes(entry[0x1c:0x1e], 'little'))
                pointer = int.from_bytes(entry[0x11:0x13], 'little')
                if storage == _SUBDIRECTORY:
                    if pointer in ancestors:
                        raise ValueError('ProDOS directory refers to itself or an ancestor')
                    child = ProDOSDirectory(self, pointer, name, ancestors | {pointer})
                    child._stat_metadata.update(prodos_timestamps(entry))
                    child._stat_metadata.update(access=entry[0x1e], file_type=entry[0x10])
                    yield name, child
                    continue
                yield name, ProDOSFile(self, self._file_extents(storage, entry), name, entry)
            block = int.from_bytes(data[2:4], 'little')

    def _file_extents(self: Self, storage: int, entry: bytes) -> tuple[_Extent, ...]:
        pointer = int.from_bytes(entry[0x11:0x13], 'little')
        match storage:
            case 1 | 2 | 3:
                return self._fork_extents(storage, pointer, int.from_bytes(entry[0x15:0x18], 'little'))
            case 4:
                count = int.from_bytes(entry[0x13:0x15], 'little')
                if pointer + count > self._blocks:
                    raise ValueError('ProDOS Pascal area outside volume')
                return (_Extent(start=pointer * BLOCK_SIZE, size=count * BLOCK_SIZE),)
            case 5:
                fork = self._block(pointer)
                return self._fork_extents(fork[0] & 0xf, int.from_bytes(fork[1:3], 'little'), int.from_bytes(fork[5:8], 'little'))
            case _:
                raise ValueError('Unsupported ProDOS storage type')

    def _fork_extents(self: Self, storage: int, key: int, eof: int) -> tuple[_Extent, ...]:
        count = -(-eof // BLOCK_SIZE)
        match storage:
            case 1:
                if count > 1:
                    raise ValueError('ProDOS seedling file too large')
                pointers = [key]
            case 2:
                if count > 0x100:
                    raise ValueError('ProDOS sapling file too large')
                pointers = self._index(key)
            case 3:
                # A 24-bit end of file never needs more than the 128 index blocks a master index block holds.
                pointers = []
                for index in self._index(key)[:-(-count // 0x100)]:
                    pointers.extend(self._index(index) if index else [0] * 0x100)
            case _:
                raise ValueError('Unsupported ProDOS fork storage type')
        extents: list[_Extent] = []
        for number, pointer in enumerate(pointers[:count]):
            size = min(BLOCK_SIZE, eof - number * BLOCK_SIZE)
            if not pointer:
                extents.append(_Extent(start=None, size=size))
                continue
            if pointer >= self._blocks:
                raise ValueError('ProDOS block outside volume')
            previous = extents[-1] if extents else None
            if previous is not None and previous.start is not None and previous.start + previous.size == pointer * BLOCK_SIZE:
                extents[-1] = _Extent(start=previous.start, size=previous.size + size)
            else:
                extents.append(_Extent(start=pointer * BLOCK_SIZE, size=size))
        return tuple(extents)

    def _index(self: Self, block: int) -> list[int]:
        data = self._block(block)
        return [data[i] | (data[0x100 + i] << 8) for i in range(0x100)]
