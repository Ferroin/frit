# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CD-based generic optical media formats.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file',
    'frit.core.formats._platform',
    'frit.core.formats.media._common',
    'frit.core.rom.base',
    'frit.core.rom.chd.cd',
    'frit.core.rom.chd.codec',
    'frit.core.rom.chd.content',
    'frit.core.rom.cue',
    'frit.core.rom.fs.iso9660',
    'frit.core.rom.fs.udf',
    'frit.core.rom.hash',
    'frit.core.rom.optical',
    'frit.core.types.format',
    'frit.core.types.frozen',
    'pathlib',
    'typing',
)

from pathlib import Path
from typing import TYPE_CHECKING

from ._common import DATA_TRACK_TYPES, ERRORS, MODE2_TRACK_TYPES, PRIORITY, fs_file, open_filesystem
from .._platform import Platform
from ...file import open_file
from ...rom.base import CompoundROMFormat, ROMFile
from ...rom.chd.cd import CHDCD
from ...rom.chd.codec import CD_FRAME_SIZE, CD_SECTOR_SIZE, CD_SUBCODE_SIZE
from ...rom.chd.content import open_chd
from ...rom.cue import CUETrackType
from ...rom.fs.iso9660 import ISO9660Image
from ...rom.fs.udf import UDFImage
from ...rom.hash import RANotSupported
from ...rom.optical import (CHD_MAGIC, CDUserData, ConcatenatedROMPart, DiscSource,
                            LibRetroSerial, OpticalMedia, OpticalROM, _OpticalROMMeta, load_cue)
from ...types.format import FormatMatch, InvalidFormat
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROMPart
    from ...rom.cue import CUETrack
    from ...types.file import ROBinary

_SUBCODE_PACK_SIZE: Final = 24
_SUBCODE_SCAN_SECTORS: Final = 2000
_EXTENDED_GRAPHICS_MODE: Final = 2

_VCD_PATHS: Final = (('VCD', 'INFO.VCD'), ('VCD', 'ENTRIES.VCD'))
_SVCD_PATHS: Final = (('SVCD', 'INFO.SVD'), ('SVCD', 'ENTRIES.SVD'))
_PCD_PATHS: Final = (('PHOTO_CD', 'INFO.PCD'),)

_VCD_TRACK_TYPES: Final = MODE2_TRACK_TYPES | frozenset((CUETrackType.AUDIO,))
_PCD_TRACK_TYPES: Final = DATA_TRACK_TYPES | frozenset((CUETrackType.AUDIO,))


def _load_cd_chd(file: FileObjectInfo) -> tuple[DiscSource, frozendict[int, ROBinary]]:
    '''Load a CD-style CHD (`chdman createcd`), returning its DiscSource and subcode streams.'''
    file.file.seek(0)
    if file.file.read(len(CHD_MAGIC)) != CHD_MAGIC:
        raise ValueError('File is not a CHD file')

    file.file.seek(0)
    view = open_chd(file.file, name=file.path.name)

    if not isinstance(view, CHDCD) or view.gd_rom:
        raise ValueError('CHD file does not contain a CD')

    source = DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=file.path.name),
        files=frozendict(view.files),
        separate_files=False,
        tracks=view.tracks,
        libretro_source=str(file.path),
        lbas=view.lbas,
    )
    return source, frozendict(view.subcodes)


def _has_extended_graphics(tracks: Sequence[CUETrack], subcodes: Mapping[int, ROBinary]) -> bool:
    '''Whether any subcode-bearing track contains Extended Graphics (Mode 2) R-W packs.'''
    for track in tracks:
        if track.number in subcodes:
            stream = subcodes[track.number]
            stream.seek(0)
            data = stream.read(_SUBCODE_SCAN_SECTORS * CD_SUBCODE_SIZE)
        elif track.track_type is CUETrackType.CDG:
            track.seek(0)
            raw = track.read(_SUBCODE_SCAN_SECTORS * CD_FRAME_SIZE)
            data = b''.join(raw[i + CD_SECTOR_SIZE:i + CD_FRAME_SIZE] for i in range(0, len(raw), CD_FRAME_SIZE))
        else:
            continue

        for offset in range(0, len(data) - _SUBCODE_PACK_SIZE + 1, _SUBCODE_PACK_SIZE):
            if (data[offset] >> 3) & 0x07 == _EXTENDED_GRAPHICS_MODE:
                return True

    return False


