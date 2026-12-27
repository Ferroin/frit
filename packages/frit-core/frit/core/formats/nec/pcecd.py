# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for NEC CD-ROM², Super CD-ROM², and TurboGrafx-CD disc images.

   A disc is recognized by the boot structure the System Card loads the program of the disc with, as described in
   the PC Engine CD-ROM documentation at http://shu.sheldows.com/shu/download/pcedocs/pce_cdrom.html, which is the
   description rcheevos and other tools identify these discs with:

   - The program is located in the first data track of the disc. Track 1 is normally an audio track holding a
     warning for people playing the disc in a CD player, and the data track is normally track 2, but neither is
     required here. The data track must hold Mode 1 data.
   - The second sector of the data track starts with the 128-byte IPL information data block, which tells the
     System Card where the program is located on the disc, and where to load and run it.
   - The IPL information data block has the system ID `PC Engine CD-ROM SYSTEM` 32 bytes into it.

   The first sector of the data track is not described by that documentation, and is not checked.

   Super CD-ROM² and Arcade CD-ROM² discs have exactly the same structure as CD-ROM² discs. They only differ in
   the System Card their program expects to find, which nothing in the boot structure records, so all of them are
   handled as one format. Discs for the unlicensed Games Express System Card, which boot from an ISO 9660 filesystem
   instead, are not recognized. These discs carry no serial number.
