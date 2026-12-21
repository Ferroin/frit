# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Disk images for IBM PC compatibles.'''

import re

from typing import TYPE_CHECKING, cast
lazy from io import BytesIO

from ._diskette_dsk import MAX_DSK_SIZE, dsk_geometry, encode_dsk, transcode_dsk
from ._diskette_mfm import decode_disk as decode_mfm_disk, encode_disk as encode_mfm_disk, matches_pc as matches_pc_mfm, timing as mfm_timing
from ._floppy import MAX_FLOPPY, MIN_FLOPPY, bpb_geometry, floppy_geometry
from .._helpers.mfm import MFM_HEADER_SIZE, MFMHeader
from .._helpers.td0 import TD0_MIN_SIZE, TD0Header
from .._platform import Platform
from ..amstrad._dsk_rom import DSKROM, CPCDSKHeader, CPCExtendedDSKHeader
from ...rom.base import FileSizeConstraint, ROMFile
from ...rom.convert import ROMConverter
from ...rom.hash import RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import HeaderFieldMeta
from ...rom.magnetic import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...struct import FieldType
from ...types.exceptions import InvalidPath
from ...types.format import PRIORITY_DEFAULT, PRIORITY_HEURISTIC, FormatMatch
lazy from . import _diskette_td0
lazy from ._qcow import open_disk as open_qcow, read_layout as read_qcow
lazy from ._qcow2 import QCOW_MAGIC, open_disk as open_qcow2, read_layout as read_qcow2, write_disk as write_qcow2
lazy from ._vhd import VHD_MAGIC, open_disk as open_vhd, read_layout as read_vhd
lazy from ..amstrad._dsk import read_dsk
lazy from ..microsoft.msx import partitions as mbr_partitions
lazy from ...rom.fs.fat import FATImage
lazy from ...rom.header.exceptions import BadHeader
lazy from ...util import copy_file_data, new_output, preserve_stream_position

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Any, Final, Self

    from ._floppy import FloppyGeometry
    from ._qcow import QCOWLayout
    from ._qcow2 import QCOW2Layout
    from ._vhd import VHDLayout
    from ..amstrad._dsk import DSKImage
    from ...file import FileObjectInfo
    from ...rom.base import ROM, ROMPart
    from ...rom.header.core import VariableHeader
    from ...types.file import ROBinary
    from ...types.info import InfoDict

_SECTOR_SIZE: Final = 0x200
_RAW_SIZE: Final = FileSizeConstraint(minimum=_SECTOR_SIZE, alignment=_SECTOR_SIZE)

type Partition = tuple[int, int, int]


def _primary_partitions(source: ROBinary, size: int) -> tuple[Partition, ...]:
    '''Return valid MBR entries as type, byte offset, and byte size.'''
    with preserve_stream_position(source):
        source.seek(0)
        sector = source.read(_SECTOR_SIZE)
    if sector[0x1fe:] != b'\x55\xaa':
        return ()

    partitions = []
    for offset in range(0x1be, 0x1fe, 0x10):
        entry = sector[offset:offset + 0x10]
        if entry[0] not in (0, 0x80):
            return ()
        if not entry[4]:
            continue
        start = int.from_bytes(entry[8:0xc], 'little') * _SECTOR_SIZE
        length = int.from_bytes(entry[0xc:0x10], 'little') * _SECTOR_SIZE
        if not start or not length or start + length > size:
            return ()
        partitions.append((entry[4], start, length))

    return tuple(partitions)


def _read_fat(source: ROBinary, *, media_fallback: bool = False) -> FATImage | None:
    try:
        with preserve_stream_position(source):
            return FATImage(source, media_fallback=media_fallback)
    except ValueError:
        return None


class _PCHardDisk(MagneticROM, meta=_MagneticROMMeta, base=True):
    '''Common partition and filesystem views over the logical disk sectors.'''
    __slots__ = ('_partition_info',)

    def _set_disk(self: Self, disk: ROMPart) -> None:
        self._parts['disk'] = self._parts['data'] = disk
        partition_info: list[InfoDict] = []
        filesystems: list[FATImage] = []

        with preserve_stream_position(disk):
            if _primary_partitions(disk, disk.size):
                table = mbr_partitions(disk) or ()
                for kind, offset, size in table:
                    if not offset or not size or offset + size > disk.size:
                        continue
                    index = len(partition_info) + 1
                    part = ROMFile(file=disk, name=f'Partition {index}', start=offset, size=size)
                    fs = _read_fat(part)
                    self._parts[f'partition{index:02}'] = fs or part
                    partition_info.append({'type': kind, 'offset': offset, 'size': size})
                    if fs is not None:
                        filesystems.append(fs)
            else:
                fs = _read_fat(disk)
                if fs is not None:
                    filesystems.append(fs)

        self._partition_info = tuple(frozendict(partition) for partition in partition_info)
        self._parts.update((f'fs{index}', fs) for index, fs in enumerate(filesystems))
        if filesystems:
            self._parts['data'] = filesystems[0]

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {'partitions': self._partition_info}


