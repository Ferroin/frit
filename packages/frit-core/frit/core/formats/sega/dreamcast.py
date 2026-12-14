# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Sega Dreamcast GD-ROM disc images.

   A GD-ROM has a single-density area, which starts at logical block address (LBA) 0 and holds tracks 1 and 2, and a
   high-density area, which starts at LBA 45000 and holds track 3 onwards. A disc is recognized when it has the
   structure the Dreamcast needs to boot it, as described for IP0000.BIN in Marcus Comstedt's Dreamcast programming
   notes (https://mc.pp.se/dc/ip0000.bin.html):

   - Track 3 is a Mode 1 data track at the start of the high-density area.
   - The system area at the start of track 3 holds the bootstrap, which starts with the 256-byte system ID described
     there.
   - The system ID starts with the hardware identifier `SEGA SEGAKATANA `.

   The ISO 9660 filesystem of the high-density area starts in track 3, and its files are usually stored in the last
   track of the disc, with audio tracks in between. It is not needed to load the bootstrap, so discs without a
   readable one are still recognized. The copy of the system ID in track 1, the bootstrap code, and the area symbols
   are not checked, as they do not affect whether the disc is a Dreamcast disc.

   MIL-CD discs are CDs that hold the same boot structure on their last data track.
'''

import re

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
lazy import hashlib

lazy from pathlib import Path

from .._platform import Platform
from ...rom.base import CompoundROMFormat, ROMFile, ROMTuning
from ...rom.hash import DeferredHash
from ...rom.optical.base import (
    CD_USER_DATA_SIZE,
    CDUserData,
    ConcatenatedROMPart,
    DiscSource,
    LBAUserData,
    LibRetroDescriptorCRC,
    LibRetroSerial,
    OpticalMedia,
    OpticalROM,
    _OpticalROMMeta,
    libretro_disc_suffix,
    load_ccd,
    load_cdi,
    load_chd,
    load_cue,
    load_gdi,
    load_iso,
    load_mds,
    load_nrg,
    load_toc,
)
from ...rom.optical.chd.file import CHDTuning
from ...rom.optical.convert import optical_converter
from ...rom.optical.cue import HIGH_DENSITY_LBA, CUETrackType
from ...types.format import PRIORITY_MEDIA, PRIORITY_MULTI_FILE, PRIORITY_STEP
lazy from .._isz import isz_capacity, load_isz
lazy from ...file import open_file, retain_opened_file
lazy from ...rom.fs.iso9660 import ISO9660Image
lazy from ...rom.optical.base import retain_disc_sources
lazy from ...types.exceptions import FRITException
lazy from ...types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROM, ROMPart
    from ...rom.optical.cue import CUETrack
    from ...types.info import InfoDict, InfoProp

# A data track located on the disc: its LBA and its user data.
type _LocatedTrack = tuple[int, CDUserData]

PLATFORM: Final = Platform.SEGA_DREAMCAST

_HARDWARE_IDENTIFIER: Final = b'SEGA SEGAKATANA '
_SYSTEM_ID_SIZE: Final = 0x100
_BOOT_TRACK: Final = 3
# MIL-CD discs are more specific than the other generic media formats.
_MIL_CD_PRIORITY: Final = PRIORITY_MEDIA - PRIORITY_STEP
# A first-session lead-out occupies 90 seconds, before the next lead-in.
_MIL_CD_SESSION_GAP: Final = 90 * 75

# Track types able to hold Mode 1 data.
_DATA_TRACK_TYPES: Final = frozenset((CUETrackType.MODE1_2048, CUETrackType.MODE1_2352))
_MIL_CD_DATA_TRACK_TYPES: Final = _DATA_TRACK_TYPES | frozenset((
    CUETrackType.MODE2_2048,
    CUETrackType.MODE2_2324,
    CUETrackType.MODE2_2336,
    CUETrackType.MODE2_2352,
))

# System ID layout from the IP0000.BIN description: the name, offset, and size of each field.
_SYSTEM_ID_FIELDS: Final = (
    ('hardware_identifier', 0, 0x10),
    ('maker_id', 0x10, 0x10),
    ('device_information', 0x20, 0x10),
    ('area_symbols', 0x30, 0x8),
    ('peripherals', 0x38, 0x8),
    ('product_number', 0x40, 0xa),
    ('version', 0x4a, 0x6),
    ('release_date', 0x50, 0x10),
    ('boot_file', 0x60, 0x10),
    ('producer', 0x70, 0x10),
    ('title', 0x80, 0x80),
)
_DISC_NUMBER: Final = re.compile(r'.*GD-ROM([0-9]+)/([0-9]+)')

# Constants from rc_hash_dreamcast(), rc_cd_find_file_sector(), and rc_hash_cd_file() in rcheevos
# (src/hash/rc_hash_disc.c and rc_hash_internal.h).
_RA_BOOT_FILE: Final = (0x60, 0x10)
_RA_MAX_SIZE: Final = 64 * 1024 * 1024
_RA_VOLUME_DESCRIPTOR_SECTOR: Final = 16
_RA_VOLUME_DESCRIPTOR_SIZE: Final = 0x100
_RA_RECORD_MARGIN: Final = 34
_RA_NO_BOOT_FILE: Final = 'Hashing failed: Boot executable not specified on IP.BIN'
_RA_NOT_FOUND: Final = 'Hashing failed: Could not locate boot executable'
_RA_UNREADABLE: Final = 'Hashing failed: Could not read boot executable'
_C_SPACE: Final = b' \t\n\v\f\r'
_READ_SIZE: Final = 0x10_0000

# Constants from detect_system() and detect_dc_game() in RetroArch (tasks/task_database_cue.c), and from
# lr_char_props and string_trim_whitespace_left() in libretro-common (string/stdstring.c).
_LIBRETRO_MAGIC: Final = (0x10, b'SEGA SEGAKATANA')
_LIBRETRO_SERIAL: Final = (0x50, 10)
_LIBRETRO_REGION: Final = 0x42
_LIBRETRO_SCAN_SIZE: Final = 0x5a
_LIBRETRO_SPACE: Final = b' \t\n\r'
_LIBRETRO_LEFT_SPACE: Final = b' \t\n\r\v\f'
_LIBRETRO_SPACES: Final = re.compile(rb'[ \t\n\r]+')
_LIBRETRO_UNPREFIXED_EXCEPTION: Final = b'MK-51053'


class NotDreamcastDisc(ValueError):
    '''Raised when a disc image does not have the structure needed to boot on a Dreamcast.'''
    __slots__ = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class _Disc:
    '''The boot structure of a Dreamcast disc.

       `boot_track` is the index of track 3 within `tracks`. `high_density_data` holds the data tracks of the
       high-density area, in order. `filesystem` is the filesystem of the high-density area, and
       `single_density_filesystem` that of track 1.'''
    tracks: tuple[CUETrack, ...]
    lbas: tuple[int, ...]
    boot_track: int
    boot_header: bytes
    high_density_data: tuple[_LocatedTrack, ...]
    filesystem: ISO9660Image | None
    single_density_filesystem: ISO9660Image | None
    system_id: frozendict[str, str]


def parse_system_id(data: bytes) -> frozendict[str, str]:
    '''Parse the system ID at the start of track 3.

       The layout follows the description of IP0000.BIN. Fields are returned as strings without the surrounding
       spaces and NUL bytes, under the names in `_SYSTEM_ID_FIELDS`, except for the area symbols, from which all
       spaces are removed, since each symbol has a fixed position within the field. Text is decoded as ASCII, with
       any other bytes kept as Latin-1 characters. Raises NotDreamcastDisc if the data is too short to hold a system
       ID, or does not start with the `SEGA SEGAKATANA ` hardware identifier.'''
    if len(data) < _SYSTEM_ID_SIZE or not data.startswith(_HARDWARE_IDENTIFIER):
        raise NotDreamcastDisc('Track 3 does not start with a SEGA SEGAKATANA system ID')

    fields = {name: data[offset:offset + size].decode('latin-1').strip('\0 ') for name, offset, size in _SYSTEM_ID_FIELDS}
    fields['area_symbols'] = fields['area_symbols'].replace(' ', '')

    return frozendict(fields)


def parse_device_information(value: str) -> tuple[int, int] | None:
    '''Parse the device information of a system ID into the disc number and the number of discs in the set.

       The documented form is a four-digit checksum followed by `GD-ROM<disc number>/<number of discs>`, such as
       `8B40 GD-ROM2/3`. The checksum is not verified. Returns None for values not ending in that form.'''
    match = _DISC_NUMBER.fullmatch(value)
    return None if match is None else (int(match[1]), int(match[2]))


def _filesystem(data: ROMPart, session_start: int = 0) -> ISO9660Image | None:
    '''The ISO 9660 filesystem of a session, or None if it has no readable one.'''
    try:
        return ISO9660Image(data, session_start=session_start)
    except ValueError:
        return None


def _analyze(source: DiscSource) -> _Disc:
    '''Check that a disc has the structure needed to boot on a Dreamcast, and parse that structure.

       Raises NotDreamcastDisc if it does not, or ValueError for malformed tracks.'''
    tracks = source.tracks
    boot_track = next((index for index, track in enumerate(tracks) if track.number == _BOOT_TRACK), None)

    if boot_track is None or source.lbas[boot_track] != HIGH_DENSITY_LBA or tracks[boot_track].track_type not in _DATA_TRACK_TYPES:
        raise NotDreamcastDisc('Track 3 is not a Mode 1 data track at the start of the high-density area')

    data_tracks = tuple((lba, track) for track, lba in zip(tracks, source.lbas, strict=True) if track.track_type in _DATA_TRACK_TYPES)
    high_density_data = tuple((lba, CDUserData(track)) for lba, track in data_tracks if lba >= HIGH_DENSITY_LBA)
    # This checks that the tracks are in order, so that track 3 is the first data track of the high-density area.
    high_density = LBAUserData(high_density_data, name='High-density area')
    user_data = high_density_data[0][1]
    user_data.seek(0)
    boot_header = user_data.read(_SYSTEM_ID_SIZE)
    system_id = parse_system_id(boot_header)
    first_lba, first = data_tracks[0]

    return _Disc(
        tracks=tracks,
        lbas=source.lbas,
        boot_track=boot_track,
        boot_header=boot_header,
        high_density_data=high_density_data,
        filesystem=_filesystem(high_density, HIGH_DENSITY_LBA * CD_USER_DATA_SIZE),
        single_density_filesystem=_filesystem(CDUserData(first)) if not first_lba and first.number == 1 else None,
        system_id=system_id,
    )


def _c_string(data: bytes) -> bytes:
    '''The bytes of a NUL-terminated C string.'''
    return data.split(b'\0', 1)[0]


def _ra_read(track: _LocatedTrack | None, sector: int, size: int) -> bytes:
    '''Read user data starting at a sector of the disc the way the default rc_cd_read_sector() of rcheevos does.

       Sectors before the track cannot be read, and reads end at the end of the track.'''
    if track is None or sector < track[0]:
        return b''

    lba, data = track
    data.seek((sector - lba) * CD_USER_DATA_SIZE)
    return data.read(size)


def _ra_scan(track: _LocatedTrack, sector: int, size: int, block_size: int, name: bytes, directory: bool) -> tuple[int, int] | None:
    '''Find a directory record the way rc_cd_find_next_file() and rc_cd_find_file_sector() in rcheevos do.

       The directory starts at `sector`, and further sectors are read as long as `size` covers them. Names are
       matched without regard to ASCII case. File names also match when they are followed by a version number.
       Returns the sector and size recorded for the first match.'''
    buffer = _ra_read(track, sector, CD_USER_DATA_SIZE)
    position = 0

    while buffer:
        # rcheevos reads into a zeroed buffer that keeps its size, so the end of a short read is not a record.
        buffer = buffer.ljust(CD_USER_DATA_SIZE, b'\0')

        if position >= CD_USER_DATA_SIZE - _RA_RECORD_MARGIN or not buffer[position]:
            if size <= block_size:
                break

            size -= block_size
            sector += 1
            buffer = _ra_read(track, sector, CD_USER_DATA_SIZE)
            position = 0
            continue

        record = position
        position += buffer[record]

        if position > CD_USER_DATA_SIZE:
            continue

        start = record + 33
        end = start + len(name)

        if buffer[start:end].lower() != name.lower():
            continue

        if buffer[record + 32] == len(name) or (not directory and buffer[end:end + 1] == b';'):
            return int.from_bytes(buffer[record + 2:record + 5], 'little'), int.from_bytes(buffer[record + 10:record + 14], 'little')

    return None


def _ra_find_file(track: _LocatedTrack, path: bytes) -> tuple[int, int] | None:
    '''Find a file the way rc_cd_find_file_sector() in rcheevos does, returning its sector and size.

       Only the track holding the primary volume descriptor is read, which must be at sector 16 of the track. One
       leading backslash is removed from the path, and the remaining backslash-separated components are looked up
       from the root directory. The size of the root directory is used for all directories.'''
    descriptor = _ra_read(track, track[0] + _RA_VOLUME_DESCRIPTOR_SECTOR, _RA_VOLUME_DESCRIPTOR_SIZE)

    if len(descriptor) < _RA_VOLUME_DESCRIPTOR_SIZE or not descriptor.startswith(b'\x01CD001'):
        return None

    block_size = int.from_bytes(descriptor[0x80:0x82], 'little')
    sector = int.from_bytes(descriptor[0x9e:0xa1], 'little')
    size = int.from_bytes(descriptor[0xa6:0xaa], 'little')
    *directories, name = path.removeprefix(b'\\').split(b'\\')

    for directory in directories:
        found = _ra_scan(track, sector, size, block_size, directory, True)

        if found is None:
            return None

        sector = found[0]

    return _ra_scan(track, sector, size, block_size, name, False)


def retroachievements_hash(boot_header: bytes, boot_track: _LocatedTrack, last_track: _LocatedTrack | None) -> str:
    '''Compute the RetroAchievements hash of a Dreamcast disc.

       `boot_header` is the system ID from the selected boot track, `boot_track` is its LBA and user data, and
       `last_track` is the LBA and user data of the last track of the disc, or None if that is not a data track.

       This replicates rc_hash_dreamcast() in rcheevos for GD-ROMs and MIL-CDs, with the default CD reader of
       rcheevos and one file per track: the MD5 of the 256-byte system ID, followed by the contents of the boot
       file. The name of the boot file is read from the system ID, up to the first whitespace character, and is
       looked up in the directories recorded in the boot track. Its contents are read as contiguous sectors from that track
       if they start there, and from the last track of the disc otherwise, limited to the size recorded in the
       directory, the end of that track, and 64 MiB.

       If rcheevos would fail to produce a hash, a message describing the failure is returned instead, matching
       the error rcheevos reports: `_RA_NO_BOOT_FILE` if the system ID names no boot file, `_RA_NOT_FOUND` if
       the boot file cannot be found, or `_RA_UNREADABLE` if its first sector cannot be read in full.'''
    offset, length = _RA_BOOT_FILE
    field = boot_header[offset:offset + length]
    end = next((index for index, character in enumerate(field) if character in _C_SPACE), length)

    if not end:
        return _RA_NO_BOOT_FILE

    found = _ra_find_file(boot_track, _c_string(field[:end]))

    if found is None or not found[0]:
        return _RA_NOT_FOUND

    sector, size = found
    track = boot_track if _ra_read(boot_track, sector, 1) else last_track

    if len(_ra_read(track, sector, CD_USER_DATA_SIZE)) < CD_USER_DATA_SIZE:
        return _RA_UNREADABLE

    assert track is not None
    lba, data = track
    data.seek((sector - lba) * CD_USER_DATA_SIZE)
    digest = hashlib.md5(boot_header[:_SYSTEM_ID_SIZE], usedforsecurity=False)
    remaining = min(size, _RA_MAX_SIZE)

    while remaining and (block := data.read(min(remaining, _READ_SIZE))):
        digest.update(block)
        remaining -= len(block)

    return digest.hexdigest()


def libretro_serial(data: bytes, name: str) -> str | None:
    '''Detect the serial number RetroArch's database scanner finds for a Dreamcast disc, including any disc suffix.

       `data` is the start of the first data track as stored in the disc image, and `name` is the name of the file
       it was read from, which selects the disc suffix as described for
       frit.core.rom.optical.base.libretro_disc_suffix(). This replicates detect_dc_game() in RetroArch, which is only
       used when detect_system() finds `SEGA SEGAKATANA` 16 bytes into the track. That is where the copy of the
       system ID in track 1 is located in tracks with full 2352-byte sectors, so None is returned for tracks with
       2048-byte sectors, which RetroArch identifies by CRC32 instead. Discs that RetroArch would identify as
       another system because of data matching an earlier entry in its list of magic numbers are not considered.

       The 10 bytes of the product number, at offset 0x50, are read as a C string, and the third area symbol is
       read from offset 0x42. None is returned if the product number starts with a NUL byte or a space. Otherwise,
       leading and trailing whitespace is removed, and each remaining run of whitespace is replaced by a hyphen.
       The result depends on how the product number starts:

       - For `T-`, product numbers with a single hyphen and more than 7 characters are reduced to their first 7
         characters, a hyphen, and their last 2 characters.
       - For `T` not followed by a hyphen, a hyphen is inserted after the `T`. If that leaves a single hyphen, the
         first 8 characters are used when there are at most 9, and otherwise the first 7 characters, a hyphen, and
         the last 3 characters. With more hyphens, the part before the last hyphen is followed by a
         hyphen and the last 2 characters.
       - For `HDR-`, product numbers with more hyphens lose the character before the last hyphen, and what
         follows that hyphen is replaced by the last 4 characters.
       - For `MK-`, product numbers of up to 8 characters lose that prefix and are limited to 5 characters, except
         for `MK-51053`, which is used as read, and for discs whose third area symbol is `E`, which keep the prefix
         and, if they have 8 characters, are followed by `-50`. Longer ones are reduced to their first 8
         characters, a hyphen, and their last 2 characters.
       - Any other product number is used as read, without a disc suffix.

       The disc suffix is appended in all but the last case.'''
    offset, magic = _LIBRETRO_MAGIC
    serial_offset, serial_size = _LIBRETRO_SERIAL

    if data[offset:offset + len(magic)] != magic or len(data) < _LIBRETRO_SCAN_SIZE:
        return None

    raw = _c_string(data[serial_offset:serial_offset + serial_size])

    if not raw or raw.startswith(b' '):
        return None

    raw = _LIBRETRO_SPACES.sub(b'-', raw.rstrip(_LIBRETRO_SPACE).lstrip(_LIBRETRO_LEFT_SPACE))
    length = len(raw)
    hyphens = raw.count(b'-')

    if raw.startswith(b'T-'):
        serial = raw if hyphens >= 2 or length <= 7 else raw[:7] + b'-' + raw[-2:]
    elif raw.startswith(b'T'):
        prefixed = b'T-' + raw[1:]

        if prefixed.count(b'-') >= 2:
            serial = prefixed[:prefixed.rindex(b'-')] + b'-' + prefixed[-2:]
        elif len(prefixed) <= 9:
            serial = prefixed[:8]
        else:
            serial = prefixed[:7] + b'-' + prefixed[-3:]
    elif raw.startswith(b'HDR-'):
        serial = raw[:raw.rindex(b'-') - 1] + b'-' + raw[-4:] if hyphens >= 2 else raw
    elif raw.startswith(b'MK-'):
        if length > 8:
            serial = raw[:8] + b'-' + raw[-2:]
        elif raw == _LIBRETRO_UNPREFIXED_EXCEPTION:
            serial = raw
        elif data[_LIBRETRO_REGION] == ord('E'):
            serial = raw + b'-50' if length == 8 else raw
        else:
            serial = raw[3:8]
    else:
        return raw.decode('latin-1')

    return serial.decode('latin-1') + libretro_disc_suffix(name)


class RADreamcastHash(
    DeferredHash,
    name='Custom (MD5 of system ID and boot file)',
):
    '''Deferred hash implementing the RetroAchievements hash for Dreamcast discs.

       See retroachievements_hash() for details.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, (DreamcastDisc, MILCDDisc)):
            raise TypeError('RADreamcastHash can only hash Dreamcast disc images')

        self.__value = rom._retroachievements_hash

    @property
    def value(self: Self) -> str:
        return self.__value


