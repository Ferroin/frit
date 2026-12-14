# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Nintendo GameCube Game Disc images.

   GameCube Game Discs hold a single data area of 2048-byte sectors, which ISO images store as is. The layouts used
   here follow the disc header, BI2, apploader, and DOL descriptions in Yet Another GameCube Documentation
   (https://www.gc-forever.com/yagcd/chap13.html), with the BI2 region codes as used by Dolphin
   (Source/Core/DiscIO/Enums.h). A disc is recognized by the magic word 0xC2339F3D at offset 0x1C of its header,
   and must hold its complete disc header, BI2, apploader header, and the header and segments of its boot DOL.
'''

import re
import struct

from dataclasses import dataclass
from enum import StrEnum, unique
from typing import TYPE_CHECKING, cast
lazy import hashlib

lazy from pathlib import Path

from ._fst import _DiscFilesystem
from .._platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMFile, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import DeferredHash, LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.exceptions import BadHeader
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.optical.base import LibRetroDescriptorCRC, OpticalMedia, OpticalROM, _OpticalROMMeta, libretro_disc_suffix
from ...rom.optical.convert import optical_converter
from ...types.format import PRIORITY_MULTI_FILE, FormatMatch, InvalidFormat
lazy from .._isz import isz_capacity, load_isz_image
lazy from ...file import open_file, retain_loaded_resources, retain_opened_file
lazy from ...rom.optical.gcwii import BlockStream, CISOFile, GCZFile, standard_disc_size
lazy from ...rom.optical.nkit import open_nkit, reject_nkit
lazy from ...rom.optical.rvz import RVZDiscType, open_image
lazy from ...rom.optical.tgc import open_tgc
lazy from ...types.exceptions import FRITException
lazy from ...util import file_size, preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROM, ROMPart
    from ...rom.header.core import BaseHeader
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

PLATFORM: Final = Platform.NINTENDO_GAMECUBE

GAMECUBE_MAGIC: Final = b'\xc2\x33\x9f\x3d'
_MAGIC_OFFSET: Final = 0x1c

# The disc header and BI2 occupy the first 0x2440 bytes of the disc, followed by the 0x20-byte apploader header.
_BOOT_SIZE: Final = 0x2440
_APPLOADER_HEADER_SIZE: Final = 0x20
_DOL_HEADER_SIZE: Final = 0xd8
_DOL_SEGMENTS: Final = 18

# Disc header layout: the game code, maker code, disc number, version, audio streaming flag, and stream buffer
# size, reserved bytes, the Wii and GameCube magic words, and the game name.
_DISC_HEADER: Final = struct.Struct('>4s2sBBBB14x4s4s992s')

# Layout from offset 0x400: the debug monitor offset and load address, reserved bytes, and the boot DOL offset,
# FST offset, FST size, and maximum FST size.
_BOOT_INFO: Final = struct.Struct('>LL24xLLLL')
_BOOT_INFO_OFFSET: Final = 0x400
_REGION_OFFSET: Final = 0x458

# Apploader header layout: the build date, reserved bytes, the entry point, size, and trailer size, and reserved bytes.
_APPLOADER_HEADER: Final = struct.Struct('>10s6xLLL4x')

# Constants from rc_hash_nintendo_disc_partition() in rcheevos (src/hash/rc_hash_disc.c).
_RA_MAX_HEADER_SIZE: Final = 0x10_0000

# Regions RetroArch's detect_gc_game() (tasks/task_database_cue.c) maps the fourth character of the game code to.
_LIBRETRO_REGIONS: Final = frozendict({
    'E': 'USA',
    'J': 'JPN',
    'P': 'EUR',
    'X': 'EUR',
    'Y': 'FAH',
    'D': 'NOE',
    'S': 'ESP',
    'F': 'FRA',
    'I': 'ITA',
    'H': 'HOL',
})


class NotGameCubeDisc(ValueError):
    '''Raised when a disc image does not have the structure of a GameCube disc.'''
    __slots__ = ()


@unique
class GameCubeRegion(StrEnum):
    '''Enumeration of the region codes of the BI2 of a GameCube disc.'''
    __slots__ = ()
    NTSC_J = 'NTSC-J'
    NTSC_U = 'NTSC-U'
    PAL = 'PAL'
    NTSC_K = 'NTSC-K'
    UNKNOWN = 'Unknown'


_REGIONS: Final = frozendict({
    0: GameCubeRegion.NTSC_J,
    1: GameCubeRegion.NTSC_U,
    2: GameCubeRegion.PAL,
    4: GameCubeRegion.NTSC_K,
})


@dataclass(frozen=True, slots=True, kw_only=True)
class _Disc:
    '''The structure of a GameCube disc.'''
    header: frozendict[str, InfoProp]
    region: GameCubeRegion
    apploader_size: int
    dol_segments: tuple[tuple[int, int], ...]


def _read_at(file: ROBinary, offset: int, size: int) -> bytes:
    '''Read exactly `size` bytes at an offset, raising NotGameCubeDisc if the file ends first.'''
    file.seek(offset)
    data = file.read(size)

    if len(data) != size:
        raise NotGameCubeDisc(f'Image ends before offset {offset + size:#x}')

    return data


def _decode_name(data: bytes, region: GameCubeRegion) -> str:
    '''Decode a NUL-terminated name, as Shift JIS for NTSC-J discs and Windows-1252 otherwise, as Dolphin does.'''
    encoding = 'shift_jis' if region is GameCubeRegion.NTSC_J else 'cp1252'
    return data.split(b'\0', 1)[0].decode(encoding, 'replace')


def parse_header(data: bytes) -> frozendict[str, InfoProp]:
    '''Parse the first 0x2440 bytes of a GameCube disc, holding the disc header and BI2.

       Returns the game code, maker code, disc number (counted from 0), version, audio streaming flag, stream buffer
       size, game name, debug monitor offset and load address, boot DOL offset, FST offset, FST size, maximum FST size,
       and the raw BI2 region code. The game code and maker code are decoded as Latin-1, keeping any NUL bytes.
       Raises NotGameCubeDisc if the data is too short or lacks the GameCube magic word.'''
    if len(data) < _BOOT_SIZE or data[_MAGIC_OFFSET:_MAGIC_OFFSET + 4] != GAMECUBE_MAGIC:
        raise NotGameCubeDisc('Image does not start with a GameCube disc header')

    code, maker, disc, version, streaming, buffer_size, _wii, _gc, name = _DISC_HEADER.unpack_from(data)
    monitor, load_address, dol, fst, fst_size, fst_max = _BOOT_INFO.unpack_from(data, _BOOT_INFO_OFFSET)
    region_code = int.from_bytes(data[_REGION_OFFSET:_REGION_OFFSET + 4], 'big')
    region = _REGIONS.get(region_code, GameCubeRegion.UNKNOWN)

    return frozendict({
        'game_code': code.decode('latin-1'),
        'maker_code': maker.decode('latin-1'),
        'disc_number': disc,
        'version': version,
        'audio_streaming': bool(streaming),
        'stream_buffer_size': buffer_size,
        'game_name': _decode_name(name, region),
        'debug_monitor_offset': monitor,
        'debug_load_address': load_address,
        'dol_offset': dol,
        'fst_offset': fst,
        'fst_size': fst_size,
        'max_fst_size': fst_max,
        'region_code': region_code,
    })


def parse_dol_header(data: bytes) -> tuple[tuple[int, int], ...]:
    '''Parse the file offsets and sizes of the 7 text and 11 data segments from the start of a DOL header.'''
    offsets = struct.unpack_from(f'>{_DOL_SEGMENTS}L', data)
    sizes = struct.unpack_from(f'>{_DOL_SEGMENTS}L', data, 0x90)
    return tuple(zip(offsets, sizes, strict=True))


def _analyze(file: ROBinary) -> _Disc:
    '''Check that an image has the structure of a GameCube disc, and parse that structure.

       Raises NotGameCubeDisc if it does not.'''
    size = file.seek(0, 2)
    header = parse_header(_read_at(file, 0, min(size, _BOOT_SIZE)))
    date, _entry, body, trailer = _APPLOADER_HEADER.unpack(_read_at(file, _BOOT_SIZE, _APPLOADER_HEADER_SIZE))
    apploader_size = _APPLOADER_HEADER_SIZE + body + trailer

    if _BOOT_SIZE + apploader_size > size:
        raise NotGameCubeDisc('Apploader extends beyond the end of the image')

    dol = cast(int, header['dol_offset'])
    segments = parse_dol_header(_read_at(file, dol, _DOL_HEADER_SIZE))

    # Segments are checked at their offsets from the start of the disc, where rcheevos reads them.
    for offset, length in segments:
        if length and offset + length > size:
            raise NotGameCubeDisc('Boot DOL segment extends beyond the end of the image')

    region_code = cast(int, header['region_code'])

    return _Disc(
        header=header | {'apploader_date': date.split(b'\0', 1)[0].decode('latin-1')},
        region=_REGIONS.get(region_code, GameCubeRegion.UNKNOWN),
        apploader_size=apploader_size,
        dol_segments=segments,
    )


def retroachievements_hash(file: ROBinary, disc: _Disc) -> str:
    '''Compute the RetroAchievements hash of a GameCube disc image.

       This replicates rc_hash_gamecube() in rcheevos: the MD5 of the disc header, BI2, and apploader, limited to
       the first 1 MiB of the image, followed by each non-empty segment of the boot DOL in the order of the DOL
       header. As rcheevos does, the segments are read at their file offsets from the start of the disc, rather than
       from the start of the DOL as the console reads them. Images with data beyond their end, including those whose
       apploader size rcheevos would wrap to a smaller 32-bit value, are rejected by format detection, so the cases
       where rcheevos hashes stale buffer contents do not arise.'''
    header_size = min(_BOOT_SIZE + disc.apploader_size, _RA_MAX_HEADER_SIZE)
    with preserve_stream_position(file):
        file.seek(0)
        digest = hashlib.md5(file.read(header_size), usedforsecurity=False)

        for offset, length in disc.dol_segments:
            if not length:
                continue

            file.seek(offset)

            while length:
                chunk = file.read(min(length, 0x10_0000))
                digest.update(chunk)
                length -= len(chunk)

    return digest.hexdigest()


def libretro_serial(game_code: str, source: str) -> str | None:
    '''The serial number RetroArch's detect_gc_game() (tasks/task_database_cue.c) derives for a GameCube disc.

       This is `DL-DOL-`, the game code, the multi-disc suffix described for
       frit.core.rom.optical.base.libretro_disc_suffix() derived from `source`, a hyphen, and a region derived from the
       fourth character of the game code as in `_LIBRETRO_REGIONS`. None is returned when RetroArch detects no
       serial number: when the game code starts with a NUL byte or space, or its fourth character is not one of
       those regions. A game code with a NUL byte elsewhere also gives None, as RetroArch then reads an
       uninitialized byte as the region.'''
    if not game_code or game_code[0] == ' ' or '\0' in game_code or game_code[3] not in _LIBRETRO_REGIONS:
        return None

    return f'DL-DOL-{game_code}{libretro_disc_suffix(source)}-{_LIBRETRO_REGIONS[game_code[3]]}'


class RAGameCubeHash(
    DeferredHash,
    name='Custom (MD5 of disc header, apploader, and boot DOL)',
):
    '''Deferred hash implementing the RetroAchievements hash for GameCube discs.

       See retroachievements_hash() for details.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, GameCubeDisc):
            raise TypeError('RAGameCubeHash can only hash GameCube disc images')

        self.__value = retroachievements_hash(rom._file, rom._disc)

    @property
    def value(self: Self) -> str:
        return self.__value