def _convert_to_raw(rom: ROM, target: Path) -> None:
    disk = rom['disk']
    if disk.size not in _RAW_SIZE:
        raise ValueError('Raw hard disk output requires a positive multiple of 512 bytes')
    with new_output(target) as output:
        copy_file_data(disk, output)


def _convert_to_qcow2(rom: ROM, target: Path) -> None:
    with new_output(target) as output:
        write_qcow2(rom['disk'], output)


class RawHardDisk(
    _PCHardDisk,
    meta=_MagneticROMMeta,
    name='IBM PC Raw Hard Disk Image',
    id='ibm-pc-hd-raw',
    converter=ROMConverter({'ibm-pc-qcow': _convert_to_raw, 'ibm-pc-qcow2': _convert_to_raw, 'ibm-pc-vhd': _convert_to_raw}),
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.hdd', '.img', '.raw'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.HARD_DISK,),
    headers=(),
    file_size=_RAW_SIZE,
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''An image containing the disk's logical sectors in order.'''
    __slots__ = ()

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        disk = self._parts['data']
        if disk.size not in _RAW_SIZE:
            raise BadHeader('Raw hard disk size must be a positive multiple of 512 bytes')
        self._set_disk(disk)

    @classmethod
    def _match_headerless(cls: type[RawHardDisk], file: ROBinary, size: int, extension: FormatMatch) -> FormatMatch:
        if extension == FormatMatch.EXTENSION_MATCH and _primary_partitions(file, size):
            return FormatMatch.HEURISTIC_MATCH
        return FormatMatch.NO_MATCH

class QCOW2Header(
    FixedHeader,
    name='QCOW2 header',
    regex=re.compile(rb'QFI\xfb\x00\x00\x00[\x02\x03]'),
    fields=(
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=4),
    ),
    data=(HeaderDataMeta(name='Version', type=int),),
):
    '''QCOW2 version and active guest disk allocation metadata.'''
    __slots__ = ('layout',)
    layout: QCOW2Layout

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        try:
            self.layout = read_qcow2(file)
        except ValueError as error:
            raise BadHeader(str(error)) from error


