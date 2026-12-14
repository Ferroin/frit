# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Sega Saturn disc images.

   A disc is recognized when it has the structure the Saturn boot ROM needs to boot it, as described in the Sega
   `DISC format standard specifications` of the Sega Saturn programmer's guide (1997):

   - Track 1 is a Mode 1 data track (`DISC physical format`). Other tracks are not used to boot, and may be of any
     type.
   - The system area at the start of track 1 holds the initial program, which starts with the 256-byte system ID
     (`Boot system`, table 4.2).
   - The system ID starts with the hardware identifier `SEGA SEGASATURN `.

   The ISO 9660 filesystem of track 1 (`DISC logical format`) is not needed to boot, so discs without a readable one
   are still recognized. The security code and area codes following the system ID are not checked, as they are only
   compared against the boot ROM of the console.

   Saturn sound rips in the SSF format are also supported.
'''

import re
import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
lazy import hashlib

lazy from pathlib import Path

from .._helpers.sound import PSFHeader, SoundRip
from .._platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMFile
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
    load_toc,
)
from ...rom.optical.convert import optical_converter
from ...rom.optical.cue import CUETrackType
from ...types.format import PRIORITY_MULTI_FILE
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

PLATFORM: Final = Platform.SEGA_SATURN

_HARDWARE_IDENTIFIER: Final = b'SEGA SEGASATURN '
_SYSTEM_ID_SIZE: Final = 0x100

# Track types able to hold Mode 1 data.
_DATA_TRACK_TYPES: Final = frozenset((CUETrackType.MODE1_2048, CUETrackType.MODE1_2352))

# System ID layout from table 4.2: the text fields up to the game name, 16 reserved bytes, the IP size, a reserved
# longword, the master and slave SH-2 stack pointers, the first read address and size, and two reserved longwords.
_SYSTEM_ID: Final = struct.Struct('>16s16s10s6s8s8s10s6x16s112s16xL4xLLLL8x')
_SYSTEM_ID_FIELDS: Final = (
    'hardware_identifier',
    'maker_id',
    'product_number',
    'version',
    'release_date',
    'device_information',
    'area_symbols',
    'peripherals',
    'game_name',
    'ip_size',
    'master_stack',
    'slave_stack',
    'first_read_address',
    'first_read_size',
)
_DISC_NUMBER: Final = re.compile(r'CD-([0-9]+)/([0-9]+)')

# Constants from rc_hash_sega_cd() in rcheevos (src/hash/rc_hash_disc.c), which also hashes Saturn discs.
_RA_HASH_SIZE: Final = 0x200
_RA_IDENTIFIERS: Final = (b'SEGADISCSYSTEM  ', b'SEGA SEGASATURN ')

# Constants from detect_system() and detect_sat_game() in RetroArch (tasks/task_database_cue.c), and from
# lr_char_props and string_trim_whitespace_left() in libretro-common (string/stdstring.c).
_LIBRETRO_MAGIC: Final = (0x10, b'SEGA SEGASATURN')
_LIBRETRO_SERIAL: Final = (0x30, 9)
_LIBRETRO_REGION: Final = 0x50
_LIBRETRO_SCAN_SIZE: Final = 0x51
_LIBRETRO_SPACE: Final = b' \t\n\r'
_LIBRETRO_LEFT_SPACE: Final = b' \t\n\r\v\f'
_LIBRETRO_SUFFIXED_REGIONS: Final = frozenset(b'BTKAU')
_LIBRETRO_ID_SIZE: Final = 9


class NotSaturnDisc(ValueError):
    '''Raised when a disc image does not have the structure needed to boot on a Saturn.'''
    __slots__ = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class _Disc:
    '''The boot structure of a Saturn disc.'''
    tracks: tuple[CUETrack, ...]
    boot_header: bytes
    filesystem: ISO9660Image | None
    system_id: frozendict[str, InfoProp]


def parse_system_id(data: bytes) -> frozendict[str, InfoProp]:
    '''Parse the system ID at the start of track 1.

       The layout follows table 4.2 of the `DISC format standard specifications`. Text fields are returned as
       strings without the surrounding spaces and NUL bytes, and the other fields as integers, under the keys in
       `_SYSTEM_ID_FIELDS`. Text is decoded as ASCII, with any other bytes kept as Latin-1 characters. Raises
       NotSaturnDisc if the data is too short to hold a system ID, or does not start with the `SEGA SEGASATURN `
       hardware identifier.'''
    if len(data) < _SYSTEM_ID_SIZE or not data.startswith(_HARDWARE_IDENTIFIER):
        raise NotSaturnDisc('Track 1 does not start with a SEGA SEGASATURN system ID')

    values = _SYSTEM_ID.unpack_from(data)

    return frozendict({
        name: value.decode('latin-1').strip('\0 ') if isinstance(value, bytes) else value
        for name, value in zip(_SYSTEM_ID_FIELDS, values, strict=True)
    })


def parse_device_information(value: str) -> tuple[int, int] | None:
    '''Parse the device information of a system ID into the disc number and the number of discs in the set.

       The documented form is `CD-<disc number>/<number of discs>`, such as `CD-2/3`. Returns None for values not
       in that form.'''
    match = _DISC_NUMBER.fullmatch(value)
    return None if match is None else (int(match[1]), int(match[2]))


def _analyze(tracks: Sequence[CUETrack]) -> _Disc:
    '''Check that a disc has the structure needed to boot on a Saturn, and parse that structure.

       Raises NotSaturnDisc if it does not, or ValueError for malformed tracks.'''
    if not tracks or tracks[0].number != 1 or tracks[0].track_type not in _DATA_TRACK_TYPES:
        raise NotSaturnDisc('Track 1 is not a Mode 1 data track')

    user_data = CDUserData(tracks[0])
    user_data.seek(0)
    boot_header = user_data.read(_RA_HASH_SIZE)
    system_id = parse_system_id(boot_header)

    try:
        filesystem: ISO9660Image | None = ISO9660Image(user_data)
    except ValueError:
        filesystem = None

    return _Disc(
        tracks=tuple(tracks),
        boot_header=boot_header,
        filesystem=filesystem,
        system_id=system_id,
    )


def retroachievements_hash(boot_header: bytes) -> str:
    '''Compute the RetroAchievements hash of a Saturn disc from the first 512 bytes of track 1.

       This replicates rc_hash_sega_cd() in rcheevos, which hashes Saturn discs the same way as Mega CD discs: the
       MD5 of the first 512 bytes of sector 0 of track 1, which hold the system ID and the start of the security
       code. The `SEGA SEGASATURN ` hardware identifier is always present on recognized discs, so the hash never
       fails.'''
    assert boot_header.startswith(_RA_IDENTIFIERS)
    return hashlib.md5(boot_header[:_RA_HASH_SIZE], usedforsecurity=False).hexdigest()


def _c_string(data: bytes) -> bytes:
    '''The bytes of a NUL-terminated C string.'''
    return data.split(b'\0', 1)[0]


def libretro_serial(data: bytes, name: str) -> str | None:
    '''Detect the serial number RetroArch's database scanner finds for a Saturn disc, including any disc suffix.

       `data` is the start of track 1 as stored in the disc image, and `name` is the name of the file it was read
       from, which selects the disc suffix as described for frit.core.rom.optical.base.libretro_disc_suffix(). This
       replicates detect_sat_game() in RetroArch, which is only used when detect_system() finds `SEGA SEGASATURN`
       16 bytes into the track. That is where it is located in tracks with full 2352-byte sectors, so None is
       returned for tracks with 2048-byte sectors, which RetroArch identifies by CRC32 instead. Discs that RetroArch
       would identify as another system because of data matching an earlier entry in its list of magic numbers are
       not considered.

       The first 9 bytes of the product number, at offset 0x30, are read as a C string, and the first area symbol
       is read from offset 0x50. None is returned if the product number starts with a NUL byte or a space.
       Otherwise, with leading and trailing whitespace removed, product numbers shorter than 2 characters are used
       as read. Longer ones depend on the area symbol:

       - For `B`, `T`, `K`, `A`, and `U`, product numbers starting with `MK-` have that prefix and any leading
         zeros following it removed, keeping at least one character. The disc suffix is appended.
       - For `E`, the first two characters are followed by the rest of the product number, without its last two
         characters if they are `-5` or `50`, limited to 9 characters, and then by `-50` and the disc suffix.
       - For `J`, the product number is used as read, followed by the disc suffix.
       - For any other area symbol, the product number is used as read, without a disc suffix.'''
    offset, magic = _LIBRETRO_MAGIC
    serial_offset, serial_size = _LIBRETRO_SERIAL

    if data[offset:offset + len(magic)] != magic or len(data) <= _LIBRETRO_REGION:
        return None

    raw = _c_string(data[serial_offset:serial_offset + serial_size])

    if not raw or raw.startswith(b' '):
        return None

    serial = raw.rstrip(_LIBRETRO_SPACE).lstrip(_LIBRETRO_LEFT_SPACE)
    region = data[_LIBRETRO_REGION]

    if len(serial) < 2:
        return serial.decode('latin-1')

    if region in _LIBRETRO_SUFFIXED_REGIONS:
        if serial.startswith(b'MK-'):
            number = serial[3:]
            stripped = number.lstrip(b'0')
            serial = stripped if stripped else number[-1:]
    elif region == ord('E'):
        rest = serial[2:-2] if serial.endswith((b'-5', b'50')) and len(serial) >= 4 else serial[2:]
        serial = serial[:2] + rest[:_LIBRETRO_ID_SIZE] + b'-50'
    elif region != ord('J'):
        return serial.decode('latin-1')

    return serial.decode('latin-1') + libretro_disc_suffix(name)


class RASaturnHash(
    DeferredHash,
    name='Custom (MD5 of system ID and security code start)',
):
    '''Deferred hash implementing the RetroAchievements hash for Saturn discs.

       See retroachievements_hash() for details.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, SaturnDisc):
            raise TypeError('RASaturnHash can only hash Saturn disc images')

        self.__value = retroachievements_hash(rom._boot_header)

    @property
    def value(self: Self) -> str:
        return self.__value