class LibRetroGameCubeSerial(
    DeferredHash,
    name='Disc serial number',
):
    '''Deferred hash for the libretro playlist ID of a GameCube disc.

       RetroArch identifies GameCube discs only by the serial number described for libretro_serial(), recording the
       ID as `<serial>|serial`, with the multi-disc suffix inside the serial number. It does not fall back to a
       CRC32, so the value is `Not Supported` when it detects no serial number.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, GameCubeDisc):
            raise TypeError('LibRetroGameCubeSerial can only hash GameCube disc images')

        serial = libretro_serial(cast(str, rom.header['game_code']), str(rom.path))
        self.__value = 'Not Supported' if serial is None else f'{serial}|serial'

    @property
    def value(self: Self) -> str:
        return self.__value


class _GameCubeFilesystem(_DiscFilesystem):
    '''Read-only filesystem exposed by the GameCube disc's file table.'''
    __slots__ = ()

    FORMAT: ClassVar[str] = 'GameCubeFST'


class GameCubeDisc(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for GameCube disc images.

       In addition to the parts required by OpticalROM, `track01` is the data of the whole disc, as GameCube discs
       have no tracks. The `data` part is the same data. Standard hashes cover it when every block is available.

       Raises frit.core.types.format.InvalidFormat if the image is not a GameCube disc.'''
    __slots__ = (
        '__disc',
        '__file',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            opened = open_file(path, skip_container_formats=skip_container_formats)
            with retain_opened_file(opened):
                self.__file, files = self._load_files(opened)
                with retain_loaded_resources(self.__file, *(stream for _, stream in files), borrowed=(opened.file, opened.unpatched_file)):
                    self.__disc = _analyze(self.__file)
        except (FRITException, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a GameCube disc image: {exc}') from exc

        self._parts['raw'] = ROMFile(file=opened.unpatched_file, name=path.name)
        for index, (name, stream) in enumerate(files, 1):
            self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)
        self._parts['data'] = ROMFile(file=self.__file, name='ROM data')
        self._parts['track01'] = ROMFile(file=self.__file, name='Track 01')

        try:
            self._parts['fs0'] = _GameCubeFilesystem(
                self.__file, cast(int, self.header['fst_offset']), cast(int, self.header['fst_size']),
                file_shift=0, encoding='shift_jis',
            )
        except (OSError, ValueError):
            # A missing or unreadable FST does not prevent reading the other disc parts.
            pass

    @classmethod
    def _load(cls: type[GameCubeDisc], file: FileObjectInfo) -> ROBinary:
        '''Return the decoded disc data of an image opened by frit.core.file.open_file().

           Raises ValueError, NotImplementedError, OSError, or a FRITException if the file is not a disc image in the
           format of the class.'''
        raise NotImplementedError

    @classmethod
    def _load_files(cls: type[GameCubeDisc], file: FileObjectInfo) -> tuple[ROBinary, tuple[tuple[str, ROBinary], ...]]:
        return cls._load(file), ()

    @classmethod
    def _match_format(
        cls: type[GameCubeDisc],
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
        except (FRITException, NotImplementedError, OSError, ValueError):
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if base_match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def _whole_hash_data(self: Self) -> ROMPart | None:
        if isinstance(self.__file, BlockStream) and not self.__file.complete:
            return None
        return self._hash_data

    @property
    def _file(self: Self) -> ROBinary:
        return self.__file

    @property
    def _disc(self: Self) -> _Disc:
        return self.__disc

    @property
    def header(self: Self) -> frozendict[str, InfoProp]:
        '''The parsed disc header, as for parse_header(), with the build date of the apploader as `apploader_date`.'''
        return self.__disc.header

    @property
    def game_id(self: Self) -> str:
        '''The six-character game ID, made of the game code and maker code.'''
        return cast(str, self.__disc.header['game_code']) + cast(str, self.__disc.header['maker_code'])

    @property
    def serial(self: Self) -> str | None:
        '''The four-character game code, or None if it is not made of ASCII letters and digits.

           The serial number printed on the disc, such as `DOL-GALE-USA`, is derived from the game code, but its region
           suffix cannot be determined reliably from the disc data.'''
        code = cast(str, self.__disc.header['game_code'])
        return code if code.isascii() and code.isalnum() else None

    @property
    def region(self: Self) -> GameCubeRegion:
        '''The region of the disc, from the region code of the BI2.'''
        return self.__disc.region

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({
            'whole_disc': (self._parts['track01'],),
        })

    @property
    def info(self: Self) -> InfoDict:
        # Mappings are invariant in their key type, so this is not recognized as frozendict[str | int, InfoProp].
        return super().info | {
            'game_id': self.game_id,
            'region': self.region,
            'header': cast('InfoProp', self.header),
        }


class GameCubeISO(
    GameCubeDisc,
    meta=_OpticalROMMeta,
    name='Nintendo GameCube Game Disc Image (ISO)',
    id='nintendo-gamecube-iso',
    aliases=frozenset({
        'gamecube-iso',
        'gc-iso',
    }),
    file_extensions=frozenset({
        '.iso',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.GCGD,
    ),
    ra_hash=RAGameCubeHash,
    lr_crc=LibRetroGameCubeSerial,
    converter=optical_converter('disc', 'nintendo-gamecube', 'ciso', 'gcz', 'rvz', 'wia', 'isz', 'nkit-iso', 'nkit-gcz', 'tgc'),
):
    '''GameCube disc images in ISO format, holding the data of the whole disc as stored on it.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[GameCubeISO], file: FileObjectInfo) -> ROBinary:
        return reject_nkit(file.file)


