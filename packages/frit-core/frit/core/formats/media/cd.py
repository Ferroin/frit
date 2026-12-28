# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CD-based generic optical media formats.'''

import io

from typing import TYPE_CHECKING
lazy from dataclasses import replace
lazy from pathlib import Path

from ._common import DATA_TRACK_TYPES, ERRORS, MODE2_TRACK_TYPES, PRIORITY, fs_file, open_filesystem
from ..platform import Platform
from ...rom.base import CompoundROMFormat, ROMFile, ROMView, ROMViewRole, ViewDerivation
from ...rom.hash import RANotSupported
from ...rom.optical.base import (
    CDUserData,
    ConcatenatedROMPart,
    DiscSource,
    LibRetroDescriptorCRC,
    LibRetroSerial,
    OpticalMedia,
    OpticalROM,
    _OpticalROMMeta,
    load_ccd,
    load_cue,
    load_mds,
    load_nrg,
    load_toc,
)
from ...rom.optical.convert import optical_converter
from ...rom.optical.cue import CUETrack, CUETrackType
from ...types.format import PRIORITY_MEDIA
lazy from ...file import open_file, retain_opened_file
lazy from ...rom.fs.iso9660 import ISO9660Image
lazy from ...rom.fs.udf import UDFImage
lazy from ...rom.optical import retroarch
lazy from ...rom.optical.base import disc_track_stream, retain_disc_sources
lazy from ...rom.optical.chd.cd import CHDCD
lazy from ...rom.optical.chd.codec import CD_FRAME_SIZE, CD_SECTOR_SIZE, CD_SUBCODE_SIZE
lazy from ...rom.optical.chd.content import open_chd_file
lazy from ...rom.optical.gcwii import BlockStream
lazy from ...rom.optical.mds import InterleavedTrack
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import CanonicalData, ROMPart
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
    view = open_chd_file(file)

    if not isinstance(view, CHDCD) or view.gd_rom:
        raise ValueError('CHD file does not contain a CD')

    source = DiscSource(
        raw=ROMFile(file=file.unpatched_file, name=file.path.name),
        files=frozendict(view.files),
        separate_files=False,
        tracks=view.tracks,
        libretro_source=str(file.path),
        lbas=view.lbas,
        chd=view.chd,
        exact=view.pregaps_exposed,
        sheet=view.sheet_extension,
    )
    return source, frozendict(view.subcodes)


def _graphics_subcodes(subcodes: Mapping[int, bytes]) -> frozendict[int, ROBinary]:
    '''The interleaved subcode data of the tracks whose R-W channels hold any data, as streams.

       CloneCD and MDS/MDF images store subcode data whether or not a disc has CD+G graphics, so only tracks with
       data in the channels CD+G uses are treated as having subcodes.'''
    return frozendict({number: io.BytesIO(data) for number, data in subcodes.items() if any(byte & 0x3F for byte in data)})


