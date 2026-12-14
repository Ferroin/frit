# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Fujitsu FM Towns floppy disk images.

   FM Towns floppy disks use the MS-DOS FAT filesystem, usually on 1.2 MiB 2HD disks
   with 1024-byte sectors like those of the NEC PC-98.'''

import re
import struct

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy import hashlib

from .._helpers.d88 import D88ROM, MEDIA_2HD
from .._platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMFile
from ...rom.fs.fat import MEDIA_GEOMETRY, PC98_2HD_GEOMETRY, FATImage
from ...rom.hash import DeferredHash, LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.exceptions import BadHeader
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...rom.optical.base import (
    CDUserData,
    ConcatenatedROMPart,
    DiscSource,
    LibRetroDescriptorCRC,
    OpticalMedia,
    OpticalROM,
    _OpticalROMMeta,
    load_ccd,
    load_chd,
    load_cue,
    load_iso,
    load_mds,
    load_nrg,
    load_toc,
)
from ...rom.optical.convert import optical_converter
from ...rom.optical.cue import CUETrackType
from ...types.format import PRIORITY_HEURISTIC, PRIORITY_MULTI_FILE, FormatMatch, InvalidFormat
lazy from .._isz import isz_capacity, load_isz
lazy from ...file import open_file
lazy from ...rom.fs.iso9660 import ISO9660Image
lazy from ...types.exceptions import FRITException
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from collections.abc import Collection
    from typing import Any, Final, Self

    from .._helpers.d88 import D88Disk
    from ...file import FileObjectInfo
    from ...rom.base import ROM, ROMPart
    from ...rom.header.core import BaseHeader
    from ...rom.optical.cue import CUETrack
    from ...types.file import ROBinary
    from ...types.info import InfoDict

PLATFORM: Final = Platform.FUJITSU_FM_TOWNS

HDM_SIZE: Final = 77 * 2 * 8 * 0x400

# The PC-98 2HD geometry replaces that of 160 KiB disks, which share its media descriptor.
_GEOMETRIES: Final = frozendict({**MEDIA_GEOMETRY, **PC98_2HD_GEOMETRY})


def open_fat(source: ROBinary) -> FATImage | None:
    '''Open a FAT volume, using the PC-98 2HD geometry for disks without a BIOS parameter block.'''
    try:
        return FATImage(source, media_fallback=True, geometries=_GEOMETRIES)
    except ValueError:
        return None


class RAFMTownsFloppyHash(DeferredHash, name='MD5 of up to 64 MiB of the floppy image'):
    '''Hash the disk image file, including headers and all disks in a D88 image.'''
    __slots__ = ('__value',)

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        digest = hashlib.md5(usedforsecurity=False)
        image = rom['patched']
        remaining = 64 * 1024 * 1024

        with stream_lock(image):
            position = image.tell()
            try:
                image.seek(0)
                while remaining and (block := image.read(min(remaining, 1024 * 1024))):
                    digest.update(block)
                    remaining -= len(block)
            finally:
                image.seek(position)

        self.__value = digest.hexdigest()

    @property
    def value(self: Self) -> str:
        return self.__value


class FMTownsD88(
    D88ROM,
    meta=_MagneticROMMeta,
    name='Fujitsu FM Towns Disk Image (D88)',
    id='fujitsu-fm-towns-d88',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'fmt-d88',
    }),
    file_extensions=frozenset({
        '.d88',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(
        minimum=0x2b0,
    ),
    ra_hash=RAFMTownsFloppyHash,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for FM Towns floppy disk images in D88 format.

       Files are reported as heuristic matches if a disk in them is a 2HD disk or holds a
       FAT volume. The FAT filesystem is read from the sectors of each disk in logical
       order, using the sector count and size of its first track.'''
    __slots__ = ()

    @classmethod
    def _open_filesystem(cls: type[FMTownsD88], disk: D88Disk, source: ROBinary) -> FATImage | None:
        if not disk.tracks or not disk.tracks[0]:
            return None
        first = disk.tracks[0]
        return open_fat(disk.stream(source, len(first), 0x80 << min(first[0].size_code, 7), first=min(s.record for s in first)))

    @classmethod
    def _platform_match(cls: type[FMTownsD88], disk: D88Disk, source: ROBinary) -> bool:
        return disk.media == MEDIA_2HD or cls._open_filesystem(disk, source) is not None