class GameCubeISZ(
    GameCubeISO,
    meta=_OpticalROMMeta,
    name='Nintendo GameCube Game Disc Image (ISZ)',
    id='nintendo-gamecube-isz',
    aliases=frozenset({
        'gamecube-isz',
        'gc-isz',
    }),
    file_extensions=frozenset({'.isz'}),
    priority=PRIORITY_MULTI_FILE,
    platform=PLATFORM,
    multi_file=True,
    media_types=(
        OpticalMedia.GCGD,
    ),
    ra_hash=RAGameCubeHash,
    lr_crc=LibRetroGameCubeSerial,
):
    '''UltraISO compressed image of the corresponding disc.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[GameCubeISZ], file: FileObjectInfo) -> ROBinary:
        return cls._load_files(file)[0]

    @classmethod
    def _load_files(cls: type[GameCubeISZ], file: FileObjectInfo) -> tuple[ROBinary, tuple[tuple[str, ROBinary], ...]]:
        return load_isz_image(file, max_size=isz_capacity(cls.META.media))


class GameCubeRVZ(
    GameCubeDisc,
    meta=_OpticalROMMeta,
    name='Nintendo GameCube Game Disc Image (RVZ)',
    id='nintendo-gamecube-rvz',
    aliases=frozenset({
        'gamecube-rvz',
        'gc-rvz',
    }),
    file_extensions=frozenset({
        '.rvz',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.GCGD,
    ),
    ra_hash=RAGameCubeHash,
    lr_crc=LibRetroGameCubeSerial,
    converter=optical_converter(
        'rvz', 'nintendo-gamecube', 'ciso', 'gcz', 'iso', 'isz', 'wia', 'nkit-iso', 'nkit-gcz', 'tgc',
        plugin_id='nintendo_gamecube',
    ),
):
    '''GameCube disc images in RVZ format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[GameCubeRVZ], file: FileObjectInfo) -> ROBinary:
        return open_image(file.file, wia=False, disc_type=RVZDiscType.GAMECUBE).open_disc()


