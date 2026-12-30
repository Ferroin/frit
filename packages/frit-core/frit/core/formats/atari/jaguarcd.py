# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Atari Jaguar CD disc images.'''

from typing import TYPE_CHECKING
lazy import hashlib

lazy from pathlib import Path

from ..platform import Platform
from ...rom.base import CompoundROMFormat, ROMFile, ROMPart
from ...rom.hash import DeferredHash
from ...rom.optical.base import (
    DiscSource,
    LibRetroDescriptorCRC,
    LibRetroSerial,
    OpticalMedia,
    OpticalROM,
    _OpticalROMMeta,
    load_ccd,
    load_cdi,
    load_cue,
    load_mds,
    load_nrg,
    load_toc,
)
from ...rom.optical.convert import optical_converter
from ...types.format import PRIORITY_MULTI_FILE
lazy from ...file import FileObjectInfo, open_file, retain_opened_file
lazy from ...rom.optical import retroarch
lazy from ...rom.optical.base import retain_disc_sources
lazy from ...rom.optical.chd.cd import CHDCD
lazy from ...rom.optical.chd.content import open_chd_file
lazy from ...rom.optical.cue import CUETrackType
lazy from ...types.exceptions import FRITException
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import read_exact, stream_lock

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, Final, Self

    from ...file.patch import Patch
    from ...rom.base import ROM

PLATFORM: Final = Platform.ATARI_JAGUAR_CD

# The boot signature can be stored in either 16-bit byte order.
_ATARI_HEADER_MAGIC: Final = (b'ATARI APPROVED DATA HEADER', b'TARA IPARPVODED TA AEHDARE')
_RAW_SECTOR_SIZE: Final = 2352
_RA_MAX_SIZE: Final = 64 * 1024 * 1024
_RA_APPROVED: Final = b'ATARI APPROVED DATA HEADER ATRI '
# Public MD5 of the shared homebrew bootstrap in rcheevos rc_hash_jaguar_cd().
_RA_HOMEBREW_BOOT_HASH: Final = '254487b59ab21bc005338e85cbf9fd2f'  # pragma: allowlist secret


def _swap_audio_words(data: bytes) -> bytes:
    swapped = bytearray(len(data))
    swapped[0::2] = data[1::2]
    swapped[1::2] = data[0::2]
    return bytes(swapped)


def _jaguar_boot_hash(track: ROMPart, *, kart: bool = False) -> tuple[str, bool] | None:
    '''Hash a Jaguar CD boot payload and report whether its sectors were byte-swapped.'''
    digest = hashlib.md5(usedforsecurity=False)

    with stream_lock(track):
        position = track.tell()
        try:
            track.seek(0)
            first = read_exact(track, _RAW_SECTOR_SIZE)
            if kart:
                if first[0x5e:0x66] != b'RT!IRTKA':
                    return None

                swapped = True
                size_offset = 0xa6
            else:
                end = _RAW_SECTOR_SIZE - 13
                native_offset = first.find(_RA_APPROVED, 64, end)
                swapped_offset = first.find(_swap_audio_words(_RA_APPROVED), 64, end)
                if native_offset < 0 and swapped_offset < 0:
                    return None

                swapped = swapped_offset >= 0 and (native_offset < 0 or swapped_offset < native_offset)
                header = swapped_offset if swapped else native_offset
                size_offset = header + len(_RA_APPROVED) + 4

            # The length field is word-swapped relative to its own offset.
            size_bytes = first[size_offset:size_offset + 4]
            if swapped:
                size_bytes = _swap_audio_words(size_bytes)

            offset = size_offset + 4
            remaining = min(int.from_bytes(size_bytes, 'big'), _RA_MAX_SIZE)
            if remaining == 0:
                return None

            sector = first
            while remaining:
                decoded = _swap_audio_words(sector) if swapped else sector
                count = min(remaining, _RAW_SECTOR_SIZE - offset)
                digest.update(decoded[offset:offset + count])
                remaining -= count
                offset = 0
                if remaining:
                    sector = read_exact(track, _RAW_SECTOR_SIZE)
        finally:
            track.seek(position)

    return digest.hexdigest(), swapped


