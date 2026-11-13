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
    'frit.core.rom.base',
    'frit.core.rom.cue',
    'frit.core.rom.hash',
    'frit.core.types.frozen',
    'logging',
    'typing',
    'zlib',
)

import logging
import zlib

from abc import abstractmethod
from dataclasses import dataclass
from enum import StrEnum, unique
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self

from .base import ROM, ROMConverter, ROMPart, _ROMMeta
from .cue import CUETrackType
from .hash import DeferredHash, FullHash
from ..types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .cue import CUETrack
    from ..types.file import ROBinary
    from ..types.info import InfoDict

_LOGGER: Final = logging.getLogger(__name__)

CD_USER_DATA_SIZE: Final = 0x800

# Offset of the 2048 bytes of user data within each sector of a CD track, by track type. Raw Mode 1 sectors have a
# 16-byte sync pattern and header, raw Mode 2 (CD-ROM XA) and CD-i sectors add an 8-byte subheader after that, and
# 2336-byte sectors are raw sectors with the sync pattern and header removed (ECMA-130 section 14, and the System
# Description CD-ROM XA).
_USER_DATA_OFFSETS: Final = frozendict({
    CUETrackType.MODE1_2048: 0,
    CUETrackType.MODE1_2352: 0x10,
    CUETrackType.MODE2_2048: 0,
    CUETrackType.MODE2_2336: 0x8,
    CUETrackType.MODE2_2352: 0x18,
    CUETrackType.CDI_2336: 0x8,
    CUETrackType.CDI_2352: 0x18,
})

# Disc numbers RetroArch's `cue_find_disc_number()` assigns to each letter after a `(Disc ` marker in a file name.
_LIBRETRO_DISC_LETTERS: Final = frozendict({letter: index + 1 for index, letter in enumerate(b'ABCDEFGHI')})
_LIBRETRO_DISC_MARKERS: Final = (b'(Disc ', b'(disc ', b'(Disk ', b'(disk ')


@unique
class OpticalMedia(StrEnum):
    '''Enumeration of known optical media types.

       UNKNOWN represents the specific case of not being able to determine the media type.

       Values are user-facing descriptions of the associated media types.'''
    UNKNOWN = 'Unknown'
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


class CDUserData(ROMPart):
    '''Read-only view of the 2048 bytes of user data in each sector of a CD data track.

       User data is located using the track type, as described for `_USER_DATA_OFFSETS`. Cooked 2048-byte tracks
       are passed through unchanged. Mode 2 Form 2 sectors are read as though they were Form 1 sectors, so only the
       first 2048 bytes of their 2324 bytes of user data are exposed, which is how CD-ROM XA filesystem structures
       and executables are read by most software. A trailing partial sector is ignored.

       Seeking past the end is allowed, and reads there return no data. Seeking to a negative position raises
       ValueError. Tracks without 2048-byte user data, such as audio tracks, raise ValueError.'''
    __slots__ = (
        '__name',
        '__offset',
        '__position',
        '__sector_size',
        '__size',
        '__track',
    )

    def __init__(self: Self, track: CUETrack, /, *, name: str | None = None) -> None:
        if track.track_type not in _USER_DATA_OFFSETS:
            raise ValueError(f'{track.track_type} tracks do not contain 2048-byte user data')

        self.__track = track
        self.__name = track.name if name is None else name
        self.__offset = _USER_DATA_OFFSETS[track.track_type]
        self.__sector_size = track.sector_size
        self.__size = track.size // self.__sector_size * CD_USER_DATA_SIZE
        self.__position = 0

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.__size - self.__position)
        count = remaining if size < 0 else min(size, remaining)

        if self.__sector_size == CD_USER_DATA_SIZE:
            self.__track.seek(self.__position)
            ret = self.__track.read(count)
            self.__position += len(ret)
            return ret

        chunks = []

        while count:
            sector, within = divmod(self.__position, CD_USER_DATA_SIZE)
            length = min(count, CD_USER_DATA_SIZE - within)
            self.__track.seek(sector * self.__sector_size + self.__offset + within)
            chunks.append(self.__track.read(length))
            self.__position += length
            count -= length

        return b''.join(chunks)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self.__position + offset
            case 2:
                position = self.__size + offset
            case _:
                raise ValueError('Invalid seek origin')

        if position < 0:
            raise ValueError('Negative seek position')

        self.__position = position
        return position

    def tell(self: Self) -> int:
        return self.__position

    @property
    def size(self: Self) -> int:
        return self.__size

    @property
    def name(self: Self) -> str:
        return self.__name


