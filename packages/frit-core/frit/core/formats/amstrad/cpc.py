# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Amstrad CPC disk images in DSK and extended DSK formats.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.amstrad._cpm',
    'frit.core.formats.amstrad._dsk',
    'frit.core.rom.base',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.rom.magnetic',
    're',
    'typing',
)

import re

from typing import TYPE_CHECKING

from ._cpm import FORMATS, SECTOR_SIZE, CPMImage
from ._dsk import DSK_MAGIC, EDSK_MAGIC, read_dsk
from ...rom.base import FileSizeConstraint
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta, parse_decode, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic import MagneticMedia, MagneticROM, _MagneticROMMeta

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any, Final, Self

    from ._dsk import DSKImage
    from ...types.info import InfoDict

PLATFORM: Final = 'Amstrad CPC'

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

       The filesystem format is chosen by the lowest sector record number of the first
       track: C1 for the AMSDOS data format, 41 for the system (vendor) format, and 01 for
       the IBM format. Only the first side is read.'''
    __slots__ = ('_dsk', '_filesystem', '_cpm_format')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        self._dsk: DSKImage | None = None
        self._filesystem: CPMImage | None = None
        self._cpm_format: str | None = None
        try:
            self._dsk = read_dsk(source)
            first = min((s.record for s in self._dsk.track_map.get((0, 0), ())), default=None)
            if first in FORMATS:
                self._cpm_format, reserved, sectors = FORMATS[first]
                stream = self._dsk.stream(source, side=0, first=first, sectors=sectors, sector_size=SECTOR_SIZE)
                self._filesystem = CPMImage(stream, reserved=reserved, sectors=sectors, tracks=self._dsk.tracks)
        except ValueError:
            self._filesystem = None
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem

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
