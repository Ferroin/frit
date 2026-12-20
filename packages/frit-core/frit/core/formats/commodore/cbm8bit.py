# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes shared by the Commodore 8-bit computers.'''

import re

from typing import TYPE_CHECKING

from ._cbmdos import D64_35, D64_40, D64_42, CBMDOSImage, Geometry, mount, probe
from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...types.format import PRIORITY_HEURISTIC
lazy from ...types.format import FormatMatch
lazy from ...util import file_size, preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...rom.header.core import BaseHeader, VariableHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary
    from ...types.info import InfoDict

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
    __slots__ = ('_filesystem', '_geometry', '_errors')

    _layouts: ClassVar[Mapping[int, tuple[Geometry, int]]]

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
            return probe(file, *layout)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        with stream_lock(source), preserve_stream_position(source):
            size = file_size(source)
            layout = self._layout(source, size)
            if layout is None:
                raise ValueError(f'{size} bytes is not a valid size for {self.META.name}')
            self._geometry, base = layout
            end = base + self._geometry.size
            self._errors = 0
            if end < size:
                source.seek(end)
                self._errors = sum(1 for code in source.read(self._geometry.sectors) if code > 1)
            self._filesystem = mount(source, self._geometry, base)
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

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
        if self._filesystem is not None:
            info.update(self._filesystem.disk_info.items())
        return super().info | info


def _with_errors(*geometries: Geometry) -> frozendict[int, tuple[Geometry, int]]:
    '''Map the sizes of images with and without error bytes to their geometries.'''
    return frozendict({
        size: (geometry, 0)
        for geometry in geometries
        for size in (geometry.size, geometry.size + geometry.sectors)
    })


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
):
    '''Class for sector images of 35, 40, and 42 track 1541 disks in D64 format.

       Images may be followed by one error byte per sector. Images holding a
       CBM DOS header and a complete directory chain match heuristically.'''
    __slots__ = ()

    _layouts = _with_errors(D64_35, D64_40, D64_42)


#: The formats provided by this module.
FORMATS: Final = (
    CBMProgram,
    CBMD64,
)