class LibRetroDreamcastSerial(
    DeferredHash,
    name='Disc serial number, or CRC32 of the primary data track',
):
    '''Deferred hash for the libretro playlist ID of a Dreamcast disc.

       This is `<serial>|serial` when libretro_serial() detects a serial number. Otherwise, it is the CRC32 of the
       primary data track as described for frit.core.rom.optical.base.LibRetroSerial. Unlike that class, the disc
       suffix is not appended to every serial number, as RetroArch omits it for some product numbers.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, DreamcastDisc):
            raise TypeError('LibRetroDreamcastSerial can only hash Dreamcast disc images')

        serial = rom._libretro_full_serial

        if serial is not None:
            self.__value = f'{serial}|serial'
            return

        # DreamcastDisc reports no serial number to LibRetroSerial, so it falls back to the CRC32.
        fallback = LibRetroSerial()
        fallback.update(rom)
        self.__value = fallback.value

    @property
    def value(self: Self) -> str:
        return self.__value


class _DreamcastSystemIDBase(OpticalROM, meta=_OpticalROMMeta, base=True):
    '''Shared system ID metadata properties for Dreamcast GD-ROM and MIL-CD formats.'''
    __slots__ = ()

    @property
    def _system_id_fields(self: Self) -> frozendict[str, str]:
        raise NotImplementedError

    @property
    def serial(self: Self) -> str | None:
        '''The product number from the system ID, or None if it is empty.'''
        return self._system_id_fields['product_number'] or None

    @property
    def version(self: Self) -> str | None:
        '''The product version from the system ID, such as `V1.000`, or None if it is empty.'''
        return self._system_id_fields['version'] or None

    @property
    def area_symbols(self: Self) -> str:
        '''The area symbols of the regions the system ID declares compatibility with, such as `JUE`.'''
        return self._system_id_fields['area_symbols']

    @property
    def boot_file(self: Self) -> str | None:
        '''The name of the boot file from the system ID, such as `1ST_READ.BIN`, or None if it is empty.'''
        return self._system_id_fields['boot_file'] or None

    @property
    def disc_number(self: Self) -> tuple[int, int] | None:
        '''The disc number and number of discs in the set, as for parse_device_information().'''
        return parse_device_information(self._system_id_fields['device_information'])

    @property
    def system_id(self: Self) -> frozendict[str, str]:
        '''The parsed system ID, as for parse_system_id().'''
        return self._system_id_fields

    @property
    def info(self: Self) -> InfoDict:
        disc_number = self.disc_number

        # Mappings are invariant in their key type, so this is not recognized as frozendict[str | int, InfoProp].
        return super().info | {
            'version': self.version,
            'area_symbols': self.area_symbols,
            'disc_number': None if disc_number is None else disc_number[0],
            'disc_count': None if disc_number is None else disc_number[1],
            'boot_file': self.boot_file,
            'system_id': cast('InfoProp', self.system_id),
        }


class DreamcastDisc(
    _DreamcastSystemIDBase,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for Dreamcast disc images.

       In addition to the parts required by OpticalROM, `track03` is the ISO 9660 filesystem of the high-density
       area if it has a readable one, `track01` is the ISO 9660 filesystem of track 1 if it has a readable one, and
       the other tracks, as well as those two tracks when they have no readable filesystem, are the raw track data.
       The `data` part is the data of the files making up the image, joined in the order they are used, and is also
       the data hashed by the standard hashes.

       Raises frit.core.types.format.InvalidFormat if the image is not a bootable Dreamcast disc.'''
    __slots__ = (
        '__disc',
        '__source',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            with retain_opened_file(open_file(path, skip_container_formats=skip_container_formats)) as opened:
                self.__source = self._load(opened)
                self._disc_source = self.__source

                with retain_disc_sources(self.__source):
                    self.__disc = _analyze(self.__source)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a Dreamcast disc image: {exc}') from exc

        self._parts['raw'] = self.__source.raw

        if self.__source.separate_files:
            for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)

        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')
        filesystems = {1: self.__disc.single_density_filesystem, _BOOT_TRACK: self.__disc.filesystem}
        self._parts.update((f'fs{index}', fs) for index, fs in enumerate(fs for fs in filesystems.values() if fs is not None))

        for track in self.__disc.tracks:
            filesystem = filesystems.get(track.number)
            self._parts[f'track{track.number:02}'] = track if filesystem is None else filesystem

    @classmethod
    def _load(cls: type[DreamcastDisc], file: FileObjectInfo) -> DiscSource:
        '''Load the tracks of a disc image from a file opened by frit.core.file.open_file().

           Raises ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a disc
           image in the format of the class.'''
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[DreamcastDisc],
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
                    _analyze(cls._load(opened))
            else:
                _analyze(cls._load(file))
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError):
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if base_match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    def _region(self: Self, selected: Callable[[int], bool]) -> tuple[ROMPart, ...]:
        '''The parts of the tracks whose LBA is selected.'''
        located = zip(self.__disc.tracks, self.__disc.lbas, strict=True)
        return tuple(self._parts[f'track{track.number:02}'] for track, lba in located if selected(lba))

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def _retroachievements_hash(self: Self) -> str:
        '''The RetroAchievements hash of the disc, as for retroachievements_hash().'''
        disc = self.__disc
        last = disc.high_density_data[-1]

        return retroachievements_hash(disc.boot_header, disc.high_density_data[0], last if last[0] == disc.lbas[-1] else None)

    @property
    def _libretro_serial(self: Self) -> str | None:
        # LibRetroDreamcastSerial handles serial numbers itself, and only uses LibRetroSerial for the CRC32 fallback.
        return None

    @property
    def _libretro_full_serial(self: Self) -> str | None:
        '''The serial number RetroArch detects for the disc, as for libretro_serial().'''
        # RetroArch reads the first track that is not an audio track. Track 3 is never an audio track.
        track = next(track for track in self.__disc.tracks if track.track_type is not CUETrackType.AUDIO)
        track.seek(0)
        return libretro_serial(track.read(_LIBRETRO_SCAN_SIZE), self.__source.libretro_source)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart:
        # RetroArch uses the largest data track, preferring the earliest of equally large tracks.
        data = [track for track in self.__disc.tracks if track.track_type is not CUETrackType.AUDIO]
        return max(data, key=lambda track: track.size)

    @property
    def filesystem(self: Self) -> ISO9660Image | None:
        '''The ISO 9660 filesystem of the high-density area, or None if it has no readable one.'''
        return self.__disc.filesystem

    @property
    def _system_id_fields(self: Self) -> frozendict[str, str]:
        return self.__disc.system_id

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        '''The tracks of the single-density area, as `single_density`, and of the high-density area, as `high_density`.'''
        return frozendict({
            'single_density': self._region(lambda lba: lba < HIGH_DENSITY_LBA),
            'high_density': self._region(lambda lba: lba >= HIGH_DENSITY_LBA),
        })