class FMTownsHDM(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Fujitsu FM Towns Disk Image (HDM)',
    id='fujitsu-fm-towns-hdm',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'fmt-hdm',
    }),
    file_extensions=frozenset({
        '.hdm',
    }),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    file_size=FileSizeConstraint(
        minimum=HDM_SIZE,
        maximum=HDM_SIZE,
    ),
    ra_hash=RAFMTownsFloppyHash,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''Class for FM Towns 2HD floppy disk images in HDM format.

       HDM images hold the 1024-byte sectors of 77 cylinders, 2 heads, and 8 sectors per
       track, in order. Files are reported as heuristic matches if they hold a FAT volume,
       which is exposed as the `data` part.'''
    __slots__ = ('_filesystem',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._filesystem = open_fat(self._parts['patched'])
        if self._filesystem is not None:
            self._parts['data'] = self._filesystem
            self._parts['fs0'] = self._filesystem

    @classmethod
    def _heuristic_match(cls: type[FMTownsHDM], file: ROBinary, size: int) -> bool:
        return open_fat(file) is not None

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem on the disk, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'FAT{filesystem.fat_bits}',
            'volume_label': None if filesystem is None else filesystem.name,
        }


_IPL4_MAGIC: Final = b'IPL4'
_HDI_HEADER_SIZE: Final = 0x1000
_MFM_HEADER_SIZE: Final = 19
_MFM_HEADER_STRUCT: Final = struct.Struct('<7sHBHHBI')


@dataclass(frozen=True, kw_only=True, slots=True)
class _FMTownsDiscInfo:
    tracks: tuple[CUETrack, ...]
    filesystem: ISO9660Image


def _analyze_disc(tracks: tuple[CUETrack, ...]) -> _FMTownsDiscInfo:
    if not tracks or tracks[0].track_type == CUETrackType.AUDIO:
        raise ValueError('Track 1 is not a data track')
    data = CDUserData(tracks[0])
    data.seek(0)
    if data.read(4) != _IPL4_MAGIC:
        raise ValueError('Track 1 does not start with the FM Towns IPL4 signature')
    filesystem = ISO9660Image(data)
    return _FMTownsDiscInfo(tracks=tracks, filesystem=filesystem)


class FMTownsDisc(OpticalROM, meta=_OpticalROMMeta, base=True):
    '''Base class for Fujitsu FM Towns CD-ROM disc images.'''
    __slots__ = ('__disc', '__source')

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            self.__source = self._load(open_file(path, skip_container_formats=skip_container_formats))
            self._disc_source = self.__source
            self.__disc = _analyze_disc(self.__source.tracks)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not an FM Towns disc image: {exc}') from exc

        self._parts['raw'] = self.__source.raw
        if self.__source.separate_files:
            for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)
        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')
        self._parts['fs0'] = self.__disc.filesystem
        for track in self.__disc.tracks:
            self._parts[f'track{track.number:02}'] = self.__disc.filesystem if track.number == 1 else track

    @classmethod
    def _load(cls: type[FMTownsDisc], file: FileObjectInfo) -> DiscSource:
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[FMTownsDisc],
        file: Path | FileObjectInfo,
        *args: Any,
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        extension = super()._match_format(
            file, *args, skip_container_formats=skip_container_formats, ignore_extensions=ignore_extensions, **kwargs,
        )
        if extension is FormatMatch.UNDETECTABLE:
            return extension
        try:
            if isinstance(file, Path):
                with open_file(file, skip_container_formats=skip_container_formats) as opened:
                    _analyze_disc(cls._load(opened).tracks)
            else:
                _analyze_disc(cls._load(file).tracks)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError):
            return FormatMatch.BAD_STRUCTURE
        return FormatMatch.FULL_MATCH if extension is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict()

    @property
    def serial(self: Self) -> str | None:
        return None

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'volume_id': self.__disc.filesystem.name,
        }


class FMTownsCUE(
    FMTownsDisc,
    meta=_OpticalROMMeta,
    name='Fujitsu FM Towns Disc Image (BIN/CUE)',
    id='fujitsu-fm-towns-cue',
    file_extensions=frozenset({'.cue'}),
    priority=PRIORITY_MULTI_FILE,
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
    converter=optical_converter('cue', 'fujitsu-fm-towns', 'ccd', 'chd', 'iso', 'isz', 'mds', 'nrg', 'toc'),
):
    '''FM Towns CD-ROM disc images in BIN/CUE format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[FMTownsCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class FMTownsTOC(
    FMTownsDisc,
    meta=_OpticalROMMeta,
    name='Fujitsu FM Towns Disc Image (cdrdao TOC)',
    id='fujitsu-fm-towns-toc',
    file_extensions=frozenset({'.toc'}),
    priority=PRIORITY_MULTI_FILE,
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''FM Towns CD-ROM disc images in cdrdao TOC format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[FMTownsTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class FMTownsCCD(
    FMTownsDisc,
    meta=_OpticalROMMeta,
    name='Fujitsu FM Towns Disc Image (CloneCD)',
    id='fujitsu-fm-towns-ccd',
    file_extensions=frozenset({'.ccd'}),
    priority=PRIORITY_MULTI_FILE,
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''FM Towns CD-ROM disc images in CloneCD format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[FMTownsCCD], file: FileObjectInfo) -> DiscSource:
        return load_ccd(file)


class FMTownsMDS(
    FMTownsDisc,
    meta=_OpticalROMMeta,
    name='Fujitsu FM Towns Disc Image (MDS/MDF)',
    id='fujitsu-fm-towns-mds',
    file_extensions=frozenset({'.mds'}),
    priority=PRIORITY_MULTI_FILE,
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''FM Towns CD-ROM disc images in MDS/MDF format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[FMTownsMDS], file: FileObjectInfo) -> DiscSource:
        return load_mds(file)


class FMTownsNRG(
    FMTownsDisc,
    meta=_OpticalROMMeta,
    name='Fujitsu FM Towns Disc Image (Nero NRG)',
    id='fujitsu-fm-towns-nrg',
    file_extensions=frozenset({'.nrg'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''FM Towns CD-ROM disc images in Nero NRG format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[FMTownsNRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file)


class FMTownsCHD(
    FMTownsDisc,
    meta=_OpticalROMMeta,
    name='Fujitsu FM Towns Disc Image (CHD)',
    id='fujitsu-fm-towns-chd',
    file_extensions=frozenset({'.chd'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
    converter=optical_converter(
        'chd-cd', 'fujitsu-fm-towns', 'ccd', 'cue', 'iso', 'isz', 'mds', 'nrg', 'toc', plugin_id='fujitsu_fmtowns',
    ),
):
    '''FM Towns CD-ROM disc images in MAME CHD format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[FMTownsCHD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


class FMTownsISO(
    FMTownsDisc,
    meta=_OpticalROMMeta,
    name='Fujitsu FM Towns Disc Image (ISO)',
    id='fujitsu-fm-towns-iso',
    file_extensions=frozenset({'.iso'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
    converter=optical_converter('iso', 'fujitsu-fm-towns', 'ccd', 'chd', 'cue', 'isz', 'mds', 'nrg', 'toc'),
):
    '''FM Towns single-track CD-ROM disc images in ISO format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[FMTownsISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)


class FMTownsISZ(
    FMTownsISO,
    meta=_OpticalROMMeta,
    name='Fujitsu FM Towns Disc Image (ISZ)',
    id='fujitsu-fm-towns-isz',
    file_extensions=frozenset({'.isz'}),
    priority=PRIORITY_MULTI_FILE,
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''FM Towns CD-ROM disc images in UltraISO ISZ format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[FMTownsISZ], file: FileObjectInfo) -> DiscSource:
        return load_isz(file, max_size=isz_capacity(cls.META.media))


def _hdd_headered(header: BaseHeader) -> bool:
    return cast(FMTownsHDDHeader, header).headered


class FMTownsHDDHeader(
    FixedHeader,
    name='FM Towns hard disk header',
    regex=re.compile(rb'.{16}', re.DOTALL),
    fields=(HeaderFieldMeta(name='Prefix', type=FieldType.FIXED_STRING, size=16),),
    data=(HeaderDataMeta(name='Headered HDI', parser=_hdd_headered),),
):
    '''Boot sector and optional HDI header for an FM Towns SCSI hard disk image.'''
    __slots__ = ('_headered',)

    @property
    def headered(self: Self) -> bool:
        '''Whether the image starts with a 4,096-byte HDI header.'''
        return self._headered

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            total = file_size(file)
            prefix = cast(bytes, self.fields['Prefix'])
            if prefix.startswith(_IPL4_MAGIC):
                file.seek(0x200)
                if file.read(4) != b'SCSI':
                    raise BadHeader('FM Towns raw hard disk lacks SCSI partition table signature')
                self._headered = False
                return
            header_size = int(struct.unpack_from('<I', prefix, 8)[0])
            if header_size == _HDI_HEADER_SIZE and total >= _HDI_HEADER_SIZE + 0x204:
                file.seek(_HDI_HEADER_SIZE)
                if file.read(4) == _IPL4_MAGIC:
                    file.seek(_HDI_HEADER_SIZE + 0x200)
                    if file.read(4) == b'SCSI':
                        self._headered = True
                        return
        raise BadHeader('Image is not an FM Towns SCSI hard disk')


class FMTownsHDD(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Fujitsu FM Towns Hard Disk Image',
    id='fujitsu-fm-towns-hdd',
    file_extensions=frozenset({'.h0', '.h1', '.h2', '.h3', '.hdi'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.HARD_DISK,),
    headers=(FMTownsHDDHeader,),
    file_size=FileSizeConstraint(minimum=0x400),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A raw or HDI-headered Fujitsu FM Towns SCSI hard disk image.'''
    __slots__ = ()


def _mfm_tracks(header: BaseHeader) -> int:
    return cast(FMTownsMFMHeader, header).tracks


def _mfm_sides(header: BaseHeader) -> int:
    return cast(FMTownsMFMHeader, header).sides


def _mfm_rpm(header: BaseHeader) -> int:
    return cast(FMTownsMFMHeader, header).rpm


class FMTownsMFMHeader(
    FixedHeader,
    name='HxC MFM floppy header',
    regex=re.compile(rb'HXCMFM\x00.{12}', re.DOTALL),
    fields=(HeaderFieldMeta(name='MFM header', type=FieldType.FIXED_STRING, size=_MFM_HEADER_SIZE),),
    data=(
        HeaderDataMeta(name='Tracks', parser=_mfm_tracks),
        HeaderDataMeta(name='Sides', parser=_mfm_sides),
        HeaderDataMeta(name='RPM', parser=_mfm_rpm),
    ),
):
    '''19-byte HxC MFM floppy image header.'''
    __slots__ = ('_tracks', '_sides', '_rpm')

    @property
    def tracks(self: Self) -> int:
        '''Number of tracks.'''
        return self._tracks

    @property
    def sides(self: Self) -> int:
        '''Number of sides (1 or 2).'''
        return self._sides

    @property
    def rpm(self: Self) -> int:
        '''Floppy rotational speed in RPM.'''
        return self._rpm

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            total = file_size(file)
        raw = cast(bytes, self.fields['MFM header'])
        _magic, tracks, sides, rpm, _bitrate, _iftype, table_offset = _MFM_HEADER_STRUCT.unpack(raw)
        if tracks == 0 or sides not in (1, 2) or table_offset < _MFM_HEADER_SIZE or table_offset >= total:
            raise BadHeader('Invalid HxC MFM header geometry or track table offset')
        self._tracks = int(tracks)
        self._sides = int(sides)
        self._rpm = int(rpm)


class FMTownsMFM(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Fujitsu FM Towns Floppy Disk Image (HxC MFM)',
    id='fujitsu-fm-towns-mfm',
    file_extensions=frozenset({'.mfm'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(FMTownsMFMHeader,),
    file_size=FileSizeConstraint(minimum=_MFM_HEADER_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''A Fujitsu FM Towns floppy disk image in HxC MFM format.'''
    __slots__ = ()


FUJITSU_FM_TOWNS: Final = CompoundROMFormat(
    name='Fujitsu FM Towns Disc Image',
    id='fujitsu-fm-towns',
    aliases=frozenset({'fm-towns', 'fmtowns'}),
    platform=PLATFORM,
    formats=(
        FMTownsCUE,
        FMTownsTOC,
        FMTownsCCD,
        FMTownsMDS,
        FMTownsNRG,
        FMTownsCHD,
        FMTownsISO,
        FMTownsISZ,
    ),
)


#: The formats provided by this module.
FORMATS: Final = (
    FUJITSU_FM_TOWNS,
    FMTownsCCD,
    FMTownsCHD,
    FMTownsCUE,
    FMTownsD88,
    FMTownsHDD,
    FMTownsHDM,
    FMTownsISO,
    FMTownsISZ,
    FMTownsMDS,
    FMTownsMFM,
    FMTownsNRG,
    FMTownsTOC,
)