def _analyze_audio(source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
    if not source.tracks or subcodes or any(track.track_type is not CUETrackType.AUDIO for track in source.tracks):
        raise ValueError('Audio CD must contain only standard audio tracks')
    return {f'track{track.number:02}': track for track in source.tracks}


def _analyze_cdg(source: DiscSource, subcodes: Mapping[int, ROBinary], *, extended: bool) -> dict[str, ROMPart]:
    if not source.tracks or any(track.track_type not in (CUETrackType.AUDIO, CUETrackType.CDG) for track in source.tracks):
        raise ValueError('CD+G/CD+EG disc must contain only audio or CD+G tracks')

    if not subcodes and not any(track.track_type is CUETrackType.CDG for track in source.tracks):
        raise ValueError('CD+G/CD+EG disc must contain subcode data')

    if _has_extended_graphics(source.tracks, subcodes) is not extended:
        raise ValueError('Subcode graphics mode does not match expected CD+G/CD+EG format')

    return {f'track{track.number:02}': track for track in source.tracks}


def _analyze_fs_cd(
    source: DiscSource,
    required_paths: tuple[tuple[str, ...], ...],
    *,
    allowed_extra_types: frozenset[CUETrackType],
) -> dict[str, ROMPart]:
    if not source.tracks or source.tracks[0].track_type not in DATA_TRACK_TYPES:
        raise ValueError('Track 1 must be a data track')

    if any(track.track_type not in allowed_extra_types for track in source.tracks[1:]):
        raise ValueError('Unexpected track type after track 1')

    filesystem = ISO9660Image(CDUserData(source.tracks[0]))

    for path in required_paths:
        fs_file(filesystem, path, case_insensitive=True)

    parts: dict[str, ROMPart] = {'fs0': filesystem, 'track01': filesystem}
    for track in source.tracks[1:]:
        parts[f'track{track.number:02}'] = track
    return parts


def _analyze_enhanced(source: DiscSource) -> dict[str, ROMPart]:
    if len(source.tracks) < 2:
        raise ValueError('Enhanced CD must contain at least two tracks')

    if any(track.track_type is not CUETrackType.AUDIO for track in source.tracks[:-1]):
        raise ValueError('Enhanced CD must begin with one or more audio tracks')

    data_track = source.tracks[-1]
    if data_track.track_type not in DATA_TRACK_TYPES:
        raise ValueError('Enhanced CD must end with a data track')

    parts: dict[str, ROMPart] = {f'track{track.number:02}': track for track in source.tracks[:-1]}

    try:
        filesystem: ROMPart = open_filesystem(CDUserData(data_track), (ISO9660Image, UDFImage))
    except ValueError:
        parts[f'track{data_track.number:02}'] = data_track
    else:
        parts['fs0'] = filesystem
        parts[f'track{data_track.number:02}'] = filesystem

    return parts


class _CDMediaDisc(OpticalROM, meta=_OpticalROMMeta, base=True):
    '''Base class for CD-based generic media disc images.'''
    __slots__ = ('__source', '__track_parts')

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            self.__source, subcodes = self._load(open_file(path, skip_container_formats=skip_container_formats))
            self._disc_source = self.__source
            self.__track_parts = self._analyze(self.__source, subcodes)
        except ERRORS as exc:
            raise InvalidFormat(f'{path} is not a {self.META.name}: {exc}') from exc

        self._parts['raw'] = self.__source.raw
        if self.__source.separate_files:
            for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)
        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')
        self._parts |= self.__track_parts

    @classmethod
    def _load(cls: type[_CDMediaDisc], file: FileObjectInfo) -> tuple[DiscSource, frozendict[int, ROBinary]]:
        raise NotImplementedError

    @classmethod
    def _analyze(cls: type[_CDMediaDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[_CDMediaDisc], file: Path | FileObjectInfo, *args: Any,
        patches: Sequence[str | Path | Patch] = (), autopatch: bool = False,
        skip_container_formats: Collection[str] = (),
        ignore_extensions: bool = False, **kwargs: Any,
    ) -> FormatMatch:
        match = super()._match_format(
            file,
            skip_container_formats=skip_container_formats,
            ignore_extensions=ignore_extensions,
        )

        if match is FormatMatch.UNDETECTABLE:
            return match

        try:
            if isinstance(file, Path):
                with open_file(file, skip_container_formats=skip_container_formats) as opened:
                    source, subcodes = cls._load(opened)
                    cls._analyze(source, subcodes)
            else:
                source, subcodes = cls._load(file)
                cls._analyze(source, subcodes)
        except ERRORS:
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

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
        return frozendict({'whole_disc': tuple(self._parts[f'track{track.number:02}'] for track in self.__source.tracks)})


class _CUECDMixin:
    '''Mixin loading BIN/CUE CD images for _CDMediaDisc subclasses.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[_CUECDMixin], file: FileObjectInfo) -> tuple[DiscSource, frozendict[int, ROBinary]]:
        return load_cue(file), frozendict()


class _CHDCDMixin:
    '''Mixin loading CD-style CHD images for _CDMediaDisc subclasses.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[_CHDCDMixin], file: FileObjectInfo) -> tuple[DiscSource, frozendict[int, ROBinary]]:
        return _load_cd_chd(file)