class LBAUserData(ROMPart):
    '''Read-only view of the user data of the data tracks of a disc, each placed at its logical block address.

       `tracks` holds pairs of the logical block address (LBA) of a track and its user data, in order of
       increasing address. The user data of each track starts at 2048 times its LBA within the view, so that
       positions within the view are the positions filesystems recorded on the disc refer to. The parts of the disc
       not covered by the tracks, such as audio tracks and the gaps between tracks, read as zero bytes. The view
       ends at the end of the last track.

       Seeking past the end is allowed, and reads there return no data. Seeking to a negative position raises
       ValueError, as do tracks that overlap or are not in order.'''
    __slots__ = (
        '__name',
        '__position',
        '__size',
        '__tracks',
    )

    def __init__(self: Self, tracks: Sequence[tuple[int, CDUserData]], /, *, name: str) -> None:
        self.__tracks = tuple((lba * CD_USER_DATA_SIZE, data) for lba, data in tracks)
        self.__name = name
        self.__position = 0
        self.__size = 0

        for start, data in self.__tracks:
            if start < self.__size:
                raise ValueError('Tracks overlap or are not in order')

            self.__size = start + data.size

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.__size - self.__position)
        count = remaining if size < 0 else min(size, remaining)
        end = self.__position + count
        chunks = []

        for start, data in self.__tracks:
            if self.__position >= end:
                break

            if start + data.size <= self.__position:
                continue

            if start > self.__position:
                gap = min(end, start) - self.__position
                chunks.append(bytes(gap))
                self.__position += gap

            if self.__position < end:
                data.seek(self.__position - start)
                chunk = data.read(end - self.__position)
                chunks.append(chunk)
                self.__position += len(chunk)

        return b''.join(chunks)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self.__position + offset
            case 2:
                position = self.__size + offset
            case _:
                raise ValueError('Invalid seek origin')

        if position < 0:
            raise ValueError('Negative seek position')

        self.__position = position
        return position

    def tell(self: Self) -> int:
        return self.__position

    @property
    def size(self: Self) -> int:
        return self.__size

    @property
    def name(self: Self) -> str:
        return self.__name


class ConcatenatedROMPart(ROMPart):
    '''Read-only view of several binary streams placed one after another.

       The size of each stream is determined once, when the view is created, by seeking to its end. The positions
       of the streams are not preserved. Seeking past the end is allowed, and reads there return no data. Seeking to
       a negative position raises ValueError. A stream that ends early while being read raises ValueError.'''
    __slots__ = (
        '__name',
        '__position',
        '__sizes',
        '__streams',
    )

    def __init__(self: Self, streams: Sequence[ROBinary], /, *, name: str) -> None:
        self.__streams = tuple(streams)
        self.__sizes = tuple(stream.seek(0, 2) for stream in self.__streams)
        self.__name = name
        self.__position = 0

    def read(self: Self, size: int = -1) -> bytes:
        remaining = max(0, self.size - self.__position)
        count = remaining if size < 0 else min(size, remaining)
        offset = self.__position
        chunks = []

        for stream, length in zip(self.__streams, self.__sizes, strict=True):
            if not count:
                break

            if offset >= length:
                offset -= length
                continue

            stream.seek(offset)

            while count and offset < length:
                data = stream.read(min(count, length - offset))

                if not data:
                    raise ValueError('Truncated stream data')

                chunks.append(data)
                offset += len(data)
                count -= len(data)
                self.__position += len(data)

            offset = 0

        return b''.join(chunks)

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        match whence:
            case 0:
                position = offset
            case 1:
                position = self.__position + offset
            case 2:
                position = self.size + offset
            case _:
                raise ValueError('Invalid seek origin')

        if position < 0:
            raise ValueError('Negative seek position')

        self.__position = position
        return position

    def tell(self: Self) -> int:
        return self.__position

    @property
    def size(self: Self) -> int:
        return sum(self.__sizes)

    @property
    def name(self: Self) -> str:
        return self.__name


def libretro_disc_suffix(name: str) -> str:
    '''The multi-disc suffix RetroArch appends to a disc serial number based on the name of the file it was read from.

       This replicates `cue_append_multi_disc_suffix()` from RetroArch\'s `tasks/task_database_cue.c`. The first
       of the markers `(Disc `, `(disc `, `(Disk `, and `(disk ` found in the name, checked in that order, selects
       the character following it. The letters A through I, in either case, give the disc numbers 1 through 9.
       Any other character gives its character code minus that of `0`, so `2` gives 2, but `J` gives 26. A
       disc number of at least 1 produces a suffix of a hyphen followed by one less than the disc number. Names
       are compared as UTF-8, and bytes outside the ASCII range give no suffix, as RetroArch uses signed
       characters for this calculation on the platforms it is normally built for.'''
    data = name.encode('utf-8', 'surrogateescape')

    for marker in _LIBRETRO_DISC_MARKERS:
        index = data.find(marker)

        if index >= 0:
            break
    else:
        return ''

    position = index + len(marker)
    character = data[position] if position < len(data) else 0
    upper = character & ~0x20 if 0x61 <= character <= 0x7a else character
    number = _LIBRETRO_DISC_LETTERS.get(upper, character - 0x30 if character < 0x80 else 0)

    return f'-{number - 1}' if number >= 1 else ''


