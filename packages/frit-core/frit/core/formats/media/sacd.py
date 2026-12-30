# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Super Audio CD (SACD) disc images.'''

from typing import TYPE_CHECKING

from ._common import PRIORITY, SingleTrackMediaDisc, load_dvd_chd, require_single_mode1_data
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
lazy from ...rom.optical.cue import CUETrackType
lazy from ...rom.optical.isz import isz_capacity, load_isz

if TYPE_CHECKING:
    from typing import Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROMPart
    from ...rom.optical.base import DiscSource
    from ...types.info import InfoDict

PLATFORM: Final = Platform.SUPER_AUDIO_CD
_SACD_TOC_OFFSET: Final = 0xff000
_SACD_TOC_MAGIC: Final = b'SACD_TOC'
_SACD_MEDIA_TYPES: Final = (
    OpticalMedia.DVD_5,
    OpticalMedia.DVD_9,
    OpticalMedia.SACD_HYBRID,
)


class _SACDDisc(SingleTrackMediaDisc, meta=_OpticalROMMeta, base=True):
    '''Base class for Super Audio CD disc images.'''
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_SACDDisc], source: DiscSource) -> tuple[ROMPart, InfoDict]:
        data = require_single_mode1_data(source, max_media=OpticalMedia.DVD_9)
        data.seek(_SACD_TOC_OFFSET)
        if data.read(len(_SACD_TOC_MAGIC)) != _SACD_TOC_MAGIC:
            raise ValueError('Missing SACD Master TOC signature')
        data.seek(0)
        return data, {}

    @property
    def media(self: Self) -> OpticalMedia:
        size = self._track_part.size
        return OpticalMedia.DVD_5 if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_5].max_size else OpticalMedia.DVD_9


class SACDTOC(
    _SACDDisc,
    meta=_OpticalROMMeta,
    name='Super Audio CD Disc Image (cdrdao TOC)',
    id='media-sacd-toc',
    file_extensions=frozenset({'.toc'}),
    priority=PRIORITY,
    multi_file=True,
    platform=PLATFORM,
    media_types=_SACD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SACDTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class SACDCUE(
    _SACDDisc,
    meta=_OpticalROMMeta,
    name='Super Audio CD Disc Image (BIN/CUE)',
    id='media-sacd-cue',
    file_extensions=frozenset({'.cue'}),
    priority=PRIORITY,
    multi_file=True,
    platform=PLATFORM,
    media_types=_SACD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'media-sacd', 'toc', 'chd', 'chd-cd', 'iso', 'isz'),
):
    '''Super Audio CD disc images in BIN/CUE format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SACDCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class SACDCHD(
    _SACDDisc,
    meta=_OpticalROMMeta,
    name='Super Audio CD Disc Image (CHD)',
    id='media-sacd-chd',
    file_extensions=frozenset({'.chd'}),
    priority=PRIORITY,
    platform=PLATFORM,
    media_types=_SACD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
    converter=optical_converter('chd-dvd', 'media-sacd', 'chd-cd', 'cue', 'toc', 'iso', 'isz', plugin_id='media_sacd'),
):
    '''Super Audio CD disc images in DVD-style CHD format (`chdman createdvd`).'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SACDCHD], file: FileObjectInfo) -> DiscSource:
        return load_dvd_chd(file)


class SACDCHDCD(
    _SACDDisc,
    meta=_OpticalROMMeta,
    name='Super Audio CD Disc Image (CD-style CHD)',
    id='media-sacd-chd-cd',
    file_extensions=frozenset({'.chd'}),
    priority=PRIORITY,
    platform=PLATFORM,
    media_types=_SACD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', 'media-sacd', 'chd', 'cue', 'toc', 'iso', 'isz', plugin_id='media_sacd'),
):
    '''Super Audio CD disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SACDCHDCD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


class SACDISO(
    _SACDDisc,
    meta=_OpticalROMMeta,
    name='Super Audio CD Disc Image (ISO)',
    id='media-sacd-iso',
    file_extensions=frozenset({'.iso'}),
    priority=PRIORITY,
    platform=PLATFORM,
    media_types=_SACD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroBareImage,
    converter=optical_converter('iso', 'media-sacd', 'chd', 'chd-cd', 'cue', 'toc', 'isz'),
):
    '''Super Audio CD disc images in ISO format with 2048-byte sectors.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SACDISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)


class SACDISZ(
    UnscannedImageMixin,
    SACDISO,
    meta=_OpticalROMMeta,
    name='Super Audio CD Disc Image (ISZ)',
    id='media-sacd-isz',
    file_extensions=frozenset({'.isz'}),
    priority=PRIORITY,
    platform=PLATFORM,
    multi_file=True,
    media_types=_SACD_MEDIA_TYPES,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
    libretro_derived_id=LibRetroSerial,
):
    '''UltraISO compressed image of the corresponding disc.

       RetroArch's database scanner does not decode ISZ images, so the libretro ID is the CRC32 of the ISZ file.
       The derived libretro ID is that of the disc.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SACDISZ], file: FileObjectInfo) -> DiscSource:
        return load_isz(file, max_size=isz_capacity(cls.META.media))


SACD: Final = CompoundROMFormat(
    name='Super Audio CD Disc Image',
    id='media-sacd',
    priority=PRIORITY_MEDIA,
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(SACDCUE, SACDTOC, SACDCHD, SACDCHDCD, SACDISO),
)


#: The formats provided by this module.
FORMATS: Final = (
    SACD,
    SACDCHD,
    SACDCHDCD,
    SACDCUE,
    SACDISO,
    SACDISZ,
    SACDTOC,
)
