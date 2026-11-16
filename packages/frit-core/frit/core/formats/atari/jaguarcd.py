# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Atari Jaguar CD disc images.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'collections.abc',
    'frit.core.file',
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.chd.cd',
    'frit.core.rom.chd.content',
    'frit.core.rom.cue',
    'frit.core.rom.hash',
    'frit.core.rom.optical',
    'frit.core.types.exceptions',
    'frit.core.types.format',
    'frit.core.types.frozen',
    'pathlib',
    'typing',
)

from pathlib import Path
from typing import TYPE_CHECKING

from .._platform import Platform
from ...file import FileObjectInfo, open_file
from ...rom.base import CompoundROMFormat, ROMPart
from ...rom.chd.cd import CHDCD
from ...rom.chd.content import open_chd
from ...rom.cue import CUETrackType
from ...rom.hash import RANotSupported
from ...rom.optical import DiscSource, LibRetroSerial, OpticalMedia, OpticalROM, _OpticalROMMeta, load_cue
from ...types.exceptions import FRITException
from ...types.format import FormatMatch, InvalidFormat
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, Final, Self

    from ...file.patch import Patch

PLATFORM: Final = Platform.ATARI_JAGUAR_CD

_ATARI_HEADER_MAGIC: Final = b'ATARI APPROVED DATA HEADER'
_RAW_SECTOR_SIZE: Final = 2352


def _analyze_jaguar_cd(source: DiscSource | CHDCD) -> int:
    '''Validate a Jaguar CD disc layout and return the index of the data track.

       Jaguar CD discs use Red Book audio tracks across both sessions, with
       Session 2 containing a data track after track 1 that starts with the
       `ATARI APPROVED DATA HEADER` signature.'''
    tracks = source.tracks

    if len(tracks) < 2:
        raise InvalidFormat('Jaguar CD disc images must contain at least two tracks')

    if any(track.track_type is not CUETrackType.AUDIO for track in tracks):
        raise InvalidFormat('Jaguar CD disc images must only contain audio-type tracks')

    for idx, track in enumerate(tracks[1:], start=1):
        track.seek(0, 0)
        if _ATARI_HEADER_MAGIC in track.read(_RAW_SECTOR_SIZE):
            return idx

    raise InvalidFormat('No track after track 1 starts with ATARI APPROVED DATA HEADER')


class AtariJaguarCDDisc(OpticalROM, meta=_OpticalROMMeta, base=True):
    '''Base class for Atari Jaguar CD disc images.'''
    __slots__ = (
        '__data_index',
        '__source',
    )

    def __init__(
        self: Self,
        file: Path,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            file,
            *args,
            patches=patches,
            autopatch=autopatch,
            skip_container_formats=skip_container_formats,
            ignore_extensions=ignore_extensions,
            **kwargs,
        )

        try:
            opened = open_file(file, skip_container_formats=skip_container_formats) if isinstance(file, Path) else file
            self.__source = self._load(opened)
            self._disc_source = self.__source if isinstance(self.__source, DiscSource) else None
            self.__data_index = _analyze_jaguar_cd(self.__source)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{file} is not a {self.META.name}: {exc}') from exc

        for track in self.__source.tracks:
            self._parts[f'track{track.number:02}'] = track

        self._parts['data'] = self.__source.tracks[self.__data_index]

    @classmethod
    def _load(cls: type[AtariJaguarCDDisc], file: FileObjectInfo) -> DiscSource | CHDCD:
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[AtariJaguarCDDisc],
        file: Path | FileObjectInfo,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        base_match = super()._match_format(
            file,
            skip_container_formats=skip_container_formats,
            ignore_extensions=ignore_extensions,
        )

        if base_match is FormatMatch.UNDETECTABLE:
            return base_match

        try:
            if isinstance(file, Path):
                with open_file(file, skip_container_formats=skip_container_formats) as opened:
                    _analyze_jaguar_cd(cls._load(opened))
            else:
                _analyze_jaguar_cd(cls._load(file))
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError):
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if base_match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def media(self: Self) -> OpticalMedia:
        return OpticalMedia.CD

    @property
    def serial(self: Self) -> None:
        return None

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        tracks = self.__source.tracks
        data_track = tracks[self.__data_index]
        return frozendict({
            'whole_disc': tuple(self._parts[f'track{track.number:02}'] for track in tracks),
            'data': (self._parts[f'track{data_track.number:02}'],),
            'audio': tuple(self._parts[f'track{track.number:02}'] for track in tracks if track is not data_track),
        })


class AtariJaguarCDCUE(
    AtariJaguarCDDisc,
    meta=_OpticalROMMeta,
    name='Atari Jaguar CD Disc Image (BIN/CUE)',
    id='atari-jaguar-cd-cue',
    aliases=frozenset({
        'jaguar-cd-cue',
    }),
    file_extensions=frozenset({
        '.cue',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
):
    '''Class for Atari Jaguar CD disc images in BIN/CUE format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[AtariJaguarCDCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class AtariJaguarCDCHD(
    AtariJaguarCDDisc,
    meta=_OpticalROMMeta,
    name='Atari Jaguar CD Disc Image (CHD)',
    id='atari-jaguar-cd-chd',
    aliases=frozenset({
        'jaguar-cd-chd',
    }),
    file_extensions=frozenset({
        '.chd',
    }),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
):
    '''Class for Atari Jaguar CD disc images in CHD format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[AtariJaguarCDCHD], file: FileObjectInfo) -> DiscSource | CHDCD:
        chd = open_chd(file.file)

        if not isinstance(chd, CHDCD):
            raise InvalidFormat('Jaguar CD CHD images must be CD-ROM CHD images')

        return chd


ATARI_JAGUAR_CD: Final = CompoundROMFormat(
    name='Atari Jaguar CD Disc Image',
    id='atari-jaguar-cd',
    aliases=frozenset({
        'jaguar-cd',
    }),
    platform=PLATFORM,
    formats=(
        AtariJaguarCDCUE,
        AtariJaguarCDCHD,
    ),
)
