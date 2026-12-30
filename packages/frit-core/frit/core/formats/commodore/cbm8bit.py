# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes shared by the Commodore 8-bit computers.'''

import re

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import partial, reduce
from operator import xor
from typing import TYPE_CHECKING
from zlib import crc32

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMFSImage, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM
from ...rom.fs.filesystem import _Directory, _Extent, _FilesystemFile, _Stream
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic.base import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...rom.magnetic.tape.csw import CSW_MAGIC
from ...rom.validated import ValidatedImage
from ...types.format import PRIORITY_HEURISTIC
lazy from ...file.tempfile import SpooledCompressedTempFile
lazy from ...rom.magnetic.tape.csw import read_csw
lazy from ...types.format import FormatMatch
lazy from ...util import file_size, new_output, preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence
    from pathlib import Path
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROM, ROMFSDir, ROMFSFile
    from ...rom.header.core import BaseHeader, VariableHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

# Track tables of GCR-encoded Commodore disk images.
#  G64 and G71 images follow the G64 chapter of the VICE file formats
# specification: a 12-byte header holding the signature, the version, the
# number of half-track entries, and the maximum stored track size is
# followed by a table of 32-bit little-endian file offsets of the stored
# half-tracks and a table of their speed zones. A speed zone below 4 applies
# to the whole half-track, and larger values are file offsets of per-byte
# speed zone data. Each stored half-track starts with its 16-bit
# little-endian size. G71 images store the half-tracks of the second side
# of a disk after those of the first side.
#  NIB images follow the NIB reader and writer of nibtools: a 256-byte header
# holding the `MNIB-1541-RAW` signature and the version is followed at
# offset $10 by pairs of half-track numbers, counting track 1 as half-track
# 2, and density flags, ending at the first pair with a half-track number of
# 0. The low 2 bits of each density flag give the speed zone. Each pair
# describes one 8192-byte capture of raw GCR data, which follows the header
# in the same order and holds more than one revolution of the half-track.
#  Sectors are decoded following the 1541 track layout. Each GCR byte encodes
# a nibble as 5 bits, so that two of them hold a byte. A sync mark of at
# least 10 consecutive 1 bits precedes each block. A header block holds
# $08, the checksum, the sector, the track, the two disk ID bytes, and two
# $0F bytes, where the checksum is the exclusive or of the sector, track,
# and ID bytes. The data block of the sector follows the header block after
# another sync mark, holding $07, the 256 bytes of the sector, and their
# exclusive or.

G64_MAGIC: Final = b'GCR-1541'
G71_MAGIC: Final = b'GCR-1571'
G64_HEADER_SIZE: Final = 0x0c

#: Number of half-track entries per side of G64 and G71 images, enough for 42 tracks and their half-tracks.
SIDE_HALF_TRACKS: Final = 84

NIB_MAGIC: Final = b'MNIB-1541-RAW'
NIB_HEADER_SIZE: Final = 0x100
NIB_TRACK_SIZE: Final = 0x2000
_NIB_TABLE: Final = 0x10


@dataclass(frozen=True, slots=True, kw_only=True)
class GCRTrack:
    '''A stored half-track of a GCR disk image.

       `half_track` counts track 1 of each side as half-track 2, and `density`
       is the speed zone of the whole half-track, or None if it varies along
       the half-track. `offset` and `size` locate the GCR data in the image.'''
    side: int
    half_track: int
    density: int | None
    offset: int
    size: int


def _u32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 4], 'little')


def read_g64(source: ROBinary, size: int) -> tuple[GCRTrack, ...]:
    '''Return the stored half-tracks of a G64 or G71 image of `size` bytes.

       Raises ValueError if the track tables or any stored half-track or speed
       zone data do not fit in the image, or if a stored half-track is larger
       than the maximum size given in the header.'''
    source.seek(0)
    header = source.read(G64_HEADER_SIZE)
    if len(header) != G64_HEADER_SIZE:
        raise ValueError('Truncated G64 header')
    entries = header[9]
    maximum = int.from_bytes(header[0x0a:0x0c], 'little')
    tables = source.read(entries * 8)
    if len(tables) != entries * 8:
        raise ValueError('Truncated G64 track tables')
    tracks = []
    for index in range(entries):
        offset = _u32(tables, index * 4)
        speed = _u32(tables, (entries + index) * 4)
        if not offset:
            continue
        source.seek(offset)
        length = source.read(2)
        if len(length) != 2:
            raise ValueError(f'Half-track entry {index} starts past the end of the image')
        track_size = int.from_bytes(length, 'little')
        if track_size > maximum:
            raise ValueError(f'Half-track entry {index} holds {track_size} bytes, more than the maximum of {maximum}')
        if offset + 2 + track_size > size:
            raise ValueError(f'Half-track entry {index} runs past the end of the image')
        if speed >= 4 and speed + (track_size + 3) // 4 > size:
            raise ValueError(f'Speed zone data of half-track entry {index} runs past the end of the image')
        side, half_track = divmod(index, SIDE_HALF_TRACKS)
        tracks.append(GCRTrack(
            side=side,
            half_track=half_track + 2,
            density=speed if speed < 4 else None,
            offset=offset + 2,
            size=track_size,
        ))
    return tuple(tracks)


def nib_tracks(header: bytes) -> tuple[GCRTrack, ...]:
    '''Return the captured half-tracks listed in the 256-byte header of a NIB image.

       Raises ValueError for half-track numbers outside the 42 tracks of a
       1541 disk and their half-tracks.'''
    tracks = []
    for index, position in enumerate(range(_NIB_TABLE, NIB_HEADER_SIZE, 2)):
        half_track, density = header[position], header[position + 1]
        if not half_track:
            break
        if not 2 <= half_track <= SIDE_HALF_TRACKS + 1:
            raise ValueError(f'Half-track {half_track} is not on a 1541 disk')
        tracks.append(GCRTrack(
            side=0,
            half_track=half_track,
            density=density & 0x03,
            offset=NIB_HEADER_SIZE + index * NIB_TRACK_SIZE,
            size=NIB_TRACK_SIZE,
        ))
    return tuple(tracks)


def read_nib(source: ROBinary, size: int) -> tuple[GCRTrack, ...]:
    '''Return the captured half-tracks of a NIB image of `size` bytes.

       Raises ValueError if the header is truncated or lists invalid
       half-tracks, or the image does not hold exactly one capture for each of
       them.'''
    source.seek(0)
    header = source.read(NIB_HEADER_SIZE)
    if len(header) != NIB_HEADER_SIZE:
        raise ValueError('Truncated NIB header')
    tracks = nib_tracks(header)
    expected = NIB_HEADER_SIZE + len(tracks) * NIB_TRACK_SIZE
    if size != expected:
        raise ValueError(f'NIB image holding {len(tracks)} half-tracks should be {expected} bytes, not {size}')
    return tracks


#: 5-bit GCR codes of the nibbles $0 to $F.
_GCR_CODES: Final = (0x0a, 0x0b, 0x12, 0x13, 0x0e, 0x0f, 0x16, 0x17, 0x09, 0x19, 0x1a, 0x1b, 0x0d, 0x1d, 0x1e, 0x15)

#: The bytes encoded by each valid pair of GCR codes, written as strings of 10 bits.
_DECODE: Final = frozendict({f'{_GCR_CODES[byte >> 4]:05b}{_GCR_CODES[byte & 0x0f]:05b}': byte for byte in range(0x100)})

_GCR_SYNC: Final = re.compile('1{10,}')
_HEADER_MARK: Final = 0x08
_DATA_MARK: Final = 0x07
_HEADER_SIZE: Final = 8
_DATA_SIZE: Final = 0x102
_SECTOR_SIZE: Final = 0x100

#: Number of bits after the end of a revolution searched for blocks that wrap around to the start of a track.
_WRAP_BITS: Final = (_HEADER_SIZE + _DATA_SIZE + 0x40) * 10


def _decode(bits: str, start: int, count: int) -> bytes | None:
    '''Decode `count` bytes from the GCR bits starting at `start`, or return None if any of them is invalid.'''
    out = bytearray(count)
    for index in range(count):
        position = start + index * 10
        byte = _DECODE.get(bits[position:position + 10])
        if byte is None:
            return None
        out[index] = byte
    return bytes(out)


def decode_track(data: bytes, track: int, *, circular: bool) -> dict[int, bytes]:
    '''Decode the sectors of `track` from its GCR data.

       Returns the data of each sector whose header names the track and whose
       header and data checksums are correct, keeping the first copy of each.
       With `circular`, the data holds one revolution of the track, and blocks
       wrapping around from its end to its start are decoded as well.'''
    size = len(data) * 8
    bits = f'{int.from_bytes(data, "big"):0{size}b}' if data else ''
    if circular:
        bits += bits[:_WRAP_BITS]
    sectors: dict[int, bytes] = {}
    pending: int | None = None
    for sync in _GCR_SYNC.finditer(bits):
        start = sync.end()
        mark = _decode(bits, start, 1)
        if mark == bytes((_HEADER_MARK,)) and sync.start() < size:
            header = _decode(bits, start, _HEADER_SIZE)
            valid = header is not None and header[1] == reduce(xor, header[2:6]) and header[3] == track
            pending = header[2] if valid and header is not None else None
        elif mark == bytes((_DATA_MARK,)) and pending is not None:
            block = _decode(bits, start, _DATA_SIZE)
            if block is not None and block[-1] == reduce(xor, block[1:-1]):
                sectors.setdefault(pending, block[1:-1])
            pending = None
        else:
            pending = None
    return sectors


def decode_tracks(tracks: Mapping[int, bytes], *, circular: bool) -> dict[int, dict[int, bytes]]:
    '''Decode the sectors of each track from its GCR data, keyed by track number, leaving out tracks without any.'''
    decoded = {track: decode_track(data, track, circular=circular) for track, data in tracks.items()}
    return {track: sectors for track, sectors in decoded.items() if sectors}


def build_image(tracks: Mapping[int, Mapping[int, bytes]], geometry: Geometry) -> tuple[bytes, int]:
    '''Build the sector data of a disk from its decoded sectors, keyed by track and sector number.

       Returns the sector data, in which sectors that could not be decoded
       hold zeros, and the number of such sectors.'''
    image = bytearray(geometry.size)
    missing = 0
    for track, count in enumerate(geometry.tracks, 1):
        sectors = tracks.get(track, {})
        for sector in range(count):
            if (contents := sectors.get(sector)) is None:
                missing += 1
            else:
                offset = geometry.offset(track, sector)
                image[offset:offset + _SECTOR_SIZE] = contents
    return bytes(image), missing

