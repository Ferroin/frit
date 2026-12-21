# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for MSX cartridge, cassette, floppy disk, and hard disk images.'''

import re
import struct

from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast
lazy from io import BytesIO

from ..platform import Platform
from ...file import open_file
from ...file.patch import DEFAULT_LIMITS
from ...rom.base import FileSizeConstraint, ROMFile, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.exceptions import BadHeader
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic.base import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFMHeader, read_mfm_track_sectors
from ...rom.magnetic.disk.td0 import TD0_MIN_SIZE, TD0Header, read_td0_sectors
from ...rom.magnetic.tape.csw import CSW_HEADER_MIN_SIZE, CSWHeader, read_csw_pulses
from ...types.format import PRIORITY_HEURISTIC, PRIORITY_STEP, FormatMatch
from ...util import file_size, preserve_stream_position, stream_lock
lazy from . import _msx_media
lazy from ._cas import CASImage
lazy from ...file.tempfile import SpooledCompressedTempFile
lazy from ...rom.fs.fat import FATImage
lazy from ...rom.magnetic.disk.dsk import is_dsk_container

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch, PatchLimits
    from ...rom.base import ROMFSImage
    from ...rom.header.core import BaseHeader, VariableHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary
    from ...types.info import InfoDict

PLATFORM: Final = Platform.MSX

_SECTOR: Final = 0x200
_MAX_FLOPPY: Final = 1440 * _SECTOR

# Bank switching addresses written by each mapper, as counted by the fMSX and openMSX
# heuristics for cartridges without a known hash. Ties are resolved in this order.
_MAPPER_ADDRESSES: Final = (
    ('ASCII 8', frozenset({0x6000, 0x6800, 0x7000, 0x7800})),
    ('ASCII 16', frozenset({0x6000, 0x7000, 0x77ff})),
    ('Konami SCC', frozenset({0x5000, 0x7000, 0x9000, 0xb000})),
    ('Konami', frozenset({0x4000, 0x6000, 0x8000, 0xa000})),
)
_LD_NN_A: Final = re.compile(rb'\x32(..)', re.DOTALL)

_PARTITION_TYPES: Final = frozenset({0x01, 0x04, 0x06, 0x0e})
_EXTENDED_TYPES: Final = frozenset({0x05, 0x0f})
_MAX_PARTITIONS: Final = 0x80


def _validate_address(value: int) -> ValidationStatus:
    '''Entry point addresses MUST be zero or lie in pages 1 or 2 (0x4000-0xBFFF).'''
    if not value or 0x4000 <= value < 0xc000:
        return (True, '')
    return (False, f'Address {value:#06x} outside cartridge pages 1 and 2')


