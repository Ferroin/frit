# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Apple II disk images.

   Sector images in DOS order and ProDOS order, NIB nibble images, and WOZ
   bit stream images are supported. When a disk holds an Apple DOS or ProDOS
   filesystem, the `data` part of the ROM is the filesystem image. NIB and
   WOZ images are decoded to sectors for this, which is only supported for
   16-sector 5.25-inch disks.'''

import re

from abc import abstractmethod
from typing import TYPE_CHECKING, cast
lazy import zlib

lazy from io import BytesIO
lazy from struct import unpack

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMFile, ROMFSDir, ROMFSFile, ROMFSImage, ROMMedia
from ...rom.flat import FlatROM
from ...rom.fs.filesystem import _Children, _Directory, _Extent, _FilesystemFile, _Stream
from ...rom.hash import LibRetroCRC, RAFullMD5, RANotSupported
from ...rom.header.core import FixedHeader, VariableHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic.base import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...types.format import PRIORITY_HEURISTIC, PRIORITY_STEP, FormatMatch
from ...util import preserve_stream_position
lazy from ...rom.fs.timestamps import prodos_timestamps
lazy from ...rom.magnetic.disk.dsk import is_dsk_container

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...rom.header.core import BaseHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

# Decoding of 16-sector Apple II 5.25-inch disk tracks recorded with 6-and-2 GCR encoding.
#  Tracks are decoded from nibble streams, either as stored in NIB images or as read
# from the bit streams of WOZ images. Each sector is located by its address field
# (prologue D5 AA 96, followed by the volume, track, sector and checksum in 4-and-4
# encoding), which is followed by a data field (prologue D5 AA AD, followed by 342
# data nibbles and a checksum nibble). Sectors are placed at the DOS 3.3 logical
# sector number corresponding to their physical sector number, producing an image
# in DOS order.
#  13-sector (5-and-3) disks and 3.5-inch disks are not supported.

SECTORS: Final = 16
SECTOR_SIZE: Final = 0x100
TRACK_SIZE: Final = SECTORS * SECTOR_SIZE

_ADDRESS_PROLOGUE: Final = b'\xd5\xaa\x96'
_DATA_PROLOGUE: Final = b'\xd5\xaa\xad'

# Maximum number of nibbles between the end of an address field and a data prologue.
_DATA_SEARCH: Final = 0x40

# The 64 valid disk nibbles of 6-and-2 encoding, indexed by the 6-bit value they encode.
_WRITE_TABLE: Final = bytes.fromhex(
    '96979a9b9d9e9fa6a7abacadaeafb2b3'  # pragma: allowlist secret
    'b4b5b6b7b9babbbcbdbebfcbcdcecfd3'
    'd6d7d9dadbdcdddedfe5e6e7e9eaebec'
    'edeeeff2f3f4f5f6f7f9fafbfcfdfeff'
)

_READ_TABLE: Final = tuple(_WRITE_TABLE.find(bytes((n,))) for n in range(0x100))

# DOS 3.3 logical sector number for each physical sector number.
_LOGICAL: Final = (0x0, 0x7, 0xe, 0x6, 0xd, 0x5, 0xc, 0x4, 0xb, 0x3, 0xa, 0x2, 0x9, 0x1, 0x8, 0xf)

_NIBBLE: Final = re.compile(r'0*(1[01]{7})')


def _four_and_four(data: bytes) -> int:
    return ((data[0] << 1) | 1) & data[1]


def decode_data_field(nibbles: bytes) -> bytes | None:
    '''Decode the 343 nibbles following a data prologue, returning None if they are invalid.'''
    if len(nibbles) < 0x157:
        return None
    values = []
    previous = 0
    for nibble in nibbles[:0x157]:
        value = _READ_TABLE[nibble]
        if value < 0:
            return None
        previous ^= value
        values.append(previous)
    if values[-1]:
        return None
    auxiliary = values[:0x56]
    data = bytearray(SECTOR_SIZE)
    for index in range(SECTOR_SIZE):
        bits = auxiliary[index % 0x56] >> (index // 0x56 * 2)
        data[index] = (values[0x56 + index] << 2) | ((bits & 1) << 1) | ((bits >> 1) & 1)
    return bytes(data)


def decode_track(nibbles: bytes, track: int) -> dict[int, bytes]:
    '''Decode the sectors of one track, returning a mapping of DOS 3.3 logical sector numbers to data.

       The track is treated as circular. Sectors whose address field names another
       track, or whose fields have invalid checksums, are ignored.'''
    sectors: dict[int, bytes] = {}
    data = nibbles + nibbles
    position = data.find(_ADDRESS_PROLOGUE)
    while 0 <= position < len(nibbles):
        field = data[position + 3:position + 0xb]
        end = position + 0xb
        position = data.find(_ADDRESS_PROLOGUE, position + 3)
        if len(field) < 8:
            break
        volume, number, sector, checksum = (_four_and_four(field[i:i + 2]) for i in range(0, 8, 2))
        if volume ^ number ^ sector ^ checksum or number != track or sector >= SECTORS:
            continue
        offset = data.find(_DATA_PROLOGUE, end, end + _DATA_SEARCH)
        if offset < 0:
            continue
        decoded = decode_data_field(data[offset + 3:offset + 3 + 0x157])
        if decoded is not None:
            sectors.setdefault(_LOGICAL[sector], decoded)
    return sectors


def bits_to_nibbles(data: bytes, bit_count: int) -> bytes:
    '''Convert a circular bit stream, packed most significant bit first, into the nibbles a disk controller would read.

       The stream is read for three revolutions, so that the controller has
       synchronized and no nibble crossing the end of the stream is lost, and the
       result holds the nibbles starting during the second revolution.'''
    if bit_count <= 0:
        return b''
    count = (bit_count + 7) // 8
    bits = format(int.from_bytes(data[:count].ljust(count, b'\0'), 'big'), f'0{count * 8}b')[:bit_count]
    stream = bits * 3
    nibbles = bytearray()
    for match in _NIBBLE.finditer(stream):
        if bit_count <= match.start(1) < 2 * bit_count:
            nibbles.append(int(match.group(1), 2))
    return bytes(nibbles)


def decode_disk(tracks: Sequence[bytes | None]) -> tuple[bytes, int] | None:
    '''Decode the nibble streams of whole tracks into a DOS-order sector image.

       Returns the image and the number of sectors that could not be decoded, which
       are filled with zeros, or None if no sector could be decoded at all.'''
    image = bytearray(len(tracks) * TRACK_SIZE)
    missing = 0
    for number, nibbles in enumerate(tracks):
        sectors = decode_track(nibbles, number) if nibbles else {}
        missing += SECTORS - len(sectors)
        for sector, data in sectors.items():
            offset = number * TRACK_SIZE + sector * SECTOR_SIZE
            image[offset:offset + SECTOR_SIZE] = data
    if missing == len(tracks) * SECTORS:
        return None
    return bytes(image), missing

# Read-only Apple DOS and ProDOS filesystems for Apple II disk images.
#  DOS13Image and DOS33Image read streams of 256-byte sectors in DOS order.
# ProDOSImage reads a stream of 512-byte blocks in ProDOS order. `reorder()`
# presents a 16-sector 5.25-inch disk image in one order as a stream in the other.
#  Malformed structures raise ValueError when they are visited. Loops in chains
# of catalog sectors, track/sector lists, and directory blocks are detected.
#  Apple DOS files are exposed as the whole sectors listed in their track/sector
# lists, including the length or address prefixes that DOS stores in them, as
# DOS does not record the length of a file. Unallocated sectors in sparse files
# read as zeros. Catalog scanning stops at the first entry that was never used.
#  ProDOS files are truncated to their end of file, and sparse blocks read as
# zeros. Only the data fork of extended (forked) files is exposed. Pascal areas
# are exposed as files holding all of their blocks. GS/OS lowercase flags are
# applied to file and volume names.

BLOCK_SIZE: Final = 0x200
SECTORS_13: Final = 13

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
        if storage in (_SEEDLING, _SAPLING, _TREE):
            return self._fork_extents(storage, pointer, int.from_bytes(entry[0x15:0x18], 'little'))
        if storage == _PASCAL:
            count = int.from_bytes(entry[0x13:0x15], 'little')
            if pointer + count > self._blocks:
                raise ValueError('ProDOS Pascal area outside volume')
            return (_Extent(start=pointer * BLOCK_SIZE, size=count * BLOCK_SIZE),)
        if storage == _EXTENDED:
            fork = self._block(pointer)
            return self._fork_extents(fork[0] & 0xf, int.from_bytes(fork[1:3], 'little'), int.from_bytes(fork[5:8], 'little'))
        raise ValueError('Unsupported ProDOS storage type')

    def _fork_extents(self: Self, storage: int, key: int, eof: int) -> tuple[_Extent, ...]:
        count = -(-eof // BLOCK_SIZE)
        if storage == _SEEDLING:
            if count > 1:
                raise ValueError('ProDOS seedling file too large')
            pointers = [key]
        elif storage == _SAPLING:
            if count > 0x100:
                raise ValueError('ProDOS sapling file too large')
            pointers = self._index(key)
        elif storage == _TREE:
            # A 24-bit end of file never needs more than the 128 index blocks a master index block holds.
            pointers = []
            for index in self._index(key)[:-(-count // 0x100)]:
                pointers.extend(self._index(index) if index else [0] * 0x100)
        else:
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


PLATFORM: Final = Platform.APPLE_II

_SIZE_D13: Final = 35 * SECTORS_13 * SECTOR_SIZE
_DOS13_RELEASES: Final = frozendict({1: 'DOS 3.1', 2: 'DOS 3.2'})

_SIZE_525: Final = frozenset({35 * TRACK_SIZE, 40 * TRACK_SIZE})
_SIZE_35: Final = frozenset({800 * 0x200, 1600 * 0x200})

_NIB_TRACK_SIZE: Final = 0x1a00

_WOZ_REGEX: Final = re.compile(rb'WOZ[12]\xff\n\r\n.{4}', re.DOTALL)
_WOZ_TRACKS: Final = 0xa0
_WOZ1_TRACK_SIZE: Final = 0x1a00
_WOZ_DISK_TYPES: Final = frozendict({1: MagneticMedia.FLOPPY_525, 2: MagneticMedia.FLOPPY_35})
_WOZ_BOOT_FORMATS: Final = ('Unknown', '16-sector', '13-sector', '16-sector and 13-sector')


def _filesystem(dos_order: ROBinary | None, prodos_order: ROBinary | None, prefer_prodos: bool) -> DOS33Image | ProDOSImage | None:
    '''Open whichever filesystem is found, trying the native order of the image first.'''
    candidates: tuple[tuple[type[DOS33Image | ProDOSImage], ROBinary | None], ...] = (
        (DOS33Image, dos_order),
        (ProDOSImage, prodos_order),
    )
    for image, source in reversed(candidates) if prefer_prodos else candidates:
        if source is None:
            continue
        try:
            return image(source)
        except ValueError:
            continue
    return None


def _sector_filesystem(file: ROBinary, size: int, prodos_order: bool) -> DOS33Image | ProDOSImage | None:
    other = reorder(file, size) if size % TRACK_SIZE == 0 else None
    if prodos_order:
        return _filesystem(other, file, True)
    return _filesystem(file, other, False)


def _dos13_filesystem(file: ROBinary, size: int) -> DOS13Image | None:
    if size != _SIZE_D13:
        return None
    try:
        image = DOS13Image(file)
        image.catalog_sector_count()
    except ValueError:
        return None
    return image


def _filesystem_info(filesystem: DOSImage | ProDOSImage | None) -> InfoDict:
    if isinstance(filesystem, DOS13Image):
        return {'filesystem': _DOS13_RELEASES.get(filesystem.release, filesystem.FORMAT), 'volume_number': filesystem.volume}
    if isinstance(filesystem, DOS33Image):
        return {'filesystem': 'DOS 3.3', 'volume_number': filesystem.volume}
    if isinstance(filesystem, ProDOSImage):
        return {'filesystem': 'ProDOS', 'volume_name': filesystem.name}
    return {'filesystem': None}


class _AppleIIDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    base=True,
):
    '''Base class for Apple II disk images exposing an optional filesystem as the `data` part.'''
    __slots__ = ('_filesystem',)

    @classmethod
    def _match_headerless(cls: type[_AppleIIDisk], file: ROBinary, size: int, extension: FormatMatch) -> FormatMatch:
        if is_dsk_container(file):
            return FormatMatch.BAD_STRUCTURE
        return super()._match_headerless(file, size, extension)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._filesystem = self._open_filesystem(self._parts['patched'])
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @abstractmethod
    def _open_filesystem(self: Self, file: ROBinary) -> DOSImage | ProDOSImage | None:
        '''Open the filesystem on the disk, returning None if none is recognized.'''

    @property
    def filesystem(self: Self) -> DOSImage | ProDOSImage | None:
        '''The Apple DOS or ProDOS filesystem on the disk, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        return super().info | _filesystem_info(self._filesystem)


