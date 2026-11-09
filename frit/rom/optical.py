# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Classes for optical-media ROMs.

   An optical-media ROM is one that was dumped from or created to replicate
   physical media such as a CD-ROM, GD-ROM, DVD-ROM, or BD-ROM.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'abc',
    'dataclasses',
    'enum',
    'frit.rom.base',
    'frit.types.frozen',
    'logging',
    'typing',
)

import logging

from abc import abstractmethod
from dataclasses import dataclass
from enum import StrEnum, unique
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self

from .base import ROM, ROMConverter, ROMPart, _ROMMeta
from ..types.frozen import frozendict

if TYPE_CHECKING:
    from .hash import DeferredHash, FullHash
    from ..types.info import InfoDict

_LOGGER: Final = logging.getLogger(__name__)


@unique
class OpticalMedia(StrEnum):
    '''Enumeration of known optical media types.

       Values are user-facing descriptions of the associated media types.'''
    CD = 'CD-ROM'
    DVD_5 = 'DVD-ROM (Single Layer)'
    DVD_9 = 'DVD-ROM (Dual Layer)'
    DVD_10 = 'DVD-ROM (Double Sided, Two Total Layers)'
    DVD_14 = 'DVD-ROM (Double Sided, Three Total Layers)'
    DVD_18 = 'DVD-ROM (Double Sided, Four Total Layers)'
    UMD_SL = 'Universal Media Disc (Single Layer)'
    UMD_DL = 'Universal Media Disc (Dual Layer)'
    BD_SL = 'BD-ROM (Single Layer)'
    BD_DL = 'BD-ROM (Dual Layer)'
    GD_ROM = 'GD-ROM'
    GCGD = 'Nintendo GameCube Game Disc'
    WOD_SL = 'Nintendo Wii Optical Disc (Single Layer)'
    WOD_DL = 'Nintendo Wii Optical Disc (Dual Layer)'
    WUOD = 'Nintendo Wii U Optical Disc'


@dataclass(kw_only=True, frozen=True, slots=True)
class _OpticalFormatInfo:
    '''Dataclass describing parameters of a recognized optical media format.'''
    max_size: int
    sector_size: int


OPTICAL_MEDIA_TYPES: Final = frozendict({
    OpticalMedia.CD: _OpticalFormatInfo(
        max_size=847_000_000,
        sector_size=2352,
    ),
    OpticalMedia.DVD_5: _OpticalFormatInfo(
        max_size=4_699_979_776,
        sector_size=2048,
    ),
    OpticalMedia.DVD_9: _OpticalFormatInfo(
        max_size=8_511_160_320,
        sector_size=2048,
    ),
    OpticalMedia.DVD_10: _OpticalFormatInfo(
        max_size=9_414_639_616,
        sector_size=2048,
    ),
    OpticalMedia.DVD_14: _OpticalFormatInfo(
        max_size=13_300_000_000,
        sector_size=2048,
    ),
    OpticalMedia.DVD_18: _OpticalFormatInfo(
        max_size=17_087_332_352,
        sector_size=2048,
    ),
    OpticalMedia.UMD_SL: _OpticalFormatInfo(
        max_size=943_718_400,
        sector_size=2048,
    ),
    OpticalMedia.UMD_DL: _OpticalFormatInfo(
        max_size=1_932_735_283,
        sector_size=2048,
    ),
    OpticalMedia.BD_SL: _OpticalFormatInfo(
        max_size=25_025_314_816,
        sector_size=2048,
    ),
    OpticalMedia.BD_DL: _OpticalFormatInfo(
        max_size=50_050_629_632,
        sector_size=2048,
    ),
    OpticalMedia.GD_ROM: _OpticalFormatInfo(
        max_size=1_068_544_000,
        sector_size=2352,
    ),
    OpticalMedia.GCGD: _OpticalFormatInfo(
        max_size=1_459_978_240,
        sector_size=2048,
    ),
    OpticalMedia.WOD_SL: _OpticalFormatInfo(
        max_size=4_699_979_776,
        sector_size=2048,
    ),
    OpticalMedia.WOD_DL: _OpticalFormatInfo(
        max_size=8_511_160_320,
        sector_size=2048,
    ),
    OpticalMedia.WUOD: _OpticalFormatInfo(
        max_size=50_050_629_632,
        sector_size=2048,
    ),
})


