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

from ._filesystem import (
    SECTOR_SIZE,
    SECTORS_13,
    TRACK_SIZE,
    DOS13Image,
    DOS33Image,
    DOSImage,
    ProDOSImage,
    dos33_catalog_sectors,
    probe_prodos,
    reorder,
)
from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...types.format import PRIORITY_HEURISTIC, PRIORITY_STEP
lazy from ._gcr import bits_to_nibbles, decode_disk

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Final, Self

    from ...rom.header.core import BaseHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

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


#: The formats provided by this module.
FORMATS: Final = (
    AppleIID13,
    AppleIIDOSOrder,
    AppleIINIB,
    AppleIIProDOSOrder,
    AppleIIWOZ,
)