class _AudioCDDisc(_CDMediaDisc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_AudioCDDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        return _analyze_audio(source, subcodes)


class AudioCDCUE(
    _CUECDMixin, _AudioCDDisc, meta=_OpticalROMMeta,
    name='Audio CD Disc Image (BIN/CUE)', id='media-audio-cd-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.AUDIO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''Audio CD disc images in BIN/CUE format.'''
    __slots__ = ()


class AudioCDCHD(
    _CHDCDMixin, _AudioCDDisc, meta=_OpticalROMMeta,
    name='Audio CD Disc Image (CHD)', id='media-audio-cd-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.AUDIO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''Audio CD disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()


AUDIO_CD: Final = CompoundROMFormat(
    name='Audio CD Disc Image', id='media-audio-cd', aliases=frozenset(), platform=Platform.AUDIO_CD,
    formats=(AudioCDCUE, AudioCDCHD),
)


class _CDGDisc(_CDMediaDisc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_CDGDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        return _analyze_cdg(source, subcodes, extended=False)


class CDGCUE(
    _CUECDMixin, _CDGDisc, meta=_OpticalROMMeta,
    name='CD+G Disc Image (BIN/CUE)', id='media-cdg-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.CD_G, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''CD+G disc images in BIN/CUE format.'''
    __slots__ = ()


class CDGCHD(
    _CHDCDMixin, _CDGDisc, meta=_OpticalROMMeta,
    name='CD+G Disc Image (CHD)', id='media-cdg-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.CD_G, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''CD+G disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()


CDG: Final = CompoundROMFormat(
    name='CD+G Disc Image', id='media-cdg', aliases=frozenset(), platform=Platform.CD_G, formats=(CDGCUE, CDGCHD),
)


class _CDEGDisc(_CDMediaDisc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_CDEGDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        return _analyze_cdg(source, subcodes, extended=True)


class CDEGCUE(
    _CUECDMixin, _CDEGDisc, meta=_OpticalROMMeta,
    name='CD+EG Disc Image (BIN/CUE)', id='media-cdeg-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.CD_EG, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''CD+EG disc images in BIN/CUE format.'''
    __slots__ = ()


class CDEGCHD(
    _CHDCDMixin, _CDEGDisc, meta=_OpticalROMMeta,
    name='CD+EG Disc Image (CHD)', id='media-cdeg-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.CD_EG, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''CD+EG disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()


CDEG: Final = CompoundROMFormat(
    name='CD+EG Disc Image', id='media-cdeg', aliases=frozenset(), platform=Platform.CD_EG, formats=(CDEGCUE, CDEGCHD),
)


class _VideoCDDisc(_CDMediaDisc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_VideoCDDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        return _analyze_fs_cd(source, _VCD_PATHS, allowed_extra_types=_VCD_TRACK_TYPES)


class VideoCDCUE(
    _CUECDMixin, _VideoCDDisc, meta=_OpticalROMMeta,
    name='Video CD Disc Image (BIN/CUE)', id='media-vcd-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''Video CD disc images in BIN/CUE format.'''
    __slots__ = ()


class VideoCDCHD(
    _CHDCDMixin, _VideoCDDisc, meta=_OpticalROMMeta,
    name='Video CD Disc Image (CHD)', id='media-vcd-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''Video CD disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()


VIDEO_CD: Final = CompoundROMFormat(
    name='Video CD Disc Image', id='media-vcd', aliases=frozenset(), platform=Platform.VIDEO_CD,
    formats=(VideoCDCUE, VideoCDCHD),
)


class _SuperVideoCDDisc(_CDMediaDisc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_SuperVideoCDDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        return _analyze_fs_cd(source, _SVCD_PATHS, allowed_extra_types=_VCD_TRACK_TYPES)


class SuperVideoCDCUE(
    _CUECDMixin, _SuperVideoCDDisc, meta=_OpticalROMMeta,
    name='Super Video CD Disc Image (BIN/CUE)', id='media-svcd-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.SUPER_VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''Super Video CD disc images in BIN/CUE format.'''
    __slots__ = ()


class SuperVideoCDCHD(
    _CHDCDMixin, _SuperVideoCDDisc, meta=_OpticalROMMeta,
    name='Super Video CD Disc Image (CHD)', id='media-svcd-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.SUPER_VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''Super Video CD disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()


SUPER_VIDEO_CD: Final = CompoundROMFormat(
    name='Super Video CD Disc Image', id='media-svcd', aliases=frozenset(), platform=Platform.SUPER_VIDEO_CD,
    formats=(SuperVideoCDCUE, SuperVideoCDCHD),
)


class _PhotoCDDisc(_CDMediaDisc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_PhotoCDDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        return _analyze_fs_cd(source, _PCD_PATHS, allowed_extra_types=_PCD_TRACK_TYPES)


class PhotoCDCUE(
    _CUECDMixin, _PhotoCDDisc, meta=_OpticalROMMeta,
    name='Photo CD Disc Image (BIN/CUE)', id='media-pcd-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.PHOTO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''Photo CD disc images in BIN/CUE format.'''
    __slots__ = ()


class PhotoCDCHD(
    _CHDCDMixin, _PhotoCDDisc, meta=_OpticalROMMeta,
    name='Photo CD Disc Image (CHD)', id='media-pcd-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.PHOTO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''Photo CD disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()


PHOTO_CD: Final = CompoundROMFormat(
    name='Photo CD Disc Image', id='media-pcd', aliases=frozenset(), platform=Platform.PHOTO_CD,
    formats=(PhotoCDCUE, PhotoCDCHD),
)


class _EnhancedCDDisc(_CDMediaDisc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_EnhancedCDDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        return _analyze_enhanced(source)


class EnhancedCDCUE(
    _CUECDMixin, _EnhancedCDDisc, meta=_OpticalROMMeta,
    name='Enhanced CD Disc Image (BIN/CUE)', id='media-enhanced-cd-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.ENHANCED_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''Enhanced CD (CD-Extra / Blue Book) disc images in BIN/CUE format.'''
    __slots__ = ()


class EnhancedCDCHD(
    _CHDCDMixin, _EnhancedCDDisc, meta=_OpticalROMMeta,
    name='Enhanced CD Disc Image (CHD)', id='media-enhanced-cd-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.ENHANCED_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
):
    '''Enhanced CD (CD-Extra / Blue Book) disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()


ENHANCED_CD: Final = CompoundROMFormat(
    name='Enhanced CD Disc Image', id='media-enhanced-cd', aliases=frozenset(), platform=Platform.ENHANCED_CD,
    formats=(EnhancedCDCUE, EnhancedCDCHD),
)
