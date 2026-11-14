# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback ROM classes for disc images that do not match any more specific format.

   These formats are only checked during format detection when no other format matches better than
   frit.core.types.format.FormatMatch.NO_MATCH, as described for the `fallback` field of format metadata. They
   check only the structure of the image itself, and not that it is for any particular platform.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file',
    'frit.core.rom.base',
    'frit.core.rom.cue',
    'frit.core.rom.disc',
    'frit.core.rom.hash',
    'frit.core.rom.iso9660',
    'frit.core.rom.optical',
    'frit.core.rom.udf',
    'frit.core.types.exceptions',
    'frit.core.types.format',
    'frit.core.types.frozen',
    'pathlib',
    'typing',
)

from pathlib import Path
from typing import TYPE_CHECKING

from ...file import open_file
from ...rom.base import ROMFile
from ...rom.cue import HIGH_DENSITY_LBA, CUETrackType
from ...rom.disc import load_cue
from ...rom.hash import RANotSupported
from ...rom.iso9660 import ISO9660Image
from ...rom.optical import OPTICAL_MEDIA_TYPES, CDUserData, ConcatenatedROMPart, LibRetroSerial, OpticalMedia, OpticalROM, _OpticalROMMeta
from ...rom.udf import UDFImage
from ...types.exceptions import FRITException
from ...types.format import FormatMatch, InvalidFormat
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROMFSImage, ROMPart
    from ...rom.cue import CUETrack
    from ...types.info import InfoDict

PLATFORM: Final = 'Unknown'

# Exceptions raised by the disc loaders and filesystem parsers for files that do not have the expected structure.
_ERRORS: Final = (FRITException, KeyError, NotImplementedError, OSError, ValueError)

# The remark that starts the high-density area of a GD-ROM in a CUE sheet, as split into words by frit.core.rom.cue.
_HIGH_DENSITY_REMARK: Final = ('REM', 'HIGH-DENSITY', 'AREA')

# Media types that filesystem images are assumed to be from, by increasing capacity.
_IMAGE_MEDIA: Final = (
    OpticalMedia.CD,
    OpticalMedia.DVD_5,
    OpticalMedia.DVD_9,
    OpticalMedia.BD_SL,
    OpticalMedia.BD_DL,
)


def _track_filesystem(track: CUETrack) -> ROMFSImage | None:
    '''The ISO 9660 or UDF filesystem in a data track, preferring ISO 9660, or None if it holds neither.'''
    if track.track_type is CUETrackType.AUDIO:
        return None

    for parser in (ISO9660Image, UDFImage):
        try:
            return parser(CDUserData(track))
        except _ERRORS:
            pass

    return None


def image_media(size: int) -> OpticalMedia:
    '''The media type of a filesystem image of the given size in bytes.

       This is the smallest of single and dual layer DVD-ROM and BD-ROM that the image fits on. Images that fit on a
       CD-ROM may also be from any of the others, so their media type is OpticalMedia.UNKNOWN, as is that of images
       too large for any of them.'''
    if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.CD].max_size:
        return OpticalMedia.UNKNOWN

    return next((media for media in _IMAGE_MEDIA[1:] if size <= OPTICAL_MEDIA_TYPES[media].max_size), OpticalMedia.UNKNOWN)