def _validate_entry(_value: bool, header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''At least one of the initialization and BASIC text addresses MUST be set.'''
    if header.fields.get_value(int, 'Init') or header.fields.get_value(int, 'Text'):
        return (True, '')
    return (False, 'Neither an initialization nor a BASIC text address is set')


def _parse_entry(header: BaseHeader) -> bool:
    return bool(header.fields.get_value(int, 'Init') or header.fields.get_value(int, 'Text'))


def guess_mapper(data: bytes) -> str:
    '''Guess the mapper of a MegaROM from the bank switching addresses its code writes to with `LD (nn),A`.

       Returns ‘Unknown’ if no such write is found.'''
    counts = dict.fromkeys((name for name, _ in _MAPPER_ADDRESSES), 0)
    for match in _LD_NN_A.finditer(data):
        address = int.from_bytes(match.group(1), 'little')
        for name, addresses in _MAPPER_ADDRESSES:
            if address in addresses:
                counts[name] += 1
    best = max(counts.values())
    return next(name for name, count in counts.items() if count == best) if best else 'Unknown'


class MSXCartridgeHeader(
    FixedHeader,
    name='MSX Cartridge Header',
    regex=re.compile(rb'AB.{14}', re.DOTALL),
    offset=(0, 0x4000),
    required=True,
    fields=(
        HeaderFieldMeta(name='ID', type=FieldType.FIXED_STRING, size=2),
        HeaderFieldMeta(name='Init', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Statement', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Device', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Text', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Reserved', type=FieldType.FIXED_STRING, size=6),
    ),
    data=(
        HeaderDataMeta(name='ID', type=bytes, validator=validate_via_header_regex, must_validate=True),
        HeaderDataMeta(name='Init', type=int, validator=_validate_address, must_validate=True),
        HeaderDataMeta(name='Statement', type=int, validator=_validate_address, must_validate=True),
        HeaderDataMeta(name='Device', type=int, validator=_validate_address, must_validate=True),
        HeaderDataMeta(name='Text', type=int, validator=_validate_address, must_validate=True),
        HeaderDataMeta(name='Has Entry Point', parser=_parse_entry, validator=_validate_entry, must_validate=True),
    ),
):
    '''Class for the 16-byte header of MSX cartridge ROMs.

       The header consists of the ID ‘AB’, the addresses of the initialization
       routine, the CALL statement handler, the device handler, and the tokenized
       BASIC program text (each 0 if absent, and otherwise within pages 1 and 2),
       and 6 reserved bytes. It is found at the start of the ROM, or 16 KiB into
       it for ROMs that start in page 0.'''
    __slots__ = ()


class MSXCartridge(
    FlatROM,
    name='MSX Cartridge Dump',
    id='microsoft-msx-cartridge',
    aliases=frozenset({
        'msx-cartridge',
    }),
    file_extensions=frozenset({
        '.rom',
        '.mx1',
        '.mx2',
        '.ri',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        MSXCartridgeHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x10,
        maximum=0x800000,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for MSX cartridge ROMs.

       ROMs larger than 64 KiB (MegaROMs) need a mapper, which is guessed by
       counting writes to the bank switching addresses of each common mapper.'''
    __slots__ = ('_mapper',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        data = self._parts['patched']
        if data.size > 0x10000:
            data.seek(0)
            self._mapper = guess_mapper(data.read())
        else:
            self._mapper = 'None'

    @property
    def mapper(self: Self) -> str:
        '''The guessed mapper: ‘None’ for ROMs of up to 64 KiB, otherwise a mapper name or ‘Unknown’.'''
        return self._mapper

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {'mapper': self._mapper}


class MSXCassetteHeader(
    FixedHeader,
    name='MSX CAS Block Header',
    regex=re.compile(re.escape(b'\x1f\xa6\xde\xba\xcc\x13\x7d\x74')),
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=8),
    ),
    data=(
        HeaderDataMeta(name='Magic', type=bytes, validator=validate_via_header_regex, must_validate=True),
    ),
):
    '''Class for the block header at the start of MSX CAS images.'''
    __slots__ = ()


