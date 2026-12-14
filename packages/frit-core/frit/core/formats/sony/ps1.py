# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Sony PlayStation (PS1/PSX) disc images.

   A disc is recognized when it has the structure the PlayStation BIOS needs to boot it, as described in the
   `CDROM File Formats` and `CDROM Disk Format` chapters of psx-spx (https://psx-spx.consoledev.net/):

   - Track 1 is a Mode 2 (CD-ROM XA) data track. Other tracks are not used to boot, and may be of any type.
   - Track 1 holds an ISO 9660 filesystem.
   - The root directory holds a SYSTEM.CNF file whose BOOT entry names a PS-X EXE executable, or, if there is
     no SYSTEM.CNF file, a PS-X EXE executable named PSX.EXE.

   File and directory names are matched without regard to case, as the BIOS does. The license string and logo in
   the system area are not required, since they are not needed to boot on all consoles and homebrew discs often
   lack them.

   Discs are supported in TOC, CUE, CCD, MDS, NRG, CHD, CBN, ECM, ISO, raw, and PBP images. PlayStation sound rips in the
   PSF format are also supported.
'''

import re
import struct

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import zlib

lazy from itertools import takewhile
lazy from pathlib import Path

from ._pbp import LibRetroPBP
from .._helpers.retroarch import LibRetroBareImage
from .._helpers.sound import PSFHeader, SoundRip
from .._platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMConverter, ROMFile, ROMFSDir, ROMFSFile, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import DeferredHash, LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.optical.base import (
    OPTICAL_MEDIA_TYPES,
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
    load_iso,
    load_mds,
    load_nrg,
    load_raw_cd,
    load_toc,
)
from ...rom.optical.convert import optical_converter
from ...rom.optical.cue import CUETrackType
from ...types.format import PRIORITY_MULTI_FILE
lazy from ._ciso import load_ciso_image
lazy from ._pbp import BlockImage, build_sfo, raw_part, read_at, sections, write_pbp_header
lazy from .._isz import isz_capacity, load_isz
lazy from ...file import open_file, retain_opened_file
lazy from ...file.expansion import check_expanded_size
lazy from ...rom.fs.iso9660 import ISO9660File, ISO9660Image
lazy from ...rom.optical.base import retain_disc_sources
lazy from ...rom.optical.chd._ecc import SYNC, regenerate_many
lazy from ...rom.optical.convert import edc32, open_output, track_stream
lazy from ...rom.optical.cue import CUETrack
lazy from ...rom.optical.ecm import read_ecm
lazy from ...types.exceptions import FRITException
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import file_size, stream_lock

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Sequence
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROM, ROMPart
    from ...rom.header.core import BaseHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

PLATFORM: Final = Platform.SONY_PLAYSTATION

_PBP_BLOCK: Final = struct.Struct('<IH26x')
_PBP_SECTOR_SIZE: Final = 2352
_PBP_BLOCK_SIZE: Final = 16 * _PBP_SECTOR_SIZE
_PS1_PBP_DATA_START: Final = 0x10_0000
_PS1_PBP_MAX_BLOCKS: Final = (_PS1_PBP_DATA_START - 0x4000) // _PBP_BLOCK.size
_XA_FORM1_SUBHEADER: Final = b'\x00\x00\x08\x00\x00\x00\x08\x00'
_SECTOR_SIZE: Final = 0x800
_CBN_EXTENSIONS: Final = frozenset({'.cbn', '.cbin'})
_EXE_MAGIC: Final = b'PS-X EXE'

# PS-X EXE header fields from 0x10 to 0x37, following the 8-byte ID and 8 zero bytes (psx-spx `CDROM File Formats`).
_EXE_HEADER: Final = struct.Struct('<16x10I')
_EXE_FIELDS: Final = (
    'initial_pc',
    'initial_gp',
    'load_address',
    'load_size',
    'data_address',
    'data_size',
    'bss_address',
    'bss_size',
    'stack_base',
    'stack_offset',
)
_EXE_MARKER_OFFSET: Final = 0x4c

# Track types able to hold a Mode 2 Form 1 filesystem.
_DATA_TRACK_TYPES: Final = frozenset((CUETrackType.MODE2_2048, CUETrackType.MODE2_2336, CUETrackType.MODE2_2352))

_BOOT_DEVICE: Final = re.compile(r'cdrom0?:', re.IGNORECASE)
_SERIAL_NAME: Final = re.compile(r'([A-Z]{4}).([0-9]{3})\.([0-9]{2})', re.IGNORECASE)

# Constants from rc_hash_psx() and rc_hash_cd_file() in rcheevos (src/hash/rc_hash_disc.c and rc_hash_internal.h).
_RA_MAX_SIZE: Final = 64 * 1024 * 1024
_RA_MAX_NAME: Final = 63
_RA_SYSTEM_CNF_SIZE: Final = _SECTOR_SIZE - 1
_RA_NOT_FOUND: Final = 'Hashing failed: could not locate primary executable'
_RA_UNREADABLE: Final = 'Hashing failed: could not read primary executable'

# Constants from detect_system() and detect_ps1_game() in RetroArch (tasks/task_database_cue.c).
_LIBRETRO_SCAN_SIZE: Final = 60_000
_LIBRETRO_LICENSE: Final = (0x24f8, b'Sony Computer ')
_LIBRETRO_PREFIXES: Final = frozenset((
    b'SCUS_', b'SLUS_', b'SLES_', b'SCED_', b'SLPS_', b'SLPM_', b'SCPS_', b'SLED_', b'SIPS_', b'ESPM_', b'SCES_', b'SLKA_', b'SCAJ_',
))
_LIBRETRO_ID_SIZE: Final = 50
_C_SPACE: Final = b' \t\n\v\f\r'


class NotPlayStationDisc(ValueError):
    '''Raised when a disc image does not have the structure needed to boot on a PlayStation.'''
    __slots__ = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class _Disc:
    '''The boot structure of a PlayStation disc.'''
    tracks: tuple[CUETrack, ...]
    filesystem: ISO9660Image
    user_data: CDUserData
    system_config: frozendict[str, str] | None
    executable_path: tuple[str, ...]
    executable_header: frozendict[str, InfoProp]


def parse_system_config(data: bytes) -> frozendict[str, str]:
    '''Parse the contents of a SYSTEM.CNF file into a mapping of entry names to values.

       Each line holds an entry name and a value separated by `=`. Surrounding whitespace is removed from both, and
       both are otherwise kept exactly as written, so values such as the hexadecimal TCB, EVENT, and STACK entries
       are not interpreted. Lines without `=` or with an empty name are ignored, as is anything from the first NUL
       byte onwards. When an entry name appears more than once, the first value is used.'''
    text = data.split(b'\0', 1)[0].decode('latin-1')
    entries: dict[str, str] = {}

    for line in text.splitlines():
        key, separator, value = line.partition('=')

        if separator and key.strip():
            entries.setdefault(key.strip(), value.strip())

    return frozendict(entries)


def parse_boot_path(value: str) -> tuple[str, ...]:
    '''Split the value of a SYSTEM.CNF BOOT entry into the path components of the executable it names.

       The value has the form `cdrom:\\path\\name.ext;version argument` (psx-spx `CDROM File Formats`). The
       `cdrom:` or `cdrom0:` device name, leading backslashes, the version number, and the argument are removed.
       Raises NotPlayStationDisc if no path remains or the path has an empty component.'''
    words = value.split(None, 1)
    path = words[0] if words else ''

    if (device := _BOOT_DEVICE.match(path)) is not None:
        path = path[device.end():]

    components = tuple(path.lstrip('\\').split(';', 1)[0].split('\\'))

    if not all(components):
        raise NotPlayStationDisc(f'Invalid boot executable path: {value!r}')

    return components


def parse_executable_header(data: bytes) -> frozendict[str, InfoProp]:
    '''Parse the header of a PS-X EXE executable.

       The header layout follows psx-spx `CDROM File Formats`. The addresses and sizes are returned as integers
       under the keys in `_EXE_FIELDS`, and the ASCII marker string as `marker`, with an empty string for the
       zero-filled marker of many homebrew executables. Raises NotPlayStationDisc if the data does not start with a
       complete header with the `PS-X EXE` ID.'''
    if len(data) < _SECTOR_SIZE or not data.startswith(_EXE_MAGIC):
        raise NotPlayStationDisc('Boot executable is not a PS-X EXE executable')

    values = _EXE_HEADER.unpack_from(data)
    marker = data[_EXE_MARKER_OFFSET:_SECTOR_SIZE].split(b'\0', 1)[0].decode('latin-1')

    return frozendict(dict(zip(_EXE_FIELDS, values, strict=True)) | {'marker': marker})


def _lookup(directory: ROMFSDir, components: Sequence[str]) -> ROMFSDir | ROMFSFile | None:
    '''Find a path within a directory, matching names without regard to ASCII case.'''
    node: ROMFSDir | ROMFSFile = directory

    for component in components:
        if not isinstance(node, ROMFSDir):
            return None

        wanted = component.upper()
        child = next((child for name, child in node.children.items() if name.upper() == wanted), None)

        if child is None:
            return None

        node = child

    return node


def _analyze(tracks: Sequence[CUETrack], data_track_types: frozenset[CUETrackType]) -> _Disc:
    '''Check that a disc has the structure needed to boot on a PlayStation, and parse that structure.

       Raises NotPlayStationDisc if it does not, or ValueError for malformed filesystems.'''
    if not tracks or tracks[0].number != 1 or tracks[0].track_type not in data_track_types:
        raise NotPlayStationDisc('Track 1 is not a supported data track')

    user_data = CDUserData(tracks[0])
    filesystem = ISO9660Image(user_data)
    config_file = _lookup(filesystem, ('SYSTEM.CNF',))

    if isinstance(config_file, ROMFSFile):
        config_file.seek(0)
        system_config: frozendict[str, str] | None = parse_system_config(config_file.read())
        assert system_config is not None
        boot = next((value for key, value in system_config.items() if key.upper() == 'BOOT'), None)

        if boot is None:
            raise NotPlayStationDisc('SYSTEM.CNF does not name a boot executable')

        path = parse_boot_path(boot)
    else:
        system_config = None
        path = ('PSX.EXE',)

    executable = _lookup(filesystem, path)

    if not isinstance(executable, ROMFSFile):
        raise NotPlayStationDisc(f'Boot executable {"\\".join(path)} not found')

    executable.seek(0)
    header = parse_executable_header(executable.read(_SECTOR_SIZE))

    return _Disc(
        tracks=tuple(tracks),
        filesystem=filesystem,
        user_data=user_data,
        system_config=system_config,
        executable_path=path,
        executable_header=header,
    )


def serial_from_executable(name: str) -> str | None:
    '''Derive the disc serial number from the name of a boot executable.

       Licensed discs name the boot executable after the serial number printed on the disc, with the hyphen
       replaced by an underscore and the last two digits moved into the extension, so `SLUS_007.12` is the boot
       executable of `SLUS-00712` (psx-spx `CDROM File Formats`). Any single character is accepted in place of
       the underscore, since some discs use another character, such as `SLUSP012.06` for `SLUS-01206`. Returns
       None for names not following that convention.

       The result is not necessarily the serial number printed on the disc. Re-releases may keep the boot
       executable of the original release, so the serial number of the original release is returned for them.'''
    match = _SERIAL_NAME.fullmatch(name)

    if match is None:
        return None

    return f'{match[1].upper()}-{match[2]}{match[3]}'


def _c_string(data: bytes | bytearray) -> bytes:
    '''The bytes of a NUL-terminated C string.'''
    return bytes(data.split(b'\0', 1)[0])


def _ra_find(filesystem: ISO9660Image, path: bytes) -> ISO9660File | None:
    '''Find a file the way rc_cd_find_file_sector() in rcheevos does.

       One leading backslash is removed, and the remaining backslash-separated components are matched without
       regard to ASCII case.'''
    components = path.removeprefix(b'\\').split(b'\\')
    node: ROMFSDir | ROMFSFile = filesystem

    for component in components:
        if not isinstance(node, ROMFSDir):
            return None

        wanted = component.lower()
        child = next((child for name, child in node.children.items() if name.encode('latin-1', 'replace').lower() == wanted), None)

        if child is None:
            return None

        node = child

    return node if isinstance(node, ISO9660File) else None


def _ra_boot_executable(filesystem: ISO9660Image, user_data: CDUserData) -> tuple[bytes, ISO9660File] | None:
    '''Find the primary executable the way rc_hash_psx() and rc_hash_find_playstation_executable() in rcheevos do.

       Only the start of the first sector of SYSTEM.CNF is read, and a BOOT entry is only recognized at the start of
       a line. If SYSTEM.CNF is missing, has no usable BOOT entry, or names an executable that cannot be found,
       PSX.EXE is used instead.'''
    config = _ra_find(filesystem, b'SYSTEM.CNF')

    if config is not None and config.extent_offset is not None:
        user_data.seek(config.extent_offset)
        buffer = _c_string(user_data.read(_RA_SYSTEM_CNF_SIZE))
        position = 0

        while position < len(buffer):
            if buffer.startswith(b'BOOT', position):
                position += 4

                while position < len(buffer) and buffer[position] in _C_SPACE:
                    position += 1

                if buffer.startswith(b'=', position):
                    position += 1

                    while position < len(buffer) and buffer[position] in _C_SPACE:
                        position += 1

                    if buffer.startswith(b'cdrom:', position):
                        position += 6

                    while buffer.startswith(b'\\', position):
                        position += 1

                    start = position

                    while position < len(buffer) and buffer[position] not in _C_SPACE and buffer[position] != 0x3b:
                        position += 1

                    name = buffer[start:position][:_RA_MAX_NAME]
                    found = _ra_find(filesystem, name)

                    if found is not None:
                        return name, found

                    break

            end = buffer.find(b'\n', position)

            if end < 0:
                break

            position = end + 1

    executable = _ra_find(filesystem, b'PSX.EXE')
    return None if executable is None else (b'PSX.EXE', executable)


def retroachievements_hash(filesystem: ISO9660Image, user_data: CDUserData) -> str:
    '''Compute the RetroAchievements hash of a PlayStation disc.

       This replicates rc_hash_psx() in rcheevos: the MD5 of the name of the primary executable, as written in
       SYSTEM.CNF, followed by the contents of the executable. The contents are read as contiguous sectors from the
       start of the executable. Their size is the size given in the PS-X EXE header plus the 2048 bytes of the
       header itself, or the size recorded in the directory if the executable has no `PS-X EX` ID, limited to 64
       MiB.

       If rcheevos would fail to produce a hash, a message describing the failure is returned instead, matching
       the error rcheevos reports: `_RA_NOT_FOUND` if the primary executable cannot be found, or `_RA_UNREADABLE`
       if its first sector cannot be read in full.'''
    found = _ra_boot_executable(filesystem, user_data)

    if found is None:
        return _RA_NOT_FOUND

    name, executable = found
    assert executable.extent_offset is not None
    user_data.seek(executable.extent_offset)
    first = user_data.read(_SECTOR_SIZE)

    if len(first) < _SECTOR_SIZE:
        return _RA_UNREADABLE

    size = executable.size

    if first.startswith(_EXE_MAGIC[:7]):
        size = int.from_bytes(first[0x1c:0x20], 'little') + _SECTOR_SIZE

    user_data.seek(executable.extent_offset)
    digest = hashlib.md5(name, usedforsecurity=False)
    digest.update(user_data.read(min(size, _RA_MAX_SIZE)))
    return digest.hexdigest()


def _libretro_boots_psx_exe(data: bytes, length: int) -> bool:
    '''Replicates ps1_boots_psx_exe() in RetroArch.'''
    window = data[:length]
    lower = window.lower()

    for match in re.finditer(re.escape(b'cdrom:'), lower):
        boot = match.end()

        while boot < length and data[boot] == 0x5c:
            boot += 1

        if boot + 7 <= length and lower[boot:boot + 7] == b'psx.exe':
            return True

    return b'PSX.EXE' in window and b'SYSTEM.CNF' not in window


def libretro_serial(data: bytes) -> str | None:
    '''Detect the serial number RetroArch's database scanner finds for a PlayStation disc, without any disc suffix.

       `data` is the start of track 1 as stored in the disc image, with full 2352-byte sectors. This replicates
       detect_ps1_game() in RetroArch, which scans the first 60000 bytes for strings starting with a known serial
       number prefix, such as `SLUS_`, and is only used when RetroArch's detect_system() identifies the disc by the
       license string in the system area. Returns None for discs RetroArch identifies by CRC32 instead, including
       discs booting from PSX.EXE.

       RetroArch copies each candidate string into a reused buffer, so bytes of earlier candidates remain after the
       end of shorter ones. This is replicated, since it affects the serial numbers produced from candidates near
       NUL bytes.'''
    offset, license = _LIBRETRO_LICENSE

    if data[offset:offset + len(license)] != license:
        return None

    length = min(len(data), _LIBRETRO_SCAN_SIZE)
    disc = bytearray(data[:length])

    if length < _LIBRETRO_SCAN_SIZE:
        disc.append(0)
    else:
        disc[-1] = 0

    if _libretro_boots_psx_exe(bytes(disc), length):
        return None

    game_id = bytearray(_LIBRETRO_ID_SIZE)

    for position in range(length):
        end = disc.find(0, position, position + _LIBRETRO_ID_SIZE - 1)
        count = (end if end >= 0 else position + _LIBRETRO_ID_SIZE - 1) - position
        game_id[:count] = disc[position:position + count]
        game_id[count] = 0
        game_id[12] = 0

        if game_id[0] in b'SE':
            if bytes(game_id[:5]) not in _LIBRETRO_PREFIXES:
                continue

            game_id[4] = 0x2d

            if game_id[8] == 0x2e:
                game_id[8:10] = game_id[9:11]
            elif game_id[7] == 0x2e:
                game_id[7:10] = game_id[8:11]
        elif game_id[:4] != b'LSP-':
            continue

        game_id[10] = 0
        return bytes(c for c in _c_string(game_id) if c not in _C_SPACE).decode('latin-1')

    return None


class RAPlayStationHash(
    DeferredHash,
    name='Custom (MD5 of primary executable name and contents)',
):
    '''Deferred hash implementing the RetroAchievements hash for PlayStation discs.

       See retroachievements_hash() for details.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, PlayStationDisc):
            raise TypeError('RAPlayStationHash can only hash PlayStation disc images')

        self.__value = retroachievements_hash(rom.filesystem, rom._user_data)

    @property
    def value(self: Self) -> str:
        return self.__value


