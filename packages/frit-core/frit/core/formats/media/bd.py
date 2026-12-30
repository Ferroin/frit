# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''BD-Video (Blu-ray Disc Video) disc images.'''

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

PLATFORM: Final = Platform.BD_VIDEO
_INDEX_PATH: Final = ('BDMV', 'index.bdmv')
_MOVIE_OBJECT_PATH: Final = ('BDMV', 'MovieObject.bdmv')
_INDEX_MAGIC: Final = b'INDX'
_MOVIE_OBJECT_MAGIC: Final = b'MOBJ'
_BD_MEDIA_TYPES: Final = (
    OpticalMedia.BD_SL,
    OpticalMedia.BD_DL,
)


class _BDVideoDisc(SingleTrackMediaDisc, meta=_OpticalROMMeta, base=True):
    '''Base class for BD-Video disc images.'''
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_BDVideoDisc], source: DiscSource) -> tuple[ROMPart, InfoDict]:
        data = require_single_mode1_data(source, max_media=OpticalMedia.BD_DL)
        filesystem = open_filesystem(data, (UDFImage, ISO9660Image))

        if fs_file(filesystem, _INDEX_PATH, case_insensitive=True).read(len(_INDEX_MAGIC)) != _INDEX_MAGIC:
            raise ValueError('Invalid BDMV/index.bdmv header')

        if fs_file(filesystem, _MOVIE_OBJECT_PATH, case_insensitive=True).read(len(_MOVIE_OBJECT_MAGIC)) != _MOVIE_OBJECT_MAGIC:
            raise ValueError('Invalid BDMV/MovieObject.bdmv header')

        return filesystem, {}

    @property
    def media(self: Self) -> OpticalMedia:
        size = self._track_part.size
        return OpticalMedia.BD_SL if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.BD_SL].max_size else OpticalMedia.BD_DL


class BDVideoTOC(
    _BDVideoDisc,
    meta=_OpticalROMMeta,
    name='BD-Video Disc Image (cdrdao TOC)',
    id='media-bd-video-toc',
    file_extensions=frozenset({'.toc'}),
    priority=PRIORITY,
    multi_file=True,
    platform=PLATFORM,
    media_types=_BD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[BDVideoTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class BDVideoCUE(
    _BDVideoDisc,
    meta=_OpticalROMMeta,
    name='BD-Video Disc Image (BIN/CUE)',
    id='media-bd-video-cue',
    file_extensions=frozenset({'.cue'}),
    priority=PRIORITY,
    multi_file=True,
    platform=PLATFORM,
    media_types=_BD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'media-bd-video', 'toc', 'chd', 'chd-cd', 'iso', 'isz'),
):
    '''BD-Video disc images in BIN/CUE format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[BDVideoCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class BDVideoCHD(
    _BDVideoDisc,
    meta=_OpticalROMMeta,
    name='BD-Video Disc Image (CHD)',
    id='media-bd-video-chd',
    file_extensions=frozenset({'.chd'}),
    priority=PRIORITY,
    platform=PLATFORM,
    media_types=_BD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
    converter=optical_converter('chd-dvd', 'media-bd-video', 'chd-cd', 'cue', 'toc', 'iso', 'isz', plugin_id='media_bd'),
):
    '''BD-Video disc images in DVD-style CHD format (`chdman createdvd`).'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[BDVideoCHD], file: FileObjectInfo) -> DiscSource:
        return load_dvd_chd(file)


class BDVideoCHDCD(
    _BDVideoDisc,
    meta=_OpticalROMMeta,
    name='BD-Video Disc Image (CD-style CHD)',
    id='media-bd-video-chd-cd',
    file_extensions=frozenset({'.chd'}),
    priority=PRIORITY,
    platform=PLATFORM,
    media_types=_BD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
):
    '''BD-Video disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[BDVideoCHDCD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


class BDVideoISO(
    _BDVideoDisc,
    meta=_OpticalROMMeta,
    name='BD-Video Disc Image (ISO)',
    id='media-bd-video-iso',
    file_extensions=frozenset({'.iso'}),
    priority=PRIORITY,
    platform=PLATFORM,
    media_types=_BD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroBareImage,
    converter=optical_converter('iso', 'media-bd-video', 'chd', 'chd-cd', 'cue', 'toc', 'isz'),
):
    '''BD-Video disc images in ISO format with 2048-byte sectors.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[BDVideoISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)


class BDVideoISZ(
    UnscannedImageMixin,
    BDVideoISO,
    meta=_OpticalROMMeta,
    name='BD-Video Disc Image (ISZ)',
    id='media-bd-video-isz',
    file_extensions=frozenset({'.isz'}),
    priority=PRIORITY,
    platform=PLATFORM,
    multi_file=True,
    media_types=_BD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
    libretro_derived_id=LibRetroSerial,
):
    '''UltraISO compressed image of the corresponding disc.

       RetroArch's database scanner does not decode ISZ images, so the libretro ID is the CRC32 of the ISZ file.
       The derived libretro ID is that of the disc.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[BDVideoISZ], file: FileObjectInfo) -> DiscSource:
        return load_isz(file, max_size=isz_capacity(cls.META.media))


BD_VIDEO: Final = CompoundROMFormat(
    name='BD-Video Disc Image',
    id='media-bd-video',
    priority=PRIORITY_MEDIA,
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(BDVideoCUE, BDVideoTOC, BDVideoCHD, BDVideoCHDCD, BDVideoISO),
)


#: The formats provided by this module.
FORMATS: Final = (
    BD_VIDEO,
    BDVideoCHD,
    BDVideoCHDCD,
    BDVideoCUE,
    BDVideoISO,
    BDVideoISZ,
    BDVideoTOC,
)