class QCOW2(
    _PCHardDisk,
    meta=_MagneticROMMeta,
    name='IBM PC Virtual Hard Disk Image (QCOW2)',
    id='ibm-pc-qcow2',
    converter=ROMConverter({'ibm-pc-hd-raw': _convert_to_qcow2, 'ibm-pc-qcow': _convert_to_qcow2, 'ibm-pc-vhd': _convert_to_qcow2}),
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.qcow2'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.HARD_DISK,),
    headers=(QCOW2Header,),
    file_size=FileSizeConstraint(minimum=72),
    supports_softpatching=False,
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''A QCOW2 disk exposing the active unencrypted guest disk.'''
    __slots__ = ('_layout',)

    def __init__(self: Self, path: Path, /, *, data_file: Path | None = None, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._layout = cast('QCOW2Header', self.headers['QCOW2 header']).layout
        try:
            disk = open_qcow2(self._parts['data'], self._layout, path, data_file=data_file)
        except (InvalidPath, OSError, ValueError) as error:
            raise BadHeader(str(error) or 'Cannot open a QCOW2 companion file') from error
        self._set_disk(disk)

    @classmethod
    def _probe_structure(cls: type[QCOW2], file: ROBinary, size: int) -> bool:
        signature = file.read(8)
        return signature[:4] == QCOW_MAGIC and signature[4:] in (b'\0\0\0\x02', b'\0\0\0\x03')

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'virtual_size': self._layout.guest_size,
            'cluster_size': self._layout.cluster_size,
            'snapshot_count': self._layout.snapshots,
            'backing_file': self._layout.backing_name,
            'external_data_file': self._layout.data_name,
        }


class QCOWHeader(
    FixedHeader,
    name='QCOW header',
    regex=re.compile(rb'QFI\xfb\x00\x00\x00\x01'),
    fields=(
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=4),
    ),
    data=(HeaderDataMeta(name='Version', type=int),),
):
    '''QCOW v1 header, including allocation metadata and encryption method.'''
    __slots__ = ('layout',)
    layout: QCOWLayout

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        try:
            self.layout = read_qcow(file)
        except ValueError as error:
            raise BadHeader(str(error)) from error


class QCOW(
    _PCHardDisk,
    meta=_MagneticROMMeta,
    name='IBM PC Virtual Hard Disk Image (QCOW)',
    id='ibm-pc-qcow',
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.qcow'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.HARD_DISK,),
    headers=(QCOWHeader,),
    file_size=FileSizeConstraint(minimum=48),
    supports_softpatching=False,
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''QCOW v1 disk image with a seekable unencrypted guest view.'''
    __slots__ = ('_layout',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._layout = cast('QCOWHeader', self.headers['QCOW header']).layout
        try:
            disk = open_qcow(self._parts['data'], self._layout, path)
        except (InvalidPath, OSError, ValueError) as error:
            raise BadHeader(str(error) or 'Cannot open a QCOW backing file') from error
        self._set_disk(disk)

    @classmethod
    def _probe_structure(cls: type[QCOW], file: ROBinary, size: int) -> bool:
        return file.read(8) == QCOW_MAGIC + b'\0\0\0\x01'

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'virtual_size': self._layout.guest_size,
            'cluster_size': self._layout.cluster_size,
            'backing_file': self._layout.backing_name,
        }


class VHDFooter(
    FixedHeader,
    name='VHD footer',
    regex=re.compile(rb'conectix'),
    offset=(-512, -511),
    fields=(HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=8),),
    data=(HeaderDataMeta(name='Signature', type=bytes),),
):
    '''Validated VHD footer and optional sparse disk layout.'''
    __slots__ = ('layout',)
    layout: VHDLayout

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        try:
            self.layout = read_vhd(file)
        except ValueError as error:
            raise BadHeader(str(error)) from error