class DreamcastGDI(
    DreamcastDisc,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast Disc Image (GDI)',
    id='sega-dreamcast-gdi',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'dreamcast-gdi',
        'dc-gdi',
    }),
    file_extensions=frozenset({
        '.gdi',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.GD_ROM,
    ),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroDreamcastSerial,
    converter=optical_converter('gdi', 'sega-dreamcast', 'cdi', 'chd', 'cue', 'toc'),
):
    '''Dreamcast disc images in GDI format.

       GDI sheets are loaded as described for frit.core.rom.optical.base.load_gdi(). `file01` and onwards are the files
       named by the GDI sheet, in order of the tracks they hold.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[DreamcastGDI], file: FileObjectInfo) -> DiscSource:
        return load_gdi(file)


class DreamcastTOC(
    DreamcastDisc,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast Disc Image (cdrdao TOC)',
    id='sega-dreamcast-toc',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'dreamcast-toc',
        'dc-toc',
    }),
    file_extensions=frozenset({
        '.toc',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.GD_ROM,
    ),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[DreamcastTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class DreamcastCUE(
    DreamcastDisc,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast Disc Image (BIN/CUE)',
    id='sega-dreamcast-cue',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'dreamcast-cue',
        'dc-cue',
    }),
    file_extensions=frozenset({
        '.cue',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.GD_ROM,
    ),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroDreamcastSerial,
    converter=optical_converter('cue', 'sega-dreamcast', 'toc', 'cdi', 'chd', 'gdi'),
):
    '''Dreamcast disc images in BIN/CUE format.

       CUE sheets are loaded as described for frit.core.rom.optical.base.load_cue(), and must mark the start of the
       high-density area with a `REM HIGH-DENSITY AREA` remark, as described for frit.core.rom.optical.cue. `file01` and
       onwards are the files named by the CUE sheet, in the order they appear.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[DreamcastCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class DreamcastCHD(
    DreamcastDisc,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast Disc Image (CHD)',
    id='sega-dreamcast-chd',
    aliases=frozenset({
        'dreamcast-chd',
        'dc-chd',
    }),
    file_extensions=frozenset({
        '.chd',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.GD_ROM,
    ),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroDreamcastSerial,
    tuning=ROMTuning(chd=CHDTuning(hash_window_bytes=32 * 1024 * 1024, hunks_per_thread=32)),
    converter=optical_converter('chd-cd', 'sega-dreamcast', 'cdi', 'cue', 'toc', 'gdi', plugin_id='sega_dreamcast'),
):
    '''Dreamcast disc images in MAME CHD format, loaded as GD-ROMs as described for frit.core.rom.optical.base.load_chd().'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[DreamcastCHD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file, gd_rom=True, tuning=cls.META.tuning.chd)


class DreamcastCDI(
    DreamcastDisc,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast Disc Image (DiscJuggler CDI)',
    id='sega-dreamcast-cdi',
    aliases=frozenset({'dreamcast-cdi', 'dc-cdi'}),
    file_extensions=frozenset({'.cdi'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.GD_ROM,),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''DiscJuggler images with a Dreamcast GD-ROM track layout.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[DreamcastCDI], file: FileObjectInfo) -> DiscSource:
        return load_cdi(file, gd_rom=True)


DREAMCAST: Final = CompoundROMFormat(
    name='Sega Dreamcast Disc Image',
    id='sega-dreamcast',
    aliases=frozenset({
        'dreamcast',
        'dc',
    }),
    platform=PLATFORM,
    formats=(
        DreamcastGDI,
        DreamcastCUE,
        DreamcastTOC,
        DreamcastCHD,
        DreamcastCDI,
    ),
)


def _analyze_mil_cd(source: DiscSource) -> tuple[frozendict[str, str], ISO9660Image | None]:
    '''Validate a MIL-CD disc layout and parse its system ID and optional ISO 9660 filesystem.'''
    tracks = source.tracks
    if not tracks or tracks[-1].track_type not in _MIL_CD_DATA_TRACK_TYPES:
        raise NotDreamcastDisc('MIL-CD must end with a data track')

    gd_layout = source.lbas[2:3] == (HIGH_DENSITY_LBA,) and tracks[2].track_type in _DATA_TRACK_TYPES
    if source.gd_rom or gd_layout:
        raise NotDreamcastDisc('MIL-CD cannot have a GD-ROM track layout')

    if any(track.track_type is not CUETrackType.AUDIO for track in tracks[:-1]):
        previous = tracks[-2]
        gap = source.lbas[-1] - source.lbas[-2] - previous.size // previous.sector_size - tracks[-1].stored_pregap
        if gap < _MIL_CD_SESSION_GAP:
            raise NotDreamcastDisc('MIL-CD data tracks must be separated from the final data track by a session gap')

    data = CDUserData(tracks[-1])
    data.seek(0)
    system_id = parse_system_id(data.read(_SYSTEM_ID_SIZE))
    filesystem = _filesystem(data, source.lbas[-1] * CD_USER_DATA_SIZE)
    if filesystem is None and source.lbas[-1]:
        filesystem = _filesystem(data, 0)
    return system_id, filesystem


class MILCDDisc(_DreamcastSystemIDBase, meta=_OpticalROMMeta, base=True):
    '''Base class for Sega Dreamcast MIL-CD disc images.'''
    __slots__ = (
        '__filesystem',
        '__source',
        '__system_id',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            self.__source = self._load(open_file(path, skip_container_formats=skip_container_formats))
            self._disc_source = self.__source
            self.__system_id, self.__filesystem = _analyze_mil_cd(self.__source)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a MIL-CD disc image: {exc}') from exc

        self._parts['raw'] = self.__source.raw

        if self.__source.separate_files:
            for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)

        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')

        for track in self.__source.tracks[:-1]:
            self._parts[f'track{track.number:02}'] = track

        last = self.__source.tracks[-1]
        if self.__filesystem is not None:
            self._parts['fs0'] = self.__filesystem
            self._parts[f'track{last.number:02}'] = self.__filesystem
        else:
            self._parts[f'track{last.number:02}'] = last

    @classmethod
    def _load(cls: type[MILCDDisc], file: FileObjectInfo) -> DiscSource:
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[MILCDDisc],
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
                    _analyze_mil_cd(cls._load(opened))
            else:
                _analyze_mil_cd(cls._load(file))
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError):
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if base_match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _retroachievements_hash(self: Self) -> str:
        tracks = self.__source.tracks
        data = {
            track.number: (lba, CDUserData(track))
            for track, lba in zip(tracks, self.__source.lbas, strict=True)
            if track.track_type in _MIL_CD_DATA_TRACK_TYPES
        }
        first = next(iter(data.values()))
        preferred = data.get(3)
        last = data.get(tracks[-1].number)

        for boot in (first,) if preferred is None or preferred is first else (preferred, first):
            header = _ra_read(boot, boot[0], _SYSTEM_ID_SIZE)
            if len(header) == _SYSTEM_ID_SIZE and header.startswith(_HARDWARE_IDENTIFIER):
                return retroachievements_hash(header, boot, last)

        return ''

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def _system_id_fields(self: Self) -> frozendict[str, str]:
        return self.__system_id

    @property
    def filesystem(self: Self) -> ISO9660Image | None:
        '''The ISO 9660 filesystem of the data track, or None if it has no readable one.'''
        return self.__filesystem

    @property
    def media(self: Self) -> OpticalMedia:
        return OpticalMedia.CD

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({'whole_disc': tuple(self._parts[f'track{track.number:02}'] for track in self.__source.tracks)})


class MILCDTOC(
    MILCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast MIL-CD Disc Image (cdrdao TOC)',
    id='media-mil-cd-toc',
    file_extensions=frozenset({'.toc'}),
    priority=_MIL_CD_PRIORITY,
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MILCDTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


class MILCDCUE(
    MILCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast MIL-CD Disc Image (BIN/CUE)',
    id='media-mil-cd-cue',
    file_extensions=frozenset({'.cue'}),
    priority=_MIL_CD_PRIORITY,
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'media-mil-cd', 'nrg', 'toc', 'ccd', 'cdi', 'chd', 'iso', 'isz', 'mds'),
):
    '''Dreamcast MIL-CD disc images in BIN/CUE format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MILCDCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file)


class MILCDCCD(
    MILCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast MIL-CD Disc Image (CloneCD)',
    id='media-mil-cd-ccd',
    file_extensions=frozenset({'.ccd'}),
    priority=_MIL_CD_PRIORITY,
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Dreamcast MIL-CD disc images in CloneCD (CCD/IMG) format.

       Images are loaded as described for frit.core.rom.optical.base.load_ccd(). `file01` is the IMG file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MILCDCCD], file: FileObjectInfo) -> DiscSource:
        return load_ccd(file)