class GenericCUE(
    OpticalROM,
    meta=_OpticalROMMeta,
    name='Generic BIN/CUE disc image',
    id='unknown-cue',
    aliases=frozenset({
        'cue',
    }),
    file_extensions=frozenset({
        '.cue',
    }),
    fallback=True,
    multi_file=True,
    platform=PLATFORM,
    media_types=frozenset({
        OpticalMedia.CD,
        OpticalMedia.GD_ROM,
    }),
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
):
    '''BIN/CUE disc images that do not match any more specific format.

       Any CUE sheet that frit.core.rom.disc.load_cue() can load matches. In addition to the parts required by
       OpticalROM, `file01` and onwards are the files named by the CUE sheet, in the order they appear, and the
       `data` part is the data of those files joined in that order, which is also the data hashed by the standard
       hashes. Data tracks holding an ISO 9660 or UDF filesystem, checked in that order, are exposed as that
       filesystem, and other tracks as their raw track data.

       Raises frit.core.types.format.InvalidFormat if the file is not a usable CUE sheet.'''
    __slots__ = (
        '__gd_rom',
        '__source',
    )

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path)

        try:
            # The opened file backs the parts of the ROM, so it is not closed here.
            self.__source = load_cue(open_file(path))
        except _ERRORS as exc:
            raise InvalidFormat(f'{path} is not a BIN/CUE disc image: {exc}') from exc

        self._parts['raw'] = self.__source.raw
        self.__source.raw.seek(0)
        # The remark is ASCII, so Latin-1 finds it whichever encoding the CUE sheet uses.
        lines = self.__source.raw.read().decode('latin-1').splitlines()
        self.__gd_rom = any(tuple(line.upper().split()) == _HIGH_DENSITY_REMARK for line in lines)
        self.__source.raw.seek(0)

        for index, (name, stream) in enumerate(self.__source.files.items(), 1):
            self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)

        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')

        for track in self.__source.tracks:
            filesystem = _track_filesystem(track)
            self._parts[f'track{track.number:02}'] = track if filesystem is None else filesystem

    @classmethod
    def _match_format(
        cls: type[GenericCUE],
        file: Path | FileObjectInfo,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        base_match = super()._match_format(file)

        if base_match is FormatMatch.UNDETECTABLE:
            return base_match

        try:
            if isinstance(file, Path):
                with open_file(file) as opened:
                    load_cue(opened)
            else:
                load_cue(file)
        except _ERRORS:
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if base_match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def media(self: Self) -> OpticalMedia:
        '''GD-ROM if the CUE sheet has a `REM HIGH-DENSITY AREA` remark, otherwise CD-ROM.'''
        return OpticalMedia.GD_ROM if self.__gd_rom else OpticalMedia.CD

    @property
    def serial(self: Self) -> None:
        '''Always None, as serial numbers are specific to each platform.'''
        return None

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        '''All tracks as `whole_disc` for CD-ROMs, or as `single_density` and `high_density` for GD-ROMs.'''
        tracks = tuple(zip(self.__source.tracks, self.__source.lbas, strict=True))

        if not self.__gd_rom:
            return frozendict({'whole_disc': tuple(self._parts[f'track{t.number:02}'] for t, _ in tracks)})

        return frozendict({
            'single_density': tuple(self._parts[f'track{t.number:02}'] for t, lba in tracks if lba < HIGH_DENSITY_LBA),
            'high_density': tuple(self._parts[f'track{t.number:02}'] for t, lba in tracks if lba >= HIGH_DENSITY_LBA),
        })


class _GenericFilesystemImage(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for images of a single filesystem that do not match any more specific format.

       In addition to the parts required by OpticalROM, `track01` is the filesystem, and the `data` part is the
       data of the image, which is also the data hashed by the standard hashes. The media type is detected as
       described for image_media().

       Raises frit.core.types.format.InvalidFormat if the image does not hold a filesystem of the type parsed by
       `_PARSER`.'''
    __slots__ = (
        '__filesystem',
    )

    _PARSER: ClassVar[type[ISO9660Image] | type[UDFImage]]

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path)

        try:
            # The opened file backs the parts of the ROM, so it is not closed here.
            opened = open_file(path)
            self.__filesystem = type(self)._PARSER(opened.file)
        except _ERRORS as exc:
            raise InvalidFormat(f'{path} is not a {self.META.name}: {exc}') from exc

        self._parts['raw'] = ROMFile(file=opened.unpatched_file, name=path.name)
        self._parts['data'] = ROMFile(file=opened.file, name='ROM data')
        self._parts['track01'] = self.__filesystem

    @classmethod
    def _match_format(
        cls: type[_GenericFilesystemImage],
        file: Path | FileObjectInfo,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        base_match = super()._match_format(file)

        if base_match is FormatMatch.UNDETECTABLE:
            return base_match

        try:
            if isinstance(file, Path):
                with open_file(file) as opened:
                    cls._PARSER(opened.file)
            else:
                cls._PARSER(file.file)
        except _ERRORS:
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if base_match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def media(self: Self) -> OpticalMedia:
        return image_media(self._parts['data'].size)

    @property
    def serial(self: Self) -> None:
        '''Always None, as serial numbers are specific to each platform.'''
        return None

    @property
    def filesystem(self: Self) -> ROMFSImage:
        '''The filesystem held by the image.'''
        return self.__filesystem

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({
            'whole_disc': (self.__filesystem,),
        })

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'volume_label': self.__filesystem.name,
        }


class GenericISO9660(
    _GenericFilesystemImage,
    meta=_OpticalROMMeta,
    name='Generic ISO 9660 filesystem image',
    id='unknown-iso9660',
    aliases=frozenset({
        'iso9660',
    }),
    file_extensions=frozenset({
        '.iso',
    }),
    fallback=True,
    platform=PLATFORM,
    media_types=frozenset(_IMAGE_MEDIA),
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
):
    '''Images of an ISO 9660 filesystem with 2048-byte sectors that do not match any more specific format.'''
    __slots__ = ()

    _PARSER = ISO9660Image


class GenericUDF(
    _GenericFilesystemImage,
    meta=_OpticalROMMeta,
    name='Generic UDF filesystem image',
    id='unknown-udf',
    aliases=frozenset({
        'udf',
    }),
    file_extensions=frozenset({
        '.img',
        '.iso',
    }),
    fallback=True,
    priority=90,
    platform=PLATFORM,
    media_types=frozenset(_IMAGE_MEDIA),
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
):
    '''Images of a UDF filesystem that do not match any more specific format.

       Images holding both a UDF and an ISO 9660 filesystem, such as UDF bridge images, are detected as this format
       in preference to GenericISO9660, as UDF is the filesystem that such discs are normally read through.'''
    __slots__ = ()

    _PARSER = UDFImage
