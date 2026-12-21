# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes shared by the Commodore 8-bit computers.'''

import re

from functools import partial
from typing import TYPE_CHECKING

from . import _cmdfd, _csw, _gcr, _lz77, _p64, _t64, _tap
from ._cbmdos import D64_35, D64_40, D64_42, D71, D80, D81, D81_81, D81_82, D81_83, D82, SECTOR_SIZE, CBMDOSImage, Geometry, header_info, probe
from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM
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
    from collections.abc import Callable, Mapping
    from pathlib import Path
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROM
    from ...rom.header.core import BaseHeader, VariableHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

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
    _partitions: tuple[_cmdfd.Partition, ...]

    @classmethod
    def _match_headerless(cls: type[_CMDFDDisk], file: ROBinary, size: int, extension: FormatMatch) -> FormatMatch:
        if size not in (cls._sectors * SECTOR_SIZE, cls._sectors * (SECTOR_SIZE + 1)):
            return FormatMatch.INVALID
        return super()._match_headerless(file, size, extension)

    @classmethod
    def _heuristic_match(cls: type[_CMDFDDisk], file: ROBinary, size: int) -> bool:
        with stream_lock(file):
            return _cmdfd.probe(file, cls._sectors)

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
            table = _cmdfd.read_table(source, self._sectors) if _cmdfd.probe(source, self._sectors) else (None, ())
            self._default_partition, self._partitions = table
            self._filesystems = tuple(self._mount(source, partition) for partition in self._partitions)
            self._partition_info = tuple(map(self._describe, self._partitions, self._filesystems))
        mounted = tuple((partition, fs) for partition, fs in zip(self._partitions, self._filesystems) if fs is not None)
        self._parts.update((f'fs{index}', fs) for index, (_partition, fs) in enumerate(mounted))
        if mounted:
            default = (fs for partition, fs in mounted if partition.number == self._default_partition)
            self._parts['data'] = next(default, mounted[0][1])

    @staticmethod
    def _mount(source: ROBinary, partition: _cmdfd.Partition) -> CBMDOSImage | None:
        '''Return the Commodore DOS filesystem of a partition, or None if it holds no usable one.'''
        geometry = partition.geometry
        if geometry is None or not probe(source, geometry, partition.offset):
            return None
        return CBMDOSImage(source, geometry, partition.offset)

    @staticmethod
    def _describe(partition: _cmdfd.Partition, filesystem: CBMDOSImage | None) -> frozendict[str | int, InfoProp]:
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
    def partitions(self: Self) -> tuple[_cmdfd.Partition, ...]:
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
    if not 0 < entries <= sides * _gcr.SIDE_HALF_TRACKS:
        return (False, f'{entries} half-track entries is not valid for a disk with {sides} side(s)')
    with stream_lock(file), preserve_stream_position(file):
        try:
            _gcr.read_g64(file, file_size(file))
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
    regex=re.compile(re.escape(_gcr.G64_MAGIC) + rb'.{4}', re.DOTALL),
    required=True,
    fields=_g64_fields(_gcr.G64_MAGIC),
    data=_g64_data(_validate_g64_tracks),
):
    '''Class for the 12-byte header of G64 disk images.'''
    __slots__ = ()


class CBMG71Header(
    FixedHeader,
    name='G71 Header',
    regex=re.compile(re.escape(_gcr.G71_MAGIC) + rb'.{4}', re.DOTALL),
    required=True,
    fields=_g64_fields(_gcr.G71_MAGIC),
    data=_g64_data(_validate_g71_tracks),
):
    '''Class for the 12-byte header of G71 disk images.'''
    __slots__ = ()


