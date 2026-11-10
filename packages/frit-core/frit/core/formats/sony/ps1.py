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
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'collections.abc',
    'dataclasses',
    'frit.core.file',
    'frit.core.file.node',
    'frit.core.rom.base',
    'frit.core.rom.chd.cd',
    'frit.core.rom.chd.content',
    'frit.core.rom.cue',
    'frit.core.rom.hash',
    'frit.core.rom.iso9660',
    'frit.core.rom.optical',
    'frit.core.types.exceptions',
    'frit.core.types.format',
    'frit.core.types.frozen',
    'hashlib',
    'pathlib',
    're',
    'struct',
    'typing',
)

import hashlib
import re
import struct

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from ...file import open_file
from ...file.node import Archive
from ...rom.base import CompoundROMFormat, ROMFile, ROMFSDir, ROMFSFile
from ...rom.chd.cd import CHDCD
from ...rom.chd.content import open_chd
from ...rom.cue import CUESheet, CUETrackType
from ...rom.hash import DeferredHash
from ...rom.iso9660 import ISO9660File, ISO9660Image
from ...rom.optical import CDUserData, ConcatenatedROMPart, LibRetroSerial, OpticalMedia, OpticalROM, _OpticalROMMeta
from ...types.exceptions import FRITException
from ...types.format import FormatMatch, InvalidFormat
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROM, ROMPart
    from ...rom.cue import CUETrack
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

PLATFORM: Final = 'Sony PlayStation'

_SECTOR_SIZE: Final = 0x800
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

# CUE sheets larger than this are not parsed while detecting formats, so that large unrelated files are not read in full.
_MAX_CUE_SIZE: Final = 0x10_0000
_CHD_MAGIC: Final = b'MComprHD'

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


@dataclass(frozen=True, slots=True, kw_only=True)
class _Source:
    '''The files a disc image was loaded from.

       `files` maps the names of the files holding the track data to their data, in the order they are used, and
       `separate_files` indicates whether those are files separate from the one the image was loaded from.
       `libretro_source` is the name of the file RetroArch reads track 1 from.'''
    raw: ROMPart
    files: frozendict[str, ROBinary]
    separate_files: bool
    tracks: tuple[CUETrack, ...]
    libretro_source: str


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


def _analyze(tracks: Sequence[CUETrack]) -> _Disc:
    '''Check that a disc has the structure needed to boot on a PlayStation, and parse that structure.

       Raises NotPlayStationDisc if it does not, or ValueError for malformed filesystems.'''
    if not tracks or tracks[0].number != 1 or tracks[0].track_type not in _DATA_TRACK_TYPES:
        raise NotPlayStationDisc('Track 1 is not a Mode 2 data track')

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


class _SiblingFiles(Mapping[str, 'ROBinary']):
    '''Lazily opened files next to a CUE sheet, keyed by the names used in the sheet.

       Files are kept in the order they are first opened.'''
    __slots__ = ('__directory', '__files')

    def __init__(self: Self, directory: Path) -> None:
        self.__directory = directory
        self.__files: dict[str, ROBinary] = {}

    def __getitem__(self: Self, key: str) -> ROBinary:
        if key not in self.__files:
            try:
                self.__files[key] = open_file(self.__directory / key).file
            except (FRITException, OSError, ValueError) as exc:
                raise KeyError(key) from exc

        return self.__files[key]

    def __iter__(self: Self) -> Iterator[str]:
        return iter(self.__files)

    def __len__(self: Self) -> int:
        return len(self.__files)

    def path(self: Self, name: str) -> Path:
        return self.__directory / name