class AppleIID13(
    _AppleIIDisk,
    meta=_MagneticROMMeta,
    name='Apple II 13-Sector Disk Image',
    id='apple-ii-d13',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'a2-d13',
    }),
    file_extensions=frozenset({
        '.d13',
        '.dsk',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    file_size=FileSizeConstraint(minimum=_SIZE_D13, maximum=_SIZE_D13),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''A packed 35-track Apple II disk image with thirteen 256-byte sectors per track.

       An Apple DOS VTOC and a valid catalog chain give a heuristic match.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[AppleIID13], file: ROBinary, size: int) -> bool:
        return _dos13_filesystem(file, size) is not None

    def _open_filesystem(self: Self, file: ROBinary) -> DOS13Image | None:
        return _dos13_filesystem(file, self._parts['patched'].size)


class AppleIIDOSOrder(
    _AppleIIDisk,
    meta=_MagneticROMMeta,
    name='Apple II Disk Image (DOS Order)',
    id='apple-ii-dos-order',
    aliases=frozenset({
        'a2-do',
    }),
    file_extensions=frozenset({
        '.do',
        '.dsk',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    file_size=FileSizeConstraint(
        minimum=35 * TRACK_SIZE,
        maximum=40 * TRACK_SIZE,
        alignment=TRACK_SIZE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
    priority=PRIORITY_HEURISTIC - PRIORITY_STEP,
):
    '''Class for Apple II 5.25-inch disk images in DOS 3.3 sector order.

       Files are reported as heuristic matches if they hold a ProDOS volume
       directory when read in DOS order, or a DOS 3.3 catalog chain at least
       as long as the one found when they are read in ProDOS order. The format has a
       lower priority value than ProDOS order, so that `.dsk` files without
       a recognized filesystem are detected as being in DOS order.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[AppleIIDOSOrder], file: ROBinary, size: int) -> bool:
        other = reorder(file, size)
        catalog = dos33_catalog_sectors(file)
        return (catalog > 0 and catalog >= dos33_catalog_sectors(other)) or probe_prodos(other)

    def _open_filesystem(self: Self, file: ROBinary) -> DOS33Image | ProDOSImage | None:
        return _sector_filesystem(file, self._parts['patched'].size, False)


class AppleIIProDOSOrder(
    _AppleIIDisk,
    meta=_MagneticROMMeta,
    name='Apple II Disk Image (ProDOS Order)',
    id='apple-ii-prodos-order',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'a2-po',
    }),
    file_extensions=frozenset({
        '.po',
        '.dsk',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35),
    file_size=FileSizeConstraint(
        minimum=35 * TRACK_SIZE,
        maximum=0xffff * 0x200,
        alignment=0x200,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Apple II disk images in ProDOS block order.

       Files are reported as heuristic matches if they hold a ProDOS volume
       directory, or if, when read in ProDOS order, they hold a DOS 3.3
       catalog chain longer than the one found when they are read in DOS
       order (which is only possible for 16-sector 5.25-inch disk sizes). The media type is
       determined from the size of the image.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[AppleIIProDOSOrder], file: ROBinary, size: int) -> bool:
        if probe_prodos(file):
            return True
        if size % TRACK_SIZE:
            return False
        return dos33_catalog_sectors(reorder(file, size)) > dos33_catalog_sectors(file)

    def _open_filesystem(self: Self, file: ROBinary) -> DOS33Image | ProDOSImage | None:
        return _sector_filesystem(file, self._parts['patched'].size, True)

    @property
    def media(self: Self) -> str:
        size = self._parts['patched'].size
        if size in _SIZE_525:
            return MagneticMedia.FLOPPY_525
        if size in _SIZE_35:
            return MagneticMedia.FLOPPY_35
        return ROMMedia.UNKNOWN


class AppleIINIB(
    _AppleIIDisk,
    meta=_MagneticROMMeta,
    name='Apple II Disk Image (NIB)',
    id='apple-ii-nib',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'a2-nib',
    }),
    file_extensions=frozenset({
        '.nib',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    file_size=FileSizeConstraint(
        minimum=35 * _NIB_TRACK_SIZE,
        maximum=40 * _NIB_TRACK_SIZE,
        alignment=_NIB_TRACK_SIZE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Apple II 5.25-inch disk images holding the nibbles of each track.

       Each track is stored as 6656 bytes of nibbles. Files are reported as
       heuristic matches if the first track holds a 6-and-2 address field
       prologue (D5 AA 96).'''
    __slots__ = ('_missing',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        self._missing: int | None = None
        super().__init__(path, **kwargs)

    @classmethod
    def _heuristic_match(cls: type[AppleIINIB], file: ROBinary, size: int) -> bool:
        return b'\xd5\xaa\x96' in file.read(_NIB_TRACK_SIZE)

    def _open_filesystem(self: Self, file: ROBinary) -> DOS33Image | ProDOSImage | None:
        file.seek(0)
        data = file.read()
        tracks = tuple(data[i:i + _NIB_TRACK_SIZE] for i in range(0, len(data), _NIB_TRACK_SIZE))
        return self._decoded_filesystem(tracks)

    def _decoded_filesystem(self: Self, tracks: tuple[bytes | None, ...]) -> DOS33Image | ProDOSImage | None:
        decoded = decode_disk(tracks)
        if decoded is None:
            return None
        image, self._missing = decoded
        return _sector_filesystem(BytesIO(image), len(image), False)

    @property
    def missing_sectors(self: Self) -> int | None:
        '''The number of 16-sector GCR sectors that could not be decoded, or None if no sector could be decoded.'''
        return self._missing

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {'missing_sectors': self._missing}


def _validate_woz_crc(crc: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the CRC-32 of the data following the WOZ header. A CRC of zero means that none was recorded.'''
    if not crc:
        return (None, '')
    file.seek(0xc)
    value = 0
    while chunk := file.read(0x10000):
        value = zlib.crc32(chunk, value)
    return (True, '') if value == crc else (False, f'Invalid CRC-32 (got {value:#010x}, expected {crc:#010x})')


def _parse_woz_version(header: BaseHeader) -> int:
    return header.fields.get_value(bytes, 'Magic')[3] - 0x30


class WOZHeader(
    FixedHeader,
    name='WOZ Header',
    regex=_WOZ_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='Integrity Check',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='CRC32',
            type=FieldType.INTEGER,
            size=4,
            little_endian=True,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Magic',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Version',
            parser=_parse_woz_version,
        ),
        HeaderDataMeta(
            name='CRC32',
            type=int,
            validator=_validate_woz_crc,
        ),
    ),
):
    '''Class for the 12-byte header of WOZ images.

       The header consists of the magic ‘WOZ1’ or ‘WOZ2’, the bytes FF 0A
       0D 0A, and the little-endian CRC-32 of the rest of the file, which
       is zero if no CRC was recorded.'''
    __slots__ = ()


def _woz_chunks(file: ROBinary) -> dict[bytes, tuple[int, int]]:
    '''Locate the chunks of a WOZ image, returning the offset and size of the data of the first chunk with each ID.'''
    size = file.seek(0, 2)
    chunks: dict[bytes, tuple[int, int]] = {}
    offset = 0xc
    while offset + 8 <= size:
        file.seek(offset)
        header = file.read(8)
        length = int.from_bytes(header[4:8], 'little')
        if offset + 8 + length > size:
            break
        chunks.setdefault(header[:4], (offset + 8, length))
        offset += 8 + length
    return chunks


def _woz_info(data: bytes) -> InfoDict:
    info: InfoDict = {
        'info_version': data[0],
        'disk_type': data[1],
        'write_protected': bool(data[2]),
        'synchronized': bool(data[3]),
        'cleaned': bool(data[4]),
        'creator': data[5:0x25].decode('utf-8', errors='replace').rstrip(' '),
    }
    if data[0] >= 2:
        info |= {
            'disk_sides': data[0x25],
            'boot_sector_format': _WOZ_BOOT_FORMATS[data[0x26]] if data[0x26] < len(_WOZ_BOOT_FORMATS) else 'Unknown',
            'optimal_bit_timing': data[0x27],
            'compatible_hardware': int.from_bytes(data[0x28:0x2a], 'little'),
            'required_ram': int.from_bytes(data[0x2a:0x2c], 'little'),
        }
    return info


def _woz_metadata(data: bytes) -> frozendict[str, str]:
    rows = (line.split('\t', 1) for line in data.decode('utf-8', errors='replace').split('\n'))
    return frozendict({row[0]: row[1] for row in rows if len(row) == 2})


class AppleIIWOZ(
    _AppleIIDisk,
    meta=_MagneticROMMeta,
    name='Apple II Disk Image (WOZ)',
    id='apple-ii-woz',
    aliases=frozenset({
        'a2-woz',
    }),
    file_extensions=frozenset({
        '.woz',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35),
    headers=(
        WOZHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x100,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Apple II disk images in the WOZ 1 and WOZ 2 bit stream formats.

       The INFO chunk and the optional META chunk are parsed. 5.25-inch disks
       are decoded to sectors using the whole tracks listed in the TMAP chunk.'''
    __slots__ = ('_disk_type', '_woz_info', '_woz_metadata', '_missing')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        self._disk_type = 0
        self._woz_info: InfoDict = {}
        self._woz_metadata: frozendict[str, str] = frozendict()
        self._missing: int | None = None
        super().__init__(path, **kwargs)

    def _open_filesystem(self: Self, file: ROBinary) -> DOS33Image | ProDOSImage | None:
        chunks = _woz_chunks(file)
        version = self.headers['WOZ Header'].raw[3] - 0x30
        if b'INFO' in chunks:
            info = self._chunk(file, chunks[b'INFO']).ljust(0x3c, b'\0')
            self._disk_type = info[1]
            self._woz_info = _woz_info(info)
        if b'META' in chunks:
            self._woz_metadata = _woz_metadata(self._chunk(file, chunks[b'META']))
        if self._disk_type != 1 or b'TMAP' not in chunks or b'TRKS' not in chunks:
            return None
        tmap = self._chunk(file, chunks[b'TMAP'])
        trks = self._chunk(file, chunks[b'TRKS'])
        tracks: list[bytes | None] = []
        for track in range(40):
            index = tmap[track * 4] if track * 4 < len(tmap) else 0xff
            tracks.append(None if index == 0xff else self._track(file, version, trks, index))
        while tracks and tracks[-1] is None and len(tracks) > 35:
            tracks.pop()
        decoded = decode_disk(tracks)
        if decoded is None:
            return None
        image, self._missing = decoded
        return _sector_filesystem(BytesIO(image), len(image), False)

    @staticmethod
    def _chunk(file: ROBinary, location: tuple[int, int]) -> bytes:
        file.seek(location[0])
        return file.read(location[1])

    @staticmethod
    def _track(file: ROBinary, version: int, trks: bytes, index: int) -> bytes | None:
        if version == 1:
            entry = trks[index * _WOZ1_TRACK_SIZE:(index + 1) * _WOZ1_TRACK_SIZE]
            if len(entry) < _WOZ1_TRACK_SIZE:
                return None
            return bits_to_nibbles(entry[:0x19f6], int.from_bytes(entry[0x19f8:0x19fa], 'little'))
        if index >= _WOZ_TRACKS:
            return None
        entry = trks[index * 8:index * 8 + 8]
        if len(entry) < 8:
            return None
        start, count, bits = int.from_bytes(entry[0:2], 'little'), int.from_bytes(entry[2:4], 'little'), int.from_bytes(entry[4:8], 'little')
        file.seek(start * 0x200)
        return bits_to_nibbles(file.read(count * 0x200), min(bits, count * 0x1000))

    @property
    def media(self: Self) -> str:
        return _WOZ_DISK_TYPES.get(self._disk_type, ROMMedia.UNKNOWN)

    @property
    def woz_info(self: Self) -> InfoDict:
        '''The fields of the INFO chunk.'''
        return self._woz_info

    @property
    def woz_metadata(self: Self) -> frozendict[str, str]:
        '''The key/value pairs of the META chunk.'''
        return self._woz_metadata

    @property
    def missing_sectors(self: Self) -> int | None:
        '''The number of 16-sector GCR sectors that could not be decoded, or None if no sector could be decoded.'''
        return self._missing

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'woz_info': self._woz_info,
            # Mappings are invariant in their key type, so this is not recognized as an InfoProp.
            'woz_metadata': cast('InfoProp', self._woz_metadata),
            'missing_sectors': self._missing,
        }


class AppleIIHDV(
    _AppleIIDisk,
    meta=_MagneticROMMeta,
    name='Apple II ProDOS Hard Disk Image (HDV)',
    id='apple-ii-hdv',
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.hdv'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.HARD_DISK,),
    file_size=FileSizeConstraint(minimum=3 * 512, maximum=0x10000 * 512, alignment=512),
    multi_image=True,
):
    '''Headerless Apple II hard disk in ProDOS block order.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[AppleIIHDV], file: ROBinary, size: int) -> bool:
        return probe_prodos(file)

    def _open_filesystem(self: Self, file: ROBinary) -> ProDOSImage | None:
        try:
            return ProDOSImage(file)
        except ValueError:
            return None


def _disk_part(source: ROBinary, offset: int, length: int) -> ROMFile:
    return ROMFile(file=source, start=offset, size=length, name='Disk image')


def _read_2img(source: ROBinary, size: int) -> tuple[int, int, int, dict[str, tuple[int, int]], InfoDict]:
    header = source.read(48)
    if len(header) != 48 or header[:4] != b'2IMG':
        raise ValueError('Missing 2IMG header')
    header_size, version, layout, flags, blocks, offset, length, comment, comment_size, creator, creator_size = (
        unpack('<HH9I', header[8:])
    )
    if layout == 1 and not length:
        length = blocks * 512
    if (
        header_size < 48 or version > 1 or layout > 2 or offset < header_size
        or not length or offset + length > size
        or length % (TRACK_SIZE, 512, _NIB_TRACK_SIZE)[layout]
        or (layout == 1 and blocks and blocks * 512 != length)
    ):
        raise ValueError('Invalid 2IMG data extent or layout')
    end = offset + length
    for extra_offset, extra_size in ((comment, comment_size), (creator, creator_size)):
        if extra_size and (extra_offset < end or extra_offset + extra_size > size):
            raise ValueError('Invalid 2IMG optional chunk extent')
    if comment_size and creator_size and max(comment, creator) < min(comment + comment_size, creator + creator_size):
        raise ValueError('Overlapping 2IMG optional chunks')
    chunks = {name: extent for name, extent in (
        ('comment', (comment, comment_size)), ('creator_data', (creator, creator_size)),
    ) if extent[1]}
    return layout, offset, length, chunks, {
        'creator': header[4:8].decode('ascii', errors='replace'),
        'version': version,
        'disk_layout': ('DOS order', 'ProDOS order', 'Nibbles')[layout],
        'write_protected': bool(flags & 0x80000000),
        'header_volume_number': flags & 0xff if flags & 0x100 else None,
        'block_count': blocks if layout == 1 else None,
        'comment_size': comment_size,
        'creator_data_size': creator_size,
    }


def _read_iie(source: ROBinary, size: int) -> tuple[int, bytes | tuple[int, ...], int]:
    header = source.read(88)
    if len(header) < 30 or header[:13] != b'SIMSYSTEM_IIE' or header[13] > 3:
        raise ValueError('Invalid SimSystem IIE header')
    layout = header[13]
    lengths: bytes | tuple[int, ...]
    if layout == 3:
        if len(header) < 88:
            raise ValueError('Truncated SimSystem IIE track table')
        lengths = unpack('<35H', header[14:84])
        payload_size = sum(lengths)
        offset = 88
    else:
        lengths = header[14:30]
        if set(lengths) != set(range(16)):
            raise ValueError('Invalid SimSystem IIE sector order')
        payload_size = 35 * TRACK_SIZE
        offset = 30
    if offset + payload_size > size:
        raise ValueError('Truncated SimSystem IIE image')
    return layout, lengths, payload_size


class _AppleIIWrappedDisk(_AppleIIDisk, meta=_MagneticROMMeta, base=True):
    '''Apple II disk image with an identifiable wrapper and a bounded payload.'''
    __slots__ = ('_details', '_missing')

    _details: InfoDict
    _missing: int | None

    @classmethod
    @abstractmethod
    def _check_layout(cls: type[_AppleIIWrappedDisk], source: ROBinary, size: int) -> None:
        '''Raise ValueError for an invalid wrapper.'''

    @classmethod
    def _match_format(cls: type[_AppleIIWrappedDisk], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        result = super()._match_format(file, *args, **kwargs)
        return FormatMatch.BAD_STRUCTURE if result == FormatMatch.PARTIAL_STRUCTURE_MATCH else result

    @classmethod
    def _header_valid(cls: type[_AppleIIWrappedDisk], header: FixedHeader | VariableHeader, rom: ROBinary) -> bool:
        size = rom.seek(0, 2)
        rom.seek(0)
        try:
            cls._check_layout(rom, size)
        except ValueError:
            return False
        return True

    def _decode_tracks(self: Self, tracks: Sequence[bytes | None]) -> DOS33Image | ProDOSImage | None:
        decoded = decode_disk(tracks)
        if decoded is None:
            self._missing = None
            return None
        image, self._missing = decoded
        return _sector_filesystem(BytesIO(image), len(image), False)

    @property
    def info(self: Self) -> InfoDict:
        return super().info | self._details | {'missing_sectors': self._missing}


class AppleII2IMGHeader(
    FixedHeader,
    name='2IMG Signature',
    regex=re.compile(rb'2IMG'),
    required=True,
    fields=(HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=4),),
    data=(HeaderDataMeta(name='Magic', type=bytes, validator=validate_via_header_regex, must_validate=True),),
):
    '''Signature at the start of a 2IMG image.'''
    __slots__ = ()


class AppleII2IMG(
    _AppleIIWrappedDisk,
    meta=_MagneticROMMeta,
    name='Apple II Universal Disk Image (2IMG)',
    id='apple-ii-2img',
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    file_extensions=frozenset({'.2mg', '.2img'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35, MagneticMedia.HARD_DISK),
    headers=(AppleII2IMGHeader,),
    file_size=FileSizeConstraint(minimum=48),
    multi_image=True,
):
    '''Read DOS-order, ProDOS-order, and nibble payloads from a 2IMG wrapper.'''
    __slots__ = ('_media',)

    @classmethod
    def _check_layout(cls: type[AppleII2IMG], source: ROBinary, size: int) -> None:
        _read_2img(source, size)

    def _open_filesystem(self: Self, file: ROBinary) -> DOS33Image | ProDOSImage | None:
        self._missing = None
        size = self._parts['patched'].size
        with preserve_stream_position(file):
            file.seek(0)
            layout, offset, length, chunks, self._details = _read_2img(file, size)
        for name, (start, count) in chunks.items():
            self._parts[name] = ROMFile(file=file, name=name, start=start, size=count)
        payload = _disk_part(file, offset, length)
        self._parts['image'] = self._parts['data'] = payload
        if layout == 2:
            self._media = MagneticMedia.FLOPPY_525
            with preserve_stream_position(payload):
                tracks = tuple(payload.read(_NIB_TRACK_SIZE) for _ in range(length // _NIB_TRACK_SIZE))
            return self._decode_tracks(tracks)
        if layout == 0 or length in _SIZE_525:
            self._media = MagneticMedia.FLOPPY_525
        else:
            self._media = MagneticMedia.FLOPPY_35 if length in _SIZE_35 else MagneticMedia.HARD_DISK
        with preserve_stream_position(payload):
            return _sector_filesystem(payload, length, layout == 1)

    @property
    def media(self: Self) -> str:
        return self._media


class AppleIISimSystemIIEHeader(
    FixedHeader,
    name='SimSystem IIE Signature',
    regex=re.compile(rb'SIMSYSTEM_IIE'),
    required=True,
    fields=(HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=13),),
    data=(HeaderDataMeta(name='Magic', type=bytes, validator=validate_via_header_regex, must_validate=True),),
):
    '''Signature at the start of a SimSystem IIE image.'''
    __slots__ = ()


class AppleIISimSystemIIE(
    _AppleIIWrappedDisk,
    meta=_MagneticROMMeta,
    name='Apple II SimSystem Disk Image (IIE)',
    id='apple-ii-iie',
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    file_extensions=frozenset({'.iie'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    headers=(AppleIISimSystemIIEHeader,),
    file_size=FileSizeConstraint(minimum=88),
    multi_image=True,
):
    '''Read SimSystem sector images and variable-length nibble images.'''
    __slots__ = ()

    @classmethod
    def _check_layout(cls: type[AppleIISimSystemIIE], source: ROBinary, size: int) -> None:
        _read_iie(source, size)

    def _open_filesystem(self: Self, file: ROBinary) -> DOS33Image | ProDOSImage | None:
        self._missing = None
        with preserve_stream_position(file):
            file.seek(0)
            layout, table, size = _read_iie(file, self._parts['patched'].size)
        self._details = {'disk_layout': layout, 'track_count': 35}
        offset = 88 if layout == 3 else 30
        payload = _disk_part(file, offset, size)
        self._parts['image'] = self._parts['data'] = payload
        if layout == 3:
            with preserve_stream_position(payload):
                tracks = tuple(payload.read(length) if length else None for length in table)
            return self._decode_tracks(tracks)
        self._details['sector_order'] = tuple(table)
        # Physical sector numbers are recorded in storage order.
        physical = tuple(_LOGICAL.index(sector) for sector in range(16))
        extents = tuple(
            _Extent(start=track + table.index(sector) * SECTOR_SIZE, size=SECTOR_SIZE)
            for track in range(0, size, TRACK_SIZE)
            for sector in physical
        )
        with preserve_stream_position(payload):
            return _sector_filesystem(_Stream(payload, extents, 'DOS-order sectors'), size, False)


_MAI_SIGNATURE: Final = b'MEDNAFEN_SYSTEM_APPLE2'
_MAI_MAX_SIZE: Final = 1024 * 1024
_MAI_BOM: Final = b'\xef\xbb\xbf'
_MAI_TOKEN: Final = re.compile(rb'"(?:\\.|[^"\\])*"|\\[^ \t\v\f\r]|[^"\\ \t\v\f\r]+|[ \t\v\f\r]+|.')
_MAI_ESCAPE: Final = re.compile(rb'\\(x[0-9a-fA-F]{0,2}|o[0-7]{0,3}|[0-7]{1,3}|.)')
_MAI_ESCAPES: Final = frozendict(zip(b'abfnrtv', b'\a\b\f\n\r\t\v', strict=True))


def _mai_escape(match: re.Match[bytes]) -> bytes:
    sequence = match[1]
    first = sequence[0]
    if first == ord('x'):
        value = int(sequence[1:] or b'0', 16)
    elif first == ord('o'):
        value = int(sequence[1:] or b'0', 8)
    elif ord('0') <= first <= ord('7'):
        value = int(sequence, 8)
    else:
        value = _MAI_ESCAPES.get(first, first)
    return bytes((value & 0xff,))


def _mai_tokens(line: bytes) -> tuple[str, ...]:
    tokens: list[str] = []
    fragments: list[bytes] = []
    for match in _MAI_TOKEN.finditer(line):
        token = match[0]
        if token.isspace():
            if fragments:
                tokens.append(_MAI_ESCAPE.sub(_mai_escape, b''.join(fragments)).decode('utf-8', errors='replace'))
                fragments.clear()
        elif token in (b'"', b'\\'):
            raise ValueError('Unterminated MAI argument')
        else:
            fragments.append(token[1:-1] if token.startswith(b'"') else token)
    if fragments:
        tokens.append(_MAI_ESCAPE.sub(_mai_escape, b''.join(fragments)).decode('utf-8', errors='replace'))
    return tuple(tokens)


def _read_mai(source: ROBinary, size: int) -> InfoDict:
    if size > _MAI_MAX_SIZE:
        raise ValueError('MAI descriptor is too large')
    signature, _, body = source.read(size).partition(b'\n')
    if signature.removeprefix(_MAI_BOM).rstrip() != _MAI_SIGNATURE:
        raise ValueError('Invalid MAI signature')
    settings: InfoDict = {}
    entries: dict[str, str] = {}
    for line in body.split(b'\n'):
        if line.lstrip().startswith(b'#'):
            continue
        tokens = _mai_tokens(line)
        if not tokens:
            continue
        key, *values = tokens
        if not values:
            raise ValueError(f'Missing MAI values for {key}')
        settings[key] = tuple(values)
        if key.startswith('disk2.disks.') and len(values) >= 2:
            entries[key] = values[1]
        elif key == 'hdd' and len(values) >= 2:
            entries[key] = values[1]
    return {'settings': settings, 'entries': tuple(entries.values())}


class AppleIIMAIHeader(
    VariableHeader,
    name='Mednafen MAI Signature',
    regex=re.compile(rb'\A(?:' + _MAI_BOM + rb')?(' + _MAI_SIGNATURE + rb')'),
    min_offset=0,
    min_size=len(_MAI_SIGNATURE),
    max_size=len(_MAI_BOM) + len(_MAI_SIGNATURE),
    required=True,
    fields=(HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=len(_MAI_SIGNATURE)),),
    data=(HeaderDataMeta(name='Magic', type=bytes),),
):
    '''Signature at the start of a Mednafen MAI descriptor.'''
    __slots__ = ()


class AppleIIMAI(
    FlatROM,
    name='Mednafen Apple II Configuration (MAI)',
    id='apple-ii-mai',
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    file_extensions=frozenset({'.mai'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(AppleIIMAIHeader,),
    file_size=FileSizeConstraint(minimum=len(_MAI_SIGNATURE), maximum=_MAI_MAX_SIZE),
    supports_softpatching=False,
):
    '''A standalone Mednafen configuration reporting directives and disk references.'''
    __slots__ = ('_details',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        part = self._parts['data']
        with preserve_stream_position(part):
            part.seek(0)
            self._details = _read_mai(part, part.size)

    @classmethod
    def _match_format(cls: type[AppleIIMAI], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        result = super()._match_format(file, *args, **kwargs)
        return FormatMatch.BAD_STRUCTURE if result == FormatMatch.PARTIAL_STRUCTURE_MATCH else result

    @staticmethod
    def _header_valid(header: FixedHeader | VariableHeader, rom: ROBinary) -> bool:
        size = rom.seek(0, 2)
        rom.seek(0)
        try:
            _read_mai(rom, size)
        except ValueError:
            return False
        return True

    @property
    def info(self: Self) -> InfoDict:
        return super().info | self._details


#: The formats provided by this module.
FORMATS: Final = (
    AppleII2IMG,
    AppleIID13,
    AppleIIDOSOrder,
    AppleIIHDV,
    AppleIISimSystemIIE,
    AppleIIMAI,
    AppleIINIB,
    AppleIIProDOSOrder,
    AppleIIWOZ,
)