class MSXCassette(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='MSX Cassette Image (CAS)',
    id='microsoft-msx-cas',
    aliases=frozenset({
        'msx-cas',
    }),
    file_extensions=frozenset({
        '.cas',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    headers=(
        MSXCassetteHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=8,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for MSX cassette images in CAS format.

       The files on the tape are exposed as a filesystem in the `data` part.'''
    __slots__ = ('_filesystem',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._filesystem = CASImage(self._parts['patched'])
        self._parts['data'] = self._filesystem
        self._parts['fs0'] = self._filesystem

    @property
    def filesystem(self: Self) -> CASImage:
        '''The files on the tape.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'files': tuple(self._filesystem.children),
        }


def _fat(source: ROBinary, *, media_fallback: bool) -> FATImage | None:
    try:
        return FATImage(source, media_fallback=media_fallback)
    except ValueError:
        return None


def _fat_info(filesystem: FATImage | None) -> InfoDict:
    if filesystem is None:
        return {'filesystem': None}
    return {
        'filesystem': f'FAT{filesystem.fat_bits}',
        'volume_label': filesystem.name,
        'oem_name': filesystem.oem_name,
        'media_descriptor': filesystem.media,
    }


class MSXDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='MSX Floppy Disk Image',
    id='microsoft-msx-disk',
    aliases=frozenset({
        'msx-disk',
    }),
    file_extensions=frozenset({
        '.dsk',
        '.di1',
        '.di2',
        '.360',
        '.720',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(
        minimum=320 * _SECTOR,
        maximum=_MAX_FLOPPY,
        alignment=_SECTOR,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    multi_image=True,
    # Preferred to the other formats detected by heuristics that share the .dsk extension.
    priority=PRIORITY_HEURISTIC - PRIORITY_STEP,
):
    '''Class for MSX floppy disk images.

       Files are reported as heuristic matches if they hold a FAT volume (always FAT12 at these sizes),
       described either by a BIOS parameter block or, for early MSX-DOS disks,
       by the media descriptor in the FAT. The filesystem is exposed as the
       `data` part when one is found.'''
    __slots__ = ('_filesystem',)

    @classmethod
    def _match_headerless(cls: type[MSXDisk], file: ROBinary, size: int, extension: FormatMatch) -> FormatMatch:
        if is_dsk_container(file):
            return FormatMatch.BAD_STRUCTURE
        return super()._match_headerless(file, size, extension)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._filesystem = _fat(self._parts['patched'], media_fallback=True)
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @classmethod
    def _heuristic_match(cls: type[MSXDisk], file: ROBinary, size: int) -> bool:
        return _fat(file, media_fallback=True) is not None

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem on the disk, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        return super().info | _fat_info(self._filesystem)


def partitions(source: ROBinary) -> tuple[tuple[int, int, int], ...] | None:
    '''Read the partitions of an MBR, as tuples of type, start offset, and size in bytes.

       Logical partitions in extended partitions are included, and extended partitions
       themselves are not. Returns None if the first sector holds no valid MBR.'''
    size = source.seek(0, 2)
    source.seek(0)
    mbr = source.read(_SECTOR)
    if len(mbr) < _SECTOR or mbr[0x1fe:] != b'\x55\xaa':
        return None
    found: list[tuple[int, int, int]] = []

    def entries(sector: bytes) -> list[tuple[int, int, int]]:
        table = []
        for offset in range(0x1be, 0x1fe, 0x10):
            entry = sector[offset:offset + 0x10]
            if entry[0] not in (0, 0x80):
                raise ValueError('Invalid MBR partition status')
            if entry[4]:
                table.append((entry[4], int.from_bytes(entry[8:0xc], 'little'), int.from_bytes(entry[0xc:0x10], 'little')))
        return table

    try:
        primary = entries(mbr)
    except ValueError:
        return None
    if not primary:
        return None
    for kind, start, count in primary:
        if kind not in _EXTENDED_TYPES:
            found.append((kind, start * _SECTOR, count * _SECTOR))
            continue
        ebr, seen = start, set()
        while ebr and ebr not in seen and len(found) < _MAX_PARTITIONS and (ebr + 1) * _SECTOR <= size:
            seen.add(ebr)
            source.seek(ebr * _SECTOR)
            sector = source.read(_SECTOR)
            if sector[0x1fe:] != b'\x55\xaa':
                break
            try:
                table = entries(sector)
            except ValueError:
                break
            following = 0
            for entry_kind, entry_start, entry_count in table[:2]:
                if entry_kind in _EXTENDED_TYPES:
                    following = start + entry_start
                else:
                    found.append((entry_kind, (ebr + entry_start) * _SECTOR, entry_count * _SECTOR))
            ebr = following
    return tuple(found)


def _partition_info(partition: tuple[int, int, int], filesystem: FATImage | None) -> InfoDict:
    info: InfoDict = {'type': partition[0], 'offset': partition[1], 'size': partition[2]}
    return info | _fat_info(filesystem)


class MSXHardDisk(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='MSX Hard Disk Image',
    id='microsoft-msx-hdd',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'msx-hdd',
    }),
    file_extensions=frozenset({
        '.dsk',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.HARD_DISK,),
    file_size=FileSizeConstraint(
        minimum=_MAX_FLOPPY + _SECTOR,
        maximum=0x100000000,
        alignment=_SECTOR,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for MSX hard disk images, as used with Nextor and MSX-DOS 2.

       Images hold either a single FAT12 or FAT16 volume, or an MBR whose primary
       and logical partitions hold such volumes. Files are reported as heuristic
       matches if a FAT volume is found. Each partition is exposed as a part
       named `partitionNN`, numbered from 1, holding its filesystem if one is
       recognized, and the first filesystem found is the `data` part.'''
    __slots__ = ('_filesystems', '_partitions')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._partitions, self._filesystems = self._open(self._parts['patched'])
        for index, ((_kind, start, size), filesystem) in enumerate(zip(self._partitions, self._filesystems), 1):
            self._parts[f'partition{index:02}'] = filesystem or ROMFile(file=self._parts['patched'], name=f'Partition {index}',
                                                                        start=start, size=size)
        self._parts.update((f'fs{index}', fs) for index, fs in enumerate(fs for fs in self._filesystems if fs is not None))
        first = next((fs for fs in self._filesystems if fs is not None), None)
        if first is not None:
            self._parts['data'] = first

    @staticmethod
    def _open(source: ROBinary) -> tuple[tuple[tuple[int, int, int], ...], tuple[FATImage | None, ...]]:
        whole = _fat(source, media_fallback=False)
        size = source.seek(0, 2)
        if whole is not None:
            return ((0, 0, size),), (whole,)
        table = partitions(source) or ()
        table = tuple(p for p in table if p[1] + p[2] <= size and p[2])
        filesystems = tuple(
            _fat(ROMFile(file=source, name='', start=start, size=length), media_fallback=False) if kind in _PARTITION_TYPES else None
            for kind, start, length in table
        )
        return table, filesystems

    @classmethod
    def _heuristic_match(cls: type[MSXHardDisk], file: ROBinary, size: int) -> bool:
        return any(fs is not None for fs in cls._open(file)[1])

    @property
    def filesystems(self: Self) -> tuple[FATImage | None, ...]:
        '''The filesystem of each partition, or None for partitions without a recognized filesystem.'''
        return self._filesystems

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'partitions': tuple(
                frozendict(_partition_info(partition, fs)) for partition, fs in zip(self._partitions, self._filesystems)
            ),
        }


class _MediaReader(Protocol):
    def __call__(self: Self, source: ROBinary, size: int, /) -> tuple[bytes, InfoDict]: ...


class _DecodedMSXMedia(MagneticROM, meta=_MagneticROMMeta, base=True):
    '''Magnetic media with a decoded sector or cassette stream and optional filesystem.'''

    __slots__ = ('_filesystem', '_media_info')

    _reader: ClassVar[_MediaReader]
    _signature: ClassVar[bytes]
    _decoded_name: ClassVar[str]

    @classmethod
    def _inspect(cls: type[_DecodedMSXMedia], source: ROBinary) -> tuple[bytes, InfoDict]:
        size = source.seek(0, 2)
        if size not in cls.META.file_size:
            raise ValueError('Invalid MSX media size')
        source.seek(0)
        return cls._reader(source, size)

    @classmethod
    def _match_format(
        cls: type[_DecodedMSXMedia],
        file: Path | FileObjectInfo,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        skip_patch_formats: Collection[str] = (),
        skip_container_formats: Collection[str] = (),
        patch_limits: PatchLimits = DEFAULT_LIMITS,
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        extension = super(FlatROM, cls)._match_format(
            file, *args, skip_container_formats=skip_container_formats, ignore_extensions=ignore_extensions, **kwargs,
        )
        if extension < FormatMatch.NO_MATCH:
            return extension
        if isinstance(file, Path):
            file = open_file(
                file, patches=patches, autopatch=autopatch, skip_patch_formats=skip_patch_formats,
                skip_container_formats=skip_container_formats, patch_limits=patch_limits,
            )
        source = file.file
        with preserve_stream_position(source):
            source.seek(0)
            if source.read(len(cls._signature)) != cls._signature:
                return FormatMatch.BAD_STRUCTURE
            try:
                decoded, info = cls._inspect(source)
                if not cls._identifies_platform(decoded, info):
                    return FormatMatch.BAD_STRUCTURE
            except ValueError:
                return FormatMatch.BAD_STRUCTURE
        return FormatMatch.FULL_MATCH if extension > FormatMatch.NO_MATCH else FormatMatch.STRUCTURE_MATCH

    @classmethod
    def _identifies_platform(cls: type[_DecodedMSXMedia], decoded: bytes, info: InfoDict) -> bool:
        return True

    @staticmethod
    def _mount(source: ROBinary) -> ROMFSImage | None:
        return _fat(source, media_fallback=True)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        with preserve_stream_position(source):
            decoded, self._media_info = self._inspect(source)
        stream = BytesIO(decoded)
        self._parts[self._decoded_name] = ROMFile(file=stream, name=self._decoded_name)
        self._filesystem = self._mount(stream)
        if self._filesystem is not None:
            self._parts['fs0'] = self._filesystem
        self._parts['data'] = self._filesystem or self._parts[self._decoded_name]

    @property
    def filesystem(self: Self) -> ROMFSImage | None:
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        return super().info | self._media_info


def _read_xsa(source: ROBinary, _size: int) -> tuple[bytes, InfoDict]:
    return _msx_media.xsa(source)


def _read_wav(source: ROBinary, _size: int) -> tuple[bytes, InfoDict]:
    return _msx_media.cassette(source)


def _read_fdi(source: ROBinary, size: int) -> tuple[bytes, InfoDict]:
    return _msx_media.fdi(source, size)


class MSXDiskXSA(
    _DecodedMSXMedia,
    meta=_MagneticROMMeta,
    name='MSX Compressed Floppy Disk Image (XSA)',
    id='microsoft-msx-xsa',
    aliases=frozenset({'msx-xsa'}),
    file_extensions=frozenset({'.xsa'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=14),
    multi_image=True,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''An XSA-compressed MSX sector image.'''

    __slots__ = ()
    _signature = b'PCK\x08'
    _reader = staticmethod(_read_xsa)
    _decoded_name = 'disk'


class MSXDiskFDI(
    _DecodedMSXMedia,
    meta=_MagneticROMMeta,
    name='MSX Floppy Disk Image (fMSX FDI)',
    id='microsoft-msx-fdi',
    aliases=frozenset({'msx-fdi'}),
    file_extensions=frozenset({'.fdi'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=21),
    multi_image=True,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''An fMSX FDI floppy image with per-sector geometry.'''

    __slots__ = ()
    _signature = b'FDI'
    _reader = staticmethod(_read_fdi)
    _decoded_name = 'disk'

    @classmethod
    def _identifies_platform(cls: type[_DecodedMSXMedia], decoded: bytes, info: InfoDict) -> bool:
        # FDI is also used on other platforms. Its magic alone does not identify an MSX disk.
        description = info['description']
        return (isinstance(description, str) and 'EMULib' in description) or _fat(
            BytesIO(decoded), media_fallback=True,
        ) is not None


class MSXCassetteWAV(
    _DecodedMSXMedia,
    meta=_MagneticROMMeta,
    name='MSX Cassette Recording (WAV)',
    id='microsoft-msx-wav',
    aliases=frozenset({'msx-wav'}),
    file_extensions=frozenset({'.wav'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    file_size=FileSizeConstraint(minimum=44),
    multi_image=True,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''A PCM recording of standard MSX cassette blocks.'''

    __slots__ = ()
    _signature = b'RIFF'
    _reader = staticmethod(_read_wav)
    _decoded_name = 'cas'

    @staticmethod
    def _mount(source: ROBinary) -> CASImage:
        return CASImage(source)


_DMK_HEADER_SIZE: Final = 16
_DMK_IDAM_TABLE_SIZE: Final = 128
_DMK_MAX_TRACK_LENGTH: Final = 0x4000
_DMK_HEADER_STRUCT: Final = struct.Struct('<BBHB7sI')
_DMK_IDAM_STRUCT: Final = struct.Struct('<64H')


def _dmk_write_protected(header: BaseHeader) -> bool:
    return cast(MSXDiskDMKHeader, header).write_protected


def _dmk_tracks(header: BaseHeader) -> int:
    return cast(MSXDiskDMKHeader, header).tracks


def _dmk_sides(header: BaseHeader) -> int:
    return cast(MSXDiskDMKHeader, header).sides


def _dmk_track_length(header: BaseHeader) -> int:
    return cast(MSXDiskDMKHeader, header).track_length


class MSXDiskDMKHeader(
    FixedHeader,
    name='MSX DMK floppy disk header',
    regex=re.compile(rb'[\x00\xff].{4}\x00{7}(?:\x00{4}|\x78\x56\x34\x12)', re.DOTALL),
    fields=(HeaderFieldMeta(name='DMK header', type=FieldType.FIXED_STRING, size=_DMK_HEADER_SIZE),),
    data=(
        HeaderDataMeta(name='Write Protected', parser=_dmk_write_protected),
        HeaderDataMeta(name='Tracks', parser=_dmk_tracks),
        HeaderDataMeta(name='Sides', parser=_dmk_sides),
        HeaderDataMeta(name='Track Length', parser=_dmk_track_length),
    ),
):
    '''16-byte header and track IDAM table validation for an MSX DMK floppy image.'''
    __slots__ = ('_write_protected', '_tracks', '_sides', '_track_length')

    @property
    def write_protected(self: Self) -> bool:
        '''Whether the image is marked write-protected.'''
        return self._write_protected

    @property
    def tracks(self: Self) -> int:
        '''Number of tracks (cylinders) recorded in the image.'''
        return self._tracks

    @property
    def sides(self: Self) -> int:
        '''Number of sides (1 or 2).'''
        return self._sides

    @property
    def track_length(self: Self) -> int:
        '''Byte length of each track record, including its 128-byte IDAM table.'''
        return self._track_length

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            total = file_size(file)
            raw = cast(bytes, self.fields['DMK header'])
            wp, tracks, track_length, flags, reserved, native = _DMK_HEADER_STRUCT.unpack(raw)
            if wp not in (0x00, 0xff) or tracks == 0 or not (_DMK_IDAM_TABLE_SIZE <= track_length <= _DMK_MAX_TRACK_LENGTH):
                raise BadHeader('Invalid DMK header geometry')
            if reserved != bytes(7) or native not in (0, 0x1234_5678):
                raise BadHeader('Invalid DMK reserved or mode fields')
            sides = 1 if (flags & 0x10) else 2
            expected_size = _DMK_HEADER_SIZE + tracks * sides * track_length
            if total != expected_size:
                raise BadHeader('DMK file size does not match header geometry')

            # Validate the first track's 128-byte IDAM pointer table.
            file.seek(_DMK_HEADER_SIZE)
            idam_raw = file.read(_DMK_IDAM_TABLE_SIZE)
            if len(idam_raw) != _DMK_IDAM_TABLE_SIZE:
                raise BadHeader('Truncated DMK IDAM table')

        prev = 0
        seen_zero = False
        for entry in _DMK_IDAM_STRUCT.unpack(idam_raw):
            if entry == 0:
                seen_zero = True
                continue
            if seen_zero or (entry & 0x4000):
                raise BadHeader('Malformed DMK IDAM pointer table')
            offset = entry & 0x3fff
            if not (_DMK_IDAM_TABLE_SIZE <= offset < track_length) or offset <= prev:
                raise BadHeader('Out-of-range or unsorted DMK IDAM offset')
            prev = offset

        self._write_protected = bool(wp == 0xff)
        self._tracks = int(tracks)
        self._sides = sides
        self._track_length = int(track_length)


class MSXDiskDMK(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='MSX Floppy Disk Image (DMK)',
    id='microsoft-msx-dmk',
    aliases=frozenset({'msx-dmk'}),
    file_extensions=frozenset({'.dmk', '.dsk'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(minimum=_DMK_HEADER_SIZE + _DMK_IDAM_TABLE_SIZE),
    multi_image=True,
    headers=(MSXDiskDMKHeader,),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''An MSX floppy disk image in David Keil DMK format.'''
    __slots__ = ()


class MSXCassetteCSW(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='MSX Cassette Image (CSW)',
    id='microsoft-msx-csw',
    file_extensions=frozenset({'.csw'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.COMPACT_CASSETTE,),
    headers=(CSWHeader,),
    file_size=FileSizeConstraint(minimum=CSW_HEADER_MIN_SIZE),
    multi_image=True,
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''An MSX cassette image in Compressed Square Wave (CSW) format.'''
    __slots__ = ('_baud_rates', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._baud_rates: tuple[int, ...] = ()
        self._filesystem: CASImage | None = None
        hdr = cast(CSWHeader, self.headers[CSWHeader.META.name])
        pulses = read_csw_pulses(self._parts['patched'], hdr.data_offset, hdr.encoded_bytes, hdr.compression, limit=None)
        if pulses is None:
            return
        try:
            cas_data, baud_rates = _msx_media.cassette_from_pulses(pulses, hdr.sample_rate)
        except ValueError:
            return
        self._baud_rates = baud_rates
        cas_part = ROMFile(name='cas', file=BytesIO(cas_data))
        self._parts['cas'] = cas_part
        self._filesystem = CASImage(cas_part)
        self._parts['data'] = self._filesystem
        self._parts['fs0'] = self._filesystem

    @property
    def filesystem(self: Self) -> CASImage | None:
        '''The MSX CAS filesystem decoded from the CSW pulse stream, or None.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'baud_rates': self._baud_rates,
            'files': () if filesystem is None else tuple(filesystem.children),
        }

    @classmethod
    def _extra_match_checks(
        cls: type[MSXCassetteCSW], headers: Mapping[str, FixedHeader | VariableHeader], file: FileObjectInfo, result: FormatMatch,
    ) -> FormatMatch:
        header = cast(CSWHeader, headers[CSWHeader.META.name])
        pulses = read_csw_pulses(file.file, header.data_offset, header.encoded_bytes, header.compression)
        if pulses is None:
            return FormatMatch.BAD_STRUCTURE
        try:
            _msx_media.cassette_from_pulses(pulses, header.sample_rate)
        except ValueError:
            return FormatMatch.NO_MATCH
        return result


_MFM_MSX_INTERFACE: Final = 0x09


def _is_msx_boot_sector(boot: bytes) -> bool:
    if len(boot) != _SECTOR:
        return False
    if boot[:3] == b'\xeb\xfe\x90':
        return True
    upper = boot.upper()
    return b'MSX' in upper[0x03:0x0b] or b'MSXDOS' in upper


class MSXDiskMFMHeader(
    MFMHeader,
    name='HxC MFM floppy header',
    regex=MFMHeader.META.regex,
    fields=MFMHeader.META.fields,
    data=MFMHeader.META.data,
):
    '''19-byte HxC MFM floppy image header for MSX disks.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        iftype = cast(bytes, self.fields['MFM header'])[0x0e]
        if iftype == _MFM_MSX_INTERFACE:
            return
        if iftype in (0x00, 0x07):
            track0 = self.track_table.get((0, 0))
            if track0 is not None:
                boot = read_mfm_track_sectors(file, track0[0], track0[1]).get(1)
                if boot is not None and _is_msx_boot_sector(boot):
                    return
        raise BadHeader('HxC MFM image does not identify as an MSX floppy disk')


def _open_msx_fat_from_sectors(
    track_sectors: Mapping[tuple[int, int], Mapping[int, bytes]], tracks: int, sides: int,
) -> tuple[SpooledCompressedTempFile, FATImage] | None:
    track0 = track_sectors.get((0, 0))
    if not track0 or 1 not in track0 or len(track0[1]) != _SECTOR:
        return None
    boot = track0[1]
    bpb_spt = int.from_bytes(boot[0x18:0x1a], 'little')
    bpb_sides = int.from_bytes(boot[0x1a:0x1c], 'little')
    spt = bpb_spt if 1 <= bpb_spt <= 18 else max(len(secs) for secs in track_sectors.values())
    use_sides = bpb_sides if bpb_sides in (1, 2) else sides
    buf = SpooledCompressedTempFile()
    zero = bytes(_SECTOR)
    for cyl in range(tracks):
        for side in range(use_sides):
            secs = track_sectors.get((cyl, side))
            for sec_id in range(1, spt + 1):
                payload = secs.get(sec_id) if secs is not None else None
                buf.write(payload if payload is not None and len(payload) == _SECTOR else zero)
    buf.seek(0)
    fs = _fat(buf, media_fallback=True)
    if fs is None:
        buf.close()
        return None
    return buf, fs


class MSXDiskMFM(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='MSX Floppy Disk Image (HxC MFM)',
    id='microsoft-msx-mfm',
    file_extensions=frozenset({'.mfm'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(MSXDiskMFMHeader,),
    file_size=FileSizeConstraint(minimum=MFM_HEADER_SIZE),
    multi_image=True,
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''An MSX floppy disk image in HxC MFM bitstream format.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: FATImage | None = None
        hdr = cast(MSXDiskMFMHeader, self.headers[MSXDiskMFMHeader.META.name])
        src = self._parts['patched']
        track_sectors = {
            key: read_mfm_track_sectors(src, offset, size)
            for key, (offset, size) in hdr.track_table.items()
        }
        opened = _open_msx_fat_from_sectors(track_sectors, hdr.tracks, hdr.sides)
        if opened is not None:
            self._decoded, self._filesystem = opened
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem decoded from the MFM tracks, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        return super().info | _fat_info(self._filesystem)


class MSXDiskTD0Header(
    TD0Header,
    name='TeleDisk floppy header',
    regex=TD0Header.META.regex,
    fields=TD0Header.META.fields,
    data=TD0Header.META.data,
):
    '''12-byte Sydex TeleDisk (TD0) floppy image header for MSX disks.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        tracks = read_td0_sectors(file)
        if tracks is not None:
            track0 = tracks.get((0, 0))
            boot = track0.get(1) if track0 is not None else None
            if boot is not None and _is_msx_boot_sector(boot):
                return
        raise BadHeader('TeleDisk image does not identify as an MSX floppy disk')


class MSXDiskTD0(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='MSX Floppy Disk Image (TeleDisk)',
    id='microsoft-msx-td0',
    file_extensions=frozenset({'.td0'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(MSXDiskTD0Header,),
    file_size=FileSizeConstraint(minimum=TD0_MIN_SIZE),
    multi_image=True,
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''An MSX floppy disk image in Sydex TeleDisk (TD0) format.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: FATImage | None = None
        hdr = cast(MSXDiskTD0Header, self.headers[MSXDiskTD0Header.META.name])
        track_sectors = read_td0_sectors(self._parts['patched'])
        if track_sectors:
            tracks = max(cyl for cyl, _ in track_sectors) + 1
            opened = _open_msx_fat_from_sectors(track_sectors, tracks, hdr.sides)
            if opened is not None:
                self._decoded, self._filesystem = opened
                self._parts['data'] = self._filesystem
                self._parts['fs0'] = self._filesystem

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem decoded from the TeleDisk sectors, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        return super().info | _fat_info(self._filesystem)


#: The formats provided by this module.
FORMATS: Final = (
    MSXCartridge,
    MSXCassette,
    MSXCassetteCSW,
    MSXDisk,
    MSXHardDisk,
    MSXDiskDMK,
    MSXDiskMFM,
    MSXDiskTD0,
    MSXDiskXSA,
    MSXDiskFDI,
    MSXCassetteWAV,
)