class PlayStationDisc(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for PlayStation disc images.

       In addition to the parts required by OpticalROM, `track01` is the ISO 9660 filesystem of track 1, and the
       other tracks are the raw track data. The `data` part is the data of the files making up the image, joined
       in the order they are used.

       Raises frit.core.types.format.InvalidFormat if the image is not a bootable PlayStation disc.'''
    _data_track_types = _DATA_TRACK_TYPES

    __slots__ = (
        '__disc',
        '__source',
        '__sources',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            with retain_opened_file(open_file(path, skip_container_formats=skip_container_formats)) as opened:
                self.__sources = sources = self._load_sources(opened)
                self.__source = self._disc_source = sources[0]
                with retain_disc_sources(*sources):
                    discs = tuple(_analyze(source.tracks, self._data_track_types) for source in sources)
                    self.__disc = discs[0]
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a PlayStation disc image: {exc}') from exc

        self._parts['raw'] = self.__source.raw

        if self.__source.separate_files:
            for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)

        self._parts['data'] = ConcatenatedROMPart(tuple(stream for source in sources for stream in source.files.values()), name='ROM data')

        self._parts['fs0'] = self.__disc.filesystem
        for track in self.__disc.tracks:
            self._parts[f'track{track.number:02}'] = self.__disc.filesystem if track.number == 1 else track

        for index, (source, disc) in enumerate(zip(sources[1:], discs[1:], strict=True), 2):
            self._parts[f'disc{index:02}'] = ConcatenatedROMPart(tuple(source.files.values()), name=f'Disc {index}')
            self._parts[f'fs{index - 1}'] = disc.filesystem
            for track in disc.tracks:
                self._parts[f'disc{index:02}_track{track.number:02}'] = disc.filesystem if track.number == 1 else track

    @property
    def _hash_disc_sources(self: Self) -> tuple[DiscSource, ...]:
        return self.__sources

    @classmethod
    def _load_sources(cls: type[PlayStationDisc], file: FileObjectInfo) -> tuple[DiscSource, ...]:
        return (cls._load(file),)

    @classmethod
    def _load(cls: type[PlayStationDisc], file: FileObjectInfo) -> DiscSource:
        '''Load the tracks of a disc image from a file opened by frit.core.file.open_file().

           Raises ValueError, KeyError, NotImplementedError, OSError, or a FRITException if the file is not a disc
           image in the format of the class.'''
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[PlayStationDisc],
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
                    for source in cls._load_sources(opened):
                        _analyze(source.tracks, cls._data_track_types)
            else:
                for source in cls._load_sources(file):
                    _analyze(source.tracks, cls._data_track_types)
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
    def _libretro_serial(self: Self) -> str | None:
        track = self.__disc.tracks[0]
        track.seek(0)
        return libretro_serial(track.read(_LIBRETRO_SCAN_SIZE))

    @property
    def _libretro_source(self: Self) -> str:
        return self.__source.libretro_source

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        # RetroArch uses the largest data track, preferring the earliest of equally large tracks.
        data = [track for track in self.__disc.tracks if track.track_type is not CUETrackType.AUDIO]
        return max(data, key=lambda track: track.size)

    @property
    def filesystem(self: Self) -> ISO9660Image:
        '''The ISO 9660 filesystem of track 1.'''
        return self.__disc.filesystem

    @property
    def serial(self: Self) -> str | None:
        '''The disc serial number derived from the name of the boot executable, as for serial_from_executable().

           This may differ from the serial number printed on the disc, as described there.'''
        return serial_from_executable(self.__disc.executable_path[-1])

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({
            'whole_disc': tuple(self._parts[f'track{track.number:02}'] for track in self.__disc.tracks),
        })

    @property
    def boot_executable(self: Self) -> str:
        '''The path of the boot executable within the filesystem, as named in SYSTEM.CNF, without a version number.'''
        return '\\'.join(self.__disc.executable_path)

    @property
    def system_config(self: Self) -> frozendict[str, str] | None:
        '''The entries of the SYSTEM.CNF file, as parsed by parse_system_config(), or None if there is no SYSTEM.CNF.'''
        return self.__disc.system_config

    @property
    def executable_header(self: Self) -> frozendict[str, InfoProp]:
        '''The parsed header of the boot executable, as for parse_executable_header().'''
        return self.__disc.executable_header

    @property
    def info(self: Self) -> InfoDict:
        # Mappings are invariant in their key type, so these are not recognized as frozendict[str | int, InfoProp].
        return super().info | {
            'boot_executable': self.boot_executable,
            'system_config': cast('InfoProp', self.system_config),
            'executable_header': cast('InfoProp', self.executable_header),
        }


class PlayStationTOC(
    PlayStationDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation Disc Image (cdrdao TOC)',
    id='sony-playstation-1-toc',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'sony-ps1-toc',
        'sony-psx-toc',
    }),
    file_extensions=frozenset({
        '.toc',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAPlayStationHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Disc images described by a cdrdao TOC file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStationTOC], file: FileObjectInfo) -> DiscSource:
        return load_toc(file)


def _load_cbn_image(file: FileObjectInfo) -> BlockImage:
    return load_ciso_image(file, max_size=OPTICAL_MEDIA_TYPES[OpticalMedia.CD].max_size, cbn=True)


def _decode_cue_file(file: FileObjectInfo) -> ROBinary:
    if file.path.suffix.lower() in _CBN_EXTENSIONS:
        return _load_cbn_image(file)
    return file.file


class PlayStationCUE(
    PlayStationDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation Disc Image (BIN/CUE)',
    id='sony-playstation-1-cue',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'sony-ps1-cue',
        'sony-psx-cue',
    }),
    file_extensions=frozenset({
        '.cue',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAPlayStationHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('cue', 'sony-playstation-1', 'cbin', 'cue', 'nrg', 'toc', 'ccd', 'chd', 'ecm', 'iso', 'isz', 'mds', 'pbp'),
):
    '''PlayStation disc images in BIN/CUE format.

       The files named by the CUE sheet are found relative to the directory containing it, including within the
       same archive when the CUE sheet is an archive member. The CUE sheet is read as UTF-8, or as Latin-1 if it is
       not valid UTF-8. `file01` and onwards are the files named by the CUE sheet, in the order they appear.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStationCUE], file: FileObjectInfo) -> DiscSource:
        return load_cue(file, decode=_decode_cue_file)


