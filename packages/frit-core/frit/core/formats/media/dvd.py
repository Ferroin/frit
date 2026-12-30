# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DVD Video disc images.'''

from typing import TYPE_CHECKING

from ._common import PRIORITY, SingleTrackMediaDisc, fs_file, load_dvd_chd, open_filesystem, require_single_mode1_data
from ..platform import Platform
from ...rom.base import CompoundROMFormat
from ...rom.hash import RANotSupported
from ...rom.optical.base import (
    OPTICAL_MEDIA_TYPES,
    LibRetroDescriptorCRC,
    LibRetroSerial,
    OpticalMedia,
    UnscannedImageMixin,
    _OpticalROMMeta,
    load_chd,
    load_cue,
    load_iso,
    load_mds,
    load_nrg,
    load_toc,
)
from ...rom.optical.convert import optical_converter
from ...rom.optical.retroarch import LibRetroBareImage
from ...types.format import PRIORITY_MEDIA
lazy from ...rom.fs.iso9660 import ISO9660Image
lazy from ...rom.fs.udf import UDFImage
lazy from ...rom.optical.cue import CUETrackType
lazy from ...rom.optical.isz import isz_capacity, load_isz

if TYPE_CHECKING:
    from typing import Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROMPart
    from ...rom.optical.base import DiscSource
    from ...types.info import InfoDict

PLATFORM: Final = Platform.DVD_VIDEO
_VMG_MAGIC: Final = b'DVDVIDEO-VMG'
_VMG_HEADER_SIZE: Final = 0x24
_VMG_REGION_OFFSET: Final = 0x23
_IFO_PATH: Final = ('VIDEO_TS', 'VIDEO_TS.IFO')
_DVD_MEDIA_TYPES: Final = (
    OpticalMedia.DVD_5,
    OpticalMedia.DVD_9,
)


class _DVDVideoDisc(SingleTrackMediaDisc, meta=_OpticalROMMeta, base=True):
    '''Base class for DVD Video disc images.'''
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_DVDVideoDisc], source: DiscSource) -> tuple[ROMPart, InfoDict]:
        data = require_single_mode1_data(source, max_media=OpticalMedia.DVD_9)
        filesystem = open_filesystem(data, (UDFImage, ISO9660Image))
        ifo = fs_file(filesystem, _IFO_PATH, case_insensitive=True)
        header = ifo.read(_VMG_HEADER_SIZE)

        if len(header) < _VMG_HEADER_SIZE or header[:len(_VMG_MAGIC)] != _VMG_MAGIC:
            raise ValueError('Invalid VIDEO_TS.IFO header')

        region_mask = header[_VMG_REGION_OFFSET]
        regions = tuple(region for region in range(1, 9) if not (region_mask & (1 << (region - 1))))
        return filesystem, {'regions': regions}

    @property
    def media(self: Self) -> OpticalMedia:
        size = self._track_part.size
        return OpticalMedia.DVD_5 if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_5].max_size else OpticalMedia.DVD_9