class PlayStationDisc(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for PlayStation disc images.

       In addition to the parts required by OpticalROM, `track01` is the ISO 9660 filesystem of track 1, and the
       other tracks are the raw track data. The `data` part is the data of the files making up the image, joined
       in the order they are used, and is also the data hashed by the standard hashes.

       Raises frit.core.types.format.InvalidFormat if the image is not a bootable PlayStation disc.'''
    __slots__ = (
        '__disc',
        '__source',
    )

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path)

        try:
            # The opened file backs the parts of the ROM, so it is not closed here.
            self.__source = self._load(open_file(path))

            self.__disc = _analyze(self.__source.tracks)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a PlayStation disc image: {exc}') from exc

        self._parts['raw'] = self.__source.raw

        if self.__source.separate_files:
            for index, (name, stream) in enumerate(self.__source.files.items(), 1):
                self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)

        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')

        for track in self.__disc.tracks:
            self._parts[f'track{track.number:02}'] = self.__disc.filesystem if track.number == 1 else track

    @classmethod
    def _load(cls: type[PlayStationDisc], file: FileObjectInfo) -> _Source:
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
        **kwargs: Any,
    ) -> FormatMatch:
        base_match = super()._match_format(file)

        if base_match is FormatMatch.UNDETECTABLE:
            return base_match

        try:
            if isinstance(file, Path):
                with open_file(file) as opened:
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
    def _libretro_serial(self: Self) -> str | None:
        track = self.__disc.tracks[0]
        track.seek(0)
        return libretro_serial(track.read(_LIBRETRO_SCAN_SIZE))

    @property
    def _libretro_source(self: Self) -> str:
        return self.__source.libretro_source

    @property
    def _libretro_crc_data(self: Self) -> ROMPart:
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


class PlayStationCUE(
    PlayStationDisc,
    meta=_OpticalROMMeta,
    name='Sony PlayStation Disc Image (BIN/CUE)',
    id='sony-playstation-1-cue',
    aliases=frozenset({
        'sony-ps1-cue',
        'sony-psx-cue',
    }),
    file_extensions=frozenset({
        '.cue',
    }),
    platform=PLATFORM,
    media_types=frozenset({
        OpticalMedia.CD,
    }),
    ra_hash=RAPlayStationHash,
    lr_crc=LibRetroSerial,
):
    '''PlayStation disc images in BIN/CUE format.

       The files named by the CUE sheet are found relative to the directory containing it, including within the
       same archive when the CUE sheet is an archive member. The CUE sheet is read as UTF-8, or as Latin-1 if it is
       not valid UTF-8. `file01` and onwards are the files named by the CUE sheet, in the order they appear.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStationCUE], file: FileObjectInfo) -> _Source:
        size = file.file.seek(0, 2)

        if size > _MAX_CUE_SIZE:
            raise NotPlayStationDisc('File is too large to be a CUE sheet')

        if isinstance(file.node, Archive) and file.node.default_member is not None:
            directory = file.node.path / Path(file.node.default_member).parent
        else:
            directory = file.path.parent

        files = _SiblingFiles(directory)

        try:
            file.file.seek(0)
            sheet = CUESheet(file.file, files=files, name=file.path.name)
        except UnicodeDecodeError:
            file.file.seek(0)
            sheet = CUESheet(file.file, files=files, name=file.path.name, encoding='latin-1')

        file.file.seek(0)

        return _Source(
            raw=ROMFile(file=file.unpatched_file, name=file.path.name),
            files=frozendict(files),
            separate_files=True,
            tracks=sheet.tracks,
            libretro_source=str(files.path(sheet.tracks[0].file_name)),
        )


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
    media_types=frozenset({
        OpticalMedia.CD,
    }),
    ra_hash=RAPlayStationHash,
    lr_crc=LibRetroSerial,
):
    '''PlayStation disc images in MAME CHD format, as created by `chdman createcd`.

       CHD files with a parent CHD are not supported. The `data` part is the track data as `chdman extractcd`
       would write it, with one BIN file per track.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PlayStationCHD], file: FileObjectInfo) -> _Source:
        file.file.seek(0)

        if file.file.read(len(_CHD_MAGIC)) != _CHD_MAGIC:
            raise NotPlayStationDisc('File is not a CHD file')

        file.file.seek(0)
        view = open_chd(file.file, name=file.path.name)

        if not isinstance(view, CHDCD):
            raise NotPlayStationDisc('CHD file does not contain a CD')

        return _Source(
            raw=ROMFile(file=file.unpatched_file, name=file.path.name),
            files=frozendict(view.files),
            separate_files=False,
            tracks=view.tracks,
            libretro_source=str(file.path),
        )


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
        PlayStationCHD,
    ),
)