class MILCDMDS(
    MILCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast MIL-CD Disc Image (MDS/MDF)',
    id='media-mil-cd-mds',
    file_extensions=frozenset({'.mds'}),
    priority=_MIL_CD_PRIORITY,
    multi_file=True,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Dreamcast MIL-CD disc images in Alcohol 120% MDS/MDF format.

       Images are loaded as described for frit.core.rom.optical.base.load_mds(). `file01` is the MDF file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MILCDMDS], file: FileObjectInfo) -> DiscSource:
        return load_mds(file)


class MILCDNRG(
    MILCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast MIL-CD Disc Image (Nero NRG)',
    id='media-mil-cd-nrg',
    file_extensions=frozenset({'.nrg'}),
    priority=_MIL_CD_PRIORITY,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MILCDNRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file)


class MILCDCHD(
    MILCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast MIL-CD Disc Image (CHD)',
    id='media-mil-cd-chd',
    file_extensions=frozenset({'.chd'}),
    priority=_MIL_CD_PRIORITY,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('chd-cd', 'media-mil-cd', 'nrg', 'ccd', 'cdi', 'cue', 'toc', 'iso', 'isz', 'mds', plugin_id='sega_dreamcast'),
):
    '''Dreamcast MIL-CD disc images in CD-style CHD format (`chdman createcd`).'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MILCDCHD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


class MILCDISO(
    MILCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast MIL-CD Disc Image (ISO)',
    id='media-mil-cd-iso',
    file_extensions=frozenset({'.iso'}),
    priority=_MIL_CD_PRIORITY,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('iso', 'media-mil-cd', 'nrg', 'ccd', 'cdi', 'chd', 'cue', 'toc', 'mds', 'isz'),
):
    '''Dreamcast MIL-CD disc images in ISO format with 2048-byte sectors.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MILCDISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)


