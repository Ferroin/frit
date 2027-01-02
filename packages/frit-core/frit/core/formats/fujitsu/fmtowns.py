# Copyright (c) 2026-2027 Austin S. Hemmelgarn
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

from ..platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMFile
from ...rom.hash import DeferredHash, LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.exceptions import BadHeader
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.magnetic.base import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...rom.magnetic.disk.d88 import D88ROM, MEDIA_2HD, open_d88_fat, open_fat
from ...rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFMHeader
from ...rom.magnetic.disk.td0 import TD0_MIN_SIZE, TD0Header, read_td0_sectors
from ...rom.magnetic.disk.td0_convert import td0_converter
from ...rom.optical.base import (
    CDUserData,
    ConcatenatedROMPart,
    DiscSource,
    LibRetroDescriptorCRC,
    LibRetroSerial,
    OpticalMedia,
    OpticalROM,
    UnscannedImageMixin,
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
from ...rom.optical.retroarch import LibRetroBareImage
from ...types.format import PRIORITY_HEURISTIC, PRIORITY_MULTI_FILE, FormatMatch, InvalidFormat
lazy from ...file import open_file
lazy from ...file.tempfile import SpooledCompressedTempFile
lazy from ...rom.fs.iso9660 import ISO9660Image
lazy from ...rom.magnetic.disk.mfm import read_mfm_track_sectors
lazy from ...rom.magnetic.disk.td0_convert import td0_from_d88, td0_from_image, td0_from_mfm
lazy from ...rom.optical import retroarch
lazy from ...rom.optical.isz import isz_capacity, load_isz
lazy from ...types.exceptions import FRITException
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from collections.abc import Collection
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROM, ROMPart
    from ...rom.fs.fat import FATImage
    from ...rom.header.core import BaseHeader
    from ...rom.magnetic.disk.d88 import D88Disk
    from ...rom.magnetic.disk.td0 import TD0Disk
    from ...rom.optical.cue import CUETrack
    from ...types.file import ROBinary
    from ...types.info import InfoDict

PLATFORM: Final = Platform.FUJITSU_FM_TOWNS

HDM_SIZE: Final = 77 * 2 * 8 * 0x400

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
        '.d77',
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
        return open_d88_fat(disk, source)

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
    def _libretro_serial(self: Self) -> str | None:
        # RetroArch detects serial numbers whichever platform the disc is for. LibRetroSerial adds the disc suffix.
        return retroarch.disc_serial(self.__source, self.path.name)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        return retroarch.disc_crc_data(self.__source, self.path.name)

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
    lr_crc=LibRetroSerial,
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
    lr_crc=LibRetroSerial,
    converter=optical_converter(
        'chd-cd', 'fujitsu-fm-towns', 'ccd', 'cue', 'iso', 'isz', 'mds', 'nrg', 'toc',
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
    lr_crc=LibRetroBareImage,
    converter=optical_converter('iso', 'fujitsu-fm-towns', 'ccd', 'chd', 'cue', 'isz', 'mds', 'nrg', 'toc'),
):
    '''FM Towns single-track CD-ROM disc images in ISO format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[FMTownsISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)


class FMTownsISZ(
    UnscannedImageMixin,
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
    libretro_derived_id=LibRetroSerial,
):
    '''FM Towns CD-ROM disc images in UltraISO ISZ format.

       RetroArch's database scanner does not decode ISZ images, so the libretro ID is the CRC32 of the ISZ file.
       The derived libretro ID is that of the disc.'''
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
    file_extensions=frozenset({'.h0', '.h1', '.h2', '.h3', '.h4', '.h5', '.h6', '.hdi'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.HARD_DISK,),
    headers=(FMTownsHDDHeader,),
    file_size=FileSizeConstraint(minimum=0x400),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A raw or HDI-headered Fujitsu FM Towns SCSI hard disk image.'''
    __slots__ = ()


class FMTownsMFMHeader(
    MFMHeader,
    name='HxC MFM floppy header',
    regex=MFMHeader.META.regex,
    fields=MFMHeader.META.fields,
    data=MFMHeader.META.data,
):
    '''19-byte HxC MFM floppy image header with an FM Towns IPL4 boot sector.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        track0 = self.track_table.get((0, 0))
        if track0 is None:
            raise BadHeader('HxC MFM image is missing track 0 side 0')
        sectors = read_mfm_track_sectors(file, track0[0], track0[1])
        boot_sector = sectors.get(1)
        if boot_sector is None or not boot_sector.startswith(_IPL4_MAGIC):
            raise BadHeader('HxC MFM image does not contain an FM Towns IPL4 boot sector')


class FMTownsMFM(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Fujitsu FM Towns Floppy Disk Image (HxC MFM)',
    id='fujitsu-fm-towns-mfm',
    file_extensions=frozenset({'.mfm'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(FMTownsMFMHeader,),
    file_size=FileSizeConstraint(minimum=MFM_HEADER_SIZE),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''A Fujitsu FM Towns floppy disk image in HxC MFM format.'''
    __slots__ = ()


class FMTownsTD0Header(
    TD0Header,
    name='TeleDisk floppy header',
    regex=TD0Header.META.regex,
    fields=TD0Header.META.fields,
    data=TD0Header.META.data,
):
    '''12-byte Sydex TeleDisk (TD0) floppy image header with an FM Towns IPL4 boot sector.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        tracks = read_td0_sectors(file)
        if tracks is None:
            raise BadHeader('TeleDisk image cannot be decoded for FM Towns detection')
        track0 = tracks.get((0, 0))
        boot_sector = track0.get(1) if track0 is not None else None
        if boot_sector is None or not boot_sector.startswith(_IPL4_MAGIC):
            raise BadHeader('TeleDisk image does not contain an FM Towns IPL4 boot sector')


def _d88_to_td0(rom: FMTownsD88) -> TD0Disk:
    return td0_from_d88(rom.disks, rom['patched'])


def _hdm_to_td0(rom: ROM) -> TD0Disk:
    return td0_from_image(rom['patched'], cylinders=77, sides=2, sectors=8, sector_size=1024, rate=500)


def _mfm_to_td0(rom: ROM) -> TD0Disk:
    return td0_from_mfm(rom['patched'])


class FMTownsTD0(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Fujitsu FM Towns Floppy Disk Image (TeleDisk)',
    id='fujitsu-fm-towns-td0',
    file_extensions=frozenset({'.td0'}),
    platform=PLATFORM,
    media_types=(MagneticMedia.FLOPPY_35,),
    headers=(FMTownsTD0Header,),
    file_size=FileSizeConstraint(minimum=TD0_MIN_SIZE),
    converter=td0_converter({
        'fujitsu-fm-towns-d88': _d88_to_td0,
        'fujitsu-fm-towns-hdm': _hdm_to_td0,
        'fujitsu-fm-towns-mfm': _mfm_to_td0,
    }, FMTownsTD0Header),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    multi_image=True,
):
    '''A Fujitsu FM Towns floppy disk image in Sydex TeleDisk (TD0) format.'''
    __slots__ = ('_decoded', '_filesystem')

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._decoded: SpooledCompressedTempFile | None = None
        self._filesystem: FATImage | None = None
        hdr = cast(FMTownsTD0Header, self.headers[FMTownsTD0Header.META.name])
        tracks = read_td0_sectors(self._parts['patched'])
        if not tracks:
            return
        track0 = tracks.get((0, 0))
        if not track0 or 1 not in track0:
            return
        sector_size = len(track0[1])
        spt = max(len(secs) for secs in tracks.values())
        cylinders = max(cyl for cyl, _ in tracks) + 1
        sides = hdr.sides
        buf = SpooledCompressedTempFile()
        zero = bytes(sector_size)
        for cyl in range(cylinders):
            for side in range(sides):
                secs = tracks.get((cyl, side))
                for sec_id in range(1, spt + 1):
                    payload = secs.get(sec_id) if secs is not None else None
                    buf.write(payload if payload is not None and len(payload) == sector_size else zero)
        buf.seek(0)
        fs = open_fat(buf)
        if fs is not None:
            self._decoded = buf
            self._filesystem = fs
            self._parts['data'] = fs
            self._parts['fs0'] = fs
        else:
            buf.close()

    @property
    def filesystem(self: Self) -> FATImage | None:
        '''The FAT filesystem decoded from the TeleDisk sectors, or None if none was recognized.'''
        return self._filesystem

    @property
    def info(self: Self) -> InfoDict:
        filesystem = self._filesystem
        return super().info | {
            'filesystem': None if filesystem is None else f'FAT{filesystem.fat_bits}',
            'volume_label': None if filesystem is None else filesystem.name,
            'files': () if filesystem is None else tuple(filesystem.children),
        }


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
    FMTownsTD0,
    FMTownsTOC,
)