class PlayStationCCD(
    PlayStationDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation Disc Image (CloneCD)',
    id='sony-playstation-1-ccd',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'sony-ps1-ccd',
        'sony-psx-ccd',
    }),
    file_extensions=frozenset({
        '.ccd',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAPlayStationHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''PlayStation disc images in CloneCD (CCD/IMG) format.

       Images are loaded as described for frit.core.rom.optical.base.load_ccd(). `file01` is the IMG file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStationCCD], file: FileObjectInfo) -> DiscSource:
        return load_ccd(file)


class PlayStationMDS(
    PlayStationDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation Disc Image (MDS/MDF)',
    id='sony-playstation-1-mds',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'sony-ps1-mds',
        'sony-psx-mds',
    }),
    file_extensions=frozenset({
        '.mds',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAPlayStationHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''PlayStation disc images in Alcohol 120% MDS/MDF format.

       Images are loaded as described for frit.core.rom.optical.base.load_mds(). `file01` is the MDF file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStationMDS], file: FileObjectInfo) -> DiscSource:
        return load_mds(file)


class PlayStationNRG(
    PlayStationDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation Disc Image (Nero NRG)',
    id='sony-playstation-1-nrg',
    aliases=frozenset({
        'sony-ps1-nrg',
        'sony-psx-nrg',
    }),
    file_extensions=frozenset({
        '.nrg',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAPlayStationHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''Nero Burning ROM CD disc images.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStationNRG], file: FileObjectInfo) -> DiscSource:
        return load_nrg(file)


class PlayStationCHD(
    PlayStationDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation Disc Image (CHD)',
    id='sony-playstation-1-chd',
    aliases=frozenset({
        'sony-ps1-chd',
        'sony-psx-chd',
    }),
    file_extensions=frozenset({
        '.chd',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAPlayStationHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter(
        'chd-cd', 'sony-playstation-1', 'cbin', 'nrg', 'ccd', 'cue', 'ecm', 'toc', 'iso', 'isz', 'mds', 'pbp', plugin_id='sony_ps1',
    ),
):
    '''PlayStation disc images in MAME CHD format, as created by `chdman createcd`.

       The `data` part is the track data as `chdman extractcd`
       would write it, with one BIN file per track.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStationCHD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


class PlayStationCBN(
    PlayStationDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation Disc Image (CBN)',
    id='sony-playstation-1-cbin',
    aliases=frozenset({'sony-ps1-cbin', 'sony-psx-cbin'}),
    file_extensions=_CBN_EXTENSIONS,
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAPlayStationHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''A descriptorless PlayStation disc compressed in CISO format with raw CD sectors.'''
    __slots__ = ()
    _data_track_types = frozenset((CUETrackType.MODE1_2352, CUETrackType.MODE2_2352))

    @classmethod
    def _load(cls: type[PlayStationCBN], file: FileObjectInfo) -> DiscSource:
        image = _load_cbn_image(file)
        header = image.read(16)
        if header[:12] != SYNC or header[15] not in (1, 2):
            raise ValueError('CBN image does not start with a raw CD data sector')
        name = file.path.name
        kind = CUETrackType.MODE1_2352 if header[15] == 1 else CUETrackType.MODE2_2352
        track = CUETrack(image, start=0, size=image.size, number=1, track_type=kind, file_name=name)
        return DiscSource(
            raw=raw_part(file), files=frozendict({name: image}), separate_files=False,
            tracks=(track,), libretro_source=str(file.path), lbas=(0,),
        )


class PlayStationECM(
    PlayStationDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation Disc Image (ECM)',
    id='sony-playstation-1-ecm',
    aliases=frozenset({'sony-ps1-ecm', 'sony-psx-ecm'}),
    file_extensions=frozenset({'.ecm'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAPlayStationHash,
    lr_crc=LibRetroDescriptorCRC,
):
    '''A single PlayStation data track encoded with Error Code Modeler v1.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStationECM], file: FileObjectInfo) -> DiscSource:
        decoded = read_ecm(file.file, max_size=OPTICAL_MEDIA_TYPES[OpticalMedia.CD].max_size)
        try:
            size = decoded.seek(0, 2)
            # The first ISO 9660 volume descriptor starts at logical sector 16.
            for kind, offset in (
                (CUETrackType.MODE2_2352, 0x18),
                (CUETrackType.MODE2_2336, 0x8),
                (CUETrackType.MODE2_2048, 0),
            ):
                width = kind.sector_size
                if size < 17 * width or size % width:
                    continue
                decoded.seek(16 * width)
                header = decoded.read(offset + 6)
                if kind is CUETrackType.MODE2_2352 and (header[:0xc] != SYNC or header[0xf] != 2):
                    continue
                if header[offset + 1:offset + 6] == b'CD001':
                    break
            else:
                raise ValueError('Decoded ECM image is not a PlayStation Mode 2 data track')

            name = file.path.name
            track = CUETrack(decoded, start=0, size=size, number=1, track_type=kind, file_name=name)
            return DiscSource(
                raw=ROMFile(file=file.unpatched_file, name=name),
                files=frozendict({name: decoded}),
                separate_files=False,
                tracks=(track,),
                libretro_source=str(file.path),
                lbas=(0,),
            )
        except BaseException:
            decoded.close()
            raise


class PlayStationISO(
    PlayStationDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation Disc Image (ISO)',
    id='sony-playstation-1-iso',
    aliases=frozenset({
        'sony-ps1-iso',
        'sony-psx-iso',
    }),
    file_extensions=frozenset({
        '.iso',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAPlayStationHash,
    lr_crc=LibRetroSerial,
    converter=optical_converter('iso', 'sony-playstation-1', 'cbin', 'nrg', 'ccd', 'chd', 'cue', 'ecm', 'toc', 'mds', 'pbp', 'isz'),
):
    '''PlayStation disc images in ISO format, holding only track 1 with 2048-byte sectors.

       Images are loaded as described for frit.core.rom.optical.base.load_iso(), with track 1 treated as a Mode 2 Form 1 data
       track. Other tracks, such as audio tracks, cannot be stored in ISO images. RetroArch identifies ISO images only
       by serial number, so the libretro ID is `Not Supported` when it detects none.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStationISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE2_2048)

    @property
    def _libretro_crc_data(self: Self) -> ROMPart | None:
        # RetroArch only identifies ISO images by serial number, and does not fall back to a CRC32 for them.
        return None


class PlayStationISZ(
    PlayStationISO,
    meta=_OpticalROMMeta,
    name='Sony PlayStation Disc Image (ISZ)',
    id='sony-playstation-1-isz',
    aliases=frozenset({
        'sony-ps1-isz',
        'sony-psx-isz',
    }),
    file_extensions=frozenset({'.isz'}),
    priority=PRIORITY_MULTI_FILE,
    platform=PLATFORM,
    multi_file=True,
    media_types=(
        OpticalMedia.CD,
    ),
    ra_hash=RAPlayStationHash,
    lr_crc=LibRetroSerial,
):
    '''UltraISO compressed image of the corresponding disc.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStationISZ], file: FileObjectInfo) -> DiscSource:
        return load_isz(file, max_size=isz_capacity(cls.META.media), mode2=True)


def _pbp_bcd(value: int) -> int:
    tens, ones = divmod(value, 16)
    if tens > 9 or ones > 9:
        raise ValueError('Invalid BCD in PBP table of contents')
    return tens * 10 + ones


def _pbp_frames(msf: bytes) -> int:
    minutes, seconds, frames = map(_pbp_bcd, msf)
    if seconds >= 60 or frames >= 75:
        raise ValueError('Invalid time in PBP table of contents')
    return (60 * minutes + seconds) * 75 + frames


def _inflate_pbp(data: bytes, size: int) -> bytes:
    # Popstation blocks use raw DEFLATE. Some writers use the zlib wrapper instead.
    for window in (-15, 15):
        decoder = zlib.decompressobj(window)
        try:
            decoded = decoder.decompress(data, size + 1)
        except zlib.error:
            continue
        if decoder.eof and len(decoded) == size:
            return decoded
    raise ValueError('Invalid compressed PlayStation PBP block')


def _pbp_disc(file: FileObjectInfo, disc: ROMFile) -> DiscSource:
    # PSISOIMG layout and TOC fields follow DuckStation's CDImagePBP.
    if read_at(disc, 0, 12) != b'PSISOIMG0000' or read_at(disc, 0x400, 4) == b'\0PGD':
        raise ValueError('Invalid or encrypted PlayStation PBP disc')

    toc = read_at(disc, 0x800, 30)
    if toc[2:23:10] != b'\xa0\xa1\xa2' or toc[7] != 1:
        raise ValueError('Invalid PlayStation PBP table of contents')
    track_count = _pbp_bcd(toc[17])
    if not track_count:
        raise ValueError('PlayStation PBP has no tracks')

    data_start, = struct.unpack('<I', read_at(disc, 0xbfc, 4))
    if not 0x4000 < data_start <= disc.size:
        raise ValueError('Invalid PlayStation PBP block table')

    table_size = min(32256, (data_start - 0x4000) // _PBP_BLOCK.size) * _PBP_BLOCK.size
    table = read_at(disc, 0x4000, table_size)
    blocks = []
    for offset, length in takewhile(lambda entry: entry[1] != 0, _PBP_BLOCK.iter_unpack(table)):
        if not 0 < length <= _PBP_BLOCK_SIZE or data_start + offset + length > disc.size:
            raise ValueError('Invalid PlayStation PBP block extent')
        blocks.append((data_start + offset, length))

    # The A2 entry may include the 150-sector lead-in. PSXPackager writes a file-relative
    # lead-out instead. The populated block count distinguishes the two conventions.
    leadout = _pbp_frames(toc[27:30])
    sectors = leadout - 150
    relative_toc = (leadout + 15) // 16 == len(blocks)
    if relative_toc:
        sectors = leadout
    if sectors <= 0 or (sectors + 15) // 16 != len(blocks):
        raise ValueError('PlayStation PBP lead-out does not match its block table')

    tracks_data = read_at(disc, 0x81e, track_count * 10)
    tracks = []
    for number in range(1, track_count + 1):
        entry = tracks_data[(number - 1) * 10:number * 10]
        if _pbp_bcd(entry[2]) != number:
            raise ValueError('Invalid PlayStation PBP track number')
        start = _pbp_frames(entry[7:10]) - 150
        pregap = start if relative_toc else _pbp_frames(entry[3:6]) - 150
        tracks.append((CUETrackType.AUDIO if entry[0] == 1 else CUETrackType.MODE2_2352, pregap, start))

    # A first-track pregap of 00:00:00 is the usual unstored lead-in.
    first_start = tracks[0][2]
    stored_pregap = first_start - max(0, min(tracks[0][1], first_start))
    size = sectors * _PBP_SECTOR_SIZE
    check_expanded_size(size)
    check_expanded_size(_PBP_BLOCK_SIZE)
    name = disc.name
    image = BlockImage.from_extents(disc, tuple(blocks), block_size=_PBP_BLOCK_SIZE, size=size, decode=_inflate_pbp, name=name)
    sectors_tracks = []
    lbas = []
    for index, (kind, pregap, start) in enumerate(tracks):
        end = tracks[index + 1][1] if index + 1 < track_count else sectors + stored_pregap
        if not 0 <= start - stored_pregap < end - stored_pregap <= sectors or (index and not 0 <= pregap <= start):
            raise ValueError('Invalid PlayStation PBP track extent')
        sectors_tracks.append(CUETrack(
            image, start=(start - stored_pregap) * _PBP_SECTOR_SIZE, size=(end - start) * _PBP_SECTOR_SIZE,
            number=index + 1, track_type=kind, file_name=name,
            stored_pregap=start - stored_pregap if index == 0 else start - pregap,
        ))
        lbas.append(start)

    return DiscSource(
        raw=raw_part(file), files=frozendict({name: image}), separate_files=False,
        tracks=tuple(sectors_tracks), libretro_source=str(file.path), lbas=tuple(lbas),
    )


def _encode_bcd(value: int) -> int:
    tens, ones = divmod(value, 10)
    return (tens << 4) | ones


def _encode_msf(frames: int) -> bytes:
    minutes, rem = divmod(frames, 4500)
    seconds, frame = divmod(rem, 75)
    return bytes(map(_encode_bcd, (minutes, seconds, frame)))


def _raw_ps1_sectors(track: CUETrack, first_lba: int) -> Iterator[bytes]:
    stream = track_stream(track)
    sector_size = track.sector_size
    stream.seek(0)
    while data := stream.read(16 * sector_size):
        if sector_size == _PBP_SECTOR_SIZE:
            yield data
            continue
        sectors = []
        for index in range(0, len(data), sector_size):
            sector = bytearray(_PBP_SECTOR_SIZE)
            sector[12:15] = _encode_msf(first_lba + index // sector_size + 150)
            sector[15] = 2
            if sector_size == 2336:
                # The stored sector body includes its XA subheaders, EDC, and any parity.
                sector[:0xc] = SYNC
                sector[0x10:] = data[index:index + 2336]
            else:
                sector[16:24] = _XA_FORM1_SUBHEADER
                sector[24:2072] = data[index:index + 2048]
                sector[2072:2076] = edc32(sector[16:2072]).to_bytes(4, 'little')
            sectors.append(sector)
        if sector_size == 2048:
            regenerate_many(sectors)
        yield b''.join(sectors)
        first_lba += len(sectors)


def _convert_ps1_pbp(rom: ROM, target: Path) -> None:
    assert isinstance(rom, PlayStationDisc)
    source = rom._conversion_source
    assert source is not None
    tracks, lbas = source.tracks, source.lbas
    toc_tracks: list[tuple[int, int, int, int]] = []
    gaps: list[int] = []
    end = 0

    for number, (track, lba) in enumerate(zip(tracks, lbas, strict=True), 1):
        if track.number != number or number > 99 or not track.size or track.size % track.sector_size:
            raise InvalidFormat('Track layout cannot be represented in a PlayStation PBP image')
        if track.track_type not in (CUETrackType.MODE2_2352, CUETrackType.MODE2_2336, CUETrackType.MODE2_2048, CUETrackType.AUDIO):
            raise InvalidFormat(f'Cannot store {track.track_type} track in a PlayStation PBP image')
        stored = track.stored_pregap
        if number == 1:
            if lba != stored:
                raise InvalidFormat('Track 1 image must start at LBA 0')
            gap = 0
            pregap = 0
        else:
            gap = lba - end - stored
            if gap < 0:
                raise InvalidFormat('Track layout cannot be represented in a PlayStation PBP image')
            pregap = end
        gaps.append(gap)
        toc_tracks.append((0x01 if track.track_type is CUETrackType.AUDIO else 0x41, number, pregap, lba))
        end = lba + track.size // track.sector_size

    if not 0 < end + 150 < 450000 or (end + 15) // 16 > _PS1_PBP_MAX_BLOCKS:
        raise InvalidFormat('Disc exceeds PlayStation PBP capacity')

    sfo_entries: dict[str, str | int] = {'CATEGORY': 'ME'}
    if rom.serial is not None:
        sfo_entries['DISC_ID'] = rom.serial.replace('-', '')
    sfo = build_sfo(sfo_entries)

    with open_output(target) as output:
        write_pbp_header(output, sfo)
        psar_start = output.tell()
        output.write(bytes(_PS1_PBP_DATA_START))

        header = bytearray(_PS1_PBP_DATA_START)
        header[:12] = b'PSISOIMG0000'
        struct.pack_into('<I', header, 0xbfc, _PS1_PBP_DATA_START)
        header[0x800:0x80a] = bytes((toc_tracks[0][0], 0, 0xa0, 0, 0, 0, 0, 1, 0, 0))
        header[0x80a:0x814] = bytes((toc_tracks[-1][0], 0, 0xa1, 0, 0, 0, 0, _encode_bcd(len(toc_tracks)), 0, 0))
        header[0x814:0x81e] = bytes((0x01, 0, 0xa2, 0, 0, 0, 0)) + _encode_msf(end + 150)
        for index, (kind, number, pregap, start) in enumerate(toc_tracks):
            offset = 0x81e + index * 10
            header[offset:offset + 10] = bytes((kind, 0, _encode_bcd(number))) + _encode_msf(pregap + 150) + b'\0' + _encode_msf(start + 150)

        buffer = bytearray()
        block_index = 0
        data_offset = 0

        def write_block(block: bytes) -> None:
            nonlocal block_index, data_offset
            encoder = zlib.compressobj(wbits=-15)
            compressed = encoder.compress(block) + encoder.flush()
            payload = compressed if len(compressed) < _PBP_BLOCK_SIZE else block
            struct.pack_into('<IH', header, 0x4000 + block_index * _PBP_BLOCK.size, data_offset, len(payload))
            output.write(payload)
            data_offset += len(payload)
            block_index += 1

        for track, lba, gap in zip(tracks, lbas, gaps, strict=True):
            if gap:
                buffer += bytes(gap * _PBP_SECTOR_SIZE)
            for chunk in _raw_ps1_sectors(track, lba - track.stored_pregap):
                buffer += chunk
                while len(buffer) >= _PBP_BLOCK_SIZE:
                    write_block(bytes(buffer[:_PBP_BLOCK_SIZE]))
                    del buffer[:_PBP_BLOCK_SIZE]

        if buffer:
            write_block(bytes(buffer).ljust(_PBP_BLOCK_SIZE, b'\0'))

        output.seek(psar_start)
        output.write(header)


class PlayStationPBP(
    PlayStationDisc, meta=_OpticalROMMeta, name='Sony PlayStation Disc Image (PBP)',
    id='sony-playstation-1-pbp', file_extensions=frozenset({'.pbp'}), platform=PLATFORM,
    media_types=(OpticalMedia.CD,), ra_hash=RAPlayStationHash, lr_crc=LibRetroPBP,
    converter=ROMConverter({
        f'sony-playstation-1-{source}': _convert_ps1_pbp for source in ('cbin', 'ccd', 'chd', 'cue', 'ecm', 'iso', 'isz', 'mds', 'nrg', 'toc')
    }),
):
    '''Unencrypted single-disc or multi-disc PlayStation PBP images.'''
    __slots__ = ()

    @classmethod
    def _load_sources(cls: type[PlayStationPBP], file: FileObjectInfo) -> tuple[DiscSource, ...]:
        psar = sections(file.file)[-1]
        if read_at(psar, 0, 16) == b'PSTITLEIMG000000':
            entries = struct.unpack('<5I', read_at(psar, 0x200, 20))
            starts = tuple(offset for offset in entries if offset)
            if not starts or entries[:len(starts)] != starts or starts[0] < 0x214 or starts[-1] >= psar.size:
                raise ValueError('Invalid or encrypted PlayStation PBP disc table')
            if any(start >= end for start, end in zip(starts, starts[1:])):
                raise ValueError('Invalid PlayStation PBP disc order')
        else:
            starts = (0,)

        return tuple(
            _pbp_disc(file, ROMFile(file=psar, name=f'Disc {index}', start=start, size=end - start))
            for index, (start, end) in enumerate(zip(starts, (*starts[1:], psar.size), strict=True), 1)
        )


class PlayStationRaw(
    PlayStationDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation Disc Image (Raw)',
    id='sony-playstation-1-raw',
    file_extensions=frozenset({'.bin', '.img', '.iso'}),
    platform=PLATFORM,
    media_types=(OpticalMedia.CD,),
    ra_hash=RAPlayStationHash,
    lr_crc=LibRetroBareImage,
):
    '''A descriptorless 2352-byte raw Mode 1 or Mode 2 disc image.'''
    __slots__ = ()
    _data_track_types = frozenset((CUETrackType.MODE1_2352, CUETrackType.MODE2_2352))

    @classmethod
    def _load(cls: type[PlayStationRaw], file: FileObjectInfo) -> DiscSource:
        return load_raw_cd(file)


PLAYSTATION: Final = CompoundROMFormat(
    name='Sony PlayStation Disc Image',
    id='sony-playstation-1',
    aliases=frozenset({
        'ps1',
        'psx',
        'sony-ps1',
        'sony-psx',
    }),
    platform=PLATFORM,
    formats=(
        PlayStationCUE,
        PlayStationTOC,
        PlayStationCCD,
        PlayStationMDS, PlayStationNRG,
        PlayStationCHD,
        PlayStationCBN,
        PlayStationECM,
        PlayStationISO,
        PlayStationISZ,
        PlayStationRaw,
        PlayStationPBP,
    ),
)


class PSF1Header(PSFHeader, name='PSF header', version=0x01):
    '''Sony PlayStation PSF Sound Rip header.'''
    __slots__ = ()


class PlayStationPSF(
    SoundRip,
    name='Sony PlayStation PSF Sound Rip',
    id='sony-playstation-1-psf',
    file_extensions=frozenset({'.minipsf', '.minipsf1', '.psf', '.psf1', '.psf1lib', '.psflib'}),
    platform=PLATFORM,
    headers=(PSF1Header,),
    file_size=FileSizeConstraint(minimum=0x10),
):
    '''Sony PlayStation PSF Sound Rip.'''
    __slots__ = ()


_PSEXE_HEADER_SIZE: Final = 0x800


def _psexe_marker(header: BaseHeader) -> str:
    return cast(bytes, header.fields['Marker']).split(b'\0', 1)[0].decode('ascii', errors='replace').strip()


def _psexe_payload_size(header: BaseHeader, file: ROBinary) -> int | None:
    payload_size = cast(int, header.fields['File Size'])
    with stream_lock(file):
        total = file_size(file)
    if _PSEXE_HEADER_SIZE + payload_size > total:
        return None
    return payload_size


def _valid_psexe_size(size: int | None) -> ValidationStatus:
    if size is None:
        return (False, 'PS-X EXE declared payload size exceeds file size')
    return (True, '')


class PlayStationEXEHeader(
    FixedHeader,
    name='PlayStation PS-X EXE header',
    regex=re.compile(rb'PS-X EXE.{2040}', re.DOTALL),
    fields=(
        HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=8),
        HeaderFieldMeta(name='Reserved 1', type=FieldType.FIXED_STRING, size=8),
        HeaderFieldMeta(name='Initial PC', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Initial GP', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Destination Address', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='File Size', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Data Start', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Data Size', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Memfill Start', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Memfill Size', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Initial SP Base', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Initial SP Offset', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Reserved 2', type=FieldType.FIXED_STRING, size=20),
        HeaderFieldMeta(name='Marker', type=FieldType.FIXED_STRING, size=_PSEXE_HEADER_SIZE - 0x4c),
    ),
    data=(
        HeaderDataMeta(name='Initial PC', type=int),
        HeaderDataMeta(name='Initial GP', type=int),
        HeaderDataMeta(name='Destination Address', type=int),
        HeaderDataMeta(name='File Size', parser=_psexe_payload_size, validator=_valid_psexe_size, must_validate=True),
        HeaderDataMeta(name='Memfill Start', type=int),
        HeaderDataMeta(name='Memfill Size', type=int),
        HeaderDataMeta(name='Initial SP Base', type=int),
        HeaderDataMeta(name='Initial SP Offset', type=int),
        HeaderDataMeta(name='Marker', parser=_psexe_marker),
    ),
):
    '''2,048-byte header of a Sony PlayStation PS-X EXE executable.'''
    __slots__ = ()


class PlayStationEXE(
    FlatROM,
    name='Sony PlayStation Executable (PS-X EXE)',
    id='sony-playstation-1-exe',
    file_extensions=frozenset({'.exe', '.ps-exe', '.psexe'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=_PSEXE_HEADER_SIZE),
    headers=(PlayStationEXEHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A standalone Sony PlayStation executable in PS-X EXE format.'''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    PLAYSTATION,
    PlayStationCBN,
    PlayStationCCD,
    PlayStationCHD,
    PlayStationCUE,
    PlayStationECM,
    PlayStationEXE,
    PlayStationISO,
    PlayStationISZ,
    PlayStationMDS,
    PlayStationNRG,
    PlayStationPBP,
    PlayStationPSF,
    PlayStationRaw,
    PlayStationTOC,
)