'''

import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
lazy import hashlib

lazy from pathlib import Path

from ..platform import Platform
from ...rom.base import CompoundROMFormat, ROMFile, ROMTuning
from ...rom.hash import DeferredHash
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
    load_chd,
    load_cue,
    load_mds,
    load_nrg,
    load_toc,
)
from ...rom.optical.chd.file import CHDTuning
from ...rom.optical.convert import optical_converter
from ...rom.optical.cue import CUETrackType
from ...types.exceptions import FRITException
from ...types.format import PRIORITY_MULTI_FILE
lazy from ...file import open_file
lazy from ...types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROM, ROMPart
    from ...rom.optical.cue import CUETrack
    from ...types.info import InfoDict, InfoProp

PLATFORM: Final = Platform.NEC_PC_ENGINE_CD

_SECTOR_SIZE: Final = 0x800
_IPL_SECTOR: Final = 1
_SYSTEM_ID: Final = b'PC Engine CD-ROM SYSTEM'
_SYSTEM_ID_OFFSET: Final = 0x20

# Track types able to hold Mode 1 data.
_DATA_TRACK_TYPES: Final = frozenset((CUETrackType.MODE1_2048, CUETrackType.MODE1_2352))

# IPL information data block layout: the location and length of the program in sectors, its load and execute
# addresses, the banks to map into MPR2 through MPR6, the opening mode, the location and length in sectors and the
# load address of the opening graphics, the location and length in sectors and the sampling rate of the opening
# ADPCM data, 7 reserved bytes, the system ID, the copyright notice, the program name, and 6 reserved bytes.
# Locations are 3-byte big-endian sector numbers, read here as 3 separate bytes, and addresses are little-endian.
_IPL: Final = struct.Struct('<3BBHH5sB3BBH3BBB7x24s50s16s6x')
_OPENING_MODE: Final = frozendict({
    'opening_graphics_load': 0x01,
    'opening_adpcm_load': 0x02,
    'opening_background_off': 0x20,
    'opening_adpcm_mute': 0x40,
    'opening_adpcm_repeat': 0x80,
})

# Constants from rc_hash_pce_track() in rcheevos (src/rhash/hash_disc.c).
_RA_TITLE: Final = slice(0x6a, 0x80)
_RA_NOT_PCE_CD: Final = 'Hashing failed: Not a PC Engine CD'


class NotCDROM2Disc(FRITException, ValueError):
    '''Raised when a disc image does not have the boot structure of a CD-ROM² disc.'''
    __slots__ = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class _Disc:
    '''The boot structure of a CD-ROM² disc.'''
    tracks: tuple[CUETrack, ...]
    data_track: CUETrack
    user_data: CDUserData
    ipl: frozendict[str, InfoProp]


def _text(data: bytes) -> str:
    '''Decode a NUL-terminated text field, removing the spaces that pad it.

       Text is decoded as Shift JIS, which is a superset of ASCII, replacing invalid sequences.'''
    return data.split(b'\0', 1)[0].decode('shift_jis', 'replace').strip(' ')


def parse_ipl(data: bytes) -> frozendict[str, InfoProp]:
    '''Parse the IPL information data block at the start of the second sector of the data track.

       The returned fields are:

       - `program_sector` and `program_sectors`: the location of the program, as a sector number within the data
         track, and its length in sectors.
       - `load_address` and `execute_address`: where the program is loaded and started.
       - `mpr`: a tuple of the banks mapped into MPR2 through MPR6 before the program is started.
       - `opening_mode`: the opening mode as stored, followed by one boolean for each documented bit of it under
         the keys in `_OPENING_MODE`.
       - `opening_graphics_sector`, `opening_graphics_sectors`, and `opening_graphics_address`: the location and
         length of the opening graphics, and the address they are loaded at.
       - `opening_adpcm_sector`, `opening_adpcm_sectors`, and `opening_adpcm_rate`: the location, length, and
         sampling rate of the opening ADPCM data.
       - `system_id`, `copyright`, and `program_name`: the text fields, up to their first NUL byte and without the
         spaces that pad them.

       Raises NotCDROM2Disc if the data is too short to hold an IPL information data block, or does not have the
       `PC Engine CD-ROM SYSTEM` system ID.'''
    if len(data) < _IPL.size or data[_SYSTEM_ID_OFFSET:_SYSTEM_ID_OFFSET + len(_SYSTEM_ID)] != _SYSTEM_ID:
        raise NotCDROM2Disc('Data track does not have an IPL information data block with a PC Engine CD-ROM SYSTEM ID')

    (ipl_h, ipl_m, ipl_l, ipl_len, load, execute, mpr, mode, grp_h, grp_m, grp_l, grp_len, grp_address,
     adp_h, adp_m, adp_l, adp_len, adp_rate, system_id, legal, name) = _IPL.unpack_from(data)

    return frozendict({
        'program_sector': ipl_h << 16 | ipl_m << 8 | ipl_l,
        'program_sectors': ipl_len,
        'load_address': load,
        'execute_address': execute,
        'mpr': tuple(mpr),
        'opening_mode': mode,
        **{key: bool(mode & bit) for key, bit in _OPENING_MODE.items()},
        'opening_graphics_sector': grp_h << 16 | grp_m << 8 | grp_l,
        'opening_graphics_sectors': grp_len,
        'opening_graphics_address': grp_address,
        'opening_adpcm_sector': adp_h << 16 | adp_m << 8 | adp_l,
        'opening_adpcm_sectors': adp_len,
        'opening_adpcm_rate': adp_rate,
        'system_id': _text(system_id),
        'copyright': _text(legal),
        'program_name': _text(name),
    })


def _analyze(tracks: Sequence[CUETrack]) -> _Disc:
    '''Check that a disc has the boot structure of a CD-ROM² disc, and parse that structure.

       Raises NotCDROM2Disc if it does not, or ValueError for malformed tracks.'''
    data_track = next((track for track in tracks if track.track_type is not CUETrackType.AUDIO), None)

    if data_track is None or data_track.track_type not in _DATA_TRACK_TYPES:
        raise NotCDROM2Disc('The first data track is not a Mode 1 data track')

    user_data = CDUserData(data_track)
    user_data.seek(_IPL_SECTOR * _SECTOR_SIZE)

    return _Disc(
        tracks=tuple(tracks),
        data_track=data_track,
        user_data=user_data,
        ipl=parse_ipl(user_data.read(_IPL.size)),
    )


def retroachievements_hash(user_data: CDUserData) -> str:
    '''Compute the RetroAchievements hash of a CD-ROM² disc from the user data of its first data track.

       This replicates rc_hash_pce_track() in rcheevos for discs with an IPL information data block: the MD5 of
       the last 22 bytes of that block, which hold the program name and the reserved bytes following it, followed
       by the sectors of the program the block locates.

       rcheevos reads each sector into a buffer that it hashes whether or not the sector could be read, so for a
       program that extends beyond the end of the track, the last sector that could be read is hashed again in place
       of each missing one. If no sector of the program can be read, rcheevos hashes a buffer whose contents are
       not defined beyond the IPL information data block left at its start; the rest of it is taken to be zeroed
       here.

       If rcheevos would fail to produce a hash, `_RA_NOT_PCE_CD` is returned instead, matching the error rcheevos
       reports. The fallback of rcheevos to the `BOOT.BIN` file of Games Express discs is not implemented, as those
       discs are not recognized.'''
    user_data.seek(_IPL_SECTOR * _SECTOR_SIZE)
    header = user_data.read(_IPL.size)

    if len(header) < _IPL.size or header[_SYSTEM_ID_OFFSET:_SYSTEM_ID_OFFSET + len(_SYSTEM_ID)] != _SYSTEM_ID:
        return _RA_NOT_PCE_CD

    digest = hashlib.md5(header[_RA_TITLE], usedforsecurity=False)
    buffer = header.ljust(_SECTOR_SIZE, b'\0')
    sector = int.from_bytes(header[:3], 'big')
    user_data.seek(sector * _SECTOR_SIZE)

    for _ in range(header[3]):
        # Sectors hold exactly 2048 bytes of user data, so reads past the end of the track return nothing.
        buffer = user_data.read(_SECTOR_SIZE) or buffer
        digest.update(buffer)

    return digest.hexdigest()


class RACDROM2Hash(
    DeferredHash,
    name='Custom (MD5 of program name and boot program)',
):
    '''Deferred hash implementing the RetroAchievements hash for CD-ROM² discs.

       See retroachievements_hash() for details.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, CDROM2Disc):
            raise TypeError('RACDROM2Hash can only hash CD-ROM² disc images')

        self.__value = retroachievements_hash(rom._user_data)

    @property
    def value(self: Self) -> str:
        return self.__value


