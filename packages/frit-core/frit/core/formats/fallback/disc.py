# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback ROM classes for disc images that do not match any more specific format.

   These formats are only checked during format detection when no other format matches better than
   frit.core.types.format.FormatMatch.NO_MATCH, as described for the `fallback` field of format metadata. They
   check only the structure of the image itself, and not that it is for any particular platform.
'''

from typing import TYPE_CHECKING
lazy from dataclasses import replace
lazy from pathlib import Path

from ..platform import Platform
from ...rom.base import ROMMedia
from ...rom.fs.iso9660 import ISO9660Image
from ...rom.fs.udf import UDFImage
from ...rom.hash import RANotSupported
from ...rom.magnetic.base import MagneticMedia
from ...rom.optical.base import (
    OPTICAL_MEDIA_TYPES,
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
    load_cue,
    load_mds,
    load_nrg,
    load_toc,
)
from ...rom.optical.convert import optical_converter
from ...rom.optical.retroarch import LibRetroBareImage
from ...types.exceptions import FRITException
from ...types.format import PRIORITY_FALLBACK, PRIORITY_STEP
lazy from ...file import open_file
lazy from ...rom.base import ROMFile
lazy from ...rom.optical import retroarch
lazy from ...rom.optical.chd.cd import CHDCD
lazy from ...rom.optical.chd.content import CHDParentError, open_chd_file
lazy from ...rom.optical.chd.dvd import CHDDVD
lazy from ...rom.optical.chd.hard_disk import CHDHardDisk
lazy from ...rom.optical.chd.laserdisc import CHDLaserdisc
lazy from ...rom.optical.cue import HIGH_DENSITY_LBA, CUETrack, CUETrackType
lazy from ...rom.optical.isz import isz_capacity, load_isz
lazy from ...types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import CanonicalData, ROMFSImage, ROMPart
    from ...rom.optical.chd.file import CHDFile
    from ...types.file import ROBinary
    from ...types.info import InfoDict

PLATFORM: Final = Platform.UNKNOWN

# Exceptions raised by the disc loaders and filesystem parsers for files that do not have the expected structure.
_ERRORS: Final = (FRITException, KeyError, NotImplementedError, OSError, ValueError)

# The remark that starts the high-density area of a GD-ROM in a CUE sheet, as split into words by frit.core.rom.optical.cue.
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


def _image_filesystem(data: ROBinary) -> ROMFSImage | None:
    '''The UDF or ISO 9660 filesystem in an image of 2048-byte sectors, preferring UDF, or None if it holds neither.'''
    for parser in (UDFImage, ISO9660Image):
        try:
            return parser(data)
        except _ERRORS:
            pass

    return None


def _track_parts(tracks: Sequence[CUETrack]) -> dict[str, ROMPart]:
    '''The track and filesystem parts of a disc, as described for GenericCUE and ROM.'''
    parts: dict[str, ROMPart] = {}

    fs_index = 0
    for track in tracks:
        filesystem = _track_filesystem(track)
        if filesystem is not None:
            parts[f'fs{fs_index}'] = filesystem
            fs_index += 1
        parts[f'track{track.number:02}'] = track if filesystem is None else filesystem

    return parts


def _regions(
    parts: Mapping[str, ROMPart], tracks: Sequence[CUETrack], lbas: Sequence[int], gd_rom: bool,
) -> frozendict[str, tuple[ROMPart, ...]]:
    '''All tracks as `whole_disc`, or as `single_density` and `high_density` if `gd_rom`, using the track parts in `parts`.'''
    located = tuple(zip(tracks, lbas, strict=True))

    if not gd_rom:
        return frozendict({'whole_disc': tuple(parts[f'track{t.number:02}'] for t, _ in located)})

    return frozendict({
        'single_density': tuple(parts[f'track{t.number:02}'] for t, lba in located if lba < HIGH_DENSITY_LBA),
        'high_density': tuple(parts[f'track{t.number:02}'] for t, lba in located if lba >= HIGH_DENSITY_LBA),
    })


def image_media(size: int) -> OpticalMedia | ROMMedia:
    '''The media type of a filesystem image of the given size in bytes.

       This is the smallest of single and dual layer DVD-ROM and BD-ROM that the image fits on. Images that fit on a
       CD-ROM may also be from any of the others, so their media type is ROMMedia.UNKNOWN, as is that of images
       too large for any of them.'''
    if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.CD].max_size:
        return ROMMedia.UNKNOWN

    return next((media for media in _IMAGE_MEDIA[1:] if size <= OPTICAL_MEDIA_TYPES[media].max_size), ROMMedia.UNKNOWN)


class GenericCUE(
    OpticalROM,
    meta=_OpticalROMMeta,
    name='Generic BIN/CUE disc image',
    id='unknown-cue',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({
        'cue',
    }),
    file_extensions=frozenset({
        '.cue',
        '.ins',
        '.inst',
    }),
    output_extensions=frozenset({
        '.cue',
    }),
    fallback=True,
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
        OpticalMedia.GD_ROM,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'unknown', 'nrg', 'toc', 'ccd', 'chd', 'iso9660', 'mds', 'udf', 'isz'),
):
    '''BIN/CUE disc images that do not match any more specific format.

       Any CUE sheet that frit.core.rom.optical.base.load_cue() can load matches. In addition to the parts required by
       OpticalROM, `file01` and onwards are the files named by the CUE sheet, in the order they appear, and the
       `data` part is the data of those files joined in that order, which is also the data hashed by the standard
       hashes. Data tracks holding an ISO 9660 or UDF filesystem, checked in that order, are exposed as that
       filesystem, and other tracks as their raw track data.

       Raises frit.core.types.format.InvalidFormat if the file is not a usable CUE sheet.'''
    __slots__ = (
        '__gd_rom',
        '__source',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            # The opened file backs the parts of the ROM, so it is not closed here.
            self.__source = load_cue(open_file(path, skip_container_formats=skip_container_formats))
            self._disc_source = self.__source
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

        self._parts |= _track_parts(self.__source.tracks)

    @classmethod
    def _match_format(
        cls: type[GenericCUE],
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
    def _libretro_serial(self: Self) -> str | None:
        # RetroArch detects serial numbers whichever platform the disc is for. LibRetroSerial adds the disc suffix.
        return retroarch.disc_serial(self.__source, self.path.name)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        return retroarch.disc_crc_data(self.__source, self.path.name)

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        '''All tracks as `whole_disc` for CD-ROMs, or as `single_density` and `high_density` for GD-ROMs.'''
        return _regions(self._parts, self.__source.tracks, self.__source.lbas, self.__gd_rom)


class GenericCHD(
    OpticalROM,
    meta=_OpticalROMMeta,
    name='Generic CHD image',
    id='unknown-chd',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({
        'chd',
    }),
    file_extensions=frozenset({
        '.chd',
    }),
    fallback=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.GD_ROM,
        *_IMAGE_MEDIA,
        OpticalMedia.LASERDISC,
        MagneticMedia.HARD_DISK,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroSerial,
    converter=optical_converter(
        'chd-auto', 'unknown', 'nrg', 'ccd', 'cue', 'toc', 'iso9660', 'mds', 'udf', 'isz', plugin_id='fallback_disc',
    ),
):
    '''MAME CHD images that do not match any more specific format.

       CD and GD-ROM tracks are exposed as described for GenericCUE. DVD-style
       images have one track, which exposes UDF or ISO 9660 when present.
       Hard disk, laserdisc, and raw images expose their logical bytes as
       `data` and the original image as `raw`.
    '''
    __slots__ = (
        '__view',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            # The opened file backs the parts of the ROM, so it is not closed here.
            opened = open_file(path, skip_container_formats=skip_container_formats)
            self.__view = open_chd_file(opened, tuning=self.META.tuning.chd)
        except _ERRORS as exc:
            raise InvalidFormat(f'{path} is not a CHD image: {exc}') from exc

        self._parts['raw'] = ROMFile(file=opened.unpatched_file, name=path.name)

        if isinstance(self.__view, CHDCD):
            self._parts['data'] = ConcatenatedROMPart(tuple(self.__view.files.values()), name='ROM data')
            self._parts |= _track_parts(self.__view.tracks)
            # The tracks as `chdman extractcd` would write them, compared against records of BIN files.
            self._disc_source = DiscSource(
                raw=self._parts['raw'],
                files=frozendict(self.__view.files),
                separate_files=False,
                tracks=self.__view.tracks,
                libretro_source=str(path),
                lbas=self.__view.lbas,
                chd=self.__view.chd,
                exact=self.__view.pregaps_exposed,
                sheet=self.__view.sheet_extension,
            )
        else:
            self._parts['data'] = ROMFile(file=self.__view, name='ROM data')
            if isinstance(self.__view, CHDDVD):
                filesystem = _image_filesystem(self.__view)
                if filesystem is not None:
                    self._parts['fs0'] = filesystem
                self._parts['track01'] = ROMFile(file=self.__view, name='Track 01') if filesystem is None else filesystem

    @property
    def _hash_chds(self: Self) -> tuple[CHDFile, ...]:
        return (self.__view.chd,)

    @property
    def canonical_data(self: Self) -> CanonicalData | None:
        '''The files the image was made from, as described for OpticalROM. Hard disks, laserdiscs, and raw images have none.'''
        return self._canonical_image() if isinstance(self.__view, CHDDVD) else super().canonical_data

    @classmethod
    def _match_format(
        cls: type[GenericCHD],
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
                    open_chd_file(opened)
            else:
                open_chd_file(file)
        except CHDParentError:
            return FormatMatch.INVALID
        except _ERRORS:
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if base_match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def media(self: Self) -> OpticalMedia | MagneticMedia | ROMMedia:
        '''Media indicated by the CHD metadata, with DVD-style media inferred from size.'''
        if isinstance(self.__view, CHDCD):
            return OpticalMedia.GD_ROM if self.__view.gd_rom else OpticalMedia.CD
        if isinstance(self.__view, CHDDVD):
            return image_media(self._parts['data'].size)
        if isinstance(self.__view, CHDHardDisk):
            return MagneticMedia.HARD_DISK
        if isinstance(self.__view, CHDLaserdisc):
            return OpticalMedia.LASERDISC
        return ROMMedia.UNKNOWN

    @property
    def serial(self: Self) -> None:
        '''Always None, as serial numbers are specific to each platform.'''
        return None

    @property
    def _libretro_serial(self: Self) -> str | None:
        # RetroArch detects serial numbers whichever platform the disc is for. LibRetroSerial adds the disc suffix.
        if self._disc_source is not None:
            return retroarch.disc_serial(self._disc_source, self.path.name)

        if not isinstance(self.__view, CHDDVD):
            return None

        data = self._parts['data']
        track = CUETrack(data, start=0, size=data.size, number=1, track_type=CUETrackType.MODE1_2048)
        return retroarch.chd_serial(self.__view.chd, (track,))

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        if self._disc_source is not None:
            return retroarch.disc_crc_data(self._disc_source, self.path.name)

        # RetroArch reads DVDs as a single track, and finds no tracks in hard disk, laserdisc, and raw images.
        if not isinstance(self.__view, CHDDVD):
            return None

        chd = self.__view.chd
        return retroarch.chd_crc_data(chd, ()) if chd.header.has_parent else self._parts['data']

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        '''The tracks as described for GenericCUE for CDs and GD-ROMs, or `track01` as `whole_disc` for DVDs.'''
        if isinstance(self.__view, CHDCD):
            return _regions(self._parts, self.__view.tracks, self.__view.lbas, self.__view.gd_rom)

        if isinstance(self.__view, CHDDVD):
            return frozendict({'whole_disc': (self._parts['track01'],)})
        return frozendict()


class _GenericDescriptorImage(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for disc images loaded as tracks that do not match any more specific format.

       Any image that `_load()` can load matches. In addition to the parts required by OpticalROM, `file01` and
       onwards are the data files of the image, and the `data` part is the data of those files joined in order.
       Tracks are exposed as described for GenericCUE.

       Raises frit.core.types.format.InvalidFormat if the file cannot be loaded.'''
    __slots__ = (
        '__source',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            # The opened file backs the parts of the ROM, so it is not closed here.
            self.__source = self._load(open_file(path, skip_container_formats=skip_container_formats))
            self._disc_source = self.__source
        except _ERRORS as exc:
            raise InvalidFormat(f'{path} is not a {self.META.name}: {exc}') from exc

        self._parts['raw'] = self.__source.raw

        if self.__source.separate_files:
            for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)

        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')
        self._parts |= _track_parts(self.__source.tracks)

    @classmethod
    def _load(cls: type[_GenericDescriptorImage], file: FileObjectInfo) -> DiscSource:
        '''Load the tracks of a disc image from a file opened by frit.core.file.open_file().'''
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[_GenericDescriptorImage],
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
                    cls._load(opened)
            else:
                cls._load(file)
        except _ERRORS:
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if base_match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def media(self: Self) -> OpticalMedia | ROMMedia:
        '''GD-ROM for GD-ROM images, CD-ROM, or for DVD images, the smallest DVD-ROM that the image fits on.'''
        if self.__source.gd_rom:
            return OpticalMedia.GD_ROM

        if not self.__source.dvd:
            return OpticalMedia.CD

        size = self.__source.tracks[0].size
        return OpticalMedia.DVD_5 if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.DVD_5].max_size else OpticalMedia.DVD_9

    @property
    def serial(self: Self) -> None:
        '''Always None, as serial numbers are specific to each platform.'''
        return None

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        '''Disc tracks grouped by density for GD-ROM, or as `whole_disc`.'''
        return _regions(self._parts, self.__source.tracks, self.__source.lbas, self.__source.gd_rom)