class LibRetroSaturnSerial(
    DeferredHash,
    name='Disc serial number, or CRC32 of the primary data track',
):
    '''Deferred hash for the libretro playlist ID of a Saturn disc.

       This is `<serial>|serial` when libretro_serial() detects a serial number. Otherwise, it is the CRC32 of the
       primary data track as described for frit.core.rom.optical.base.LibRetroSerial. Unlike that class, the disc
       suffix is not appended to every serial number, as RetroArch omits it for some area symbols.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, SaturnDisc):
            raise TypeError('LibRetroSaturnSerial can only hash Saturn disc images')

        serial = rom._libretro_full_serial

        if serial is not None:
            self.__value = f'{serial}|serial'
            return

        # SaturnDisc reports no serial number to LibRetroSerial, so it falls back to the CRC32.
        fallback = LibRetroSerial()
        fallback.update(rom)
        self.__value = fallback.value

    @property
    def value(self: Self) -> str:
        return self.__value


class SaturnDisc(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for Saturn disc images.

       In addition to the parts required by OpticalROM, `track01` is the ISO 9660 filesystem of track 1 if it has a
       readable one, or the raw track data otherwise, and the other tracks are the raw track data. The `data` part
       is the data of the files making up the image, joined in the order they are used, and is also the data hashed
       by the standard hashes.

       Raises frit.core.types.format.InvalidFormat if the image is not a bootable Saturn disc.'''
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
            raise InvalidFormat(f'{path} is not a Saturn disc image: {exc}') from exc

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
    def _load(cls: type[SaturnDisc], file: FileObjectInfo) -> DiscSource:
        '''Load the tracks of a disc image from a file opened by frit.core.file.open_file().

           Raises ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a disc
           image in the format of the class.'''
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[SaturnDisc],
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
        # LibRetroSaturnSerial handles serial numbers itself, and only uses LibRetroSerial for the CRC32 fallback.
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
        '''The product number from the system ID, or None if it is empty.'''
        return cast(str, self.__disc.system_id['product_number']) or None

    @property
    def version(self: Self) -> str | None:
        '''The version from the system ID, such as `V1.000`, or None if it is empty.'''
        return cast(str, self.__disc.system_id['version']) or None

    @property
    def area_symbols(self: Self) -> str:
        '''The area symbols of the regions the system ID declares compatibility with, such as `JTU`.'''
        return cast(str, self.__disc.system_id['area_symbols'])

    @property
    def disc_number(self: Self) -> tuple[int, int] | None:
        '''The disc number and number of discs in the set, as for parse_device_information().'''
        return parse_device_information(cast(str, self.__disc.system_id['device_information']))

    @property
    def system_id(self: Self) -> frozendict[str, InfoProp]:
        '''The parsed system ID, as for parse_system_id().'''
        return self.__disc.system_id

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({
            'whole_disc': tuple(self._parts[f'track{track.number:02}'] for track in self.__disc.tracks),
        })

    @property
    def info(self: Self) -> InfoDict:
        disc_number = self.disc_number

        # Mappings are invariant in their key type, so this is not recognized as frozendict[str | int, InfoProp].
        return super().info | {
            'version': self.version,
            'area_symbols': self.area_symbols,
            'disc_number': None if disc_number is None else disc_number[0],
            'disc_count': None if disc_number is None else disc_number[1],
            'system_id': cast('InfoProp', self.system_id),
        }