def _load_ccd_cd(file: FileObjectInfo) -> tuple[DiscSource, frozendict[int, ROBinary]]:
    '''Load a CloneCD image, returning its DiscSource and the subcodes of the start of each track with CD+G data.

       The subcodes are read from the SUB file next to the CCD file with the same name, if there is one, as
       frit.core.rom.optical.base.load_ccd() attaches it to the tracks.'''
    source = load_ccd(file)
    subcodes = {}
    for track in source.tracks:
        if track.subchannel is not None:
            track.subchannel.seek(track.stored_pregap * CD_SUBCODE_SIZE)
            sectors = min(_SUBCODE_SCAN_SECTORS, track.size // CD_SECTOR_SIZE)
            subcodes[track.number] = track.subchannel.read(sectors * CD_SUBCODE_SIZE)
    return source, _graphics_subcodes(subcodes)


def _load_mds_cd(file: FileObjectInfo) -> tuple[DiscSource, frozendict[int, ROBinary]]:
    '''Load an MDS/MDF CD image, returning its DiscSource and the subcodes of the start of each track with CD+G data.'''
    source = load_mds(file)
    subcodes = {
        track.number: track.read_skipped(_SUBCODE_SCAN_SECTORS)
        for track in source.tracks if isinstance(track, InterleavedTrack) and track.skip == CD_SUBCODE_SIZE
    }
    return source, _graphics_subcodes(subcodes)



def _load_nrg_cd(file: FileObjectInfo) -> tuple[DiscSource, frozendict[int, ROBinary]]:
    '''Load NRG tracks and scan their program sectors for interleaved R-W graphics.'''
    source = load_nrg(file)
    subcodes = {}
    for track in source.tracks:
        if track.packed_data is None or track.track_type is not CUETrackType.AUDIO:
            continue
        track.packed_data.seek(track.stored_pregap * CD_FRAME_SIZE)
        count = min(_SUBCODE_SCAN_SECTORS, track.size // CD_SECTOR_SIZE)
        data = track.packed_data.read(count * CD_FRAME_SIZE)
        subcodes[track.number] = b''.join(
            data[offset + CD_SECTOR_SIZE:offset + CD_FRAME_SIZE] for offset in range(0, len(data), CD_FRAME_SIZE)
        )
    return source, _graphics_subcodes(subcodes)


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


def _graphics_block(track: CUETrack, sub: ROBinary, *, index: int) -> bytes:
    '''Interleave a batch of audio sectors with their complete R-W graphics data.'''
    first = index * 64
    count = min(64, track.size // CD_SECTOR_SIZE + track.stored_pregap - first)
    # Other views of the ROM read the same streams.
    with stream_lock(sub):
        sub.seek(first * CD_SUBCODE_SIZE)
        graphics = sub.read(count * CD_SUBCODE_SIZE)
    if len(graphics) != count * CD_SUBCODE_SIZE:
        raise InvalidFormat('Truncated CD graphics subchannel data')
    with stream_lock(track.file):
        track.file.seek(track.start + (first - track.stored_pregap) * CD_SECTOR_SIZE)
        audio = track.file.read(count * CD_SECTOR_SIZE)
    if len(audio) != count * CD_SECTOR_SIZE:
        raise InvalidFormat('Truncated CD audio data')
    return b''.join(
        audio[i * CD_SECTOR_SIZE:(i + 1) * CD_SECTOR_SIZE] + graphics[i * CD_SUBCODE_SIZE:(i + 1) * CD_SUBCODE_SIZE]
        for i in range(count)
    )


def _graphics_track(track: CUETrack, sub: ROBinary) -> CUETrack:
    size = track.size // CD_SECTOR_SIZE * CD_FRAME_SIZE
    pregap = track.stored_pregap * CD_FRAME_SIZE
    if isinstance(track, InterleavedTrack):
        stream: ROBinary = track.file
        start = track.start
    else:
        def read_block(index: int) -> bytes:
            return _graphics_block(track, sub, index=index)
        stream = BlockStream(size + pregap, 64 * CD_FRAME_SIZE, read_block)
        start = pregap
    return CUETrack(
        stream, start=start, size=size, number=track.number, track_type=CUETrackType.CDG, stored_pregap=track.stored_pregap, postgap=track.postgap,
        subcode_type='RW_RAW',
    )


class _CDMediaDisc(OpticalROM, meta=_OpticalROMMeta, base=True):
    '''Base class for CD-based generic media disc images.'''
    __slots__ = ('__graphics', '__source', '__track_parts', '__subcodes')

    # Whether tracks with raw subcode data are also offered for matching together with that data.
    _GRAPHICS_VIEWS: ClassVar[bool] = False

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            with retain_opened_file(open_file(path, skip_container_formats=skip_container_formats)) as opened:
                self.__source, subcodes = self._load(opened)
                self._disc_source = self.__source
                self.__subcodes = subcodes
                with retain_disc_sources(self.__source):
                    self.__track_parts = self._analyze(self.__source, subcodes)
        except ERRORS as exc:
            raise InvalidFormat(f'{path} is not a {self.META.name}: {exc}') from exc

        self._parts['raw'] = self.__source.raw
        if self.__source.separate_files:
            for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)
        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')
        self._parts |= self.__track_parts
        self.__graphics = frozendict({
            track.number: ROMView(
                name=f'track{track.number:02}-cdg.bin', role=ROMViewRole.DERIVED, derivations=frozenset({ViewDerivation.EXTRACTED}),
                data=ROMFile(file=disc_track_stream(_graphics_track(track, track.subchannel)), name=f'track{track.number:02}-cdg.bin'),
            )
            for track in self.__source.tracks if self._GRAPHICS_VIEWS and track.subchannel is not None
        })

    @classmethod
    def _load(cls: type[_CDMediaDisc], file: FileObjectInfo) -> tuple[DiscSource, frozendict[int, ROBinary]]:
        raise NotImplementedError

    @property
    def _has_subcodes(self: Self) -> bool:
        return any(
            track.number in self.__subcodes and track.packed_data is None and track.subchannel is None for track in self.__source.tracks
        )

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
    def _conversion_source(self: Self) -> DiscSource:
        if self.META.platform not in (Platform.CD_G, Platform.CD_EG):
            return self.__source
        if all(track.number not in self.__subcodes or track.packed_data is not None for track in self.__source.tracks):
            return self.__source
        tracks = tuple(
            track if track.number not in self.__subcodes
            else _graphics_track(track, self.__subcodes[track.number] if track.subchannel is None else track.subchannel)
            for track in self.__source.tracks
        )
        return replace(self.__source, tracks=tracks)

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        '''The data of the ROM that may be compared against records of individual files, as described for OpticalROM.

           Tracks with raw subcode data in a CHD are followed by views of
           the same tracks with that data after each sector, as it is
           stored in the BIN files of CD+G tracks.'''
        return (*super().match_views, *self.__graphics.values())

    @property
    def canonical_data(self: Self) -> CanonicalData | None:
        '''The files the image was made from, as described for OpticalROM.

           Tracks with subcode data in a CD+G or CD+EG image include it. If
           any of it is not stored as raw data, its original form is not
           known, so there is no canonical form.'''
        canonical = super().canonical_data

        if canonical is None or not self._GRAPHICS_VIEWS:
            return canonical

        if any(number not in self.__graphics for number in self.__subcodes):
            return None

        return replace(canonical, files=tuple(
            replace(file, view=self.__graphics.get(track.number, file.view))
            for file, track in zip(canonical.files, self.__source.tracks, strict=True)
        ))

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
    def _libretro_serial(self: Self) -> str | None:
        # LibRetroSerial adds the disc suffix.
        assert self._disc_source is not None
        return retroarch.disc_serial(self._disc_source, self.path.name)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        assert self._disc_source is not None
        return retroarch.disc_crc_data(self._disc_source, self.path.name)

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({'whole_disc': tuple(self._parts[f'track{track.number:02}'] for track in self.__source.tracks)})


class _CUECDMixin:
    '''Mixin loading BIN/CUE CD images for _CDMediaDisc subclasses.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[_CUECDMixin], file: FileObjectInfo) -> tuple[DiscSource, frozendict[int, ROBinary]]:
        return load_cue(file), frozendict()


class _TOCCDROMMixin:
    '''Mixin loading cdrdao TOC CD images for _CDMediaDisc subclasses.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[_TOCCDROMMixin], file: FileObjectInfo) -> tuple[DiscSource, frozendict[int, ROBinary]]:
        return load_toc(file), frozendict()


class _CCDCDMixin:
    '''Mixin loading CloneCD images for _CDMediaDisc subclasses.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[_CCDCDMixin], file: FileObjectInfo) -> tuple[DiscSource, frozendict[int, ROBinary]]:
        return _load_ccd_cd(file)


class _MDSCDMixin:
    '''Mixin loading MDS/MDF CD images for _CDMediaDisc subclasses.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[_MDSCDMixin], file: FileObjectInfo) -> tuple[DiscSource, frozendict[int, ROBinary]]:
        return _load_mds_cd(file)