# The LZ77 coding of the Basic Compression Library, which nibtools uses to compress NBZ images.
#  A stream starts with a marker byte, chosen by the encoder as the least
# common byte of the data. Every other byte is copied to the output as is,
# except the marker, which is followed either by a 0 byte, standing for the
# marker byte itself, or by the length and the offset back from the end of
# the output of a string to copy from the output written so far. The length
# and offset are big-endian variable-length integers made of 7-bit groups,
# in which every byte except the last has bit 7 set. The copied string may
# overlap the bytes it produces. A stream holding only the marker decodes to
# nothing.

#: Largest offset of the strings copied by the encoder, as in the Basic Compression Library.
_MAX_OFFSET: Final = 100000

#: Smallest length of a copied string worth coding for each offset size, as in the Basic Compression Library.
_MIN_LENGTHS: Final = ((0x7f, 4), (0x3fff, 5), (0x1fffff, 6), (0xfffffff, 7))
_ANY_OFFSET_LENGTH: Final = 8
_KEY_SIZE: Final = 4


def _read_number(data: bytes, position: int) -> tuple[int, int]:
    '''Read a variable-length integer at `position`, returning it and the position after it.'''
    value = 0
    while True:
        if position >= len(data):
            raise ValueError('Truncated LZ77 stream')
        byte = data[position]
        position += 1
        value = (value << 7) | (byte & 0x7f)
        if not byte & 0x80:
            return value, position


def _write_number(value: int) -> bytes:
    '''Encode a variable-length integer.'''
    groups = [value & 0x7f]
    value >>= 7
    while value:
        groups.append((value & 0x7f) | 0x80)
        value >>= 7
    return bytes(reversed(groups))