class SaturnTOC(
    SaturnDisc,
    meta=_OpticalROMMeta,
    name='Sega Saturn Disc Image (cdrdao TOC)',
    id='sega-saturn-toc',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'saturn-toc',
        'ss-toc',
    }),
    file_extensions=frozenset({
        '.toc',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RASaturnHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SaturnTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class SaturnCUE(
    SaturnDisc,
    meta=_OpticalROMMeta,
    name='Sega Saturn Disc Image (BIN/CUE)',
    id='sega-saturn-cue',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'saturn-cue',
        'ss-cue',
    }),
    file_extensions=frozenset({
        '.cue',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RASaturnHash,
    lr_crc=LibRetroSaturnSerial,
    converter=optical_converter('cue', 'sega-saturn', 'nrg', 'toc', 'ccd', 'chd', 'iso', 'isz', 'mds'),
):
    '''Saturn disc images in BIN/CUE format.

       CUE sheets are loaded as described for frit.core.rom.optical.base.load_cue(). `file01` and onwards are the files
       named by the CUE sheet, in the order they appear.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SaturnCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class SaturnCCD(
    SaturnDisc,
    meta=_OpticalROMMeta,
    name='Sega Saturn Disc Image (CloneCD)',
    id='sega-saturn-ccd',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'saturn-ccd',
        'ss-ccd',
    }),
    file_extensions=frozenset({
        '.ccd',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RASaturnHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Saturn disc images in CloneCD (CCD/IMG) format.

       Images are loaded as described for frit.core.rom.optical.base.load_ccd(). `file01` is the IMG file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SaturnCCD], file: FileObjectInfo) -> DiscSource:
        return load_ccd(file)


class SaturnMDS(
    SaturnDisc,
    meta=_OpticalROMMeta,
    name='Sega Saturn Disc Image (MDS/MDF)',
    id='sega-saturn-mds',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'saturn-mds',
        'ss-mds',
    }),
    file_extensions=frozenset({
        '.mds',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RASaturnHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Saturn disc images in Alcohol 120% MDS/MDF format.

       Images are loaded as described for frit.core.rom.optical.base.load_mds(). `file01` is the MDF file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SaturnMDS], file: FileObjectInfo) -> DiscSource:
        return load_mds(file)


class SaturnNRG(
    SaturnDisc,
    meta=_OpticalROMMeta,
    name='Sega Saturn Disc Image (Nero NRG)',
    id='sega-saturn-nrg',
    aliases=frozenset({
        'saturn-nrg',
        'ss-nrg',
    }),
    file_extensions=frozenset({
        '.nrg',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RASaturnHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SaturnNRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file)


class SaturnCHD(
    SaturnDisc,
    meta=_OpticalROMMeta,
    name='Sega Saturn Disc Image (CHD)',
    id='sega-saturn-chd',
    aliases=frozenset({
        'saturn-chd',
        'ss-chd',
    }),
    file_extensions=frozenset({
        '.chd',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RASaturnHash,
    lr_crc=LibRetroSaturnSerial,
    converter=optical_converter('chd-cd', 'sega-saturn', 'nrg', 'ccd', 'cue', 'toc', 'iso', 'isz', 'mds', plugin_id='sega_saturn'),
):
    '''Saturn disc images in MAME CHD format, loaded as described for frit.core.rom.optical.base.load_chd().'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SaturnCHD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


class SaturnISO(
    SaturnDisc,
    meta=_OpticalROMMeta,
    name='Sega Saturn Disc Image (ISO)',
    id='sega-saturn-iso',
    aliases=frozenset({
        'saturn-iso',
        'ss-iso',
    }),
    file_extensions=frozenset({
        '.iso',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RASaturnHash,
    lr_crc=LibRetroSaturnSerial,
    converter=optical_converter('iso', 'sega-saturn', 'nrg', 'ccd', 'chd', 'cue', 'toc', 'mds', 'isz'),
):
    '''Saturn disc images in ISO format, holding only track 1 with 2048-byte sectors.

       Images are loaded as described for frit.core.rom.optical.base.load_iso(), with track 1 treated as a Mode 1 data track.
       Other tracks, such as audio tracks, cannot be stored in ISO images. RetroArch identifies ISO images only by
       serial number, so the libretro ID is `Not Supported` when it detects none.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SaturnISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        # RetroArch only identifies ISO images by serial number, and does not fall back to a CRC32 for them.
        return None


class SaturnISZ(
    SaturnISO,
    meta=_OpticalROMMeta,
    name='Sega Saturn Disc Image (ISZ)',
    id='sega-saturn-isz',
    aliases=frozenset({
        'saturn-isz',
        'ss-isz',
    }),
    file_extensions=frozenset({'.isz'}),
    priority=PRIORITY_MULTI_FILE,
    platform=PLATFORM,
    multi_file=True,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RASaturnHash,
    lr_crc=LibRetroSaturnSerial,
):
    '''UltraISO compressed image of the corresponding disc.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[SaturnISZ], file: FileObjectInfo) -> DiscSource:
        return load_isz(file, max_size=isz_capacity(cls.META.media))


SATURN: Final = CompoundROMFormat(
    name='Sega Saturn Disc Image',
    id='sega-saturn',
    aliases=frozenset({
        'saturn',
        'ss',
    }),
    platform=PLATFORM,
    formats=(
        SaturnCUE,
        SaturnTOC,
        SaturnCCD,
        SaturnMDS, SaturnNRG,
        SaturnCHD,
        SaturnISO,
        SaturnISZ,
    ),
)


class SSFHeader(PSFHeader, name='SSF header', version=0x11):
    '''Sega Saturn SSF Sound Rip header.'''
    __slots__ = ()


class SaturnSSF(
    SoundRip,
    name='Sega Saturn SSF Sound Rip',
    id='sega-saturn-ssf',
    file_extensions=frozenset({'.minissf', '.ssf', '.ssflib'}),
    platform=PLATFORM,
    headers=(SSFHeader,),
    file_size=FileSizeConstraint(minimum=0x10),
):
    '''Sega Saturn SSF Sound Rip.'''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    SATURN,
    SaturnCCD,
    SaturnCHD,
    SaturnCUE,
    SaturnISO,
    SaturnISZ,
    SaturnMDS,
    SaturnNRG,
    SaturnSSF,
    SaturnTOC,
)