class DVDVideoTOC(
    _DVDVideoDisc,
    meta=_OpticalROMMeta,
    name='DVD Video Disc Image (cdrdao TOC)',
    id='media-dvd-video-toc',
    file_extensions=frozenset({'.toc'}),
    priority=PRIORITY,
    multi_file=True,
    platform=PLATFORM,
    media_types=_DVD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[DVDVideoTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class DVDVideoCUE(
    _DVDVideoDisc,
    meta=_OpticalROMMeta,
    name='DVD Video Disc Image (BIN/CUE)',
    id='media-dvd-video-cue',
    file_extensions=frozenset({'.cue'}),
    priority=PRIORITY,
    multi_file=True,
    platform=PLATFORM,
    media_types=_DVD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'media-dvd-video', 'nrg', 'toc', 'chd', 'chd-cd', 'iso', 'isz', 'mds'),
):
    '''DVD Video disc images in BIN/CUE format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[DVDVideoCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class DVDVideoCHD(
    _DVDVideoDisc,
    meta=_OpticalROMMeta,
    name='DVD Video Disc Image (CHD)',
    id='media-dvd-video-chd',
    file_extensions=frozenset({'.chd'}),
    priority=PRIORITY,
    platform=PLATFORM,
    media_types=_DVD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
    converter=optical_converter('chd-dvd', 'media-dvd-video', 'nrg', 'chd-cd', 'cue', 'toc', 'iso', 'isz', 'mds', plugin_id='media_dvd'),
):
    '''DVD Video disc images in DVD-style CHD format (`chdman createdvd`).'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[DVDVideoCHD], file: FileObjectInfo) -> DiscSource:
        return load_dvd_chd(file)


class DVDVideoCHDCD(
    _DVDVideoDisc,
    meta=_OpticalROMMeta,
    name='DVD Video Disc Image (CD-style CHD)',
    id='media-dvd-video-chd-cd',
    file_extensions=frozenset({'.chd'}),
    priority=PRIORITY,
    platform=PLATFORM,
    media_types=_DVD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
):
    '''DVD Video disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[DVDVideoCHDCD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


class DVDVideoISO(
    _DVDVideoDisc,
    meta=_OpticalROMMeta,
    name='DVD Video Disc Image (ISO)',
    id='media-dvd-video-iso',
    file_extensions=frozenset({'.iso'}),
    priority=PRIORITY,
    platform=PLATFORM,
    media_types=_DVD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroBareImage,
    converter=optical_converter('iso', 'media-dvd-video', 'nrg', 'chd', 'chd-cd', 'cue', 'toc', 'mds', 'isz'),
):
    '''DVD Video disc images in ISO format with 2048-byte sectors.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[DVDVideoISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)


class DVDVideoISZ(
    UnscannedImageMixin,
    DVDVideoISO,
    meta=_OpticalROMMeta,
    name='DVD Video Disc Image (ISZ)',
    id='media-dvd-video-isz',
    file_extensions=frozenset({'.isz'}),
    priority=PRIORITY,
    platform=PLATFORM,
    multi_file=True,
    media_types=_DVD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
    libretro_derived_id=LibRetroSerial,
):
    '''UltraISO compressed image of the corresponding disc.

       RetroArch's database scanner does not decode ISZ images, so the libretro ID is the CRC32 of the ISZ file.
       The derived libretro ID is that of the disc.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[DVDVideoISZ], file: FileObjectInfo) -> DiscSource:
        return load_isz(file, max_size=isz_capacity(cls.META.media))


class DVDVideoMDS(
    _DVDVideoDisc,
    meta=_OpticalROMMeta,
    name='DVD Video Disc Image (MDS/MDF)',
    id='media-dvd-video-mds',
    file_extensions=frozenset({'.mds'}),
    priority=PRIORITY,
    multi_file=True,
    platform=PLATFORM,
    media_types=_DVD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''DVD Video disc images in Alcohol 120% MDS/MDF format, loaded as DVDs by frit.core.rom.optical.base.load_mds().'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[DVDVideoMDS], file: FileObjectInfo) -> DiscSource:
        return load_mds(file, dvd=True)


class DVDVideoNRG(
    _DVDVideoDisc,
    meta=_OpticalROMMeta,
    name='DVD Video Disc Image (Nero NRG)',
    id='media-dvd-video-nrg',
    file_extensions=frozenset({'.nrg'}),
    priority=PRIORITY,
    platform=PLATFORM,
    media_types=_DVD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM DVD disc images.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[DVDVideoNRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file, dvd=True)


DVD_VIDEO: Final = CompoundROMFormat(
    name='DVD Video Disc Image',
    id='media-dvd-video',
    priority=PRIORITY_MEDIA,
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(DVDVideoCUE, DVDVideoTOC, DVDVideoCHD, DVDVideoCHDCD, DVDVideoISO, DVDVideoISZ, DVDVideoMDS, DVDVideoNRG),
)


#: The formats provided by this module.
FORMATS: Final = (
    DVD_VIDEO,
    DVDVideoCHD,
    DVDVideoCHDCD,
    DVDVideoCUE,
    DVDVideoISO,
    DVDVideoISZ,
    DVDVideoMDS,
    DVDVideoNRG,
    DVDVideoTOC,
)