def decompress(data: bytes, limit: int | None = None) -> bytes:
    '''Decode an LZ77 stream, stopping early once at least `limit` bytes have been decoded if given.

       Raises ValueError for empty or truncated streams and for strings
       copied from before the start of the output.'''
    if not data:
        raise ValueError('Empty LZ77 stream')
    marker = data[0]
    out = bytearray()
    position = 1
    while position < len(data) and (limit is None or len(out) < limit):
        symbol = data[position]
        position += 1
        if symbol != marker:
            out.append(symbol)
            continue
        if position >= len(data):
            raise ValueError('Truncated LZ77 stream')
        if not data[position]:
            out.append(marker)
            position += 1
            continue
        length, position = _read_number(data, position)
        offset, position = _read_number(data, position)
        if not 0 < offset <= len(out):
            raise ValueError(f'LZ77 string at offset {offset} starts before the {len(out)} bytes decoded so far')
        pattern = out[-offset:]
        out += (pattern * (length // offset + 1))[:length]
    return bytes(out)


def _match_length(data: bytes, start: int, source: int, limit: int) -> int:
    '''Return the length of the longest string of at most `limit` bytes at `start` that equals the one at `source`.'''
    low, high = 0, 1
    while high <= limit and data[start:start + high] == data[source:source + high]:
        low, high = high, high * 2
    high = min(high, limit + 1)
    while high - low > 1:
        middle = (low + high) // 2
        if data[start:start + middle] == data[source:source + middle]:
            low = middle
        else:
            high = middle
    return low


def compress(data: bytes) -> bytes:
    '''Encode data as an LZ77 stream.

       Strings are matched greedily against the last earlier occurrence of
       their first 4 bytes within the largest offset of the Basic Compression
       Library, and coded under the same rules for their minimum lengths.'''
    if not data:
        return b''
    counts = [0] * 0x100
    for byte in data:
        counts[byte] += 1
    marker = counts.index(min(counts))
    escaped = bytes((marker, 0))
    out = bytearray((marker,))
    last: dict[bytes, int] = {}
    position = 0
    while position < len(data):
        key = data[position:position + _KEY_SIZE]
        source = last.get(key) if len(key) == _KEY_SIZE else None
        last[key] = position
        if source is not None and position - source <= _MAX_OFFSET:
            offset = position - source
            length = _match_length(data, position, source, len(data) - position)
            minimum = next((size for largest, size in _MIN_LENGTHS if offset <= largest), _ANY_OFFSET_LENGTH)
            if length >= min(minimum, _ANY_OFFSET_LENGTH):
                out.append(marker)
                out += _write_number(length)
                out += _write_number(offset)
                position += length
                continue
        byte = data[position]
        out += escaped if byte == marker else bytes((byte,))
        position += 1
    return bytes(out)

# Read-only access to Commodore DOS filesystems on sector images.
#  This follows the D64, D71, D81, D80, and D82 chapters of the VICE file
# formats specification. A disk is a sequence of 256-byte sectors grouped
# into tracks numbered from 1, whose sector counts depend on the drive. The
# header sector holds the disk name, ID, and DOS type, and the directory is a
# chain of sectors holding eight 32-byte entries each. Files are chains of
# sectors whose first two bytes link to the next sector, or for the last
# sector hold 0 and the index of its last used byte. Native partitions of
# CMD drives also hold subdirectories, whose directory entries have type 6
# and link to a header sector laid out like the header of the partition,
# which links in turn to the directory of the subdirectory.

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


def petscii_path_name(raw: bytes) -> str:
    '''Turn a PETSCII name padded with $A0 into a path component, escaping bytes that cannot be used literally.'''
    raw = raw.split(bytes((_PAD,)), 1)[0]
    text = ''.join(chr(byte) if 32 <= byte < 127 and byte not in (37, 47, 92) else f'%{byte:02X}' for byte in raw)
    return text.replace('.', '%2E') if text in ('.', '..') else text


def _read_cbmdos(source: ROBinary, offset: int, size: int) -> bytes:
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
        data = _read_cbmdos(source, offset, SECTOR_SIZE)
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


def probe_cbmdos(source: ROBinary, geometry: Geometry, base: int = 0) -> bool:
    '''Return whether the image holds a Commodore DOS header with a plausible DOS type and a complete directory chain.'''
    try:
        header = _read_cbmdos(source, base + geometry.offset(*geometry.header), SECTOR_SIZE)
        if not _DOS_TYPE.fullmatch(header[geometry.dos_type_offset:geometry.dos_type_offset + 2]):
            return False
        for _entry in _directory(source, base, geometry):
            pass
    except ValueError:
        return False
    return True


def header_info(source: ROBinary, geometry: Geometry, base: int = 0) -> dict[str, str]:
    '''Return the disk name, ID, and DOS type from the header sector.'''
    header = _read_cbmdos(source, base + geometry.offset(*geometry.header), SECTOR_SIZE)
    return {
        'disk_name': petscii_path_name(header[geometry.name_offset:geometry.name_offset + _NAME_SIZE]),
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
        stem = petscii_path_name(entry[5:5 + _NAME_SIZE])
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
            header = _read_cbmdos(source, base + index * SECTOR_SIZE, SECTOR_SIZE)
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

# Partition tables of CMD FD-2000 and FD-4000 disk images.
#  This follows the D1M, D2M, and D4M handling of VICE. An image is a
# sequence of 256-byte sectors ending with the system partition, whose sixth
# sector holds the `CMD FD SERIES` signature at offset $F0 and the default
# partition number at offset $E2. The partition table follows in the four
# sectors starting with the ninth sector of the system partition, as 32
# entries of 32 bytes. Entry 0 describes the system partition itself, and
# each other entry in use holds the partition type at offset 2, the name at
# offset 5, and the start and size of the partition in 512-byte blocks as
# 24-bit big-endian values at offsets $15 and $1D.

#: Signature of the system partition of CMD FD images.
FD_MAGIC: Final = b'CMD FD SERIES   '

#: Number of sectors at the end of an image that hold the system partition, by the number of sectors in the image.
SYSTEM_SECTORS: Final = frozendict({
    3240: 40,
    6480: 80,
    12960: 160,
})

#: Names of the partition types.
PARTITION_TYPES: Final = frozendict({
    1: 'Native',
    2: '1541 emulation',
    3: '1571 emulation',
    4: '1581 emulation',
    5: '1581 CP/M emulation',
})

_BLOCK_SIZE: Final = 0x200
_PARTITION_ENTRY_SIZE: Final = 0x20
_ENTRIES: Final = 32
_HEADER_SECTOR: Final = 5
_TABLE_SECTOR: Final = 8
_SYSTEM_TYPE: Final = 0xff


def native(tracks: int) -> Geometry:
    '''Return the geometry of a native partition holding `tracks` tracks of 256 sectors.'''
    return Geometry(
        drive='CMD native', tracks=(0x100,) * tracks, header=(1, 1),
        name_offset=0x04, id_offset=0x16, dos_type_offset=0x19, directory=(1, 0x22),
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class Partition:
    '''A partition of a CMD FD image, located by its byte offset and size in the image.'''
    number: int
    kind: int
    name: str
    offset: int
    size: int

    @property
    def type_name(self: Self) -> str:
        '''The name of the partition type.'''
        return PARTITION_TYPES.get(self.kind, f'Unknown ({self.kind})')

    @property
    def geometry(self: Self) -> Geometry | None:
        '''The layout of the Commodore DOS disk in the partition, or None if it holds none that fits.'''
        match self.kind:
            case 1:
                geometry = native(self.size // (0x100 * SECTOR_SIZE))
            case 2:
                geometry = D64_35
            case 3:
                geometry = D71
            case 4:
                geometry = D81
            case _:
                return None
        return geometry if 0 < geometry.size <= self.size else None


def _read_cmdfd(source: ROBinary, offset: int, size: int) -> bytes:
    source.seek(offset)
    data = source.read(size)
    if len(data) != size:
        raise ValueError('Truncated CMD FD image')
    return data


def system_offset(sectors: int) -> int:
    '''Return the byte offset of the system partition of an image of `sectors` sectors.'''
    return (sectors - SYSTEM_SECTORS[sectors]) * SECTOR_SIZE


def probe_cmdfd(source: ROBinary, sectors: int) -> bool:
    '''Return whether an image of `sectors` sectors holds a CMD FD system partition.'''
    try:
        header = _read_cmdfd(source, system_offset(sectors) + _HEADER_SECTOR * SECTOR_SIZE, SECTOR_SIZE)
    except ValueError:
        return False
    return header[0xf0:0x100] == FD_MAGIC


def read_table(source: ROBinary, sectors: int) -> tuple[int, tuple[Partition, ...]]:
    '''Return the default partition number and the partitions of an image of `sectors` sectors.

       Partitions that extend into the system partition are left out.'''
    system = system_offset(sectors)
    header = _read_cmdfd(source, system + _HEADER_SECTOR * SECTOR_SIZE, SECTOR_SIZE)
    table = _read_cmdfd(source, system + _TABLE_SECTOR * SECTOR_SIZE, _ENTRIES * _PARTITION_ENTRY_SIZE)
    partitions = []
    for number in range(1, _ENTRIES):
        entry = table[number * _PARTITION_ENTRY_SIZE:(number + 1) * _PARTITION_ENTRY_SIZE]
        kind = entry[2]
        if kind in (0, _SYSTEM_TYPE):
            continue
        offset = int.from_bytes(entry[0x15:0x18], 'big') * _BLOCK_SIZE
        size = int.from_bytes(entry[0x1d:0x20], 'big') * _BLOCK_SIZE
        if not size or offset + size > system:
            continue
        partitions.append(Partition(number=number, kind=kind, name=petscii_path_name(entry[5:0x15]), offset=offset, size=size))
    return header[0xe2], tuple(partitions)

# Chunk streams of NRZI flux pulse disk images in P64 format.
#  P64 images follow the P64 chapter of the VICE file formats specification
# and the P64 reader of VICE, with every value little-endian. A 24-byte
# header holding the `P64-1541` signature, the version, which is 0, flags
# telling whether the disk is write protected (bit 0) and double sided (bit
# 1), and the size and CRC-32 of the chunk stream is followed by the chunk
# stream. Each chunk starts with a 4-byte signature, the size of its data,
# and the CRC-32 of its data, which is 0 for empty chunks. `HTP` chunks,
# whose fourth signature byte holds the half-track, counting track 1 as
# half-track 2, in its low 7 bits and the side in bit 7, hold the number of
# flux pulses on the half-track and the size of the range-coded pulse data
# that follows them. An empty `DONE` chunk ends the stream, and other chunks
# are ignored.

#: Signature of P64 images.
MAGIC: Final = b'P64-1541'

#: Size of the header of P64 images.
P64_HEADER_SIZE: Final = 0x18

#: Size of the header of each chunk.
_CHUNK_HEADER_SIZE: Final = 12

#: Size of the pulse count and data size at the start of `HTP` chunks.
_TRACK_HEADER_SIZE: Final = 8

#: Signature of the chunk ending the stream.
_DONE: Final = b'DONE'

#: Signature of half-track chunks, without the half-track byte.
_HALF_TRACK: Final = b'HTP'

#: Range of half-tracks stored by VICE.
FIRST_HALF_TRACK: Final = 2
LAST_HALF_TRACK: Final = 85


@dataclass(frozen=True, slots=True)
class FluxTrack:
    '''A half-track stored in a P64 image.'''
    #: Side of the disk, 0 for the first side and 1 for the second.
    side: int
    #: Half-track number, counting track 1 as half-track 2.
    half_track: int
    #: Number of flux pulses on the half-track.
    pulses: int
    #: Size of the range-coded pulse data.
    size: int


def _half_track(signature: bytes, data: bytes) -> FluxTrack:
    '''Return the half-track stored in an `HTP` chunk.'''
    side, half_track = signature[3] >> 7, signature[3] & 0x7f
    if len(data) < _TRACK_HEADER_SIZE:
        raise ValueError(f'Truncated P64 chunk of half-track {half_track} on side {side}')
    size = _u32(data, 4)
    if _TRACK_HEADER_SIZE + size > len(data):
        raise ValueError(f'Pulse data of half-track {half_track} on side {side} runs past the end of its chunk')
    return FluxTrack(side, half_track, _u32(data, 0), size)


def read_p64(source: ROBinary, size: int) -> tuple[FluxTrack, ...]:
    '''Return the half-tracks stored in a P64 image of `size` bytes, in the order of their chunks.

       Raises ValueError if the header, the chunk stream, or a chunk is
       truncated or has a bad checksum, if a half-track chunk does not hold
       its pulse data, or if a half-track is stored more than once. Chunks
       after the `DONE` chunk and data after the chunk stream are ignored.'''
    source.seek(0)
    header = source.read(P64_HEADER_SIZE)
    if len(header) != P64_HEADER_SIZE:
        raise ValueError('Truncated P64 header')
    stream_size = _u32(header, 0x10)
    if P64_HEADER_SIZE + stream_size > size:
        raise ValueError(f'P64 chunk stream of {stream_size} bytes runs past the end of the image')
    stream = source.read(stream_size)
    if crc32(stream) != _u32(header, 0x14):
        raise ValueError('P64 chunk stream checksum does not match')
    tracks: dict[tuple[int, int], FluxTrack] = {}
    position = 0
    while position < len(stream):
        chunk = stream[position:position + _CHUNK_HEADER_SIZE]
        if len(chunk) != _CHUNK_HEADER_SIZE:
            raise ValueError(f'Truncated P64 chunk header at offset {P64_HEADER_SIZE + position}')
        signature, length = chunk[:4], _u32(chunk, 4)
        position += _CHUNK_HEADER_SIZE
        data = stream[position:position + length]
        position += length
        if len(data) != length:
            raise ValueError(f'P64 chunk {signature!r} runs past the end of the chunk stream')
        if (crc32(data) if data else 0) != _u32(chunk, 8):
            raise ValueError(f'P64 chunk {signature!r} checksum does not match')
        if signature == _DONE:
            break
        if signature[:3] == _HALF_TRACK and FIRST_HALF_TRACK <= signature[3] & 0x7f <= LAST_HALF_TRACK:
            track = _half_track(signature, data)
            if (track.side, track.half_track) in tracks:
                raise ValueError(f'Half-track {track.half_track} on side {track.side} is stored more than once')
            tracks[track.side, track.half_track] = track
    return tuple(tracks.values())

# Directories of tape images in T64 format.
#  T64 images follow the T64 chapter of the VICE file formats specification
# and the T64 reader of VICE, with every value little-endian. A 64-byte
# header holding a signature padded with zeros to 32 bytes, the version, the
# number of directory entries, the number of used entries, and a description
# padded with spaces is followed by the 32-byte directory entries and the
# contents of the files. Each directory entry holds the entry type, which is
# 0 for free entries, the CBM file type, the start and end addresses of the
# file, the offset of its contents in the image, and its name padded with
# spaces.
#  Many images hold wrong end addresses, so as in VICE the size of each file
# is the distance from its contents to those of the next file, and that of
# the last file is limited to the end of the image. Headers listing no
# directory entries are read as listing one, as in VICE.
#  The files of an image are exposed as a filesystem named after its
# description. Each file is named after its entry with its CBM file type as
# the extension, and PRG files start with their start address, as on disk.

#: Signatures that T64 images may start with, as accepted by VICE.
SIGNATURES: Final = (b'C64 tape image file', b'C64S tape file', b'C64S tape image file')

#: Size of the header of T64 images.
T64_HEADER_SIZE: Final = 0x40

#: Size of each directory entry.
ENTRY_SIZE: Final = 0x20


@dataclass(frozen=True, slots=True)
class T64Entry:
    '''A used directory entry of a T64 image.'''
    #: Position of the entry in the directory.
    index: int
    #: Entry type, 1 for normal tape files.
    entry_type: int
    #: CBM file type, 0 for C64S session snapshots.
    file_type: int
    #: Start address of the file.
    start: int
    #: End address of the file as stored in the entry.
    end: int
    #: Offset of the contents of the file in the image.
    offset: int
    #: Size of the contents of the file, or None if they do not start inside the image after the directory.
    size: int | None
    #: Name of the file, without its padding.
    name: bytes


def directory_entries(header: bytes) -> int:
    '''Return the number of directory entries listed in a header, reading 0 as 1.'''
    return max(int.from_bytes(header[0x22:0x24], 'little'), 1)


def read_t64(source: ROBinary, size: int) -> tuple[T64Entry, ...]:
    '''Return the used directory entries of a T64 image of `size` bytes, in directory order.

       Raises ValueError if the header is truncated, lists more used entries
       than directory entries, or lists more directory entries than the image
       holds.'''
    source.seek(0)
    header = source.read(T64_HEADER_SIZE)
    if len(header) != T64_HEADER_SIZE:
        raise ValueError('Truncated T64 header')
    entries = directory_entries(header)
    used = int.from_bytes(header[0x24:0x26], 'little')
    if used > entries:
        raise ValueError(f'T64 header lists {used} used entries but only {entries} directory entries')
    data_start = T64_HEADER_SIZE + entries * ENTRY_SIZE
    if data_start > size:
        raise ValueError(f'T64 directory of {entries} entries runs past the end of the image')
    directory = source.read(entries * ENTRY_SIZE)
    records = [directory[index * ENTRY_SIZE:(index + 1) * ENTRY_SIZE] for index in range(entries)]
    listed = [(index, record) for index, record in enumerate(records) if record[0]]
    starts = sorted({
        offset for _, record in listed
        if data_start <= (offset := int.from_bytes(record[8:12], 'little')) <= size
    })
    result = []
    for index, record in listed:
        start, end = int.from_bytes(record[2:4], 'little'), int.from_bytes(record[4:6], 'little')
        offset = int.from_bytes(record[8:12], 'little')
        length: int | None = None
        if offset in starts:
            position = starts.index(offset)
            if position + 1 < len(starts):
                length = starts[position + 1] - offset
            else:
                length = min((end - start) & 0xffff, size - offset)
        result.append(T64Entry(index, record[0], record[1], start, end, offset, length, record[16:32].rstrip(b' \0')))
    return tuple(result)


def file_type_name(file_type: int) -> str:
    '''Return the name of a CBM file type, which is `FRZ` for C64S session snapshots.'''
    if not file_type:
        return 'FRZ'
    return FILE_TYPES[file_type & 0x07] if file_type & 0x07 < len(FILE_TYPES) else f'{file_type & 0x0f:X}'


class _T64File(_FilesystemFile['T64Image']):
    __slots__ = ()

    def __init__(
        self: Self,
        source: ROBinary,
        image: T64Image,
        extents: tuple[_Extent, ...],
        filename: str,
        metadata: Mapping[str, object],
    ) -> None:
        super().__init__(source, image, extents, filename)
        self._stat_metadata.update(metadata)


class T64Image(_Stream, ROMFSImage):
    '''The files of a T64 image of `size` bytes in `source`, listed by its used directory entries.

       Files whose contents do not start inside the image after the directory
       are left out.'''
    __slots__ = ('_children',)
    FORMAT: ClassVar[str] = 'Commodore T64'

    def __init__(self: Self, source: ROBinary, entries: tuple[T64Entry, ...], size: int, description: str) -> None:
        super().__init__(source, (_Extent(start=0, size=size),), description)
        children: dict[str, ROMFSDir | ROMFSFile] = {}
        for entry in entries:
            if entry.size is None:
                continue
            type_name = file_type_name(entry.file_type)
            stem = f'{petscii_path_name(entry.name)}.{type_name.lower()}'
            filename = stem
            suffix = 2
            while filename in children:
                filename = f'{stem}~{suffix}'
                suffix += 1
            extents: tuple[_Extent, ...] = (_Extent(start=entry.offset, size=entry.size),) if entry.size else ()
            if type_name == 'PRG':
                extents = (_Extent(start=None, size=2, data=entry.start.to_bytes(2, 'little')), *extents)
            metadata = {
                'file_type': type_name,
                'entry_type': entry.entry_type,
                'start_address': entry.start,
                'end_address': (entry.start + entry.size) & 0xffff,
            }
            children[filename] = _T64File(source, self, extents, filename, metadata)
        self._stat_metadata['filesystem'] = self.FORMAT
        self._children = frozendict(children)

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children

# Pulse data of raw Commodore tape images in TAP format.
#  TAP images follow the TAP chapter of the VICE file formats specification
# and the TAP reader of VICE. A 20-byte header holding the `C64-TAPE-RAW` or
# `C16-TAPE-RAW` signature, the version, the platform, the video standard, a
# reserved byte, and the 32-bit little-endian size of the pulse data is
# followed by the pulse data. Each byte of the pulse data is the length of a
# pulse in units of 8 cycles of the tape timer clock of the platform. In
# version 0, a 0 byte stands for a pulse longer than 255 units. From version
# 1 on, a 0 byte is followed by the exact length of the pulse in cycles as a
# 24-bit little-endian value. Version 2, used for C16 and Plus/4 tapes, stores
# half-waves rather than whole pulses in the same way.
#  As in VICE, the pulse data runs to the end of the image whatever size the
# header gives.

#: Size of the header of TAP images.
TAP_HEADER_SIZE: Final = 0x14

#: Smallest amount of pulse data accepted by VICE.
MINIMUM_DATA: Final = 3

#: Highest known version.
LATEST_VERSION: Final = 2

#: Names of the platforms in the header.
PLATFORMS: Final = ('C64', 'VIC-20', 'C16 / Plus/4', 'PET', 'CBM-II C5x0', 'CBM-II C6x0 / C7x0')

#: Names of the video standards in the header.
VIDEO_STANDARDS: Final = ('PAL', 'NTSC', 'Old NTSC', 'PAL-N')

#: Tape timer clock rates in Hz of each platform and video standard, from VICE.
CLOCK_RATES: Final = frozendict({
    (0, 0): 985248,
    (0, 1): 1022730,
    (0, 2): 1022730,
    (0, 3): 1023440,
    (1, 0): 1108405,
    (1, 1): 1022727,
    (2, 0): 886724,
    (2, 1): 894886,
    (3, 0): 1000000,
    (3, 1): 1000000,
    (4, 0): 985248,
    (4, 1): 1022730,
    (5, 0): 2000000,
    (5, 1): 2000000,
})

#: Number of cycles in each unit of a pulse length byte.
_UNIT: Final = 8

#: Length in cycles assumed for the overflow pulses of version 0.
_OVERFLOW: Final = 0x100 * _UNIT

#: Size of the exact pulse lengths following 0 bytes from version 1 on.
_LONG_SIZE: Final = 3


def lookup_name(names: tuple[str, ...], value: int) -> str:
    '''Return the name of a platform or video standard, or the value if it is unknown.'''
    return names[value] if value < len(names) else f'Unknown ({value})'


def pulses(data: bytes, version: int) -> tuple[int, int]:
    '''Return the number of pulses or half-waves in pulse data and their total length in cycles.

       An exact pulse length cut off by the end of the data is ignored.'''
    if not version:
        return len(data), sum(data) * _UNIT + data.count(0) * _OVERFLOW
    count = cycles = position = 0
    while (zero := data.find(0, position)) != -1:
        count += zero - position
        cycles += sum(data[position:zero]) * _UNIT
        exact = data[zero + 1:zero + 1 + _LONG_SIZE]
        position = zero + 1 + _LONG_SIZE
        if len(exact) == _LONG_SIZE:
            count += 1
            cycles += int.from_bytes(exact, 'little')
    tail = data[position:]
    return count + len(tail), cycles + sum(tail) * _UNIT

# Detection of the Commodore ROM tape encoding in CSW pulse streams.
#  The ROM tape routines of Commodore 8-bit computers follow the tape decoder
# of VICE. A pilot of short pulses precedes each block, whose bytes each
# start with a long and a medium pulse, followed by 8 bits, least
# significant first, and an odd parity bit. A short pulse followed by a
# medium one is a 0 bit, and a medium pulse followed by a short one is a 1
# bit, with long pulses read as medium ones. Every block starts with a
# synchronization countdown of 9 bytes, from $89 down to $81 for the first
# copy of the block and from $09 down to $01 for the second.
#  The pulses are measured over whole square waves, while CSW pulse streams
# hold half-waves, so pairs of half-waves are read as pulses. The C64,
# VIC-20, and PET ROM routines share the pulse lengths of the C64, which
# are checked against the clock rates of both the C64 and the VIC-20, while
# the C16 and Plus/4 ROM routines use pulses about twice as long.

@dataclass(frozen=True, slots=True)
class Timing:
    '''Pulse lengths of a family of ROM tape routines, in cycles of their tape timers, from VICE.'''
    #: Name of the machines using the pulse lengths.
    name: str
    #: Clock rates in Hz of the tape timers of the machines.
    clock_rates: tuple[int, ...]
    short: tuple[int, int]
    medium: tuple[int, int]
    long: tuple[int, int]

    def symbol(self: Timing, cycles: float) -> str:
        '''Return `S`, `M`, or `L` for a pulse of `cycles` cycles that is short, medium, or long, or `-` otherwise.'''
        for symbol, (low, high) in (('S', self.short), ('M', self.medium), ('L', self.long)):
            if low <= cycles <= high:
                return symbol
        return '-'


#: Pulse lengths of the supported ROM tape routines.
TIMINGS: Final = (
    Timing('C64 / VIC-20 / PET', (985248, 1108405), (288, 432), (440, 584), (592, 800)),
    Timing('C16 / Plus/4', (886724,), (288, 528), (560, 1056), (1200, 2112)),
)

#: Shortest pilot accepted by VICE.
_PILOT: Final = 32

#: Number of bytes in a synchronization countdown.
_COUNTDOWN: Final = 9

#: A pilot followed by a synchronization countdown, as pulse symbols. Pilots are only matched from their start, so
#: that runs of short pulses are scanned once.
_CSW_SYNC: Final = re.compile(f'(?<!S)S{{{_PILOT},}}((?:LM(?:S[ML]|[ML]S){{9}}){{{_COUNTDOWN}}})')


def _byte(symbols: str) -> int | None:
    '''Decode the symbols of one byte after its marker, or return None if its parity bit is wrong.'''
    bits = [int(symbols[index] != 'S') for index in range(0, 18, 2)]
    if bits[8] != 1 ^ reduce(xor, bits[:8]):
        return None
    return sum(bit << index for index, bit in enumerate(bits[:8]))


def _countdown(symbols: str) -> bool:
    '''Check that the symbols of 9 bytes hold a synchronization countdown.'''
    copy: int | None = None
    for index in range(_COUNTDOWN):
        value = _byte(symbols[index * 20 + 2:index * 20 + 20])
        if value is None:
            return False
        if copy is None:
            copy = value & 0x80
        if value != copy | (_COUNTDOWN - index):
            return False
    return True


def find_rom_tape(half_waves: Sequence[int], sample_rate: int) -> str | None:
    '''Return the name of the machines whose ROM tape routines recorded a block in a CSW pulse stream, or None.'''
    for timing in TIMINGS:
        for clock_rate in timing.clock_rates:
            scale = clock_rate / sample_rate
            symbols: dict[int, str] = {}
            for start in (0, 1):
                pulses = (half_waves[index] + half_waves[index + 1] for index in range(start, len(half_waves) - 1, 2))
                text = ''.join(
                    symbols.get(pulse) or symbols.setdefault(pulse, timing.symbol(pulse * scale)) for pulse in pulses
                )
                if any(_countdown(match[1]) for match in _CSW_SYNC.finditer(text)):
                    return timing.name
    return None


PLATFORM: Final = Platform.COMMODORE_8BIT

#: Size of the address space of the 6502 family CPUs used by the Commodore 8-bit computers.
_ADDRESS_SPACE: Final = 0x10000

#: Start of BASIC program memory on the Commodore 8-bit computers, used as the load address of BASIC programs.
BASIC_STARTS: Final = frozendict({
    0x0401: 'BASIC (PET, or VIC-20 with 3K expansion)',
    0x0801: 'BASIC (C64)',
    0x1001: 'BASIC (Plus/4, C16, or unexpanded VIC-20)',
    0x1201: 'BASIC (VIC-20 with 8K or larger expansion)',
    0x1c01: 'BASIC (C128)',
})


def _parse_program_type(header: BaseHeader) -> str:
    '''Describe the program by its load address.'''
    return BASIC_STARTS.get(header.fields.get_value(int, 'Load Address'), 'Machine code or data')


def _validate_program_end(load: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Check that the program data fits in the address space above its load address.'''
    end = load + file_size(file) - 2
    if end <= _ADDRESS_SPACE:
        return (True, '')
    return (False, f'Program data runs past the end of the address space to ${end:x}')


class CBMProgramHeader(
    FixedHeader,
    name='Program Header',
    regex=re.compile(rb'..', re.DOTALL),
    required=True,
    fields=(
        HeaderFieldMeta(name='Load Address', type=FieldType.INTEGER, size=2, little_endian=True),
    ),
    data=(
        HeaderDataMeta(name='Load Address', type=int, validator=_validate_program_end),
        HeaderDataMeta(name='Program Type', parser=_parse_program_type),
    ),
):
    '''Class for the load address at the start of Commodore program files.'''
    __slots__ = ()


class CBMProgram(
    FlatROM,
    name='Commodore Program File in PRG Format',
    id='commodore-8bit-prg',
    file_extensions=frozenset({
        '.prg',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(CBMProgramHeader,),
    file_size=FileSizeConstraint(
        minimum=3,
        maximum=_ADDRESS_SPACE + 2,
    ),
    priority=PRIORITY_HEURISTIC,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Commodore program files in PRG format.

       A PRG file holds a 2-byte little-endian load address followed by the
       data loaded there. Nothing else marks the format, so files are only
       detected by their extension, and match heuristically when they load at
       the start of BASIC memory of one of the Commodore 8-bit computers.'''
    __slots__ = ()

    @classmethod
    def _probe_structure(cls: type[CBMProgram], file: ROBinary, size: int) -> bool:
        return False

    @classmethod
    def _extra_match_checks(
        cls: type[CBMProgram],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
    ) -> FormatMatch:
        # A program that overruns the address space is not a PRG file, and
        # nothing else in the file could support a partial structure match.
        if result != FormatMatch.FULL_MATCH:
            return FormatMatch.BAD_STRUCTURE
        load = headers['Program Header'].fields.get_value(int, 'Load Address')
        return FormatMatch.HEURISTIC_MATCH if load in BASIC_STARTS else FormatMatch.EXTENSION_MATCH


class _CBMDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    base=True,
):
    '''Base class for Commodore DOS sector images, exposing the filesystem as the `data` part.

       `_layouts` maps each valid image size to the disk geometry and the
       offset of the sector data in the image. Sector data that does not run
       to the end of the image is followed by one error byte per sector.'''
    __slots__ = ('_disk_info', '_filesystem', '_geometry', '_errors', '_base', '_has_error_bytes')

    _layouts: ClassVar[Mapping[int, tuple[Geometry, int]]]
    _exposes_filesystem: ClassVar[bool] = True

    @classmethod
    def _layout(cls: type[_CBMDisk], file: ROBinary, size: int) -> tuple[Geometry, int] | None:
        '''Return the geometry and sector data offset of an image, or None if they cannot be determined.'''
        return cls._layouts.get(size)

    @classmethod
    def _match_headerless(cls: type[_CBMDisk], file: ROBinary, size: int, extension: FormatMatch) -> FormatMatch:
        if cls._layout(file, size) is None:
            return FormatMatch.INVALID
        return super()._match_headerless(file, size, extension)

    @classmethod
    def _heuristic_match(cls: type[_CBMDisk], file: ROBinary, size: int) -> bool:
        layout = cls._layout(file, size)
        assert layout is not None
        with stream_lock(file):
            return probe_cbmdos(file, *layout)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        with stream_lock(source), preserve_stream_position(source):
            size = file_size(source)
            layout = self._layout(source, size)
            if layout is None:
                raise ValueError(f'{size} bytes is not a valid size for {self.META.name}')
            self._geometry, base = layout
            self._base = base
            end = base + self._geometry.size
            self._errors = 0
            self._has_error_bytes = end < size
            if self._has_error_bytes:
                source.seek(end)
                self._errors = sum(1 for code in source.read(self._geometry.sectors) if code > 1)
            self._disk_info = header_info(source, self._geometry, base) if probe_cbmdos(source, self._geometry, base) else None
            usable = self._disk_info is not None and self._exposes_filesystem
            self._filesystem = CBMDOSImage(source, self._geometry, base) if usable else None
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @property
    def geometry(self: Self) -> Geometry:
        '''The layout of the disk.'''
        return self._geometry

    @property
    def has_error_bytes(self: Self) -> bool:
        '''Whether the sector data is followed by one error byte per sector.'''
        return self._has_error_bytes

    def read_disk(self: Self) -> bytes:
        '''Read the sector data of the disk and any error bytes that follow it.'''
        source = self._parts['patched']
        with stream_lock(source), preserve_stream_position(source):
            source.seek(self._base)
            return source.read(self._geometry.size + (self._geometry.sectors if self._has_error_bytes else 0))

    @property
    def filesystem(self: Self) -> CBMDOSImage | None:
        '''The Commodore DOS filesystem on the disk, or None if its header or directory is unusable.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        info: InfoDict = {
            'tracks': len(self._geometry.tracks),
            'error_sectors': self._errors,
        }
        if self._disk_info is not None:
            info.update(self._disk_info.items())
        if self._filesystem is not None:
            info['filesystem'] = self._filesystem.disk_info['filesystem']
        return super().info | info


def _with_errors(*geometries: Geometry) -> frozendict[int, tuple[Geometry, int]]:
    '''Map the sizes of images with and without error bytes to their geometries.'''
    return frozendict({
        size: (geometry, 0)
        for geometry in geometries
        for size in (geometry.size, geometry.size + geometry.sectors)
    })


def _convert_to_x64(source: ROM, target: Path) -> None:
    '''Prepend a version 1.02 X64 header for a 1541 drive to the sector data and error bytes of a D64 image.'''
    if not isinstance(source, _CBMDisk):
        raise ValueError(f'{source.META.id} is not a Commodore DOS disk image')
    header = (
        _X64_MAGIC + b'\x01\x02'
        + bytes((0x01, len(source.geometry.tracks), 0, int(source.has_error_bytes)))
        + bytes(_X64_HEADER_SIZE - 10)
    )
    with new_output(target) as out:
        out.write(header)
        out.write(source.read_disk())


def _strip_x64(source: ROM, target: Path, *, geometries: tuple[Geometry, ...]) -> None:
    '''Strip the header of an X64 image holding a disk with one of `geometries`.'''
    if not isinstance(source, _CBMDisk):
        raise ValueError(f'{source.META.id} is not a Commodore DOS disk image')
    if source.geometry not in geometries:
        raise ValueError(f'X64 image holds a {source.geometry.drive} disk rather than a {geometries[0].drive} disk')
    with new_output(target) as out:
        out.write(source.read_disk())


class CBMD64(
    _CBMDisk,
    meta=_MagneticROMMeta,
    name='Commodore 1541 Disk Image in D64 Format',
    id='commodore-8bit-d64',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({
        '.d64',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    file_size=FileSizeConstraint(
        minimum=D64_35.size,
        maximum=D64_42.size + D64_42.sectors,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
    converter=ROMConverter({
        'commodore-8bit-x64': partial(_strip_x64, geometries=(D64_35, D64_40, D64_42)),
    }),
):
    '''Class for sector images of 35, 40, and 42 track 1541 disks in D64 format.

       Images may be followed by one error byte per sector. Images holding a
       CBM DOS header and a complete directory chain match heuristically.'''
    __slots__ = ()

    _layouts = _with_errors(D64_35, D64_40, D64_42)


class CBMD71(
    _CBMDisk,
    meta=_MagneticROMMeta,
    name='Commodore 1571 Disk Image in D71 Format',
    id='commodore-8bit-d71',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({
        '.d71',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    file_size=FileSizeConstraint(
        minimum=D71.size,
        maximum=D71.size + D71.sectors,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
    converter=ROMConverter({
        'commodore-8bit-x64': partial(_strip_x64, geometries=(D71,)),
    }),
):
    '''Class for sector images of double-sided 1571 disks in D71 format.

       Both sides of the disk are stored in sequence as 70 tracks, and may
       be followed by one error byte per sector. Images holding a CBM DOS
       header and a complete directory chain match heuristically.'''
    __slots__ = ()

    _layouts = _with_errors(D71)


class CBMD81(
    _CBMDisk,
    meta=_MagneticROMMeta,
    name='Commodore 1581 Disk Image in D81 Format',
    id='commodore-8bit-d81',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({
        '.d81',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(
        minimum=D81.size,
        maximum=D81_83.size + D81_83.sectors,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
    converter=ROMConverter({
        'commodore-8bit-x64': partial(_strip_x64, geometries=(D81,)),
    }),
):
    '''Class for sector images of 1581 disks in D81 format.

       Images hold 80 tracks of 40 sectors, or the 81, 82, or 83 tracks
       supported by VICE, and may be followed by one error byte per sector.
       Images holding a CBM DOS header and a complete directory chain match
       heuristically.'''
    __slots__ = ()

    _layouts = _with_errors(D81, D81_81, D81_82, D81_83)


class CBMD80(
    _CBMDisk,
    meta=_MagneticROMMeta,
    name='Commodore 8050 Disk Image in D80 Format',
    id='commodore-8bit-d80',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({
        '.d80',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    file_size=FileSizeConstraint(
        minimum=D80.size,
        maximum=D80.size,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
    converter=ROMConverter({
        'commodore-8bit-x64': partial(_strip_x64, geometries=(D80,)),
    }),
):
    '''Class for sector images of single-sided 8050 disks in D80 format.

       Images hold 77 tracks of 23 to 29 sectors. Images holding a CBM DOS
       header and a complete directory chain match heuristically.'''
    __slots__ = ()

    _layouts = frozendict({D80.size: (D80, 0)})


class CBMD82(
    _CBMDisk,
    meta=_MagneticROMMeta,
    name='Commodore 8250 / SFD-1001 Disk Image in D82 Format',
    id='commodore-8bit-d82',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({
        '.d82',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    file_size=FileSizeConstraint(
        minimum=D82.size,
        maximum=D82.size,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
    converter=ROMConverter({
        'commodore-8bit-x64': partial(_strip_x64, geometries=(D82,)),
    }),
):
    '''Class for sector images of double-sided 8250 and SFD-1001 disks in D82 format.

       Both sides of the disk are stored in sequence as 154 tracks of 23 to
       29 sectors. Images holding a CBM DOS header and a complete directory
       chain match heuristically.'''
    __slots__ = ()

    _layouts = frozendict({D82.size: (D82, 0)})


class _CMDFDDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    base=True,
):
    '''Base class for sector images of CMD FD-2000 and FD-4000 disks.

       `_sectors` is the number of sectors on the disk. The sector data may be
       followed by one error byte per sector. Images holding the signature of
       the CMD FD system partition match heuristically. The Commodore DOS
       filesystem of each partition holding a usable one is exposed as the
       `fs0`, `fs1`, and later parts in partition table order, and that of the
       default partition, or failing that the first, as the `data` part.'''
    __slots__ = ('_default_partition', '_errors', '_filesystems', '_has_error_bytes', '_partitions', '_partition_info')

    _sectors: ClassVar[int]
    _default_partition: int | None
    _partitions: tuple[Partition, ...]

    @classmethod
    def _match_headerless(cls: type[_CMDFDDisk], file: ROBinary, size: int, extension: FormatMatch) -> FormatMatch:
        if size not in (cls._sectors * SECTOR_SIZE, cls._sectors * (SECTOR_SIZE + 1)):
            return FormatMatch.INVALID
        return super()._match_headerless(file, size, extension)

    @classmethod
    def _heuristic_match(cls: type[_CMDFDDisk], file: ROBinary, size: int) -> bool:
        with stream_lock(file):
            return probe_cmdfd(file, cls._sectors)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        data_size = self._sectors * SECTOR_SIZE
        with stream_lock(source), preserve_stream_position(source):
            size = file_size(source)
            if size not in (data_size, data_size + self._sectors):
                raise ValueError(f'{size} bytes is not a valid size for {self.META.name}')
            self._errors = 0
            self._has_error_bytes = size > data_size
            if self._has_error_bytes:
                source.seek(data_size)
                self._errors = sum(1 for code in source.read(self._sectors) if code > 1)
            table = read_table(source, self._sectors) if probe_cmdfd(source, self._sectors) else (None, ())
            self._default_partition, self._partitions = table
            self._filesystems = tuple(self._mount(source, partition) for partition in self._partitions)
            self._partition_info = tuple(map(self._describe, self._partitions, self._filesystems))
        mounted = tuple((partition, fs) for partition, fs in zip(self._partitions, self._filesystems) if fs is not None)
        self._parts.update((f'fs{index}', fs) for index, (_partition, fs) in enumerate(mounted))
        if mounted:
            default = (fs for partition, fs in mounted if partition.number == self._default_partition)
            self._parts['data'] = next(default, mounted[0][1])

    @staticmethod
    def _mount(source: ROBinary, partition: Partition) -> CBMDOSImage | None:
        '''Return the Commodore DOS filesystem of a partition, or None if it holds no usable one.'''
        geometry = partition.geometry
        if geometry is None or not probe_cbmdos(source, geometry, partition.offset):
            return None
        return CBMDOSImage(source, geometry, partition.offset)

    @staticmethod
    def _describe(partition: Partition, filesystem: CBMDOSImage | None) -> frozendict[str | int, InfoProp]:
        '''Describe a partition and the Commodore DOS filesystem it holds.'''
        info: InfoDict = {
            'number': partition.number,
            'name': partition.name,
            'type': partition.type_name,
            'offset': partition.offset,
            'size': partition.size,
        }
        if filesystem is not None:
            info.update(filesystem.disk_info.items())
        return frozendict(info)

    @property
    def has_error_bytes(self: Self) -> bool:
        '''Whether the sector data is followed by one error byte per sector.'''
        return self._has_error_bytes

    @property
    def partitions(self: Self) -> tuple[Partition, ...]:
        '''The partitions listed in the partition table, or nothing if the image has no system partition.'''
        return self._partitions

    @property
    def filesystems(self: Self) -> tuple[CBMDOSImage | None, ...]:
        '''The Commodore DOS filesystem of each partition, or None for partitions without a usable one.'''
        return self._filesystems

    @property
    def info(self: Self) -> InfoDict:
        info: InfoDict = {
            'error_sectors': self._errors,
            'partitions': self._partition_info,
        }
        if self._default_partition is not None:
            info['default_partition'] = self._default_partition
        return super().info | info


class CBMD1M(
    _CMDFDDisk,
    meta=_MagneticROMMeta,
    name='Commodore CMD FD-2000 / FD-4000 Double Density Disk Image in D1M Format',
    id='commodore-8bit-d1m',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({
        '.d1m',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(
        minimum=3240 * 0x100,
        maximum=3240 * 0x101,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for sector images of double density CMD FD-2000 and FD-4000 disks in D1M format.

       Images hold 3,240 sectors, the last 40 of which form the system
       partition holding the partition table.'''
    __slots__ = ()

    _sectors = 3240


class CBMD2M(
    _CMDFDDisk,
    meta=_MagneticROMMeta,
    name='Commodore CMD FD-2000 / FD-4000 High Density Disk Image in D2M Format',
    id='commodore-8bit-d2m',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({
        '.d2m',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(
        minimum=6480 * 0x100,
        maximum=6480 * 0x101,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for sector images of high density CMD FD-2000 and FD-4000 disks in D2M format.

       Images hold 6,480 sectors, the last 80 of which form the system
       partition holding the partition table.'''
    __slots__ = ()

    _sectors = 6480


class CBMD4M(
    _CMDFDDisk,
    meta=_MagneticROMMeta,
    name='Commodore CMD FD-4000 Extra Density Disk Image in D4M Format',
    id='commodore-8bit-d4m',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({
        '.d4m',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(
        minimum=12960 * 0x100,
        maximum=12960 * 0x101,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for sector images of extra density CMD FD-4000 disks in D4M format.

       Images hold 12,960 sectors, the last 160 of which form the system
       partition holding the partition table.'''
    __slots__ = ()

    _sectors = 12960


_X64_MAGIC: Final = b'C\x15Ad'
_X64_HEADER_SIZE: Final = 0x40

#: Drive types of X64 images, from the X64 chapter of the VICE file formats specification.
X64_DEVICES: Final = frozendict({
    0x00: '1540',
    0x01: '1541',
    0x02: '1542',
    0x03: '1551',
    0x04: '1570',
    0x05: '1571',
    0x06: '1572',
    0x08: '1581',
    0x10: '2031 / 4031',
    0x11: '2040 / 3040',
    0x12: '2041',
    0x18: '4040',
    0x20: '8050',
    0x21: '8060',
    0x22: '8061',
    0x30: 'SFD-1001',
    0x31: '8250',
    0x32: '8280',
})

#: Drive types whose disks use the 1541 layout, including single-sided disks of the 1571 and 1572.
_X64_1541_DEVICES: Final = frozenset({0x00, 0x01, 0x02, 0x03, 0x04, 0x10, 0x18})
_X64_D64_TRACKS: Final = frozendict({35: D64_35, 40: D64_40, 42: D64_42})


def x64_geometry(device: int, tracks: int, sides: int, data_size: int) -> Geometry | None:
    '''Return the geometry of the sector data of an X64 image, or None if no known layout fits it.

       A track count of 0, as written before version 1.02 of the header, is
       resolved from the size of the data. The data may be followed by one
       error byte per sector.'''
    candidates: tuple[Geometry, ...]
    if device in _X64_1541_DEVICES or (device in (0x05, 0x06) and not sides):
        candidates = tuple(_X64_D64_TRACKS.values()) if not tracks else tuple(filter(None, (_X64_D64_TRACKS.get(tracks),)))
    else:
        candidates = {0x05: (D71,), 0x06: (D71,), 0x08: (D81,), 0x20: (D80,), 0x30: (D82,), 0x31: (D82,)}.get(device, ())
    for geometry in candidates:
        if data_size in (geometry.size, geometry.size + geometry.sectors):
            return geometry
    return None


def _x64_layout(header: BaseHeader, size: int) -> Geometry | None:
    fields = header.fields
    return x64_geometry(
        fields.get_value(int, 'Device Type ID'),
        fields.get_value(int, 'Maximum Tracks'),
        fields.get_value(int, 'Sides'),
        size - _X64_HEADER_SIZE,
    )


def _validate_x64_device(device: int) -> ValidationStatus:
    if device in X64_DEVICES:
        return (True, '')
    return (False, f'Unknown X64 device type 0x{device:02x}')


def _validate_x64_layout(_tracks: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    if _x64_layout(header, file_size(file)) is not None:
        return (True, '')
    return (False, 'Image size does not match a disk layout of the device type and track count')


def _parse_x64_version(header: BaseHeader) -> str:
    return f'{header.fields.get_value(int, "Version Major")}.{header.fields.get_value(int, "Version Minor"):02d}'


def _parse_x64_device(header: BaseHeader) -> str:
    device = header.fields.get_value(int, 'Device Type ID')
    return X64_DEVICES.get(device, f'Unknown (0x{device:02x})')


def _parse_x64_description(header: BaseHeader) -> str:
    return header.fields.get_value(bytes, 'Description').split(b'\0', 1)[0].decode('latin-1')


class CBMX64Header(
    FixedHeader,
    name='X64 Header',
    regex=re.compile(re.escape(_X64_MAGIC) + rb'.{60}', re.DOTALL),
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='Version Major', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Version Minor', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Device Type ID', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Maximum Tracks', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Sides', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Error Data', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Reserved', type=FieldType.FIXED_STRING, size=0x16),
        HeaderFieldMeta(name='Description', type=FieldType.FIXED_STRING, size=0x20),
    ),
    data=(
        HeaderDataMeta(name='Version', parser=_parse_x64_version),
        HeaderDataMeta(name='Device Type ID', type=int, validator=_validate_x64_device),
        HeaderDataMeta(name='Device Type', parser=_parse_x64_device),
        HeaderDataMeta(name='Maximum Tracks', type=int, validator=_validate_x64_layout),
        HeaderDataMeta(name='Sides', type=int),
        HeaderDataMeta(name='Error Data', type=int),
        HeaderDataMeta(name='Description', parser=_parse_x64_description),
    ),
):
    '''Class for the 64-byte header of X64 disk images.'''
    __slots__ = ()


class CBMX64(
    _CBMDisk,
    meta=_MagneticROMMeta,
    name='Commodore Disk Image in X64 Format',
    id='commodore-8bit-x64',
    file_extensions=frozenset({
        '.x64',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    headers=(CBMX64Header,),
    file_size=FileSizeConstraint(
        minimum=_X64_HEADER_SIZE + D64_35.size,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
    converter=ROMConverter({
        'commodore-8bit-d64': _convert_to_x64,
    }),
):
    '''Class for Commodore disk images in the legacy VICE X64 format.

       A 64-byte header holding the `C\\x15Ad` magic, the header version, the
       drive type, the track count, the number of sides, an error data flag,
       and a description precedes the sector data of a D64, D71, D81, D80, or
       D82 image, which may be followed by one error byte per sector.'''
    __slots__ = ()

    _layouts = frozendict()

    @classmethod
    def _layout(cls: type[CBMX64], file: ROBinary, size: int) -> tuple[Geometry, int] | None:
        # The header has already been validated by the time the image is loaded.
        with preserve_stream_position(file):
            file.seek(0)
            header = CBMX64Header(file)
        geometry = _x64_layout(header, size)
        return None if geometry is None else (geometry, _X64_HEADER_SIZE)


def _validate_g64_version(version: int, _header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    if version == 0:
        return (True, '')
    return (False, f'Unknown G64 version {version}')


def _check_g64_tracks(entries: int, file: ROBinary, sides: int) -> ValidationStatus:
    '''Check the number of half-track entries of a disk with `sides` sides and that the stored half-tracks fit in the image.'''
    if not 0 < entries <= sides * SIDE_HALF_TRACKS:
        return (False, f'{entries} half-track entries is not valid for a disk with {sides} side(s)')
    with stream_lock(file), preserve_stream_position(file):
        try:
            read_g64(file, file_size(file))
        except ValueError as error:
            return (False, str(error))
    return (True, '')


def _validate_g64_tracks(entries: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    return _check_g64_tracks(entries, file, 1)


def _validate_g71_tracks(entries: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    return _check_g64_tracks(entries, file, 2)


def _g64_fields(magic: bytes) -> tuple[HeaderFieldMeta, ...]:
    return (
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=len(magic)),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Half-Track Entries', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Maximum Track Size', type=FieldType.INTEGER, size=2, little_endian=True),
    )


def _g64_data(validator: Callable[[int, BaseHeader, ROBinary], ValidationStatus]) -> tuple[HeaderDataMeta, ...]:
    return (
        HeaderDataMeta(name='Version', type=int, validator=_validate_g64_version),
        HeaderDataMeta(name='Half-Track Entries', type=int, validator=validator),
        HeaderDataMeta(name='Maximum Track Size', type=int),
    )


class CBMG64Header(
    FixedHeader,
    name='G64 Header',
    regex=re.compile(re.escape(G64_MAGIC) + rb'.{4}', re.DOTALL),
    required=True,
    fields=_g64_fields(G64_MAGIC),
    data=_g64_data(_validate_g64_tracks),
):
    '''Class for the 12-byte header of G64 disk images.'''
    __slots__ = ()


class CBMG71Header(
    FixedHeader,
    name='G71 Header',
    regex=re.compile(re.escape(G71_MAGIC) + rb'.{4}', re.DOTALL),
    required=True,
    fields=_g64_fields(G71_MAGIC),
    data=_g64_data(_validate_g71_tracks),
):
    '''Class for the 12-byte header of G71 disk images.'''
    __slots__ = ()


def _validate_nib_tracks(_table: bytes, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Check the captured half-tracks listed in the header and that the image holds one capture for each.'''
    with stream_lock(file), preserve_stream_position(file):
        try:
            read_nib(file, file_size(file))
        except ValueError as error:
            return (False, str(error))
    return (True, '')


def _parse_nib_half_tracks(header: BaseHeader) -> bool:
    return bool(header.fields.get_value(int, 'Half-Track Flag'))


class CBMNIBHeader(
    FixedHeader,
    name='NIB Header',
    regex=re.compile(re.escape(NIB_MAGIC) + rb'.{243}', re.DOTALL),
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=len(NIB_MAGIC)),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Reserved', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Half-Track Flag', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Track Table', type=FieldType.FIXED_STRING, size=0xf0),
    ),
    data=(
        HeaderDataMeta(name='Version', type=int),
        HeaderDataMeta(name='Half-Tracks Read', parser=_parse_nib_half_tracks),
        HeaderDataMeta(name='Track Table', type=bytes, validator=_validate_nib_tracks),
    ),
):
    '''Class for the 256-byte header of NIB disk images.'''
    __slots__ = ()


def _validate_p64_version(version: int, _header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    if version == 0:
        return (True, '')
    return (False, f'Unknown P64 version {version}')


def _validate_p64_chunks(_size: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Check the size and checksum of the chunk stream and every chunk in it.'''
    with stream_lock(file), preserve_stream_position(file):
        try:
            read_p64(file, file_size(file))
        except ValueError as error:
            return (False, str(error))
    return (True, '')


def _parse_p64_write_protected(header: BaseHeader) -> bool:
    return bool(header.fields.get_value(int, 'Flags') & 1)


def _parse_p64_sides(header: BaseHeader) -> int:
    return 2 if header.fields.get_value(int, 'Flags') & 2 else 1


class CBMP64Header(
    FixedHeader,
    name='P64 Header',
    regex=re.compile(re.escape(MAGIC) + rb'.{16}', re.DOTALL),
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=len(MAGIC)),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Flags', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Chunk Stream Size', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Chunk Stream Checksum', type=FieldType.INTEGER, size=4, little_endian=True),
    ),
    data=(
        HeaderDataMeta(name='Version', type=int, validator=_validate_p64_version),
        HeaderDataMeta(name='Write Protected', parser=_parse_p64_write_protected),
        HeaderDataMeta(name='Sides', parser=_parse_p64_sides),
        HeaderDataMeta(name='Chunk Stream Size', type=int, validator=_validate_p64_chunks),
        HeaderDataMeta(name='Chunk Stream Checksum', type=int),
    ),
):
    '''Class for the 24-byte header of P64 disk images.'''
    __slots__ = ()


def _validate_t64_entries(_entries: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Check the number of used entries and that the directory fits in the image.'''
    with stream_lock(file), preserve_stream_position(file):
        try:
            read_t64(file, file_size(file))
        except ValueError as error:
            return (False, str(error))
    return (True, '')


def _parse_t64_signature(header: BaseHeader) -> str:
    return header.fields.get_value(bytes, 'Signature').split(b'\0', 1)[0].decode('latin-1')


def _parse_t64_version(header: BaseHeader) -> str:
    version = header.fields.get_value(int, 'Version')
    return f'{version >> 8}.{version & 0xff}'


def _parse_t64_description(header: BaseHeader) -> str:
    return header.fields.get_value(bytes, 'Description').rstrip(b' \0').decode('latin-1')


class CBMT64Header(
    FixedHeader,
    name='T64 Header',
    regex=re.compile(b'(?=' + b'|'.join(re.escape(signature) for signature in SIGNATURES) + b').{64}', re.DOTALL),
    required=True,
    fields=(
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=0x20),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Directory Entries', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Used Entries', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Reserved', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Description', type=FieldType.FIXED_STRING, size=0x18),
    ),
    data=(
        HeaderDataMeta(name='Signature', parser=_parse_t64_signature),
        HeaderDataMeta(name='Version', parser=_parse_t64_version),
        HeaderDataMeta(name='Directory Entries', type=int, validator=_validate_t64_entries),
        HeaderDataMeta(name='Used Entries', type=int),
        HeaderDataMeta(name='Description', parser=_parse_t64_description),
    ),
):
    '''Class for the 64-byte header of T64 tape images.'''
    __slots__ = ()


def _validate_tap_version(version: int, _header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    if version <= LATEST_VERSION:
        return (True, '')
    return (False, f'Unknown TAP version {version}')


def _validate_tap_size(size: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Check that the pulse data is not cut short of the size given in the header.'''
    available = file_size(file) - TAP_HEADER_SIZE
    if size <= available:
        return (True, '')
    return (False, f'TAP header gives {size} bytes of pulse data but the image holds {available}')


def _parse_tap_signature(header: BaseHeader) -> str:
    return header.fields.get_value(bytes, 'Signature').decode('ascii')


def _parse_tap_platform(header: BaseHeader) -> str:
    return lookup_name(PLATFORMS, header.fields.get_value(int, 'Platform'))


def _parse_tap_video(header: BaseHeader) -> str:
    return lookup_name(VIDEO_STANDARDS, header.fields.get_value(int, 'Video Standard'))


class CBMTAPHeader(
    FixedHeader,
    name='TAP Header',
    regex=re.compile(rb'C(?:64|16)-TAPE-RAW.{8}', re.DOTALL),
    required=True,
    fields=(
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=12),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Platform', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Video Standard', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Reserved', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Data Size', type=FieldType.INTEGER, size=4, little_endian=True),
    ),
    data=(
        HeaderDataMeta(name='Signature', parser=_parse_tap_signature),
        HeaderDataMeta(name='Version', type=int, validator=_validate_tap_version),
        HeaderDataMeta(name='Platform', parser=_parse_tap_platform),
        HeaderDataMeta(name='Video Standard', parser=_parse_tap_video),
        HeaderDataMeta(name='Data Size', type=int, validator=_validate_tap_size),
    ),
):
    '''Class for the 20-byte header of raw Commodore tape images in TAP format.'''
    __slots__ = ()


class _GCRDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    base=True,
):
    '''Base class for GCR-encoded Commodore disk images, reporting the stored tracks and half-tracks.

       The sectors of the stored whole tracks are decoded into the sector data
       of a 1541 disk with as many tracks as needed to hold every decoded
       track, and the Commodore DOS filesystem on it, if usable, is exposed as
       the `data` and `fs0` parts. Tracks of the second side of a disk count
       on from track 35 of the first side. `_circular` tells whether each
       stored half-track holds exactly one revolution, so that blocks may wrap
       around from its end to its start.'''
    __slots__ = ('_decoded', '_disk_info', '_errors', '_filesystem', '_geometry', '_tracks')

    _circular: ClassVar[bool] = True
    _exposes_filesystem: ClassVar[bool] = True

    @classmethod
    def _read_tracks(cls: type[_GCRDisk], source: ROBinary, size: int) -> tuple[GCRTrack, ...]:
        '''Return the stored half-tracks of an image of `size` bytes, which are G64 track tables by default.'''
        return read_g64(source, size)

    @classmethod
    def _geometry_for(cls: type[_GCRDisk], tracks: Mapping[int, Mapping[int, bytes]]) -> Geometry:
        '''Return the geometry of a disk whose decoded sectors are keyed by track number.'''
        last = max(tracks, default=0)
        return D64_42 if last > 40 else D64_40 if last > 35 else D64_35

    def _gcr_source(self: Self) -> ROBinary:
        '''Return the stream holding the track tables and GCR data, which is the image itself by default.'''
        return self._parts['patched']

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._gcr_source()
        with stream_lock(source), preserve_stream_position(source):
            self._tracks = self._read_tracks(source, file_size(source))
            data: dict[int, bytes] = {}
            for track in self._tracks:
                number = track.half_track // 2
                if not track.half_track % 2 and (not track.side or number <= len(D64_35.tracks)):
                    source.seek(track.offset)
                    data[number + track.side * len(D64_35.tracks)] = source.read(track.size)
        sectors = decode_tracks(data, circular=self._circular)
        self._geometry = self._geometry_for(sectors)
        image, self._errors = build_image(sectors, self._geometry)
        self._decoded = SpooledCompressedTempFile()
        self._decoded.write(image)
        self._disk_info = header_info(self._decoded, self._geometry) if probe_cbmdos(self._decoded, self._geometry) else None
        usable = self._disk_info is not None and self._exposes_filesystem
        self._filesystem = CBMDOSImage(self._decoded, self._geometry) if usable else None
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @property
    def gcr_tracks(self: Self) -> tuple[GCRTrack, ...]:
        '''The stored half-tracks of the image.'''
        return self._tracks

    @property
    def geometry(self: Self) -> Geometry:
        '''The layout of the decoded disk.'''
        return self._geometry

    @property
    def filesystem(self: Self) -> CBMDOSImage | None:
        '''The Commodore DOS filesystem on the decoded disk, or None if its header or directory is unusable.'''
        return self._filesystem

    def read_disk(self: Self) -> bytes:
        '''Read the decoded sector data of the disk, in which sectors that could not be decoded hold zeros.'''
        with stream_lock(self._decoded), preserve_stream_position(self._decoded):
            self._decoded.seek(0)
            return self._decoded.read()

    @property
    def info(self: Self) -> InfoDict:
        whole = sum(1 for track in self._tracks if not track.half_track % 2)
        info: InfoDict = {
            'stored_tracks': whole,
            'stored_half_tracks': len(self._tracks) - whole,
            'tracks': len(self._geometry.tracks),
            'undecoded_sectors': self._errors,
        }
        if self._disk_info is not None:
            info.update(self._disk_info.items())
        if self._filesystem is not None:
            info['filesystem'] = self._filesystem.disk_info['filesystem']
        return super().info | info


class CBMG64(
    _GCRDisk,
    meta=_MagneticROMMeta,
    name='Commodore 1541 GCR Disk Image in G64 Format',
    id='commodore-8bit-g64',
    file_extensions=frozenset({
        '.g41',
        '.g64',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    headers=(CBMG64Header,),
    file_size=FileSizeConstraint(
        minimum=G64_HEADER_SIZE + 8,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for GCR-encoded 1541 disk images in G64 format.

       A 12-byte header holding the `GCR-1541` signature, the version, the
       number of half-track entries, and the maximum stored track size is
       followed by the offset and speed zone tables of up to 84 half-tracks,
       which the stored half-tracks follow.'''
    __slots__ = ()


class CBMG71(
    _GCRDisk,
    meta=_MagneticROMMeta,
    name='Commodore 1571 GCR Disk Image in G71 Format',
    id='commodore-8bit-g71',
    file_extensions=frozenset({
        '.g71',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    headers=(CBMG71Header,),
    file_size=FileSizeConstraint(
        minimum=G64_HEADER_SIZE + 8,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for GCR-encoded double-sided 1571 disk images in G71 format.

       The layout is that of G64 images with the `GCR-1571` signature, holding
       up to 168 half-track entries, of which the second 84 belong to the
       second side of the disk. The decoded sectors always form a 1571 disk.'''
    __slots__ = ()

    @classmethod
    def _geometry_for(cls: type[CBMG71], tracks: Mapping[int, Mapping[int, bytes]]) -> Geometry:
        return D71


def _convert_nbz_to_nib(source: ROM, target: Path) -> None:
    '''Decompress an NBZ image to a NIB image.'''
    if not isinstance(source, CBMNBZ):
        raise ValueError(f'{source.META.id} is not an NBZ image')
    with new_output(target) as out:
        out.write(source.read_nib())


def _convert_nib_to_nbz(source: ROM, target: Path) -> None:
    '''Compress a NIB image to an NBZ image.'''
    if not isinstance(source, CBMNIB):
        raise ValueError(f'{source.META.id} is not a NIB image')
    stream = source['patched']
    with stream_lock(stream), preserve_stream_position(stream):
        stream.seek(0)
        data = stream.read()
    with new_output(target) as out:
        out.write(compress(data))


class CBMNIB(
    _GCRDisk,
    meta=_MagneticROMMeta,
    name='Commodore 1541 GCR Disk Image in NIB Format',
    id='commodore-8bit-nib',
    file_extensions=frozenset({
        '.nib',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    headers=(CBMNIBHeader,),
    file_size=FileSizeConstraint(
        minimum=NIB_HEADER_SIZE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
    converter=ROMConverter({
        'commodore-8bit-nbz': _convert_nbz_to_nib,
    }),
):
    '''Class for raw GCR captures of 1541 disks in the NIB format of nibtools.

       A 256-byte header holding the `MNIB-1541-RAW` signature, the version,
       a flag telling whether half-tracks were read, and a table of captured
       half-tracks and their densities is followed by one 8192-byte capture of
       each half-track, holding more than one revolution of it.'''
    __slots__ = ()

    _circular = False

    @classmethod
    def _read_tracks(cls: type[CBMNIB], source: ROBinary, size: int) -> tuple[GCRTrack, ...]:
        return read_nib(source, size)


class CBMNBZ(
    _GCRDisk,
    meta=_MagneticROMMeta,
    name='Commodore 1541 GCR Disk Image in NBZ Format',
    id='commodore-8bit-nbz',
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({
        '.nbz',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    file_size=FileSizeConstraint(
        minimum=2,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
    converter=ROMConverter({
        'commodore-8bit-nib': _convert_nib_to_nbz,
    }),
):
    '''Class for NIB images compressed by nibtools with the LZ77 coding of the Basic Compression Library.

       Nothing but the extension marks the format, so files match
       heuristically when they decompress to the signature of a NIB header.'''
    __slots__ = ('_nib',)

    _circular = False

    #: Number of bytes read to check whether a file decompresses to a NIB header.
    _PROBE_SIZE: ClassVar[int] = 0x1000

    @classmethod
    def _heuristic_match(cls: type[CBMNBZ], file: ROBinary, size: int) -> bool:
        with stream_lock(file):
            try:
                header = decompress(file.read(cls._PROBE_SIZE), len(NIB_MAGIC))
            except ValueError:
                return False
        return header.startswith(NIB_MAGIC)

    @classmethod
    def _read_tracks(cls: type[CBMNBZ], source: ROBinary, size: int) -> tuple[GCRTrack, ...]:
        source.seek(0)
        if source.read(len(NIB_MAGIC)) != NIB_MAGIC:
            raise ValueError('NBZ image does not decompress to a NIB image')
        return read_nib(source, size)

    def _gcr_source(self: Self) -> ROBinary:
        source = self._parts['patched']
        with stream_lock(source), preserve_stream_position(source):
            source.seek(0)
            data = decompress(source.read())
        self._nib = SpooledCompressedTempFile()
        self._nib.write(data)
        return self._nib

    def read_nib(self: Self) -> bytes:
        '''Read the decompressed NIB image.'''
        with stream_lock(self._nib), preserve_stream_position(self._nib):
            self._nib.seek(0)
            return self._nib.read()

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {'decompressed_size': file_size(self._nib)}


class CBMP64(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Commodore 1541 Flux Pulse Disk Image in P64 Format',
    id='commodore-8bit-p64',
    file_extensions=frozenset({
        '.p64',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    headers=(CBMP64Header,),
    file_size=FileSizeConstraint(
        minimum=P64_HEADER_SIZE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for NRZI flux pulse disk images in P64 format.

       The range-coded flux pulses of the stored half-tracks are not decoded.'''
    __slots__ = ('_tracks',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        with stream_lock(source), preserve_stream_position(source):
            self._tracks = read_p64(source, file_size(source))

    @property
    def flux_tracks(self: Self) -> tuple[FluxTrack, ...]:
        '''The stored half-tracks of the image.'''
        return self._tracks

    @property
    def info(self: Self) -> InfoDict:
        whole = sum(1 for track in self._tracks if not track.half_track % 2)
        return super().info | {
            'stored_tracks': whole,
            'stored_half_tracks': len(self._tracks) - whole,
            'flux_pulses': sum(track.pulses for track in self._tracks),
        }


class CBMT64(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Commodore Tape Image in T64 Format',
    id='commodore-8bit-t64',
    file_extensions=frozenset({
        '.t64',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    headers=(CBMT64Header,),
    file_size=FileSizeConstraint(
        minimum=T64_HEADER_SIZE + ENTRY_SIZE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for tape images in T64 format, which hold files listed in a directory rather than tape data.

       The files are exposed as the `data` and `fs0` parts.'''
    __slots__ = ('_entries', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        with stream_lock(source), preserve_stream_position(source):
            size = file_size(source)
            self._entries = read_t64(source, size)
        description = self.headers['T64 Header']['Description'].value
        self._filesystem = T64Image(source, self._entries, size, str(description))
        self._parts['data'] = self._filesystem
        self._parts['fs0'] = self._filesystem

    @property
    def t64_entries(self: Self) -> tuple[T64Entry, ...]:
        '''The used directory entries of the image.'''
        return self._entries

    @property
    def filesystem(self: Self) -> T64Image:
        '''The files of the image.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'files': len(self._entries),
            'unreadable_files': sum(1 for entry in self._entries if entry.size is None),
            'filesystem': T64Image.FORMAT,
        }


class CBMTAP(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Commodore Raw Cassette Image in TAP Format',
    id='commodore-8bit-tap',
    file_extensions=frozenset({
        '.tap',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    headers=(CBMTAPHeader,),
    file_size=FileSizeConstraint(
        minimum=TAP_HEADER_SIZE + MINIMUM_DATA,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for raw Commodore tape images in TAP format, which hold the lengths of the pulses recorded on a tape.

       The pulse data is not decoded into the files recorded on the tape.'''
    __slots__ = ('_cycles', '_data_size', '_pulses')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        with stream_lock(source), preserve_stream_position(source):
            source.seek(TAP_HEADER_SIZE)
            data = source.read()
        self._data_size = len(data)
        self._pulses, self._cycles = pulses(data, self._header_value('Version'))

    def _header_value(self: Self, name: str) -> int:
        return self.headers['TAP Header'].fields.get_value(int, name)

    @property
    def clock_rate(self: Self) -> int | None:
        '''The tape timer clock rate in Hz for the platform and video standard of the image, or None if unknown.'''
        return CLOCK_RATES.get((self._header_value('Platform'), self._header_value('Video Standard')))

    @property
    def info(self: Self) -> InfoDict:
        info: InfoDict = {
            'data_size': self._data_size,
            'half_waves' if self._header_value('Version') == LATEST_VERSION else 'pulses': self._pulses,
        }
        if (rate := self.clock_rate) is not None:
            info['clock_rate'] = rate
            info['duration'] = round(self._cycles / rate, 3)
        return super().info | info


def _read_csw(source: ROBinary, size: int) -> InfoDict:
    '''Read the metadata of a CSW image and the machines whose ROM tape routines recorded it, if found.'''
    info, sample_rate, pulses = read_csw(source, size)
    if (timing := find_rom_tape(pulses, sample_rate)) is not None:
        info['rom_tape_timing'] = timing
    return info


class CBMCSW(
    ValidatedImage,
    name='Commodore 8-bit Cassette Image in CSW Format',
    id='commodore-8bit-csw',
    file_extensions=frozenset({
        '.csw',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(
        minimum=32,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Compressed Square Wave cassette images of Commodore 8-bit tapes.

       Files match when a block recorded by the ROM tape routines of a
       Commodore 8-bit computer is found near the start of the pulse stream.
       The recorded files are not decoded.'''
    __slots__ = ()

    _reader = staticmethod(_read_csw)
    _signatures = ((0, CSW_MAGIC),)
    _allow_missing_signature = True

    @classmethod
    def _match_image(cls: type[CBMCSW], source: ROBinary, size: int) -> bool:
        _, sample_rate, pulses = read_csw(source, size)
        return find_rom_tape(pulses, sample_rate) is not None


#: The formats provided by this module.
FORMATS: Final = (
    CBMProgram,
    CBMD64,
    CBMD71,
    CBMD80,
    CBMD81,
    CBMD82,
    CBMD1M,
    CBMD2M,
    CBMD4M,
    CBMG64,
    CBMG71,
    CBMNBZ,
    CBMNIB,
    CBMP64,
    CBMT64,
    CBMTAP,
    CBMCSW,
    CBMX64,
)