class MILCDISZ(
    MILCDISO,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast MIL-CD Disc Image (ISZ)',
    id='media-mil-cd-isz',
    file_extensions=frozenset({'.isz'}),
    priority=_MIL_CD_PRIORITY,
    platform=PLATFORM,
    multi_file=True,
    media_types=(OpticalMedia.CD,),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroSerial,
):
    '''UltraISO compressed image of the corresponding disc.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MILCDISZ], file: FileObjectInfo) -> DiscSource:
        return load_isz(file, max_size=isz_capacity(cls.META.media))


class MILCDCDI(
    MILCDDisc,
    meta=_OpticalROMMeta,
    name='Sega Dreamcast MIL-CD Disc Image (DiscJuggler CDI)',
    id='media-mil-cd-cdi',
    file_extensions=frozenset({'.cdi'}),
    priority=_MIL_CD_PRIORITY,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RADreamcastHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Dreamcast MIL-CD disc images in DiscJuggler CDI format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[MILCDCDI], file: FileObjectInfo) -> DiscSource:
        return load_cdi(file)


MIL_CD: Final = CompoundROMFormat(
    name='Sega Dreamcast MIL-CD Disc Image',
    id='media-mil-cd',
    priority=PRIORITY_MEDIA,
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(
        MILCDCUE,
        MILCDTOC,
        MILCDCCD,
        MILCDMDS, MILCDNRG,
        MILCDCHD,
        MILCDISO,
        MILCDISZ,
        MILCDCDI,
    ),
)


#: The formats provided by this module.
FORMATS: Final = (
    MIL_CD,
    MILCDCCD,
    MILCDCDI,
    MILCDCHD,
    MILCDCUE,
    MILCDISO,
    MILCDISZ,
    MILCDMDS,
    MILCDNRG,
    MILCDTOC,
    DREAMCAST,
    DreamcastCDI,
    DreamcastCHD,
    DreamcastCUE,
    DreamcastGDI,
    DreamcastTOC,
)