class GenericCCD(
    _GenericDescriptorImage,
    meta=_OpticalROMMeta,
    name='Generic CloneCD disc image',
    id='unknown-ccd',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({
        'ccd',
    }),
    file_extensions=frozenset({
        '.ccd',
    }),
    fallback=True,
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''CloneCD (CCD/IMG) disc images, loaded by frit.core.rom.optical.base.load_ccd(), that do not match any more specific
       format. `file01` is the IMG file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[GenericCCD], file: FileObjectInfo) -> DiscSource:
        return load_ccd(file)


class GenericISZ(
    UnscannedImageMixin,
    _GenericDescriptorImage,
    meta=_OpticalROMMeta,
    name='Generic ISZ disc image',
    id='unknown-isz',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({'isz'}),
    file_extensions=frozenset({'.isz'}),
    fallback=True,
    multi_file=True,
    platform=PLATFORM,
    media_types=_IMAGE_MEDIA,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
    libretro_derived_id=LibRetroSerial,
):
    '''UltraISO ISZ images that do not match any more specific format.

       The decoded sector data is exposed as one track and hashed for the standard ROM hashes.

       RetroArch's database scanner does not decode ISZ images, so the libretro ID is the CRC32 of the ISZ file.
       The derived libretro ID is that of the disc.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[GenericISZ], file: FileObjectInfo) -> DiscSource:
        source = load_isz(file, max_size=isz_capacity(_IMAGE_MEDIA), allow_raw=True)
        track = source.tracks[0]
        if track.track_type is CUETrackType.MODE1_2048 and image_media(track.size) is not ROMMedia.UNKNOWN:
            return replace(source, dvd=True)
        return source

    @property
    def media(self: Self) -> OpticalMedia | ROMMedia:
        '''CD-ROM for raw Mode 1 sectors, or the media inferred from the cooked image size.'''
        source = self._disc_source
        assert source is not None
        track = source.tracks[0]
        return OpticalMedia.CD if track.track_type is CUETrackType.MODE1_2352 else image_media(track.size)

    @property
    def _libretro_serial(self: Self) -> str | None:
        # RetroArch detects serial numbers whichever platform the disc is for. LibRetroSerial adds the disc suffix.
        assert self._disc_source is not None
        return retroarch.disc_serial(self._disc_source, self.path.name)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        assert self._disc_source is not None
        return retroarch.disc_crc_data(self._disc_source, self.path.name)


class GenericMDS(
    _GenericDescriptorImage,
    meta=_OpticalROMMeta,
    name='Generic MDS/MDF disc image',
    id='unknown-mds',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({
        'mds',
    }),
    file_extensions=frozenset({
        '.mds',
    }),
    fallback=True,
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
        OpticalMedia.DVD_5,
        OpticalMedia.DVD_9,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Alcohol 120% MDS/MDF CD-ROM and DVD-ROM disc images, loaded by frit.core.rom.optical.base.load_mds(), that do not
       match any more specific format. `file01` is the MDF file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[GenericMDS], file: FileObjectInfo) -> DiscSource:
        return load_mds(file, dvd=None)


class GenericNRG(
    _GenericDescriptorImage,
    meta=_OpticalROMMeta,
    name='Generic Nero NRG disc image',
    id='unknown-nrg',
    aliases=frozenset({
        'nrg',
    }),
    file_extensions=frozenset({
        '.nrg',
    }),
    fallback=True,
    # A cooked NRG data track may start with a valid filesystem image.
    priority=PRIORITY_FALLBACK - 2 * PRIORITY_STEP,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
        OpticalMedia.DVD_5,
        OpticalMedia.DVD_9,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD or DVD disc images.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[GenericNRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file, dvd=None)


class GenericTOC(
    _GenericDescriptorImage,
    meta=_OpticalROMMeta,
    name='Generic cdrdao TOC disc image',
    id='unknown-toc',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({'toc'}),
    file_extensions=frozenset({'.toc'}),
    fallback=True,
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD, OpticalMedia.GD_ROM),
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
):
    '''cdrdao TOC disc images that do not match any more specific format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[GenericTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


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

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            # The opened file backs the parts of the ROM, so it is not closed here.
            opened = open_file(path, skip_container_formats=skip_container_formats)
            self.__filesystem = type(self)._PARSER(opened.file)
        except _ERRORS as exc:
            raise InvalidFormat(f'{path} is not a {self.META.name}: {exc}') from exc

        self._parts['raw'] = ROMFile(file=opened.unpatched_file, name=path.name)
        self._parts['data'] = ROMFile(file=opened.file, name='ROM data')
        self._parts['track01'] = self.__filesystem
        self._parts['fs0'] = self.__filesystem

    @classmethod
    def _match_format(
        cls: type[_GenericFilesystemImage],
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
    def media(self: Self) -> OpticalMedia | ROMMedia:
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
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({
        'iso9660',
    }),
    file_extensions=frozenset({
        '.iso',
    }),
    fallback=True,
    platform=PLATFORM,
    media_types=_IMAGE_MEDIA,
    ra_hash=RANotSupported,
    lr_crc=LibRetroBareImage,
    converter=optical_converter('iso9660', 'unknown', 'nrg', 'ccd', 'chd', 'cue', 'toc', 'mds', 'udf', 'isz'),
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
    preferred_extension='.iso',
    fallback=True,
    priority=PRIORITY_FALLBACK - PRIORITY_STEP,
    platform=PLATFORM,
    media_types=_IMAGE_MEDIA,
    ra_hash=RANotSupported,
    lr_crc=LibRetroBareImage,
    converter=optical_converter('udf', 'unknown', 'nrg', 'ccd', 'chd', 'cue', 'toc', 'iso9660', 'mds', 'isz'),
):
    '''Images of a UDF filesystem that do not match any more specific format.

       Images holding both a UDF and an ISO 9660 filesystem, such as UDF bridge images, are detected as this format
       in preference to GenericISO9660, as UDF is the filesystem that such discs are normally read through.'''
    __slots__ = ()

    _PARSER = UDFImage


#: The formats provided by this module.
FORMATS: Final = (
    GenericCCD,
    GenericCHD,
    GenericCUE,
    GenericISO9660,
    GenericISZ,
    GenericMDS,
    GenericNRG,
    GenericTOC,
    GenericUDF,
)
