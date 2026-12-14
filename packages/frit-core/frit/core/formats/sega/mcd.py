# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Sega Mega CD / Sega CD disc images.

   A disc is recognized when it has the structure the Mega CD boot ROM needs to boot it, as described in the Sega
   `Mega-CD Disc Format Specifications` (version 2.00, February 1992):

   - Track 1 is a Mode 1 data track (section 3-1). Other tracks are not used to boot, and may be of any type.
   - Sector 0 of track 1 is the boot sector, which starts with the 256-byte system ID (appendix 2, figure A-2),
     followed by the 256-byte disc ID (appendix 3, figure A-3).
   - The system ID starts with the disc identifier `SEGADISCSYSTEM`, which marks a bootable system disc. Data
     discs, identified by `SEGADATADISC`, contain no boot program and are not recognized.

   The ISO 9660 filesystem that follows the system area (section 3-4) is not needed to boot, so discs without a
   readable one are still recognized. The security code of the initial program is not checked, as it is only
   compared against the copy in the boot ROM of the console.
'''

import re
import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
lazy import hashlib

lazy from pathlib import Path

from .md import MDRegion
from .._platform import Platform
from ...rom.base import CompoundROMFormat, ROMFile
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
    libretro_disc_suffix,
    load_ccd,
    load_chd,
    load_cue,
    load_iso,
    load_mds,
    load_nrg,
    load_raw_mode1,
    load_toc,
)
from ...rom.optical.convert import optical_converter
from ...rom.optical.cue import CUETrackType
from ...types.format import PRIORITY_DEFAULT, PRIORITY_MULTI_FILE, PRIORITY_STEP
lazy from .._isz import isz_capacity, load_isz
lazy from ...file import open_file
lazy from ...rom.fs.iso9660 import ISO9660Image
lazy from ...types.exceptions import FRITException
lazy from ...types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROM, ROMPart
    from ...rom.optical.cue import CUETrack
    from ...types.info import InfoDict, InfoProp

PLATFORM: Final = Platform.SEGA_MEGA_CD

_DISC_IDENTIFIER: Final = b'SEGADISCSYSTEM'
_BOOT_HEADER_SIZE: Final = 0x200

# Track types able to hold Mode 1 data.
_DATA_TRACK_TYPES: Final = frozenset((CUETrackType.MODE1_2048, CUETrackType.MODE1_2352))

# System ID layout from figure A-2: the disc identifier, the volume name, a zero byte, the volume version and type,
# the system name, a zero byte, the system version, a zero word, and the IP and SP load parameters.
_SYSTEM_ID: Final = struct.Struct('>16s11sxHH11sxH2x8L')
_SYSTEM_ID_FIELDS: Final = (
    'disc_identifier',
    'volume_name',
    'volume_version',
    'volume_type',
    'system_name',
    'system_version',
    'ip_address',
    'ip_size',
    'ip_entry',
    'ip_work_ram_size',
    'sp_address',
    'sp_size',
    'sp_entry',
    'sp_work_ram_size',
)
_SYSTEM_ID_TEXT: Final = frozenset(('disc_identifier', 'volume_name', 'system_name'))

# Disc ID layout from figure A-3, as offsets and sizes within the boot sector. The product code field holds the disc
# type, product number, and version, and the regional compatibility field is limited to three characters, as in the
# Mega Drive ROM header the disc ID is modeled on.
_DISC_ID_FIELDS: Final = (
    ('hardware', 0x100, 0x10),
    ('copyright', 0x110, 0x10),
    ('domestic_title', 0x120, 0x30),
    ('overseas_title', 0x150, 0x30),
    ('product_code', 0x180, 0xe),
    ('io_support', 0x190, 0x10),
    ('modem_support', 0x1bc, 0xc),
    ('regions', 0x1f0, 0x3),
)
_DISC_ID_TITLES: Final = frozenset(('domestic_title', 'overseas_title'))

_DISC_TYPE: Final = re.compile(r'[A-Z]{2} ')
_PRODUCT_CODE: Final = re.compile(r'\s*(?P<serial>.*?)(?:\s*-\s*(?P<version>[0-9]{2}))?\s*', re.DOTALL)
_REGIONS: Final = frozendict({'J': MDRegion.JAPAN, 'U': MDRegion.AMERICAS, 'E': MDRegion.EUROPE})

# Constants from rc_hash_sega_cd() in rcheevos (src/hash/rc_hash_disc.c).
_RA_IDENTIFIERS: Final = (b'SEGADISCSYSTEM  ', b'SEGA SEGASATURN ')
_RA_NOT_SEGA_CD: Final = 'Hashing failed: Not a Sega CD'

# Constants from detect_system() and detect_scd_game() in RetroArch (tasks/task_database_cue.c), and from
# lr_char_props and string_trim_whitespace_left() in libretro-common (string/stdstring.c).
_LIBRETRO_MAGIC: Final = (0x10, b'SEGADISCSYSTEM')
_LIBRETRO_SERIAL: Final = (0x193, 11)
_LIBRETRO_REGION: Final = 0x200
_LIBRETRO_SCAN_SIZE: Final = 0x201
_LIBRETRO_SPACE: Final = b' \t\n\r'
_LIBRETRO_LEFT_SPACE: Final = b' \t\n\r\v\f'


class NotMegaCDDisc(ValueError):
    '''Raised when a disc image does not have the structure needed to boot on a Mega CD.'''
    __slots__ = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class _Disc:
    '''The boot structure of a Mega CD disc.'''
    tracks: tuple[CUETrack, ...]
    boot_header: bytes
    filesystem: ISO9660Image | None
    system_id: frozendict[str, InfoProp]
    disc_id: frozendict[str, str]


def _text(data: bytes) -> str:
    '''Decode an ASCII text field, removing the padding around it.'''
    return data.decode('latin-1').strip('\0 ')


def parse_system_id(data: bytes) -> frozendict[str, InfoProp]:
    '''Parse the system ID at the start of the boot sector.

       The layout follows figure A-2 of the `Mega-CD Disc Format Specifications`. Text fields are returned as
       strings without the surrounding spaces and NUL bytes, and the other fields as integers, under the keys in
       `_SYSTEM_ID_FIELDS`. The volume and system versions are returned as stored, without decoding their BCD
       digits. Raises NotMegaCDDisc if the data is too short to hold a system ID, or does not start with the
       `SEGADISCSYSTEM` identifier.'''
    if len(data) < _SYSTEM_ID.size or not data.startswith(_DISC_IDENTIFIER):
        raise NotMegaCDDisc('Boot sector does not start with a SEGADISCSYSTEM system ID')

    values = _SYSTEM_ID.unpack_from(data)

    return frozendict({
        name: _text(value) if name in _SYSTEM_ID_TEXT else value
        for name, value in zip(_SYSTEM_ID_FIELDS, values, strict=True)
    })


def parse_disc_id(data: bytes) -> frozendict[str, str]:
    '''Parse the disc ID following the system ID in the boot sector.

       `data` is the start of the boot sector. The fields follow figure A-3 of the `Mega-CD Disc Format
       Specifications`, and are returned as strings without the surrounding spaces and NUL bytes, under the names
       in `_DISC_ID_FIELDS`. The game titles are decoded as Shift JIS, which is a superset of ASCII, replacing
       invalid sequences, and the other fields as ASCII text, with any other bytes kept as Latin-1 characters.
       Raises NotMegaCDDisc if the data is too short to hold a disc ID.'''
    if len(data) < _BOOT_HEADER_SIZE:
        raise NotMegaCDDisc('Boot sector is too short to hold a disc ID')

    fields = {}

    for name, offset, size in _DISC_ID_FIELDS:
        value = data[offset:offset + size]
        fields[name] = value.decode('shift_jis', 'replace').strip('\0 ') if name in _DISC_ID_TITLES else _text(value)

    return frozendict(fields)


def split_product_code(value: str) -> tuple[str | None, int | None]:
    '''Split a disc ID product code into the product number and version.

       The documented layout is the two-letter disc type, a space, the product number, a hyphen, and a two-digit
       version, such as `GM T-12345 -00`. The disc type is removed when present. Space around the hyphen is
       ignored, and the version may be missing. Returns None for a missing product number or version.'''
    if _DISC_TYPE.match(value):
        value = value[3:]

    match = cast(re.Match[str], _PRODUCT_CODE.fullmatch(value))
    version = match['version']

    return match['serial'] or None, None if version is None else int(version)


def parse_regions(value: str) -> MDRegion:
    '''Parse the regional compatibility codes of a disc ID.

       The codes are `J` for Japan, `U` for the USA, and `E` for Europe, in any order. Spaces are ignored. Any
       other character adds MDRegion.INVALID.'''
    ret = MDRegion(0)

    for char in value:
        if char != ' ':
            ret |= _REGIONS.get(char, MDRegion.INVALID)

    return ret


def _analyze(tracks: Sequence[CUETrack]) -> _Disc:
    '''Check that a disc has the structure needed to boot on a Mega CD, and parse that structure.

       Raises NotMegaCDDisc if it does not, or ValueError for malformed tracks.'''
    if not tracks or tracks[0].number != 1 or tracks[0].track_type not in _DATA_TRACK_TYPES:
        raise NotMegaCDDisc('Track 1 is not a Mode 1 data track')

    user_data = CDUserData(tracks[0])
    user_data.seek(0)
    boot_header = user_data.read(_BOOT_HEADER_SIZE)
    system_id = parse_system_id(boot_header)
    disc_id = parse_disc_id(boot_header)

    try:
        filesystem: ISO9660Image | None = ISO9660Image(user_data)
    except ValueError:
        filesystem = None

    return _Disc(
        tracks=tuple(tracks),
        boot_header=boot_header,
        filesystem=filesystem,
        system_id=system_id,
        disc_id=disc_id,
    )


def retroachievements_hash(boot_header: bytes) -> str:
    '''Compute the RetroAchievements hash of a Mega CD disc from the first 512 bytes of its boot sector.

       This replicates rc_hash_sega_cd() in rcheevos: the MD5 of the system ID and disc ID, which make up the first
       512 bytes of sector 0 of track 1. rcheevos requires the disc identifier to be padded with two spaces, so
       `_RA_NOT_SEGA_CD`, matching the error rcheevos reports, is returned instead of a hash for discs with
       anything else after `SEGADISCSYSTEM`.'''
    if not boot_header.startswith(_RA_IDENTIFIERS):
        return _RA_NOT_SEGA_CD

    return hashlib.md5(boot_header[:_BOOT_HEADER_SIZE], usedforsecurity=False).hexdigest()


def libretro_serial(data: bytes, name: str) -> str | None:
    '''Detect the serial number RetroArch's database scanner finds for a Mega CD disc, including any disc suffix.

       `data` is the start of track 1 as stored in the disc image, and `name` is the name of the file it was read
       from, which selects the disc suffix as described for frit.core.rom.optical.base.libretro_disc_suffix(). This
       replicates detect_scd_game() in RetroArch, which is only used when detect_system() finds `SEGADISCSYSTEM`
       16 bytes into the track. That is where it is located in tracks with full 2352-byte sectors, so None is
       returned for tracks with 2048-byte sectors, which RetroArch identifies by CRC32 instead. Discs that
       RetroArch would identify as another system because of data matching an earlier entry in its list of magic
       numbers are not considered.

       The 11 bytes from offset 0x193, which hold the disc ID product code after its disc type, are read as a C
       string, and the first regional compatibility code is read from offset 0x200. With whitespace removed:

       - For product numbers starting with `T-`, the version after the last hyphen is removed, and is replaced by
         `-50` unless the first region code is `U` or `J`.
       - For product numbers starting with `G-`, the version after the last hyphen is removed.
       - For product numbers starting with `MK-`, the 4 characters following that prefix are used, followed by
         `-50` if the product code ends with `50`.

       The disc suffix is appended in those cases. Other product codes are used as read, with only leading and
       trailing whitespace removed, and without a disc suffix.'''
    offset, magic = _LIBRETRO_MAGIC
    serial_offset, serial_size = _LIBRETRO_SERIAL

    if data[offset:offset + len(magic)] != magic or len(data) <= _LIBRETRO_REGION:
        return None

    raw = data[serial_offset:serial_offset + serial_size].split(b'\0', 1)[0]
    region = data[_LIBRETRO_REGION:_LIBRETRO_REGION + 1]
    compact = bytes(c for c in raw if c not in _LIBRETRO_SPACE)
    suffix = libretro_disc_suffix(name)

    if compact.startswith(b'T-'):
        base = compact[:compact.rfind(b'-')]
        ret = base if region in (b'U', b'J') else base + b'-50'
    elif compact.startswith(b'G-'):
        ret = compact[:compact.rfind(b'-')]
    elif compact.startswith(b'MK-'):
        ret = compact[3:7] + b'-50' if compact.endswith(b'50') else compact[3:7]
    else:
        return raw.rstrip(_LIBRETRO_SPACE).lstrip(_LIBRETRO_LEFT_SPACE).decode('latin-1')

    return ret.decode('latin-1') + suffix


class RAMegaCDHash(
    DeferredHash,
    name='Custom (MD5 of system ID and disc ID)',
):
    '''Deferred hash implementing the RetroAchievements hash for Mega CD discs.

       See retroachievements_hash() for details.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, MegaCDDisc):
            raise TypeError('RAMegaCDHash can only hash Mega CD disc images')

        self.__value = retroachievements_hash(rom._boot_header)

    @property
    def value(self: Self) -> str:
        return self.__value


