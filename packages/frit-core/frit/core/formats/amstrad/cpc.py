# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Amstrad CPC disk images in DSK and extended DSK formats.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.formats.amstrad._cpm',
    'frit.core.formats.amstrad._dsk',
    'frit.core.rom.base',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.rom.magnetic',
    'frit.core.types.frozen',
    're',
    'typing',
)

import re

from typing import TYPE_CHECKING

from ._cpm import CPMGeometry, CPMImage
from ._dsk import DSK_MAGIC, EDSK_MAGIC, read_dsk
from .._platform import Platform
from ...rom.base import FileSizeConstraint
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta, parse_decode, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Final, Self

    from ._dsk import DSKImage
    from ...types.file import ROBinary
    from ...types.info import InfoDict

PLATFORM: Final = Platform.AMSTRAD_CPC

# Single-sided AMSDOS formats by the record number of the first sector of track 0.
_FIXED_FORMATS: Final = frozendict({
    0xc1: CPMGeometry(name='Data', tracks=40, sectors=9),
    0x41: CPMGeometry(name='System', tracks=40, sectors=9, reserved=2),
})

# Single-sided 173 KiB PCW / Spectrum +3 format, assumed when the disk specification is filled with E5.
_PCW_DEFAULT: Final = CPMGeometry(name='PCW/+3', tracks=40, sectors=9, reserved=1)

# CP/M-86 format for IBM PC compatible disks, which have no disk specification.
_IBM: Final = CPMGeometry(name='IBM', tracks=40, sectors=8, reserved=1)


def cpm_geometry(dsk: DSKImage, source: ROBinary) -> tuple[CPMGeometry, int, int] | None:
    '''Choose the CP/M format of a disk, returning its geometry, sidedness, and first sector record number.

       Disks whose first sector is numbered C1 or 41 use the AMSDOS data and system formats.
       Disks whose first sector is numbered 01 hold the 16-byte PCW / Spectrum +3 disk
       specification at its start: the format number (0 or 3), the sidedness (0 single,
       1 alternating sides, 2 up and over; higher bits are flags), tracks per side, sectors
       per track, the sector size as a shift of 128 bytes, reserved tracks, the block size
       as a shift of 128 bytes, the number of directory blocks, two gap lengths, five unused
       bytes, and a checksum adjustment. A specification filled with E5 means the 173 KiB
       default format, and disks with 8 sectors on their first track and no valid
       specification use the IBM format.'''
    track = dsk.track_map.get((0, 0), ())
    if not track:
        return None
    first = min(track, key=lambda s: s.record)
    if first.record in _FIXED_FORMATS:
        return _FIXED_FORMATS[first.record], 0, first.record
    if first.record != 1:
        return None
    source.seek(first.offset)
    spec = source.read(first.size)
    if spec[:0x10] == b'\xe5' * 0x10:
        return _PCW_DEFAULT, 0, 1
    if len(spec) >= 0x10 and spec[0] in (0, 3) and spec[1] & 3 < 3 and spec[2] and spec[3] and spec[4] <= 3 \
            and 3 <= spec[6] <= 7 and spec[7]:
        sidedness = spec[1] & 3
        if sidedness and dsk.sides < 2:
            return None
        geometry = CPMGeometry(
            name='PCW/+3', tracks=spec[2] * (2 if sidedness else 1), sectors=spec[3], sector_size=0x80 << spec[4], reserved=spec[5],
            block_size=0x80 << spec[6], directory_blocks=spec[7],
        )
        return geometry, sidedness, 1
    if len(track) == _IBM.sectors:
        return _IBM, 0, 1
    return None


_FIELDS: Final = (
    HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=0x22),
    HeaderFieldMeta(name='Creator', type=FieldType.FIXED_STRING, size=0xe),
    HeaderFieldMeta(name='Tracks', type=FieldType.INTEGER, size=1),
    HeaderFieldMeta(name='Sides', type=FieldType.INTEGER, size=1),
)

_DATA: Final = (
    HeaderDataMeta(name='Magic', type=bytes, validator=validate_via_header_regex, must_validate=True),
    HeaderDataMeta(name='Creator', parser=parse_decode('latin-1', 'Creator')),
    HeaderDataMeta(name='Tracks', type=int),
    HeaderDataMeta(name='Sides', type=int),
)


class CPCDSKHeader(
    FixedHeader,
    name='CPCEMU DSK Disk Information Block',
    regex=re.compile(re.escape(DSK_MAGIC) + rb'.{42}', re.DOTALL),
    offset=0,
    required=True,
    fields=_FIELDS,
    data=_DATA,
):
    '''Class for the start of the disk information block of DSK images, identified by ‘MV - CPC’.'''
    __slots__ = ()


class CPCExtendedDSKHeader(
    FixedHeader,
    name='Extended DSK Disk Information Block',
    regex=re.compile(re.escape(EDSK_MAGIC) + rb'.{16}', re.DOTALL),
    offset=0,
    required=True,
    fields=_FIELDS,
    data=_DATA,
):
    '''Class for the start of the disk information block of extended DSK images.'''
    __slots__ = ()


class _CPCDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    base=True,
):
    '''Base class for Amstrad CPC disk images, exposing their CP/M filesystem as the `data` part when one is found.

       The filesystem format is chosen as described for cpm_geometry().'''
    __slots__ = ('_dsk', '_filesystem', '_cpm_format')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        self._dsk: DSKImage | None = None
        self._filesystem: CPMImage | None = None
        self._cpm_format: str | None = None
        try:
            self._dsk = read_dsk(source)
            found = cpm_geometry(self._dsk, source)
            if found is not None:
                geometry, sidedness, first = found
                stream = self._dsk.stream(source, sidedness=sidedness, first=first, sectors=geometry.sectors,
                                          sector_size=geometry.sector_size)
                self._filesystem = CPMImage(stream, geometry)
                self._cpm_format = geometry.name
        except ValueError:
            self._filesystem = None
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @property
    def dsk(self: Self) -> DSKImage | None:
        '''The structure of the image, or None if its track data is invalid.'''
        return self._dsk

    @property
    def filesystem(self: Self) -> CPMImage | None:
        '''The CP/M filesystem on the disk, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'filesystem': None if self._cpm_format is None or self._filesystem is None else f'CP/M ({self._cpm_format} format)',
            'files': () if self._filesystem is None else tuple(self._filesystem.children),
        }


class CPCDSK(
    _CPCDisk,
    meta=_MagneticROMMeta,
    name='Amstrad CPC Disk Image (DSK)',
    id='amstrad-cpc-dsk',
    aliases=frozenset({
        'cpc-dsk',
    }),
    file_extensions=frozenset({
        '.dsk',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_3,),
    headers=(
        CPCDSKHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x100,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Amstrad CPC disk images in the original CPCEMU DSK format.'''
    __slots__ = ()


class CPCExtendedDSK(
    _CPCDisk,
    meta=_MagneticROMMeta,
    name='Amstrad CPC Disk Image (Extended DSK)',
    id='amstrad-cpc-edsk',
    aliases=frozenset({
        'cpc-edsk',
    }),
    file_extensions=frozenset({
        '.dsk',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_3,),
    headers=(
        CPCExtendedDSKHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x100,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for Amstrad CPC disk images in extended DSK format, which records the size of each track and sector.'''
    __slots__ = ()