class RAJaguarCDHash(DeferredHash, name='Custom (MD5 of Jaguar CD boot payload)'):
    '''RetroAchievements Jaguar CD hash, including the track 2 homebrew fallback.'''
    __slots__ = ('__value',)

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, AtariJaguarCDDisc):
            raise TypeError('RAJaguarCDHash can only hash Atari Jaguar CD disc images')

        self.__value = rom._retroachievements_hash()

    @property
    def value(self: Self) -> str:
        return self.__value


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
        track.seek(0)
        sector = track.read(_RAW_SECTOR_SIZE)
        if any(magic in sector for magic in _ATARI_HEADER_MAGIC):
            return idx

    raise InvalidFormat('No track after track 1 starts with ATARI APPROVED DATA HEADER')


class AtariJaguarCDDisc(OpticalROM, meta=_OpticalROMMeta, base=True):
    '''Base class for Atari Jaguar CD disc images.

       In addition to the parts required by OpticalROM, the `data` part is the data track. `raw` is the unpatched
       file the image was loaded from, and for images whose
       track data is stored in separate files, `file01` and onwards are those files, in the order they are used.'''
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
            with retain_opened_file(opened, owned=isinstance(file, Path)):
                self.__source = self._load(opened)
                self._disc_source = self.__source if isinstance(self.__source, DiscSource) else None
                sources = (self.__source,) if isinstance(self.__source, DiscSource) else ()
                with retain_disc_sources(*sources, borrowed=(opened.file, opened.unpatched_file)):
                    self.__data_index = _analyze_jaguar_cd(self.__source)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{file} is not a {self.META.name}: {exc}') from exc

        if isinstance(self.__source, DiscSource):
            self._parts['raw'] = self.__source.raw

            if self.__source.separate_files:
                for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                    self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)
        else:
            self._parts['raw'] = ROMFile(file=opened.unpatched_file, name=opened.path.name)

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
    def _conversion_source(self: Self) -> DiscSource:
        source = self.__source
        if isinstance(source, DiscSource):
            return source
        return DiscSource(
            raw=self['raw'], files=frozendict(source.files), separate_files=False, tracks=source.tracks,
            lbas=source.lbas, libretro_source=str(self.path), chd=source.chd,
        )

    def _retroachievements_hash(self: Self) -> str:
        '''Hash the second session's bootstrap or the homebrew alternative on track two.'''
        tracks = self.__source.tracks
        if isinstance(self.__source, DiscSource) and len(self.__source.session_starts) > 1:
            first = self.__source.session_starts[1]
            candidates = tuple(track for track in tracks if track.number == first)
        else:
            # KART also has an approved header prefix, so skip it during the bootstrap search.
            candidates = tracks[self.__data_index:]

        try:
            for track in candidates:
                result = _jaguar_boot_hash(track)
                if result is None:
                    continue
                digest, swapped = result
                if digest == _RA_HOMEBREW_BOOT_HASH and swapped:
                    track_two = next((track for track in tracks if track.number == 2), None)
                    kart = None if track_two is None else _jaguar_boot_hash(track_two, kart=True)
                    return '' if kart is None else kart[0]

                return digest
        except OSError:
            pass

        return ''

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
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        # RetroArch only falls back to an audio track for CUE sheets, which are always loaded as a DiscSource.
        return None if self._disc_source is None else retroarch.disc_crc_data(self._disc_source, self.path.name)

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        tracks = self.__source.tracks
        data_track = tracks[self.__data_index]
        return frozendict({
            'whole_disc': tuple(self._parts[f'track{track.number:02}'] for track in tracks),
            'data': (self._parts[f'track{data_track.number:02}'],),
            'audio': tuple(self._parts[f'track{track.number:02}'] for track in tracks if track is not data_track),
        })