class _NRGCDMixin:
    '''Mixin loading Nero NRG images for _CDMediaDisc subclasses.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[_NRGCDMixin], file: FileObjectInfo) -> tuple[DiscSource, frozendict[int, ROBinary]]:
        return _load_nrg_cd(file)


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


class AudioCDTOC(
    _TOCCDROMMixin, _AudioCDDisc, meta=_OpticalROMMeta,
    name='Audio CD Disc Image (cdrdao TOC)', id='media-audio-cd-toc',
    file_extensions=frozenset({'.toc'}), priority=PRIORITY, multi_file=True,
    platform=Platform.AUDIO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()


class AudioCDCUE(
    _CUECDMixin, _AudioCDDisc, meta=_OpticalROMMeta,
    name='Audio CD Disc Image (BIN/CUE)', id='media-audio-cd-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.AUDIO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'media-audio-cd', 'nrg', 'toc', 'ccd', 'chd', 'mds'),
):
    '''Audio CD disc images in BIN/CUE format.'''
    __slots__ = ()


class AudioCDCCD(
    _CCDCDMixin, _AudioCDDisc, meta=_OpticalROMMeta,
    name='Audio CD Disc Image (CloneCD)', id='media-audio-cd-ccd',
    file_extensions=frozenset({'.ccd'}), priority=PRIORITY, multi_file=True,
    platform=Platform.AUDIO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Audio CD disc images in CloneCD (CCD/IMG) format.'''
    __slots__ = ()