class VHD(
    _PCHardDisk,
    meta=_MagneticROMMeta,
    name='IBM PC Virtual Hard Disk Image (VHD)',
    id='ibm-pc-vhd',
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.vhd'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.HARD_DISK,),
    headers=(VHDFooter,),
    file_size=FileSizeConstraint(minimum=1023),
    supports_softpatching=False,
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''Fixed, dynamic, or differencing Microsoft VHD disk image.'''
    __slots__ = ('_layout',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._layout = cast('VHDFooter', self.headers['VHD footer']).layout
        try:
            disk = open_vhd(self._parts['data'], self._layout, path)
        except (InvalidPath, OSError, ValueError) as error:
            raise BadHeader(str(error) or 'Cannot open a VHD parent file') from error
        self._set_disk(disk)

    @classmethod
    def _probe_structure(cls: type[VHD], file: ROBinary, size: int) -> bool:
        file.seek(size - (511 if size % 512 == 511 else 512))
        return file.read(8) == VHD_MAGIC

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'virtual_size': self._layout.guest_size,
            'disk_type': {2: 'fixed', 3: 'dynamic', 4: 'differencing'}[self._layout.disk_type],
            'disk_id': self._layout.identifier.hex(),
        }


def _part_bytes(part: ROMPart, *, limit: int = MAX_DSK_SIZE) -> bytes:
    if part.size > limit:
        raise ValueError('Floppy image exceeds the supported container size')
    with preserve_stream_position(part):
        part.seek(0)
        data = part.read()
    if len(data) != part.size:
        raise ValueError('Truncated floppy disk image')
    return data


def _sector_floppy(rom: ROM) -> tuple[FloppyGeometry, bytes]:
    if isinstance(rom, RawFloppy):
        return rom.geometry, _part_bytes(rom['disk'])
    if isinstance(rom, _PCDSK) and (geometry := rom.geometry) is not None:
        data = _part_bytes(rom['disk'])
        canonical = encode_dsk(geometry, data)
        if isinstance(rom, PCExtendedDSK):
            canonical = transcode_dsk(canonical, extended=True)
        source = rom['patched']
        if source.size == len(canonical) and canonical == _part_bytes(source):
            return geometry, data
    if isinstance(rom, PCMFMDisk) and (geometry := rom.geometry) is not None:
        data = _part_bytes(rom['disk'])
        canonical = encode_mfm_disk(geometry, data)
        source = rom['patched']
        if source.size == len(canonical) and canonical == _part_bytes(source):
            return geometry, data
    if isinstance(rom, PCTeleDisk):
        return _diskette_td0.export_sectors(rom._td0)
    raise ValueError('Conversion would discard floppy track or sector information')


def _convert_to_raw_floppy(rom: ROM, target: Path) -> None:
    geometry, data = _sector_floppy(rom)
    if floppy_geometry(BytesIO(data), len(data)) != geometry:
        raise ValueError('Raw output cannot retain this floppy geometry')
    with new_output(target) as output:
        output.write(data)


def _convert_to_standard_dsk(rom: ROM, target: Path) -> None:
    if isinstance(rom, PCTeleDisk):
        encoded = _diskette_td0.export_dsk(rom._td0, extended=False)
    elif isinstance(rom, PCExtendedDSK):
        encoded = transcode_dsk(_part_bytes(rom['patched']), extended=False)
    else:
        geometry, data = _sector_floppy(rom)
        encoded = encode_dsk(geometry, data)
    with new_output(target) as output:
        output.write(encoded)


def _convert_to_extended_dsk(rom: ROM, target: Path) -> None:
    if isinstance(rom, PCTeleDisk):
        encoded = _diskette_td0.export_dsk(rom._td0, extended=True)
    else:
        if isinstance(rom, PCStandardDSK):
            source = _part_bytes(rom['patched'])
        else:
            geometry, data = _sector_floppy(rom)
            source = encode_dsk(geometry, data)
        encoded = transcode_dsk(source, extended=True)
    with new_output(target) as output:
        output.write(encoded)


def _convert_to_mfm(rom: ROM, target: Path) -> None:
    geometry, data = _sector_floppy(rom)
    encoded = encode_mfm_disk(geometry, data)
    with new_output(target) as output:
        output.write(encoded)


def _convert_to_td0(rom: ROM, target: Path) -> None:
    if isinstance(rom, _PCDSK) and (geometry := rom.geometry) is not None:
        disk = _diskette_td0.from_dsk(geometry, _part_bytes(rom['patched']))
    else:
        geometry, data = _sector_floppy(rom)
        disk = _diskette_td0.from_sectors(geometry, data)
    encoded = _diskette_td0.encode_disk(disk)
    with new_output(target) as output:
        output.write(encoded)


class RawFloppy(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='IBM PC Raw Floppy Disk Image',
    id='ibm-pc-floppy',
    converter=ROMConverter({
        'ibm-pc-dsk': _convert_to_raw_floppy,
        'ibm-pc-edsk': _convert_to_raw_floppy,
        'ibm-pc-mfm': _convert_to_raw_floppy,
        'ibm-pc-td0': _convert_to_raw_floppy,
    }),
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.img', '.ima'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35),
    headers=(),
    file_size=FileSizeConstraint(minimum=MIN_FLOPPY, maximum=MAX_FLOPPY, alignment=_SECTOR_SIZE),
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''An IBM PC diskette stored as consecutive 512-byte sectors.'''
    __slots__ = ('_geometry',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        disk = self._parts['data']
        geometry = floppy_geometry(disk, disk.size)
        if geometry is None:
            raise BadHeader('Unrecognized IBM PC raw floppy geometry')
        self._geometry = geometry
        self._parts['disk'] = disk
        filesystem = _read_fat(disk, media_fallback=True)
        if filesystem is not None:
            self._parts['fs0'] = self._parts['data'] = filesystem

    @classmethod
    def _match_headerless(cls: type[RawFloppy], file: ROBinary, size: int, extension: FormatMatch) -> FormatMatch:
        if extension != FormatMatch.EXTENSION_MATCH:
            return FormatMatch.NO_MATCH
        boot = file.read(_SECTOR_SIZE)
        if bpb_geometry(boot, size) is not None:
            return FormatMatch.HEURISTIC_MATCH
        return extension if floppy_geometry(file, size) is not None else FormatMatch.NO_MATCH

    @property
    def geometry(self: Self) -> FloppyGeometry:
        '''Cylinder, head, and sector layout of this diskette.'''
        return self._geometry

    @property
    def media(self: Self) -> MagneticMedia:
        return self._geometry.media

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'cylinders': self._geometry.cylinders,
            'heads': self._geometry.heads,
            'sectors_per_track': self._geometry.sectors,
        }


class _PCDSK(DSKROM['FATImage'], meta=_MagneticROMMeta, base=True):
    '''IBM PC DSK track structure and logical sector view.'''
    __slots__ = ('_geometry',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        dsk = self.dsk
        if dsk is None:
            raise BadHeader('Invalid DSK track layout')
        self._geometry = dsk_geometry(dsk)
        if self._geometry is not None:
            source = self._parts['patched']
            self._parts['disk'] = dsk.stream(
                source, sidedness=dsk.sides - 1, first=1, sectors=self._geometry.sectors, sector_size=_SECTOR_SIZE,
            )

    @property
    def geometry(self: Self) -> FloppyGeometry | None:
        '''Logical sector geometry when the disk has a complete regular layout.'''
        return self._geometry

    @property
    def media(self: Self) -> str:
        if self._geometry is not None:
            return self._geometry.media
        return 'Unknown'

    @classmethod
    def _open_filesystem(cls: type[_PCDSK], disk: DSKImage, source: ROBinary) -> FATImage | None:
        return None

    @classmethod
    def _extra_match_checks(
        cls: type[_PCDSK], headers: Mapping[str, FixedHeader | VariableHeader], file: FileObjectInfo, result: FormatMatch,
    ) -> FormatMatch:
        try:
            dsk = read_dsk(file.file)
        except ValueError:
            return FormatMatch.BAD_STRUCTURE
        geometry = dsk_geometry(dsk)
        if geometry is None:
            return FormatMatch.NO_MATCH
        first_sector = next(sector for sector in dsk.track_map[(0, 0)] if sector.record == 1)
        file.file.seek(first_sector.offset)
        if bpb_geometry(file.file.read(_SECTOR_SIZE), geometry.bytes) == geometry:
            return FormatMatch.HEURISTIC_MATCH
        return FormatMatch.NO_MATCH


def _fat_from_dsk(disk: DSKImage, source: ROBinary) -> FATImage | None:
    geometry = dsk_geometry(disk)
    if geometry is None:
        return None
    stream = disk.stream(source, sidedness=disk.sides - 1, first=1, sectors=geometry.sectors, sector_size=_SECTOR_SIZE)
    return _read_fat(stream, media_fallback=True)


class PCStandardDSK(
    _PCDSK,
    meta=_MagneticROMMeta,
    name='IBM PC Floppy Disk Image (DSK)',
    id='ibm-pc-dsk',
    converter=ROMConverter({
        'ibm-pc-edsk': _convert_to_standard_dsk,
        'ibm-pc-floppy': _convert_to_standard_dsk,
        'ibm-pc-mfm': _convert_to_standard_dsk,
        'ibm-pc-td0': _convert_to_standard_dsk,
    }),
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.dsk'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35),
    headers=(CPCDSKHeader,),
    file_size=FileSizeConstraint(minimum=0x100),
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''Standard CPCEMU DSK holding an IBM PC floppy diskette.'''
    __slots__ = ()

    @classmethod
    def _open_filesystem(cls: type[PCStandardDSK], disk: DSKImage, source: ROBinary) -> FATImage | None:
        return _fat_from_dsk(disk, source)


class PCExtendedDSK(
    _PCDSK,
    meta=_MagneticROMMeta,
    name='IBM PC Floppy Disk Image (Extended DSK)',
    id='ibm-pc-edsk',
    converter=ROMConverter({
        'ibm-pc-dsk': _convert_to_extended_dsk,
        'ibm-pc-floppy': _convert_to_extended_dsk,
        'ibm-pc-mfm': _convert_to_extended_dsk,
        'ibm-pc-td0': _convert_to_extended_dsk,
    }),
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.dsk'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35),
    headers=(CPCExtendedDSKHeader,),
    file_size=FileSizeConstraint(minimum=0x100),
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''Extended CPCEMU DSK holding an IBM PC floppy diskette.'''
    __slots__ = ()


    @classmethod
    def _open_filesystem(cls: type[PCExtendedDSK], disk: DSKImage, source: ROBinary) -> FATImage | None:
        return _fat_from_dsk(disk, source)


class PCMFMDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='IBM PC Floppy Disk Image (HxC MFM)',
    id='ibm-pc-mfm',
    converter=ROMConverter({
        'ibm-pc-dsk': _convert_to_mfm,
        'ibm-pc-edsk': _convert_to_mfm,
        'ibm-pc-floppy': _convert_to_mfm,
        'ibm-pc-td0': _convert_to_mfm,
    }),
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.mfm'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35),
    headers=(MFMHeader,),
    file_size=FileSizeConstraint(minimum=MFM_HEADER_SIZE),
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''IBM PC HxC MFM track bitstreams.'''
    __slots__ = ('_mfm', '_geometry')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._mfm = cast(MFMHeader, self.headers[MFMHeader.META.name])
        result = decode_mfm_disk(self._parts['patched'], self._mfm)
        self._geometry: FloppyGeometry | None = None
        if result is not None:
            self._geometry, data = result
            disk = ROMFile(file=BytesIO(data), name='Logical floppy sectors')
            self._parts['disk'] = disk
            filesystem = _read_fat(disk, media_fallback=True)
            if filesystem is not None:
                self._parts['fs0'] = self._parts['data'] = filesystem

    @classmethod
    def _extra_match_checks(
        cls: type[PCMFMDisk], headers: Mapping[str, FixedHeader | VariableHeader], file: FileObjectInfo, result: FormatMatch,
    ) -> FormatMatch:
        header = cast(MFMHeader, headers[MFMHeader.META.name])
        return FormatMatch.HEURISTIC_MATCH if matches_pc_mfm(file.file, header) else FormatMatch.NO_MATCH

    @property
    def geometry(self: Self) -> FloppyGeometry | None:
        '''Geometry if the tracks contain a complete rectangular sector layout.'''
        return self._geometry

    @property
    def media(self: Self) -> str:
        return self._geometry.media if self._geometry is not None else 'Unknown'

    @property
    def info(self: Self) -> InfoDict:
        _rpm, bitrate, interface = mfm_timing(self._mfm)
        return super().info | {'bitrate': bitrate, 'interface_type': interface}


class PCTeleDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='IBM PC Floppy Disk Image (TeleDisk)',
    id='ibm-pc-td0',
    converter=ROMConverter({
        'ibm-pc-dsk': _convert_to_td0,
        'ibm-pc-edsk': _convert_to_td0,
        'ibm-pc-floppy': _convert_to_td0,
        'ibm-pc-mfm': _convert_to_td0,
    }),
    priority=PRIORITY_HEURISTIC,
    file_extensions=frozenset({'.td0'}),
    platform=Platform.IBM_PC,
    media_types=(MagneticMedia.FLOPPY_525, MagneticMedia.FLOPPY_35),
    headers=(TD0Header,),
    file_size=FileSizeConstraint(minimum=TD0_MIN_SIZE),
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''IBM PC Sydex TeleDisk track and sector records.'''
    __slots__ = ('_td0', '_geometry')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        header = cast(TD0Header, self.headers[TD0Header.META.name])
        self._td0 = _diskette_td0.read_disk(self._parts['patched'], header)
        self._geometry: FloppyGeometry | None = None
        if (disk := self._td0.logical_disk()) is not None:
            self._geometry, data = disk
            sector_disk = ROMFile(file=BytesIO(data), name='Logical floppy sectors')
            self._parts['disk'] = sector_disk
            filesystem = _read_fat(sector_disk, media_fallback=True)
            if filesystem is not None:
                self._parts['fs0'] = self._parts['data'] = filesystem

    @classmethod
    def _extra_match_checks(
        cls: type[PCTeleDisk], headers: Mapping[str, FixedHeader | VariableHeader], file: FileObjectInfo, result: FormatMatch,
    ) -> FormatMatch:
        header = cast(TD0Header, headers[TD0Header.META.name])
        try:
            disk = _diskette_td0.read_disk(file.file, header)
        except BadHeader:
            return FormatMatch.NO_MATCH
        return FormatMatch.HEURISTIC_MATCH if disk.matches_pc() else FormatMatch.NO_MATCH

    @property
    def geometry(self: Self) -> FloppyGeometry | None:
        '''Geometry when the image exposes a complete rectangular sector layout.'''
        return self._geometry

    @property
    def media(self: Self) -> str:
        return self._geometry.media if self._geometry is not None else 'Unknown'

    @property
    def info(self: Self) -> InfoDict:
        info = super().info | {'data_rate_code': self._td0.rate, 'drive_type': self._td0.drive}
        if self._td0.comment is not None:
            info['comment'] = self._td0.comment
        return info


FORMATS: Final = (PCExtendedDSK, PCMFMDisk, PCStandardDSK, PCTeleDisk, QCOW, QCOW2, RawFloppy, RawHardDisk, VHD)