@dataclass(kw_only=True, frozen=True, slots=True)
class _OpticalROMMeta(_ROMMeta):
    '''Dataclass providing information about an OpticalROM format.

       `name` is a user-friendly name for the format. This should include
       the name of the platform the ROM is for.

       `id` is a unique ID for the format type. The ID may only contain
       lowercase ASCII characters, the ASCII digits 0-9, '-', '_', or
       '.', and the first character must be a letter or digit.

       Format IDs should be kept terse but descriptive. If there is a
       de-facto standard abbreviation for the platform name the ROM is
       for, that should be included in the format name. If more than
       one format exists for a platform, all formats for that platform
       should share a common prefix.

       `aliases` is an optional frozenset of format ID aliases that
       should map to this format. Aliases have the same restrictions
       that format IDs do.

       `file_extensions` is a frozenset of file extensions that are
       used for the ROM format. If the format is a multi-file format,
       then only the extensions for the primary file should be listed
       (for example, for optical media formats that support bin/cue,
       only 'cue' should be listed).

       `platform` is a string describing the platform the ROM is for.

       `media_types` is a frozenset of OpticalMedia instances describing
       the media types supported for this ROM format.

       `supports_softpatching` is a boolean indicating whether the format
       supports soft patching.

       `converter` is an optional frit.rom.convert.ROMConverter instance
       describing how to convert the format to other formats.

       `description` is an optional, user-facing description of the ROM
       format. For platforms that include multiple ROM formats, this
       should explain what makes this format different (and possibly
       why it exists).

       `ra_hash` is a DeferredHash or FullHash subclass that implements the
       RetroAchievements hash for the ROM format.

       `lr_crc` is a DeferredHash or FullHash subclass that implements the libretro
       'crc32' ID for the ROM format.'''
    media_types: frozenset[OpticalMedia]
    supports_softpatching: bool = False

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'media_types': self.media_types,
        }


class OpticalROM(
    ROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for optical-media ROMs.

       Subclasses must provide the following named parts:

       - `raw`: Provides direct access to the underlying file data of the file used to open the ROM without any applied patches.
       - `track01` through `track99`: Provides access to the data of the indicated track within the disc image. If the media format has
         multiple regions, tracks will be numbered starting with the first region. If the media format does not have any tracks, the
         full data will be exposed as `track01`. Data tracks containing recognized filesystems will be represented using an appropriate
         frit.rom.base.ROMFSImage subclass.

       Subclasses must support the following properties in addition to those required by the ROM base class:

       - `media`: Indicates the detected media type of the ROM.
       - `serial`: Indicates the disc serial number of the ROM, or None if one cannot be determined.
       - `regions`: Allows lookup of tracks by index within the region containing them.
    '''
    __slots__ = ()

    META: ClassVar[_OpticalROMMeta]

    @classmethod
    def __init_subclass__(
        cls: type[OpticalROM],
        /, *,
        meta: type[_OpticalROMMeta],
        media_types: frozenset[OpticalMedia] = frozenset(),
        base: bool = False,
        name: str | None = None,
        id: str | None = None,
        aliases: frozenset[str] = frozenset(),
        file_extensions: frozenset[str] = frozenset(),
        platform: str | None = None,
        ra_hash: type[DeferredHash | FullHash] | None = None,
        lr_crc: type[DeferredHash | FullHash] | None = None,
        converter: ROMConverter | None = None,
        supports_softpatching: bool = False,
        **kwargs: Any,
    ) -> None:
        if not base:
            if not media_types:
                raise RuntimeError('At least one media type must be defined.')
            elif len(media_types) > 1 and cls.media is OpticalROM.media:
                raise RuntimeError('Child classes of OpticalROM must override the `media` property if they specify more than one media type.')

        super().__init_subclass__(
            meta=meta,
            base=base,
            name=name,
            id=id,
            aliases=aliases,
            file_extensions=file_extensions,
            platform=platform,
            ra_hash=ra_hash,
            lr_crc=lr_crc,
            converter=converter,
            media_types=media_types,
            supports_softpatching=supports_softpatching,
            **kwargs,
        )

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'media': self.media,
            'serial': self.serial,
        }

    @property
    def media(self: Self) -> OpticalMedia:
        '''The media type of the ROM.

           Subclasses must override this with heuristic media type detection if the format supports more than one media type.'''
        return next(iter(self.META.media_types))

    @property
    @abstractmethod
    def serial(self: Self) -> str | None:
        '''The disc serial number of the ROM if it can be determined, otherwise None.'''

    @property
    @abstractmethod
    def regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        '''A mapping of region names to regions on the original media the ROM was dumped from.

           Most types of media only have a single region, in which case this mapping should contain a single entry named `whole_disc`.

           A region is either a physically distinct area on the media (such as the normal and high density regions on a GD-ROM disc), or a
           session on a multi-session disc.

           The actual region itself is represented as a tuple of the tracks within that region in the order they are defined (track one has
           index 0, track two has index 1, etc).

           The actual track objects should be the same objects as the corresponding `track01` through `track99` objects in the regular ROM parts.'''