class AtariJaguarCDTOC(
    AtariJaguarCDDisc,
    meta=_OpticalROMMeta,
    name='Atari Jaguar CD Disc Image (cdrdao TOC)',
    id='atari-jaguar-cd-toc',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'jaguar-cd-toc',
    }),
    file_extensions=frozenset({
        '.toc',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAJaguarCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[AtariJaguarCDTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class AtariJaguarCDCUE(
    AtariJaguarCDDisc,
    meta=_OpticalROMMeta,
    name='Atari Jaguar CD Disc Image (BIN/CUE)',
    id='atari-jaguar-cd-cue',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'jaguar-cd-cue',
    }),
    file_extensions=frozenset({
        '.cue',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAJaguarCDHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'atari-jaguar-cd', 'nrg', 'toc', 'ccd', 'cdi', 'chd', 'mds'),
):
    '''Class for Atari Jaguar CD disc images in BIN/CUE format.

       Jaguar CD discs have no data tracks, so the libretro ID is the CRC32 of the first track of the second session.
       RetroArch only finds that track if the CUE sheet has a `REM SESSION` remark for the session.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[AtariJaguarCDCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class AtariJaguarCDCCD(
    AtariJaguarCDDisc,
    meta=_OpticalROMMeta,
    name='Atari Jaguar CD Disc Image (CloneCD)',
    id='atari-jaguar-cd-ccd',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'jaguar-cd-ccd',
    }),
    file_extensions=frozenset({
        '.ccd',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAJaguarCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Atari Jaguar CD disc images in CloneCD (CCD/IMG) format.

       Images are loaded as described for frit.core.rom.optical.base.load_ccd(). `file01` is the IMG file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[AtariJaguarCDCCD], file: FileObjectInfo) -> DiscSource:
        return load_ccd(file)


class AtariJaguarCDMDS(
    AtariJaguarCDDisc,
    meta=_OpticalROMMeta,
    name='Atari Jaguar CD Disc Image (MDS/MDF)',
    id='atari-jaguar-cd-mds',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'jaguar-cd-mds',
    }),
    file_extensions=frozenset({
        '.mds',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAJaguarCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Atari Jaguar CD disc images in Alcohol 120% MDS/MDF format.

       Images are loaded as described for frit.core.rom.optical.base.load_mds(). `file01` is the MDF file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[AtariJaguarCDMDS], file: FileObjectInfo) -> DiscSource:
        return load_mds(file)


class AtariJaguarCDNRG(
    AtariJaguarCDDisc,
    meta=_OpticalROMMeta,
    name='Atari Jaguar CD Disc Image (Nero NRG)',
    id='atari-jaguar-cd-nrg',
    aliases=frozenset({
        'jaguar-cd-nrg',
    }),
    file_extensions=frozenset({
        '.nrg',
    }),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAJaguarCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[AtariJaguarCDNRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file)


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
    ra_hash=RAJaguarCDHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', 'atari-jaguar-cd', 'nrg', 'ccd', 'cdi', 'cue', 'toc', 'mds', plugin_id='atari_jaguarcd'),
):
    '''Class for Atari Jaguar CD disc images in CHD format.

       These have no libretro ID, as RetroArch only reads data tracks from CHD images.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[AtariJaguarCDCHD], file: FileObjectInfo) -> DiscSource | CHDCD:
        chd = open_chd_file(file)

        if not isinstance(chd, CHDCD):
            raise InvalidFormat('Jaguar CD CHD images must be CD-ROM CHD images')

        return chd


class AtariJaguarCDCDI(
    AtariJaguarCDDisc,
    meta=_OpticalROMMeta,
    name='Atari Jaguar CD Disc Image (DiscJuggler CDI)',
    id='atari-jaguar-cd-cdi',
    aliases=frozenset({'jaguar-cd-cdi'}),
    file_extensions=frozenset({'.cdi'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAJaguarCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Atari Jaguar CD disc images in DiscJuggler CDI format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[AtariJaguarCDCDI], file: FileObjectInfo) -> DiscSource:
        return load_cdi(file)


ATARI_JAGUAR_CD: Final = CompoundROMFormat(
    name='Atari Jaguar CD Disc Image',
    id='atari-jaguar-cd',
    aliases=frozenset({
        'jaguar-cd',
    }),
    platform=PLATFORM,
    formats=(
        AtariJaguarCDCUE,
        AtariJaguarCDTOC,
        AtariJaguarCDCCD,
        AtariJaguarCDMDS, AtariJaguarCDNRG,
        AtariJaguarCDCHD,
        AtariJaguarCDCDI,
    ),
)


#: The formats provided by this module.
FORMATS: Final = (
    ATARI_JAGUAR_CD,
    AtariJaguarCDCCD,
    AtariJaguarCDCDI,
    AtariJaguarCDCHD,
    AtariJaguarCDCUE,
    AtariJaguarCDMDS,
    AtariJaguarCDNRG,
    AtariJaguarCDTOC,
)