class LibRetroMegaCDSerial(
    DeferredHash,
    name='Disc serial number, or CRC32 of the primary data track',
):
    '''Deferred hash for the libretro playlist ID of a Mega CD disc.

       This is `<serial>|serial` when libretro_serial() detects a serial number. Otherwise, it is the CRC32 of the
       primary data track as described for frit.core.rom.optical.base.LibRetroSerial. Unlike that class, the disc
       suffix is not appended to every serial number, as RetroArch omits it for some Mega CD product codes.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, MegaCDDisc):
            raise TypeError('LibRetroMegaCDSerial can only hash Mega CD disc images')

        serial = rom._libretro_full_serial

        if serial is not None:
            self.__value = f'{serial}|serial'
            return

        # MegaCDDisc reports no serial number to LibRetroSerial, so it falls back to the CRC32.
        fallback = LibRetroSerial()
        fallback.update(rom)
        self.__value = fallback.value

    @property
    def value(self: Self) -> str:
        return self.__value


class MegaCDDisc(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for Mega CD disc images.

       In addition to the parts required by OpticalROM, `track01` is the ISO 9660 filesystem of track 1 if it has a
       readable one, or the raw track data otherwise, and the other tracks are the raw track data. The `data` part
       is the data of the files making up the image, joined in the order they are used, and is also the data hashed
       by the standard hashes.

       Raises frit.core.types.format.InvalidFormat if the image is not a bootable Mega CD disc.'''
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
            raise InvalidFormat(f'{path} is not a Mega CD disc image: {exc}') from exc

        self._parts['raw'] = self.__source.raw

        if self.__source.separate_files:
            for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)

        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')

        filesystem = self.__disc.filesystem
        if filesystem is not None:
            self._parts['fs0'] = filesystem
        for track in self.__disc.tracks:
            self._parts[f'track{track.number:02}'] = filesystem if track.number == 1 and filesystem is not None else track

    @classmethod
    def _load(cls: type[MegaCDDisc], file: FileObjectInfo) -> DiscSource:
        '''Load the tracks of a disc image from a file opened by frit.core.file.open_file().

           Raises ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a disc
           image in the format of the class.'''
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[MegaCDDisc],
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
    def _boot_header(self: Self) -> bytes:
        return self.__disc.boot_header

    @property
    def _libretro_serial(self: Self) -> str | None:
        # LibRetroMegaCDSerial handles serial numbers itself, and only uses LibRetroSerial for the CRC32 fallback.
        return None

    @property
    def _libretro_full_serial(self: Self) -> str | None:
        '''The serial number RetroArch detects for the disc, as for libretro_serial().'''
        track = self.__disc.tracks[0]
        track.seek(0)
        return libretro_serial(track.read(_LIBRETRO_SCAN_SIZE), self.__source.libretro_source)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        # RetroArch uses the largest data track, preferring the earliest of equally large tracks.
        data = [track for track in self.__disc.tracks if track.track_type is not CUETrackType.AUDIO]
        return max(data, key=lambda track: track.size)

    @property
    def filesystem(self: Self) -> ISO9660Image | None:
        '''The ISO 9660 filesystem of track 1, or None if it has no readable one.'''
        return self.__disc.filesystem

    @property
    def serial(self: Self) -> str | None:
        '''The product number from the disc ID, without the disc type and version, as for split_product_code().'''
        return split_product_code(self.__disc.disc_id['product_code'])[0]

    @property
    def version(self: Self) -> int | None:
        '''The version from the disc ID product code, or None if it has none.'''
        return split_product_code(self.__disc.disc_id['product_code'])[1]

    @property
    def regions(self: Self) -> MDRegion:
        '''The regions the disc ID declares compatibility with, as for parse_regions().'''
        return parse_regions(self.__disc.disc_id['regions'])

    @property
    def system_id(self: Self) -> frozendict[str, InfoProp]:
        '''The parsed system ID of the boot sector, as for parse_system_id().'''
        return self.__disc.system_id

    @property
    def disc_id(self: Self) -> frozendict[str, str]:
        '''The parsed disc ID of the boot sector, as for parse_disc_id().'''
        return self.__disc.disc_id

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({
            'whole_disc': tuple(self._parts[f'track{track.number:02}'] for track in self.__disc.tracks),
        })

    @property
    def info(self: Self) -> InfoDict:
        # Mappings are invariant in their key type, so these are not recognized as frozendict[str | int, InfoProp].
        return super().info | {
            'version': self.version,
            'regions': str(self.regions),
            'system_id': cast('InfoProp', self.system_id),
            'disc_id': cast('InfoProp', self.disc_id),
        }