class GameCubeGCZ(
    GameCubeDisc,
    meta=_OpticalROMMeta,
    name='Nintendo GameCube Game Disc Image (GCZ)',
    id='nintendo-gamecube-gcz',
    aliases=frozenset({
        'gamecube-gcz',
        'gc-gcz',
    }),
    file_extensions=frozenset({
        '.gcz',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.GCGD,
    ),
    ra_hash=RAGameCubeHash,
    lr_crc=LibRetroGameCubeSerial,
):
    '''GameCube disc images in Dolphin's GCZ format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[GameCubeGCZ], file: FileObjectInfo) -> ROBinary:
        return reject_nkit(GCZFile(file.file).open_disc())


class GameCubeWIA(
    GameCubeDisc,
    meta=_OpticalROMMeta,
    name='Nintendo GameCube Game Disc Image (WIA)',
    id='nintendo-gamecube-wia',
    aliases=frozenset({
        'gamecube-wia',
        'gc-wia',
    }),
    file_extensions=frozenset({
        '.wia',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.GCGD,
    ),
    ra_hash=RAGameCubeHash,
    lr_crc=LibRetroGameCubeSerial,
):
    '''GameCube disc images in WIA format.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[GameCubeWIA], file: FileObjectInfo) -> ROBinary:
        return open_image(file.file, wia=True, disc_type=RVZDiscType.GAMECUBE).open_disc()


