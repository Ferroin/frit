# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes shared by the Commodore 8-bit computers.'''

import re

from functools import partial
from typing import TYPE_CHECKING

from ._cbmdos import D64_35, D64_40, D64_42, D71, D80, D81, D81_81, D81_82, D81_83, D82, CBMDOSImage, Geometry, header_info, probe
from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...types.format import PRIORITY_HEURISTIC
lazy from ...types.format import FormatMatch
lazy from ...util import file_size, new_output, preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROM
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
            self._base = base
            end = base + self._geometry.size
            self._errors = 0
            self._has_error_bytes = end < size
            if self._has_error_bytes:
                source.seek(end)
                self._errors = sum(1 for code in source.read(self._geometry.sectors) if code > 1)
            self._disk_info = header_info(source, self._geometry, base) if probe(source, self._geometry, base) else None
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
    _exposes_filesystem = False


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


#: The formats provided by this module.
FORMATS: Final = (
    CBMProgram,
    CBMD64,
    CBMD71,
    CBMD80,
    CBMD81,
    CBMD82,
    CBMX64,
)