class MegaCDTOC(
    MegaCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Mega CD / Sega CD Disc Image (cdrdao TOC)',
    id='sega-mega-cd-toc',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'sega-cd-toc',
        'mcd-toc',
        'scd-toc',
    }),
    file_extensions=frozenset({
        '.toc',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAMegaCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MegaCDTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class MegaCDCUE(
    MegaCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Mega CD / Sega CD Disc Image (BIN/CUE)',
    id='sega-mega-cd-cue',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'sega-cd-cue',
        'mcd-cue',
        'scd-cue',
    }),
    file_extensions=frozenset({
        '.cue',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAMegaCDHash,
    lr_crc=LibRetroMegaCDSerial,
    converter=optical_converter('cue', 'sega-mega-cd', 'nrg', 'toc', 'ccd', 'chd', 'iso', 'isz', 'mds'),
):
    '''Mega CD disc images in BIN/CUE format.

       CUE sheets are loaded as described for frit.core.rom.optical.base.load_cue(). `file01` and onwards are the files
       named by the CUE sheet, in the order they appear.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MegaCDCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class MegaCDCCD(
    MegaCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Mega CD / Sega CD Disc Image (CloneCD)',
    id='sega-mega-cd-ccd',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'sega-cd-ccd',
        'mcd-ccd',
        'scd-ccd',
    }),
    file_extensions=frozenset({
        '.ccd',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAMegaCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Mega CD disc images in CloneCD (CCD/IMG) format.

       Images are loaded as described for frit.core.rom.optical.base.load_ccd(). `file01` is the IMG file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MegaCDCCD], file: FileObjectInfo) -> DiscSource:
        return load_ccd(file)


class MegaCDMDS(
    MegaCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Mega CD / Sega CD Disc Image (MDS/MDF)',
    id='sega-mega-cd-mds',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'sega-cd-mds',
        'mcd-mds',
        'scd-mds',
    }),
    file_extensions=frozenset({
        '.mds',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAMegaCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Mega CD disc images in Alcohol 120% MDS/MDF format.

       Images are loaded as described for frit.core.rom.optical.base.load_mds(). `file01` is the MDF file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MegaCDMDS], file: FileObjectInfo) -> DiscSource:
        return load_mds(file)


class MegaCDNRG(
    MegaCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Mega CD / Sega CD Disc Image (Nero NRG)',
    id='sega-mega-cd-nrg',
    aliases=frozenset({
        'sega-cd-nrg',
        'mcd-nrg',
        'scd-nrg',
    }),
    file_extensions=frozenset({
        '.nrg',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAMegaCDHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MegaCDNRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file)


class MegaCDCHD(
    MegaCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Mega CD / Sega CD Disc Image (CHD)',
    id='sega-mega-cd-chd',
    aliases=frozenset({
        'sega-cd-chd',
        'mcd-chd',
        'scd-chd',
    }),
    file_extensions=frozenset({
        '.chd',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAMegaCDHash,
    lr_crc=LibRetroMegaCDSerial,
    converter=optical_converter('chd-cd', 'sega-mega-cd', 'nrg', 'ccd', 'cue', 'toc', 'iso', 'isz', 'mds', plugin_id='sega_mcd'),
):
    '''Mega CD disc images in MAME CHD format, loaded as described for frit.core.rom.optical.base.load_chd().'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MegaCDCHD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


class MegaCDISO(
    MegaCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Mega CD / Sega CD Disc Image (ISO)',
    id='sega-mega-cd-iso',
    # Prefer the disc boot signature to generic BIN formats with weaker structure checks.
    priority=PRIORITY_DEFAULT - PRIORITY_STEP,
    aliases=frozenset({
        'sega-cd-iso',
        'mcd-iso',
        'scd-iso',
    }),
    file_extensions=frozenset({
        '.bin',
        '.iso',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAMegaCDHash,
    lr_crc=LibRetroMegaCDSerial,
    converter=optical_converter('iso', 'sega-mega-cd', 'nrg', 'ccd', 'chd', 'cue', 'toc', 'mds', 'isz'),
):
    '''Mega CD disc images stored as a single track in BIN or ISO files with 2048-byte sectors.

       Images are loaded as described for frit.core.rom.optical.base.load_iso(), with track 1 treated as a Mode 1 data track.
       Other tracks, such as audio tracks, cannot be stored in ISO images. RetroArch identifies ISO images only by
       serial number, so the libretro ID is `Not Supported` when it detects none.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MegaCDISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        # RetroArch only identifies ISO images by serial number, and does not fall back to a CRC32 for them.
        return None


class MegaCDISZ(
    MegaCDISO,
    meta=_OpticalROMMeta,
    name='Sega Mega CD / Sega CD Disc Image (ISZ)',
    id='sega-mega-cd-isz',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'sega-cd-isz',
        'mcd-isz',
        'scd-isz',
    }),
    file_extensions=frozenset({'.isz'}),
    platform=PLATFORM,
    multi_file=True,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAMegaCDHash,
    lr_crc=LibRetroMegaCDSerial,
):
    '''UltraISO compressed image of the corresponding disc.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MegaCDISZ], file: FileObjectInfo) -> DiscSource:
        return load_isz(file, max_size=isz_capacity(cls.META.media))


class MegaCDRaw(
    MegaCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Mega CD / Sega CD Disc Image (Raw)',
    id='sega-mega-cd-raw',
    # Prefer the disc boot signature to generic BIN formats with weaker structure checks.
    priority=PRIORITY_DEFAULT - PRIORITY_STEP,
    file_extensions=frozenset({'.bin', '.iso'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAMegaCDHash,
    lr_crc=LibRetroMegaCDSerial,
):
    '''Descriptorless Mega CD disc containing one raw Mode 1 track.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MegaCDRaw], file: FileObjectInfo) -> DiscSource:
        return load_raw_mode1(file)


MEGA_CD: Final = CompoundROMFormat(
    name='Sega Mega CD / Sega CD Disc Image',
    id='sega-mega-cd',
    aliases=frozenset({
        'sega-cd',
        'mcd',
        'scd',
    }),
    platform=PLATFORM,
    formats=(
        MegaCDCUE,
        MegaCDTOC,
        MegaCDCCD,
        MegaCDMDS, MegaCDNRG,
        MegaCDCHD,
        MegaCDISO,
        MegaCDISZ,
        MegaCDRaw,
    ),
)


#: The formats provided by this module.
FORMATS: Final = (
    MEGA_CD,
    MegaCDCCD,
    MegaCDCHD,
    MegaCDCUE,
    MegaCDISO,
    MegaCDISZ,
    MegaCDMDS,
    MegaCDNRG,
    MegaCDRaw,
    MegaCDTOC,
)
