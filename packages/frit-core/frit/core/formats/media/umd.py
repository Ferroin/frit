# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Sony PlayStation Portable UMD Video disc images.'''

from typing import TYPE_CHECKING, cast

from ._common import PRIORITY, SingleTrackMediaDisc, fs_file, load_dvd_chd, require_single_mode1_data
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
lazy from ...rom.helpers.sfo import parse_sfo
lazy from ...rom.optical.cue import CUETrackType
lazy from ...rom.optical.isz import isz_capacity, load_isz

if TYPE_CHECKING:
    from typing import Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROMPart
    from ...rom.optical.base import DiscSource
    from ...types.info import InfoDict, InfoProp

_SFO_PATH: Final = ('UMD_VIDEO', 'PARAM.SFO')
_MAX_SFO_SIZE: Final = 0x10_0000
_UMD_MEDIA_TYPES: Final = (
    OpticalMedia.UMD_SL,
    OpticalMedia.UMD_DL,
)


class _UMDVideoDisc(SingleTrackMediaDisc, meta=_OpticalROMMeta, base=True):
    '''Base class for UMD Video disc images.'''
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_UMDVideoDisc], source: DiscSource) -> tuple[ROMPart, InfoDict]:
        data = require_single_mode1_data(source, max_media=OpticalMedia.UMD_DL)
        filesystem = ISO9660Image(data)
        sfo = fs_file(filesystem, _SFO_PATH)

        if sfo.size > _MAX_SFO_SIZE:
            raise ValueError('PARAM.SFO is too large')

        parameters = parse_sfo(sfo.read())

        if parameters.get('CATEGORY') != 'UV':
            raise ValueError('PARAM.SFO does not describe a UMD Video disc')

        extra: InfoDict = {'parameters': cast('InfoProp', parameters)}
        if 'REGION_CODE' in parameters:
            extra['region'] = parameters['REGION_CODE']

        return filesystem, extra

    @property
    def serial(self: Self) -> str | None:
        parameters = cast('frozendict[str, InfoProp]', self._extra_info['parameters'])
        value = parameters.get('DISC_ID')
        return value if isinstance(value, str) and value else None

    @property
    def media(self: Self) -> OpticalMedia:
        size = self._track_part.size
        return OpticalMedia.UMD_SL if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.UMD_SL].max_size else OpticalMedia.UMD_DL


class UMDVideoTOC(
    _UMDVideoDisc,
    meta=_OpticalROMMeta,
    name='UMD Video Disc Image (cdrdao TOC)',
    id='media-umd-video-toc',
    file_extensions=frozenset({'.toc'}),
    priority=PRIORITY,
    multi_file=True,
    platform=Platform.SONY_PLAYSTATION_PORTABLE,
    media_types=_UMD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[UMDVideoTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class UMDVideoCUE(
    _UMDVideoDisc,
    meta=_OpticalROMMeta,
    name='UMD Video Disc Image (BIN/CUE)',
    id='media-umd-video-cue',
    file_extensions=frozenset({'.cue'}),
    priority=PRIORITY,
    multi_file=True,
    platform=Platform.SONY_PLAYSTATION_PORTABLE,
    media_types=_UMD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'media-umd-video', 'toc', 'chd', 'chd-cd', 'iso', 'isz'),
):
    '''UMD Video disc images in BIN/CUE format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[UMDVideoCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class UMDVideoCHD(
    _UMDVideoDisc,
    meta=_OpticalROMMeta,
    name='UMD Video Disc Image (CHD)',
    id='media-umd-video-chd',
    file_extensions=frozenset({'.chd'}),
    priority=PRIORITY,
    platform=Platform.SONY_PLAYSTATION_PORTABLE,
    media_types=_UMD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
    converter=optical_converter('chd-dvd', 'media-umd-video', 'chd-cd', 'cue', 'toc', 'iso', 'isz', plugin_id='media_umd'),
):
    '''UMD Video disc images in DVD-style CHD format (`chdman createdvd`).'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[UMDVideoCHD], file: FileObjectInfo) -> DiscSource:
        return load_dvd_chd(file)


class UMDVideoCHDCD(
    _UMDVideoDisc,
    meta=_OpticalROMMeta,
    name='UMD Video Disc Image (CD-style CHD)',
    id='media-umd-video-chd-cd',
    file_extensions=frozenset({'.chd'}),
    priority=PRIORITY,
    platform=Platform.SONY_PLAYSTATION_PORTABLE,
    media_types=_UMD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
):
    '''UMD Video disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[UMDVideoCHDCD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


class UMDVideoISO(
    _UMDVideoDisc,
    meta=_OpticalROMMeta,
    name='UMD Video Disc Image (ISO)',
    id='media-umd-video-iso',
    file_extensions=frozenset({'.iso'}),
    priority=PRIORITY,
    platform=Platform.SONY_PLAYSTATION_PORTABLE,
    media_types=_UMD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroBareImage,
    converter=optical_converter('iso', 'media-umd-video', 'chd', 'chd-cd', 'cue', 'toc', 'isz'),
):
    '''UMD Video disc images in ISO format with 2048-byte sectors.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[UMDVideoISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)


class UMDVideoISZ(
    UnscannedImageMixin,
    UMDVideoISO,
    meta=_OpticalROMMeta,
    name='UMD Video Disc Image (ISZ)',
    id='media-umd-video-isz',
    file_extensions=frozenset({'.isz'}),
    priority=PRIORITY,
    platform=Platform.SONY_PLAYSTATION_PORTABLE,
    multi_file=True,
    media_types=_UMD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
    libretro_derived_id=LibRetroSerial,
):
    '''UltraISO compressed image of the corresponding disc.

       RetroArch's database scanner does not decode ISZ images, so the libretro ID is the CRC32 of the ISZ file.
       The derived libretro ID is that of the disc.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[UMDVideoISZ], file: FileObjectInfo) -> DiscSource:
        return load_isz(file, max_size=isz_capacity(cls.META.media))


UMD_VIDEO: Final = CompoundROMFormat(
    name='UMD Video Disc Image',
    id='media-umd-video',
    priority=PRIORITY_MEDIA,
    aliases=frozenset(),
    platform=Platform.SONY_PLAYSTATION_PORTABLE,
    formats=(UMDVideoCUE, UMDVideoTOC, UMDVideoCHD, UMDVideoCHDCD, UMDVideoISO),
)


#: The formats provided by this module.
FORMATS: Final = (
    UMD_VIDEO,
    UMDVideoCHD,
    UMDVideoCHDCD,
    UMDVideoCUE,
    UMDVideoISO,
    UMDVideoISZ,
    UMDVideoTOC,
)
