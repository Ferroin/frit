# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared loading and matching for bootable CD images.'''

from typing import TYPE_CHECKING
lazy from pathlib import Path

from ...rom.base import ROMFile
from ...rom.hash import DeferredHash
from ...rom.optical.base import ConcatenatedROMPart, OpticalROM, _OpticalROMMeta
lazy from ...file import open_file, retain_opened_file
lazy from ...rom.optical.base import retain_disc_sources
lazy from ...rom.optical.cue import CUETrackType
lazy from ...types.exceptions import FRITException
lazy from ...types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROM, ROMPart
    from ...rom.optical.base import DiscSource
    from ...rom.optical.cue import CUETrack
    from ...types.info import InfoDict


class BootableCD(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base for track-based CD formats identified by platform-specific boot data.'''
    __slots__ = (
        '_data_track',
        '__source',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            with retain_opened_file(open_file(path, skip_container_formats=skip_container_formats)) as opened:
                self.__source = self._load(opened)
                self._disc_source = self.__source

                with retain_disc_sources(self.__source):
                    self._data_track = self._identify(self.__source.tracks)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a {self.META.name}: {exc}') from exc

        self._parts['raw'] = self.__source.raw

        if self.__source.separate_files:
            for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)

        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')

        for track in self.__source.tracks:
            self._parts[f'track{track.number:02}'] = track

    @classmethod
    def _load(cls: type[BootableCD], file: FileObjectInfo) -> DiscSource:
        '''Load the tracks of a disc image from a file opened by frit.core.file.open_file().

           Raises ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a disc
           image in the format of the class.'''
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[BootableCD],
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
                    cls._identify(cls._load(opened).tracks)
            else:
                cls._identify(cls._load(file).tracks)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError):
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if base_match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @classmethod
    def _identify(cls: type[BootableCD], tracks: Sequence[CUETrack]) -> CUETrack:
        '''Return the boot data track or raise ValueError.'''
        raise NotImplementedError

    def _ra_digest(self: Self) -> str:
        raise NotImplementedError

    @property
    def _libretro_crc_data(self: Self) -> ROMPart:
        return max((track for track in self.__source.tracks if track.track_type is not CUETrackType.AUDIO),
                   key=lambda track: track.size)

    @property
    def serial(self: Self) -> None:
        return None

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({
            'whole_disc': tuple(self._parts[f'track{track.number:02}'] for track in self.__source.tracks),
        })

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {'data_track': self._data_track.number}


class BootableCDHash(DeferredHash, name='Custom (MD5 of boot data)'):
    '''Hash the platform-specific boot data of a CD image.'''
    __slots__ = ('__value',)

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, BootableCD):
            raise TypeError('BootableCDHash requires a bootable CD image')

        self.__value = rom._ra_digest()

    @property
    def value(self: Self) -> str:
        return self.__value