def _validate_nib_tracks(_table: bytes, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Check the captured half-tracks listed in the header and that the image holds one capture for each.'''
    with stream_lock(file), preserve_stream_position(file):
        try:
            _gcr.read_nib(file, file_size(file))
        except ValueError as error:
            return (False, str(error))
    return (True, '')


def _parse_nib_half_tracks(header: BaseHeader) -> bool:
    return bool(header.fields.get_value(int, 'Half-Track Flag'))


class CBMNIBHeader(
    FixedHeader,
    name='NIB Header',
    regex=re.compile(re.escape(_gcr.NIB_MAGIC) + rb'.{243}', re.DOTALL),
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=len(_gcr.NIB_MAGIC)),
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
            _p64.read_p64(file, file_size(file))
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
    regex=re.compile(re.escape(_p64.MAGIC) + rb'.{16}', re.DOTALL),
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=len(_p64.MAGIC)),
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
            _t64.read_t64(file, file_size(file))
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
    regex=re.compile(b'(?=' + b'|'.join(re.escape(signature) for signature in _t64.SIGNATURES) + b').{64}', re.DOTALL),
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
    if version <= _tap.LATEST_VERSION:
        return (True, '')
    return (False, f'Unknown TAP version {version}')


def _validate_tap_size(size: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Check that the pulse data is not cut short of the size given in the header.'''
    available = file_size(file) - _tap.HEADER_SIZE
    if size <= available:
        return (True, '')
    return (False, f'TAP header gives {size} bytes of pulse data but the image holds {available}')


def _parse_tap_signature(header: BaseHeader) -> str:
    return header.fields.get_value(bytes, 'Signature').decode('ascii')


def _parse_tap_platform(header: BaseHeader) -> str:
    return _tap.name(_tap.PLATFORMS, header.fields.get_value(int, 'Platform'))


def _parse_tap_video(header: BaseHeader) -> str:
    return _tap.name(_tap.VIDEO_STANDARDS, header.fields.get_value(int, 'Video Standard'))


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
    def _read_tracks(cls: type[_GCRDisk], source: ROBinary, size: int) -> tuple[_gcr.GCRTrack, ...]:
        '''Return the stored half-tracks of an image of `size` bytes, which are G64 track tables by default.'''
        return _gcr.read_g64(source, size)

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
        sectors = _gcr.decode_tracks(data, circular=self._circular)
        self._geometry = self._geometry_for(sectors)
        image, self._errors = _gcr.build_image(sectors, self._geometry)
        self._decoded = SpooledCompressedTempFile()
        self._decoded.write(image)
        self._disk_info = header_info(self._decoded, self._geometry) if probe(self._decoded, self._geometry) else None
        usable = self._disk_info is not None and self._exposes_filesystem
        self._filesystem = CBMDOSImage(self._decoded, self._geometry) if usable else None
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @property
    def gcr_tracks(self: Self) -> tuple[_gcr.GCRTrack, ...]:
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
        '.g64',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_525,),
    headers=(CBMG64Header,),
    file_size=FileSizeConstraint(
        minimum=_gcr.G64_HEADER_SIZE + 8,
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
        minimum=_gcr.G64_HEADER_SIZE + 8,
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
        out.write(_lz77.compress(data))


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
        minimum=_gcr.NIB_HEADER_SIZE,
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
    def _read_tracks(cls: type[CBMNIB], source: ROBinary, size: int) -> tuple[_gcr.GCRTrack, ...]:
        return _gcr.read_nib(source, size)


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
                header = _lz77.decompress(file.read(cls._PROBE_SIZE), len(_gcr.NIB_MAGIC))
            except ValueError:
                return False
        return header.startswith(_gcr.NIB_MAGIC)

    @classmethod
    def _read_tracks(cls: type[CBMNBZ], source: ROBinary, size: int) -> tuple[_gcr.GCRTrack, ...]:
        source.seek(0)
        if source.read(len(_gcr.NIB_MAGIC)) != _gcr.NIB_MAGIC:
            raise ValueError('NBZ image does not decompress to a NIB image')
        return _gcr.read_nib(source, size)

    def _gcr_source(self: Self) -> ROBinary:
        source = self._parts['patched']
        with stream_lock(source), preserve_stream_position(source):
            source.seek(0)
            data = _lz77.decompress(source.read())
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
        minimum=_p64.HEADER_SIZE,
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
            self._tracks = _p64.read_p64(source, file_size(source))

    @property
    def flux_tracks(self: Self) -> tuple[_p64.FluxTrack, ...]:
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
        minimum=_t64.HEADER_SIZE + _t64.ENTRY_SIZE,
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
            self._entries = _t64.read_t64(source, size)
        description = self.headers['T64 Header']['Description'].value
        self._filesystem = _t64.T64Image(source, self._entries, size, str(description))
        self._parts['data'] = self._filesystem
        self._parts['fs0'] = self._filesystem

    @property
    def t64_entries(self: Self) -> tuple[_t64.T64Entry, ...]:
        '''The used directory entries of the image.'''
        return self._entries

    @property
    def filesystem(self: Self) -> _t64.T64Image:
        '''The files of the image.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'files': len(self._entries),
            'unreadable_files': sum(1 for entry in self._entries if entry.size is None),
            'filesystem': _t64.T64Image.FORMAT,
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
        minimum=_tap.HEADER_SIZE + _tap.MINIMUM_DATA,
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
            source.seek(_tap.HEADER_SIZE)
            data = source.read()
        self._data_size = len(data)
        self._pulses, self._cycles = _tap.pulses(data, self._header_value('Version'))

    def _header_value(self: Self, name: str) -> int:
        return self.headers['TAP Header'].fields.get_value(int, name)

    @property
    def clock_rate(self: Self) -> int | None:
        '''The tape timer clock rate in Hz for the platform and video standard of the image, or None if unknown.'''
        return _tap.CLOCK_RATES.get((self._header_value('Platform'), self._header_value('Video Standard')))

    @property
    def info(self: Self) -> InfoDict:
        info: InfoDict = {
            'data_size': self._data_size,
            'half_waves' if self._header_value('Version') == _tap.LATEST_VERSION else 'pulses': self._pulses,
        }
        if (rate := self.clock_rate) is not None:
            info['clock_rate'] = rate
            info['duration'] = round(self._cycles / rate, 3)
        return super().info | info


def _read_csw(source: ROBinary, size: int) -> InfoDict:
    '''Read the metadata of a CSW image and the machines whose ROM tape routines recorded it, if found.'''
    info, sample_rate, pulses = read_csw(source, size)
    if (timing := _csw.find_rom_tape(pulses, sample_rate)) is not None:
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
        return _csw.find_rom_tape(pulses, sample_rate) is not None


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