class LibRetroSerial(
    DeferredHash,
    name='Disc serial number, or CRC32 of the primary data track',
):
    '''Deferred hash for the libretro playlist ID of an optical-media ROM.

       RetroArch identifies disc images by their serial number when it can detect one, recording the ID as
       `<serial><disc suffix>|serial`, where the disc suffix is as described for libretro_disc_suffix(). When no
       serial number is detected, it falls back to the CRC32 of the primary data track, recorded as `<CRC32>|crc`
       with the CRC32 written as 8 uppercase hexadecimal digits.

       The serial number, the name the disc suffix is derived from, and the primary data track are obtained from
       the `_libretro_serial`, `_libretro_source`, and `_libretro_crc_data` properties of the OpticalROM. If no
       serial number is detected and no primary data track is available, the value is `Not Supported`.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, OpticalROM):
            raise TypeError('LibRetroSerial can only hash optical-media ROMs')

        serial = rom._libretro_serial

        if serial is not None:
            self.__value = f'{serial}{libretro_disc_suffix(rom._libretro_source)}|serial'
            return

        data = rom._libretro_crc_data

        if data is None:
            self.__value = 'Not Supported'
            return

        crc = 0
        data.seek(0)

        while block := data.read(0x10_0000):
            crc = zlib.crc32(block, crc)

        self.__value = f'{crc:08X}|crc'

    @property
    def value(self: Self) -> str:
        return self.__value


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

       `converter` is an optional frit.core.rom.convert.ROMConverter instance
       describing how to convert other formats to this format.

       `multi_file` is a boolean indicating whether a ROM in this format
       may consist of more than one file. It defaults to False.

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

       - `raw`: Provides direct access to the underlying file data of the file used to open the ROM without any applied patches. For example,
         for a ROM in BIN/CUE format, this should provide access to the CUE file.
       - `file01` through `file99`: Provides direct access to the individual files that make up the ROM, such as the associated BIN files
         for a BIN/CUE format ROM. The file represented by the `raw` part should not be provided. Only parts for files that are actually used
         need to be provided. If the ROM is a single file (such as a CHD file), then no parts need to be provided.
       - `data`: Provides a view of the decoded data of the ROM.
       - `track01` through `track99`: Provides access to the data of the indicated track within the disc image. If the media format has
         multiple regions, tracks will be numbered starting with the first region. If the media format does not have any tracks, the
         full data will be exposed as `track01`. Data tracks containing recognized filesystems will be represented using an appropriate
         frit.core.rom.base.ROMFSImage subclass. Only parts for the tracks that actually exist in the ROM should be provided.

       Subclasses must support the following properties in addition to those required by the ROM base class:

       - `media`: Indicates the detected media type of the ROM.
       - `serial`: Indicates the disc serial number of the ROM, or None if one cannot be determined.
       - `disc_regions`: Allows lookup of tracks by index within the region of the disc containing them.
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
        multi_file: bool = False,
        **kwargs: Any,
    ) -> None:
        if not base:
            if not media_types:
                raise RuntimeError('At least one media type must be defined.')
            elif len(media_types) > 1 and cls.media is OpticalROM.media:
                raise RuntimeError('Child classes of OpticalROM must override the `media` property if they specify more than one media type.')
            elif OpticalMedia.UNKNOWN in media_types:
                raise RuntimeError('OpticalMedia.UNKNOWN should not be specified as a supported media type.')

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
            multi_file=multi_file,
            **kwargs,
        )

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'media': self.media,
            'serial': self.serial,
            'tracks': len([x for x in self.keys() if x.startswith('track')]),
        }

    @property
    def _libretro_serial(self: Self) -> str | None:
        '''The serial number RetroArch detects for the ROM, without any multi-disc suffix, or None if it detects none.

           Used by LibRetroSerial. Defaults to the `serial` property. Subclasses should override this if RetroArch's
           serial number detection for the platform differs from the `serial` property.'''
        return self.serial

    @property
    def _libretro_source(self: Self) -> str:
        '''The name of the file RetroArch reads the serial number from, used to derive the multi-disc suffix.

           Used by LibRetroSerial. Defaults to the path used to load the ROM.'''
        return str(self.path)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        '''The data RetroArch computes a CRC32 of when it detects no serial number, or None if there is none.

           Used by LibRetroSerial. Defaults to None. Subclasses should override this to provide the primary data
           track of the ROM, as RetroArch reads it.'''
        return None

    @property
    def media(self: Self) -> OpticalMedia:
        '''The media type of the ROM.

           Subclasses must override this with heuristic media type detection if the format supports more than one media type.

           If the format supports more than one media type, and the media type cannot be determined, this should return OpticalMedia.UNKNOWN.'''
        return next(iter(self.META.media_types))

    @property
    @abstractmethod
    def serial(self: Self) -> str | None:
        '''The disc serial number of the ROM if it can be determined, otherwise None.'''

    @property
    @abstractmethod
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        '''A mapping of names of regions on the media to regions on the original media the ROM was dumped from.

           Most types of media only have a single region, in which case this mapping should contain a single entry named `whole_disc`.

           A region is either a physically distinct area on the media (such as the normal and high density regions on a GD-ROM disc), or a
           session on a multi-session disc.

           The actual region itself is represented as a tuple of the tracks within that region in the order they are defined (track one has
           index 0, track two has index 1, etc).

           The actual track objects should be the same objects as the corresponding `track01` through `track99` objects in the regular ROM parts.'''