class AudioCDMDS(
    _MDSCDMixin, _AudioCDDisc, meta=_OpticalROMMeta,
    name='Audio CD Disc Image (MDS/MDF)', id='media-audio-cd-mds',
    file_extensions=frozenset({'.mds'}), priority=PRIORITY, multi_file=True,
    platform=Platform.AUDIO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Audio CD disc images in Alcohol 120% MDS/MDF format.'''
    __slots__ = ()


class AudioCDNRG(
    _NRGCDMixin, _AudioCDDisc, meta=_OpticalROMMeta,
    name='Audio CD Disc Image (Nero NRG)', id='media-audio-cd-nrg',
    file_extensions=frozenset({'.nrg'}), priority=PRIORITY,
    platform=Platform.AUDIO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()


class AudioCDCHD(
    _CHDCDMixin, _AudioCDDisc, meta=_OpticalROMMeta,
    name='Audio CD Disc Image (CHD)', id='media-audio-cd-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.AUDIO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', 'media-audio-cd', 'nrg', 'ccd', 'cue', 'toc', 'mds', plugin_id='media_cd'),
):
    '''Audio CD disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()


AUDIO_CD: Final = CompoundROMFormat(
    name='Audio CD Disc Image', id='media-audio-cd', aliases=frozenset(), priority=PRIORITY_MEDIA, platform=Platform.AUDIO_CD,
    formats=(AudioCDCUE, AudioCDTOC, AudioCDCCD, AudioCDMDS, AudioCDNRG, AudioCDCHD),
)


class _CDGDisc(_CDMediaDisc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_CDGDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        return _analyze_cdg(source, subcodes, extended=False)


class CDGTOC(
    _TOCCDROMMixin, _CDGDisc, meta=_OpticalROMMeta,
    name='CD+G Disc Image (cdrdao TOC)', id='media-cdg-toc',
    file_extensions=frozenset({'.toc'}), priority=PRIORITY, multi_file=True,
    platform=Platform.CD_G, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()


class CDGCUE(
    _CUECDMixin, _CDGDisc, meta=_OpticalROMMeta,
    name='CD+G Disc Image (BIN/CUE)', id='media-cdg-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.CD_G, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'media-cdg', 'nrg', 'toc', 'ccd', 'chd', 'mds'),
):
    '''CD+G disc images in BIN/CUE format.'''
    __slots__ = ()


class CDGCCD(
    _CCDCDMixin, _CDGDisc, meta=_OpticalROMMeta,
    name='CD+G Disc Image (CloneCD)', id='media-cdg-ccd',
    file_extensions=frozenset({'.ccd'}), priority=PRIORITY, multi_file=True,
    platform=Platform.CD_G, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''CD+G disc images in CloneCD (CCD/IMG) format.'''
    __slots__ = ()


class CDGMDS(
    _MDSCDMixin, _CDGDisc, meta=_OpticalROMMeta,
    name='CD+G Disc Image (MDS/MDF)', id='media-cdg-mds',
    file_extensions=frozenset({'.mds'}), priority=PRIORITY, multi_file=True,
    platform=Platform.CD_G, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''CD+G disc images in Alcohol 120% MDS/MDF format.'''
    __slots__ = ()


class CDGNRG(
    _NRGCDMixin, _CDGDisc, meta=_OpticalROMMeta,
    name='CD+G Disc Image (Nero NRG)', id='media-cdg-nrg',
    file_extensions=frozenset({'.nrg'}), priority=PRIORITY,
    platform=Platform.CD_G, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()


class CDGCHD(
    _CHDCDMixin, _CDGDisc, meta=_OpticalROMMeta,
    name='CD+G Disc Image (CHD)', id='media-cdg-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.CD_G, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', 'media-cdg', 'nrg', 'ccd', 'cue', 'toc', 'mds', plugin_id='media_cd'),
):
    '''CD+G disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()
    _GRAPHICS_VIEWS = True


CDG: Final = CompoundROMFormat(
    name='CD+G Disc Image', id='media-cdg', aliases=frozenset(), priority=PRIORITY_MEDIA, platform=Platform.CD_G,
    formats=(CDGCUE, CDGTOC, CDGCCD, CDGMDS, CDGNRG, CDGCHD),
)


class _CDEGDisc(_CDMediaDisc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_CDEGDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        return _analyze_cdg(source, subcodes, extended=True)


class CDEGTOC(
    _TOCCDROMMixin, _CDEGDisc, meta=_OpticalROMMeta,
    name='CD+EG Disc Image (cdrdao TOC)', id='media-cdeg-toc',
    file_extensions=frozenset({'.toc'}), priority=PRIORITY, multi_file=True,
    platform=Platform.CD_EG, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()


class CDEGCUE(
    _CUECDMixin, _CDEGDisc, meta=_OpticalROMMeta,
    name='CD+EG Disc Image (BIN/CUE)', id='media-cdeg-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.CD_EG, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'media-cdeg', 'nrg', 'toc', 'ccd', 'chd', 'mds'),
):
    '''CD+EG disc images in BIN/CUE format.'''
    __slots__ = ()


class CDEGCCD(
    _CCDCDMixin, _CDEGDisc, meta=_OpticalROMMeta,
    name='CD+EG Disc Image (CloneCD)', id='media-cdeg-ccd',
    file_extensions=frozenset({'.ccd'}), priority=PRIORITY, multi_file=True,
    platform=Platform.CD_EG, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''CD+EG disc images in CloneCD (CCD/IMG) format.'''
    __slots__ = ()


class CDEGMDS(
    _MDSCDMixin, _CDEGDisc, meta=_OpticalROMMeta,
    name='CD+EG Disc Image (MDS/MDF)', id='media-cdeg-mds',
    file_extensions=frozenset({'.mds'}), priority=PRIORITY, multi_file=True,
    platform=Platform.CD_EG, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''CD+EG disc images in Alcohol 120% MDS/MDF format.'''
    __slots__ = ()


class CDEGNRG(
    _NRGCDMixin, _CDEGDisc, meta=_OpticalROMMeta,
    name='CD+EG Disc Image (Nero NRG)', id='media-cdeg-nrg',
    file_extensions=frozenset({'.nrg'}), priority=PRIORITY,
    platform=Platform.CD_EG, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()


class CDEGCHD(
    _CHDCDMixin, _CDEGDisc, meta=_OpticalROMMeta,
    name='CD+EG Disc Image (CHD)', id='media-cdeg-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.CD_EG, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', 'media-cdeg', 'nrg', 'ccd', 'cue', 'toc', 'mds', plugin_id='media_cd'),
):
    '''CD+EG disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()
    _GRAPHICS_VIEWS = True


CDEG: Final = CompoundROMFormat(
    name='CD+EG Disc Image', id='media-cdeg', aliases=frozenset(), priority=PRIORITY_MEDIA, platform=Platform.CD_EG,
    formats=(CDEGCUE, CDEGTOC, CDEGCCD, CDEGMDS, CDEGNRG, CDEGCHD),
)


class _VideoCDDisc(_CDMediaDisc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_VideoCDDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        return _analyze_fs_cd(source, _VCD_PATHS, allowed_extra_types=_VCD_TRACK_TYPES)


class VideoCDTOC(
    _TOCCDROMMixin, _VideoCDDisc, meta=_OpticalROMMeta,
    name='Video CD Disc Image (cdrdao TOC)', id='media-vcd-toc',
    file_extensions=frozenset({'.toc'}), priority=PRIORITY, multi_file=True,
    platform=Platform.VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()


class VideoCDCUE(
    _CUECDMixin, _VideoCDDisc, meta=_OpticalROMMeta,
    name='Video CD Disc Image (BIN/CUE)', id='media-vcd-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'media-vcd', 'nrg', 'toc', 'ccd', 'chd', 'mds'),
):
    '''Video CD disc images in BIN/CUE format.'''
    __slots__ = ()


class VideoCDCCD(
    _CCDCDMixin, _VideoCDDisc, meta=_OpticalROMMeta,
    name='Video CD Disc Image (CloneCD)', id='media-vcd-ccd',
    file_extensions=frozenset({'.ccd'}), priority=PRIORITY, multi_file=True,
    platform=Platform.VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Video CD disc images in CloneCD (CCD/IMG) format.'''
    __slots__ = ()


class VideoCDMDS(
    _MDSCDMixin, _VideoCDDisc, meta=_OpticalROMMeta,
    name='Video CD Disc Image (MDS/MDF)', id='media-vcd-mds',
    file_extensions=frozenset({'.mds'}), priority=PRIORITY, multi_file=True,
    platform=Platform.VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Video CD disc images in Alcohol 120% MDS/MDF format.'''
    __slots__ = ()


class VideoCDNRG(
    _NRGCDMixin, _VideoCDDisc, meta=_OpticalROMMeta,
    name='Video CD Disc Image (Nero NRG)', id='media-vcd-nrg',
    file_extensions=frozenset({'.nrg'}), priority=PRIORITY,
    platform=Platform.VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()


class VideoCDCHD(
    _CHDCDMixin, _VideoCDDisc, meta=_OpticalROMMeta,
    name='Video CD Disc Image (CHD)', id='media-vcd-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', 'media-vcd', 'nrg', 'ccd', 'cue', 'toc', 'mds', plugin_id='media_cd'),
):
    '''Video CD disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()


VIDEO_CD: Final = CompoundROMFormat(
    name='Video CD Disc Image', id='media-vcd', aliases=frozenset(), priority=PRIORITY_MEDIA, platform=Platform.VIDEO_CD,
    formats=(VideoCDCUE, VideoCDTOC, VideoCDCCD, VideoCDMDS, VideoCDNRG, VideoCDCHD),
)


class _SuperVideoCDDisc(_CDMediaDisc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_SuperVideoCDDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        return _analyze_fs_cd(source, _SVCD_PATHS, allowed_extra_types=_VCD_TRACK_TYPES)


class SuperVideoCDTOC(
    _TOCCDROMMixin, _SuperVideoCDDisc, meta=_OpticalROMMeta,
    name='Super Video CD Disc Image (cdrdao TOC)', id='media-svcd-toc',
    file_extensions=frozenset({'.toc'}), priority=PRIORITY, multi_file=True,
    platform=Platform.SUPER_VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()


class SuperVideoCDCUE(
    _CUECDMixin, _SuperVideoCDDisc, meta=_OpticalROMMeta,
    name='Super Video CD Disc Image (BIN/CUE)', id='media-svcd-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.SUPER_VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'media-svcd', 'nrg', 'toc', 'ccd', 'chd', 'mds'),
):
    '''Super Video CD disc images in BIN/CUE format.'''
    __slots__ = ()


class SuperVideoCDCCD(
    _CCDCDMixin, _SuperVideoCDDisc, meta=_OpticalROMMeta,
    name='Super Video CD Disc Image (CloneCD)', id='media-svcd-ccd',
    file_extensions=frozenset({'.ccd'}), priority=PRIORITY, multi_file=True,
    platform=Platform.SUPER_VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Super Video CD disc images in CloneCD (CCD/IMG) format.'''
    __slots__ = ()


class SuperVideoCDMDS(
    _MDSCDMixin, _SuperVideoCDDisc, meta=_OpticalROMMeta,
    name='Super Video CD Disc Image (MDS/MDF)', id='media-svcd-mds',
    file_extensions=frozenset({'.mds'}), priority=PRIORITY, multi_file=True,
    platform=Platform.SUPER_VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Super Video CD disc images in Alcohol 120% MDS/MDF format.'''
    __slots__ = ()


class SuperVideoCDNRG(
    _NRGCDMixin, _SuperVideoCDDisc, meta=_OpticalROMMeta,
    name='Super Video CD Disc Image (Nero NRG)', id='media-svcd-nrg',
    file_extensions=frozenset({'.nrg'}), priority=PRIORITY,
    platform=Platform.SUPER_VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()


class SuperVideoCDCHD(
    _CHDCDMixin, _SuperVideoCDDisc, meta=_OpticalROMMeta,
    name='Super Video CD Disc Image (CHD)', id='media-svcd-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.SUPER_VIDEO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', 'media-svcd', 'nrg', 'ccd', 'cue', 'toc', 'mds', plugin_id='media_cd'),
):
    '''Super Video CD disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()


SUPER_VIDEO_CD: Final = CompoundROMFormat(
    name='Super Video CD Disc Image', id='media-svcd', aliases=frozenset(), priority=PRIORITY_MEDIA, platform=Platform.SUPER_VIDEO_CD,
    formats=(SuperVideoCDCUE, SuperVideoCDTOC, SuperVideoCDCCD, SuperVideoCDMDS, SuperVideoCDNRG, SuperVideoCDCHD),
)


class _PhotoCDDisc(_CDMediaDisc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_PhotoCDDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        return _analyze_fs_cd(source, _PCD_PATHS, allowed_extra_types=_PCD_TRACK_TYPES)


class PhotoCDTOC(
    _TOCCDROMMixin, _PhotoCDDisc, meta=_OpticalROMMeta,
    name='Photo CD Disc Image (cdrdao TOC)', id='media-pcd-toc',
    file_extensions=frozenset({'.toc'}), priority=PRIORITY, multi_file=True,
    platform=Platform.PHOTO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()


class PhotoCDCUE(
    _CUECDMixin, _PhotoCDDisc, meta=_OpticalROMMeta,
    name='Photo CD Disc Image (BIN/CUE)', id='media-pcd-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.PHOTO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'media-pcd', 'nrg', 'toc', 'ccd', 'chd', 'mds'),
):
    '''Photo CD disc images in BIN/CUE format.'''
    __slots__ = ()


class PhotoCDCCD(
    _CCDCDMixin, _PhotoCDDisc, meta=_OpticalROMMeta,
    name='Photo CD Disc Image (CloneCD)', id='media-pcd-ccd',
    file_extensions=frozenset({'.ccd'}), priority=PRIORITY, multi_file=True,
    platform=Platform.PHOTO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Photo CD disc images in CloneCD (CCD/IMG) format.'''
    __slots__ = ()


class PhotoCDMDS(
    _MDSCDMixin, _PhotoCDDisc, meta=_OpticalROMMeta,
    name='Photo CD Disc Image (MDS/MDF)', id='media-pcd-mds',
    file_extensions=frozenset({'.mds'}), priority=PRIORITY, multi_file=True,
    platform=Platform.PHOTO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Photo CD disc images in Alcohol 120% MDS/MDF format.'''
    __slots__ = ()


class PhotoCDNRG(
    _NRGCDMixin, _PhotoCDDisc, meta=_OpticalROMMeta,
    name='Photo CD Disc Image (Nero NRG)', id='media-pcd-nrg',
    file_extensions=frozenset({'.nrg'}), priority=PRIORITY,
    platform=Platform.PHOTO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()


class PhotoCDCHD(
    _CHDCDMixin, _PhotoCDDisc, meta=_OpticalROMMeta,
    name='Photo CD Disc Image (CHD)', id='media-pcd-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.PHOTO_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', 'media-pcd', 'nrg', 'ccd', 'cue', 'toc', 'mds', plugin_id='media_cd'),
):
    '''Photo CD disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()


PHOTO_CD: Final = CompoundROMFormat(
    name='Photo CD Disc Image', id='media-pcd', aliases=frozenset(), priority=PRIORITY_MEDIA, platform=Platform.PHOTO_CD,
    formats=(PhotoCDCUE, PhotoCDTOC, PhotoCDCCD, PhotoCDMDS, PhotoCDNRG, PhotoCDCHD),
)


class _EnhancedCDDisc(_CDMediaDisc, meta=_OpticalROMMeta, base=True):
    __slots__ = ()

    @classmethod
    def _analyze(cls: type[_EnhancedCDDisc], source: DiscSource, subcodes: Mapping[int, ROBinary]) -> dict[str, ROMPart]:
        return _analyze_enhanced(source)


class EnhancedCDTOC(
    _TOCCDROMMixin, _EnhancedCDDisc, meta=_OpticalROMMeta,
    name='Enhanced CD Disc Image (cdrdao TOC)', id='media-enhanced-cd-toc',
    file_extensions=frozenset({'.toc'}), priority=PRIORITY, multi_file=True,
    platform=Platform.ENHANCED_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()


class EnhancedCDCUE(
    _CUECDMixin, _EnhancedCDDisc, meta=_OpticalROMMeta,
    name='Enhanced CD Disc Image (BIN/CUE)', id='media-enhanced-cd-cue',
    file_extensions=frozenset({'.cue'}), priority=PRIORITY, multi_file=True,
    platform=Platform.ENHANCED_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'media-enhanced-cd', 'nrg', 'toc', 'ccd', 'chd', 'mds'),
):
    '''Enhanced CD (CD-Extra / Blue Book) disc images in BIN/CUE format.'''
    __slots__ = ()


class EnhancedCDCCD(
    _CCDCDMixin, _EnhancedCDDisc, meta=_OpticalROMMeta,
    name='Enhanced CD Disc Image (CloneCD)', id='media-enhanced-cd-ccd',
    file_extensions=frozenset({'.ccd'}), priority=PRIORITY, multi_file=True,
    platform=Platform.ENHANCED_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Enhanced CD (CD-Extra / Blue Book) disc images in CloneCD (CCD/IMG) format.'''
    __slots__ = ()


class EnhancedCDMDS(
    _MDSCDMixin, _EnhancedCDDisc, meta=_OpticalROMMeta,
    name='Enhanced CD Disc Image (MDS/MDF)', id='media-enhanced-cd-mds',
    file_extensions=frozenset({'.mds'}), priority=PRIORITY, multi_file=True,
    platform=Platform.ENHANCED_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Enhanced CD (CD-Extra / Blue Book) disc images in Alcohol 120% MDS/MDF format.'''
    __slots__ = ()


class EnhancedCDNRG(
    _NRGCDMixin, _EnhancedCDDisc, meta=_OpticalROMMeta,
    name='Enhanced CD Disc Image (Nero NRG)', id='media-enhanced-cd-nrg',
    file_extensions=frozenset({'.nrg'}), priority=PRIORITY,
    platform=Platform.ENHANCED_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()


class EnhancedCDCHD(
    _CHDCDMixin, _EnhancedCDDisc, meta=_OpticalROMMeta,
    name='Enhanced CD Disc Image (CHD)', id='media-enhanced-cd-chd',
    file_extensions=frozenset({'.chd'}), priority=PRIORITY,
    platform=Platform.ENHANCED_CD, media_types=(OpticalMedia.CD,), ra_hash=RANotSupported, lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', 'media-enhanced-cd', 'nrg', 'ccd', 'cue', 'toc', 'mds', plugin_id='media_cd'),
):
    '''Enhanced CD (CD-Extra / Blue Book) disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()


ENHANCED_CD: Final = CompoundROMFormat(
    name='Enhanced CD Disc Image', id='media-enhanced-cd', aliases=frozenset(), priority=PRIORITY_MEDIA, platform=Platform.ENHANCED_CD,
    formats=(EnhancedCDCUE, EnhancedCDTOC, EnhancedCDCCD, EnhancedCDMDS, EnhancedCDNRG, EnhancedCDCHD),
)


#: The formats provided by this module.
FORMATS: Final = (
    AUDIO_CD,
    AudioCDCCD,
    AudioCDCHD,
    AudioCDCUE,
    AudioCDMDS,
    AudioCDNRG,
    AudioCDTOC,
    CDEG,
    CDEGCCD,
    CDEGCHD,
    CDEGCUE,
    CDEGMDS,
    CDEGNRG,
    CDEGTOC,
    CDG,
    CDGCCD,
    CDGCHD,
    CDGCUE,
    CDGMDS,
    CDGNRG,
    CDGTOC,
    ENHANCED_CD,
    EnhancedCDCCD,
    EnhancedCDCHD,
    EnhancedCDCUE,
    EnhancedCDMDS,
    EnhancedCDNRG,
    EnhancedCDTOC,
    PHOTO_CD,
    PhotoCDCCD,
    PhotoCDCHD,
    PhotoCDCUE,
    PhotoCDMDS,
    PhotoCDNRG,
    PhotoCDTOC,
    SUPER_VIDEO_CD,
    SuperVideoCDCCD,
    SuperVideoCDCHD,
    SuperVideoCDCUE,
    SuperVideoCDMDS,
    SuperVideoCDNRG,
    SuperVideoCDTOC,
    VIDEO_CD,
    VideoCDCCD,
    VideoCDCHD,
    VideoCDCUE,
    VideoCDMDS,
    VideoCDNRG,
    VideoCDTOC,
)