class GameCubeCISO(
    GameCubeDisc,
    meta=_OpticalROMMeta,
    name='Nintendo GameCube Game Disc Image (CISO)',
    id='nintendo-gamecube-ciso',
    aliases=frozenset({
        'gamecube-ciso',
        'gc-ciso',
    }),
    file_extensions=frozenset({
        '.ciso',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.GCGD,
    ),
    ra_hash=RAGameCubeHash,
    lr_crc=LibRetroGameCubeSerial,
):
    '''GameCube disc images in CISO format.

       CISO images do not record the size of the disc, so it is read as a full GameCube Game Disc.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[GameCubeCISO], file: FileObjectInfo) -> ROBinary:
        ciso = CISOFile(file.file)
        return ciso.open_disc(standard_disc_size(ciso.used_size, ciso.block_size, wii=False))


class GameCubeNKitISO(
    GameCubeDisc,
    meta=_OpticalROMMeta,
    name='Nintendo GameCube Game Disc Image (NKit ISO)',
    id='nintendo-gamecube-nkit-iso',
    aliases=frozenset({'gamecube-nkit-iso'}),
    file_extensions=frozenset({'.nkit.iso'}),
    platform=PLATFORM,
    ra_hash=RANotSupported,
    lr_crc=LibRetroGameCubeSerial,
    media_types=(OpticalMedia.GCGD,),
):
    '''Nintendo GameCube disc images in NKit ISO format.'''

    __slots__ = ()

    @classmethod
    def _load(cls: type[GameCubeNKitISO], file: FileObjectInfo) -> ROBinary:
        return open_nkit(file.file, wii=False, gcz=False)


class GameCubeNKitGCZ(
    GameCubeDisc,
    meta=_OpticalROMMeta,
    name='Nintendo GameCube Game Disc Image (NKit GCZ)',
    id='nintendo-gamecube-nkit-gcz',
    aliases=frozenset({'gamecube-nkit-gcz'}),
    file_extensions=frozenset({'.nkit.gcz'}),
    platform=PLATFORM,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
    media_types=(OpticalMedia.GCGD,),
):
    '''Nintendo GameCube disc images in NKit GCZ format.'''

    __slots__ = ()

    @classmethod
    def _load(cls: type[GameCubeNKitGCZ], file: FileObjectInfo) -> ROBinary:
        return open_nkit(file.file, wii=False, gcz=True)


class GameCubeTGC(
    GameCubeDisc,
    meta=_OpticalROMMeta,
    name='Nintendo GameCube Game Disc Image (TGC)',
    id='nintendo-gamecube-tgc',
    aliases=frozenset({'gamecube-tgc'}),
    file_extensions=frozenset({'.tgc'}),
    platform=PLATFORM,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
    media_types=(OpticalMedia.GCGD,),
):
    '''Nintendo GameCube disc images in TGC format.'''

    __slots__ = ()

    @classmethod
    def _load(cls: type[GameCubeTGC], file: FileObjectInfo) -> ROBinary:
        return open_tgc(file.file)


NINTENDO_GAMECUBE: Final = CompoundROMFormat(
    name='Nintendo GameCube Game Disc Image',
    id='nintendo-gamecube',
    aliases=frozenset({
        'gamecube',
        'gc',
    }),
    platform=PLATFORM,
    formats=(
        GameCubeISO,
        GameCubeISZ,
        GameCubeNKitISO,
        GameCubeNKitGCZ,
        GameCubeTGC,
        GameCubeRVZ,
        GameCubeGCZ,
        GameCubeWIA,
        GameCubeCISO,
    ),
)


_DOL_FULL_HEADER_SIZE: Final = 0x100
_DOL_HEADER_STRUCT: Final = struct.Struct('>57I28s')
_DOL_RAM_RANGES: Final = ((0x8000_0000, 0x8180_0000), (0x9000_0000, 0x9400_0000))


def _in_dol_ram(addr: int, size: int) -> bool:
    end = addr + size
    return any(start <= addr and end <= limit for start, limit in _DOL_RAM_RANGES)


def _dol_entry_point(header: BaseHeader) -> int:
    return cast(GameCubeDOLHeader, header).entry_point


def _dol_bss_address(header: BaseHeader) -> int:
    return cast(GameCubeDOLHeader, header).bss_address


def _dol_bss_size(header: BaseHeader) -> int:
    return cast(GameCubeDOLHeader, header).bss_size


def _dol_section_count(header: BaseHeader) -> int:
    return cast(GameCubeDOLHeader, header).section_count


class GameCubeDOLHeader(
    FixedHeader,
    name='GameCube / Wii DOL header',
    regex=re.compile(rb'.{228}\x00{28}', re.DOTALL),
    fields=(HeaderFieldMeta(name='DOL header', type=FieldType.FIXED_STRING, size=_DOL_FULL_HEADER_SIZE),),
    data=(
        HeaderDataMeta(name='Entry Point', parser=_dol_entry_point),
        HeaderDataMeta(name='BSS Address', parser=_dol_bss_address),
        HeaderDataMeta(name='BSS Size', parser=_dol_bss_size),
        HeaderDataMeta(name='Section Count', parser=_dol_section_count),
    ),
):
    '''256-byte big-endian header of a GameCube / Wii DOL executable.'''
    __slots__ = ('_entry_point', '_bss_address', '_bss_size', '_section_count')

    @property
    def entry_point(self: Self) -> int:
        '''Executable entry point address.'''
        return self._entry_point

    @property
    def bss_address(self: Self) -> int:
        '''BSS section load address.'''
        return self._bss_address

    @property
    def bss_size(self: Self) -> int:
        '''BSS section size in bytes.'''
        return self._bss_size

    @property
    def section_count(self: Self) -> int:
        '''Number of non-empty text and data sections.'''
        return self._section_count

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            total = file_size(file)

        raw = cast(bytes, self.fields['DOL header'])
        *words, padding = _DOL_HEADER_STRUCT.unpack(raw)
        if padding != bytes(28):
            raise BadHeader('DOL header padding is non-zero')

        offsets = words[:_DOL_SEGMENTS]
        addrs = words[_DOL_SEGMENTS:2 * _DOL_SEGMENTS]
        sizes = words[2 * _DOL_SEGMENTS:3 * _DOL_SEGMENTS]
        bss_addr, bss_size, entry = words[54], words[55], words[56]

        if entry % 4:
            raise BadHeader('DOL entry point is not word-aligned')
        if bss_size and not _in_dol_ram(bss_addr, bss_size):
            raise BadHeader('DOL BSS section lies outside GameCube/Wii RAM')

        section_count = 0
        entry_in_text = False
        for index in range(_DOL_SEGMENTS):
            off, addr, size = offsets[index], addrs[index], sizes[index]
            if size == 0:
                if off != 0 or addr != 0:
                    raise BadHeader('Empty DOL section has non-zero offset or address')
                continue
            if off < _DOL_FULL_HEADER_SIZE or off % 4 or off + size > total:
                raise BadHeader('DOL section offset or size is invalid')
            if not _in_dol_ram(addr, size):
                raise BadHeader('DOL section load address lies outside GameCube/Wii RAM')
            section_count += 1
            if index < 7 and addr <= entry < addr + size:
                entry_in_text = True

        if not entry_in_text:
            raise BadHeader('DOL entry point does not fall within a text section')

        self._entry_point = int(entry)
        self._bss_address = int(bss_addr)
        self._bss_size = int(bss_size)
        self._section_count = section_count


class GameCubeDOL(
    FlatROM,
    name='Nintendo GameCube / Wii Executable (DOL)',
    id='nintendo-gamecube-dol',
    file_extensions=frozenset({'.dol'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(minimum=_DOL_FULL_HEADER_SIZE),
    headers=(GameCubeDOLHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A standalone Nintendo GameCube or Wii executable in DOL format.'''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    NINTENDO_GAMECUBE,
    GameCubeCISO,
    GameCubeDOL,
    GameCubeGCZ,
    GameCubeISO,
    GameCubeISZ,
    GameCubeNKitISO,
    GameCubeNKitGCZ,
    GameCubeTGC,
    GameCubeRVZ,
    GameCubeWIA,
)