class CDROM2Disc(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for CD-ROM², Super CD-ROM², and TurboGrafx-CD disc images.

       In addition to the parts required by OpticalROM, `track01` and the other tracks are the raw track data, as
       these discs have no filesystem. The `data` part is the data of the files making up the image, joined in the
       order they are used, and is also the data hashed by the standard hashes.

       RetroArch's database scanner has no serial number detection for these discs, so their libretro ID is always
       the CRC32 of the primary data track, as described for frit.core.rom.optical.base.LibRetroSerial.

       Raises frit.core.types.format.InvalidFormat if the image is not a CD-ROM² disc.'''
    __slots__ = (
        '__disc',
        '__source',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            # The opened file backs the parts of the ROM, so it is not closed here.
            self.__source = self._load(open_file(path, skip_container_formats=skip_container_formats))
            self._disc_source = self.__source

            self.__disc = _analyze(self.__source.tracks)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a CD-ROM² disc image: {exc}') from exc

        self._parts['raw'] = self.__source.raw

        if self.__source.separate_files:
            for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)

        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')

        for track in self.__disc.tracks:
            self._parts[f'track{track.number:02}'] = track

    @classmethod
    def _load(cls: type[CDROM2Disc], file: FileObjectInfo) -> DiscSource:
        '''Load the tracks of a disc image from a file opened by frit.core.file.open_file().

           Raises ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a disc
           image in the format of the class.'''
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[CDROM2Disc],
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
                    _analyze(cls._load(opened).tracks)
            else:
                _analyze(cls._load(file).tracks)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError):
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if base_match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def _user_data(self: Self) -> CDUserData:
        return self.__disc.user_data

    @property
    def _libretro_crc_data(self: Self) -> ROMPart:
        # RetroArch uses the largest data track, preferring the earliest of equally large tracks.
        data = [track for track in self.__disc.tracks if track.track_type is not CUETrackType.AUDIO]
        return max(data, key=lambda track: track.size)

    @property
    def serial(self: Self) -> None:
        '''Always None, as CD-ROM² discs carry no serial number.'''
        return None

    @property
    def data_track(self: Self) -> CUETrack:
        '''The first data track of the disc, which holds the IPL information data block and the program.'''
        return self.__disc.data_track

    @property
    def program_name(self: Self) -> str:
        '''The program name from the IPL information data block.'''
        return cast(str, self.__disc.ipl['program_name'])

    @property
    def ipl(self: Self) -> frozendict[str, InfoProp]:
        '''The parsed IPL information data block, as for parse_ipl().'''
        return self.__disc.ipl

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({
            'whole_disc': tuple(self._parts[f'track{track.number:02}'] for track in self.__disc.tracks),
        })

    @property
    def info(self: Self) -> InfoDict:
        # Mappings are invariant in their key type, so this is not recognized as frozendict[str | int, InfoProp].
        return super().info | {
            'program_name': self.program_name,
            'data_track': self.data_track.number,
            'ipl': cast('InfoProp', self.ipl),
        }


class CDROM2TOC(
    CDROM2Disc,
    meta=_OpticalROMMeta,
    name='NEC PC Engine CD-ROM² / TurboGrafx-CD Disc Image (cdrdao TOC)',
    id='nec-pc-engine-cd-toc',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'nec-cd-rom2-toc',
        'nec-super-cd-rom2-toc',
        'nec-turbografx-cd-toc',
        'cd-rom2-toc',
        'pc-engine-cd-toc',
        'pce-cd-toc',
        'super-cd-rom2-toc',
        'tg-cd-toc',
        'turbografx-cd-toc',
    }),
    file_extensions=frozenset({
        '.toc',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RACDROM2Hash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[CDROM2TOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class CDROM2CUE(
    CDROM2Disc,
    meta=_OpticalROMMeta,
    name='NEC PC Engine CD-ROM² / TurboGrafx-CD Disc Image (BIN/CUE)',
    id='nec-pc-engine-cd-cue',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'nec-cd-rom2-cue',
        'nec-super-cd-rom2-cue',
        'nec-turbografx-cd-cue',
        'cd-rom2-cue',
        'pc-engine-cd-cue',
        'pce-cd-cue',
        'super-cd-rom2-cue',
        'tg-cd-cue',
        'turbografx-cd-cue',
    }),
    file_extensions=frozenset({
        '.cue',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RACDROM2Hash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'nec-pc-engine-cd', 'nrg', 'toc', 'ccd', 'chd', 'mds'),
):
    '''CD-ROM² disc images in BIN/CUE format.

       CUE sheets are loaded as described for frit.core.rom.optical.base.load_cue(). `file01` and onwards are the files
       named by the CUE sheet, in the order they appear.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[CDROM2CUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class CDROM2CCD(
    CDROM2Disc,
    meta=_OpticalROMMeta,
    name='NEC PC Engine CD-ROM² / TurboGrafx-CD Disc Image (CloneCD)',
    id='nec-pc-engine-cd-ccd',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'nec-cd-rom2-ccd',
        'nec-super-cd-rom2-ccd',
        'nec-turbografx-cd-ccd',
        'cd-rom2-ccd',
        'pc-engine-cd-ccd',
        'pce-cd-ccd',
        'super-cd-rom2-ccd',
        'tg-cd-ccd',
        'turbografx-cd-ccd',
    }),
    file_extensions=frozenset({
        '.ccd',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RACDROM2Hash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''CD-ROM² disc images in CloneCD (CCD/IMG) format.

       Images are loaded as described for frit.core.rom.optical.base.load_ccd(). `file01` is the IMG file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[CDROM2CCD], file: FileObjectInfo) -> DiscSource:
        return load_ccd(file)


class CDROM2MDS(
    CDROM2Disc,
    meta=_OpticalROMMeta,
    name='NEC PC Engine CD-ROM² / TurboGrafx-CD Disc Image (MDS/MDF)',
    id='nec-pc-engine-cd-mds',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'nec-cd-rom2-mds',
        'nec-super-cd-rom2-mds',
        'nec-turbografx-cd-mds',
        'cd-rom2-mds',
        'pc-engine-cd-mds',
        'pce-cd-mds',
        'super-cd-rom2-mds',
        'tg-cd-mds',
        'turbografx-cd-mds',
    }),
    file_extensions=frozenset({
        '.mds',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RACDROM2Hash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''CD-ROM² disc images in Alcohol 120% MDS/MDF format.

       Images are loaded as described for frit.core.rom.optical.base.load_mds(). `file01` is the MDF file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[CDROM2MDS], file: FileObjectInfo) -> DiscSource:
        return load_mds(file)


class CDROM2NRG(
    CDROM2Disc,
    meta=_OpticalROMMeta,
    name='NEC PC Engine CD-ROM² / TurboGrafx-CD Disc Image (Nero NRG)',
    id='nec-pc-engine-cd-nrg',
    aliases=frozenset({
        'nec-cd-rom2-nrg',
        'nec-super-cd-rom2-nrg',
        'nec-turbografx-cd-nrg',
        'cd-rom2-nrg',
        'pc-engine-cd-nrg',
        'pce-cd-nrg',
        'super-cd-rom2-nrg',
        'tg-cd-nrg',
        'turbografx-cd-nrg',
    }),
    file_extensions=frozenset({
        '.nrg',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RACDROM2Hash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[CDROM2NRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file)


class CDROM2CHD(
    CDROM2Disc,
    meta=_OpticalROMMeta,
    name='NEC PC Engine CD-ROM² / TurboGrafx-CD Disc Image (CHD)',
    id='nec-pc-engine-cd-chd',
    aliases=frozenset({
        'nec-cd-rom2-chd',
        'nec-super-cd-rom2-chd',
        'nec-turbografx-cd-chd',
        'cd-rom2-chd',
        'pc-engine-cd-chd',
        'pce-cd-chd',
        'super-cd-rom2-chd',
        'tg-cd-chd',
        'turbografx-cd-chd',
    }),
    file_extensions=frozenset({
        '.chd',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RACDROM2Hash,
    lr_crc=LibRetroSerial,
    tuning=ROMTuning(chd=CHDTuning(hash_window_bytes=4 * 1024 * 1024, hunks_per_thread=64)),
    converter=optical_converter('chd-cd', 'nec-pc-engine-cd', 'nrg', 'ccd', 'cue', 'toc', 'mds', plugin_id='nec_pcecd'),
):
    '''CD-ROM² disc images in MAME CHD format, loaded as described for frit.core.rom.optical.base.load_chd().'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[CDROM2CHD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file, tuning=cls.META.tuning.chd)


CD_ROM2: Final = CompoundROMFormat(
    name='NEC PC Engine CD-ROM² / TurboGrafx-CD Disc Image',
    id='nec-pc-engine-cd',
    aliases=frozenset({
        'nec-cd-rom2',
        'nec-super-cd-rom2',
        'nec-turbografx-cd',
        'cd-rom2',
        'pc-engine-cd',
        'pce-cd',
        'super-cd-rom2',
        'tg-cd',
        'turbografx-cd',
    }),
    platform=PLATFORM,
    formats=(
        CDROM2CUE,
        CDROM2TOC,
        CDROM2CCD,
        CDROM2MDS, CDROM2NRG,
        CDROM2CHD,
    ),
)


#: The formats provided by this module.
FORMATS: Final = (
    CD_ROM2,
    CDROM2CCD,
    CDROM2CHD,
    CDROM2CUE,
    CDROM2MDS,
    CDROM2NRG,
    CDROM2TOC,
)
