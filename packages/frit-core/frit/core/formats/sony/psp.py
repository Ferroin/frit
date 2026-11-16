# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Sony PlayStation Portable game UMD images.

   ISO 9660 paths and executable signatures follow PPSSPP's Core/Loaders.cpp. PARAM.SFO layouts follow
   Core/ELF/ParamSFO.cpp in the same project (https://github.com/hrydgard/ppsspp). Game discs must contain
   PSP_GAME/PARAM.SFO and PSP_GAME/SYSDIR/EBOOT.BIN; video and audio UMDs are not supported.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file',
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.chd.content',
    'frit.core.rom.chd.dvd',
    'frit.core.rom.cue',
    'frit.core.rom.fs.iso9660',
    'frit.core.rom.hash',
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

from pathlib import Path
from typing import TYPE_CHECKING, cast

from .._platform import Platform
from ...file import open_file
from ...rom.base import CompoundROMFormat, ROMFile, ROMFSDir, ROMFSFile
from ...rom.chd.content import open_chd
from ...rom.chd.dvd import CHDDVD
from ...rom.cue import CUETrack, CUETrackType
from ...rom.fs.iso9660 import ISO9660Image
from ...rom.hash import DeferredHash
from ...rom.optical import (OPTICAL_MEDIA_TYPES, CDUserData, ConcatenatedROMPart, DiscSource,
                            LibRetroSerial, OpticalMedia, OpticalROM, _OpticalROMMeta, load_chd, load_iso)
from ...types.exceptions import FRITException
from ...types.format import FormatMatch, InvalidFormat
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROM, ROMPart
    from ...types.info import InfoDict, InfoProp

PLATFORM: Final = Platform.SONY_PLAYSTATION_PORTABLE
_SFO_HEADER: Final = struct.Struct('<4s4I')
_SFO_ENTRY: Final = struct.Struct('<HHIII')
_SFO_PATH: Final = ('PSP_GAME', 'PARAM.SFO')
_EXE_PATH: Final = ('PSP_GAME', 'SYSDIR', 'EBOOT.BIN')
_MAX_SFO_SIZE: Final = 0x10_0000
_RA_MAX_FILE_SIZE: Final = 64 * 1024 * 1024
_LIBRETRO_SCAN_SIZE: Final = 300_000
_LIBRETRO_SERIAL: Final = re.compile(
    rb'(?:ULES|ULUS|ULJS|ULEM|ULUM|ULJM|UCES|UCUS|UCJS|UCAS|UCKS|ULKS|ULAS|'
    rb'NPEH|NPUH|NPJH|NPHH|NPEG|NPUG|NPJG|NPHG|NPEZ|NPUZ|NPJZ)-'
)


def parse_sfo(data: bytes) -> frozendict[str, str | int | bytes]:
    '''Parse PARAM.SFO strings, unsigned integers, and binary values.

       Values use the 0x0204, 0x0404, and 0x0004 types respectively. Unknown types and malformed tables,
       offsets, lengths, strings, or duplicate keys raise ValueError. Reserved value padding is not returned.'''
    if len(data) < _SFO_HEADER.size:
        raise ValueError('Truncated PARAM.SFO header')

    magic, version, keys, values, count = _SFO_HEADER.unpack_from(data)

    if magic != b'\0PSF' or version != 0x101:
        raise ValueError('Invalid PARAM.SFO header')

    if not _SFO_HEADER.size + count * _SFO_ENTRY.size <= keys <= values <= len(data):
        raise ValueError('Invalid PARAM.SFO tables')

    result: dict[str, str | int | bytes] = {}

    for index in range(count):
        key_offset, kind, length, capacity, value_offset = _SFO_ENTRY.unpack_from(data, _SFO_HEADER.size + index * _SFO_ENTRY.size)
        start = keys + key_offset
        end = data.find(b'\0', start, values)

        if start >= values or end <= start:
            raise ValueError('Invalid PARAM.SFO key')

        key = data[start:end].decode('utf-8')
        start = values + value_offset

        if length > capacity or start + capacity > len(data):
            raise ValueError('Invalid PARAM.SFO value extent')

        value = data[start:start + length]

        if kind == 0x0204:
            if not value.endswith(b'\0'):
                raise ValueError('Unterminated PARAM.SFO string')
            decoded: str | int | bytes = value.split(b'\0', 1)[0].decode('utf-8')
        elif kind == 0x0404:
            if length != 4:
                raise ValueError('Invalid PARAM.SFO integer size')
            decoded = int.from_bytes(value, 'little')
        elif kind == 0x0004:
            decoded = value
        else:
            raise ValueError(f'Unsupported PARAM.SFO type: {kind:#x}')

        if key in result:
            raise ValueError('Duplicate PARAM.SFO key')

        result[key] = decoded

    return frozendict(result)


def _file(filesystem: ISO9660Image, path: Sequence[str]) -> ROMFSFile:
    node: ROMFSDir | ROMFSFile = filesystem

    for component in path:
        if not isinstance(node, ROMFSDir):
            raise ValueError('Non-directory in UMD file path')
        node = node.children[component]

    if not isinstance(node, ROMFSFile):
        raise ValueError('UMD file path names a directory')

    node.seek(0)
    return node


def _analyze(source: DiscSource) -> tuple[ISO9660Image, frozendict[str, str | int | bytes]]:
    if (len(source.tracks) != 1 or source.tracks[0].number != 1
            or source.tracks[0].track_type not in (CUETrackType.MODE1_2048, CUETrackType.MODE1_2352)):
        raise ValueError('UMD image must contain one Mode 1 data track')

    data = CDUserData(source.tracks[0])

    if not 0 < data.size <= OPTICAL_MEDIA_TYPES[OpticalMedia.UMD_DL].max_size:
        raise ValueError('UMD image exceeds disc capacity or is empty')

    filesystem = ISO9660Image(data)
    sfo = _file(filesystem, _SFO_PATH)

    if sfo.size > _MAX_SFO_SIZE:
        raise ValueError('PARAM.SFO is too large')

    parameters = parse_sfo(sfo.read())

    if parameters.get('CATEGORY') != 'UG':
        raise ValueError('PARAM.SFO does not describe a UMD game')

    if _file(filesystem, _EXE_PATH).read(4) not in (b'~PSP', b'\x7fELF'):
        raise ValueError('UMD game has no PSP boot executable')

    return filesystem, parameters


class RAPSPHash(DeferredHash, name='Custom (MD5 of PARAM.SFO and EBOOT.BIN)'):
    '''RetroAchievements PSP hash, following rc_hash_psp() in rcheevos src/rhash/hash_disc.c.

       Hashes each file in order, independently capped at 64 MiB as in rc_hash_cd_file().'''
    __slots__ = ('__value',)

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, PSPDisc):
            raise TypeError('RAPSPHash can only hash PSP disc images')

        digest = hashlib.md5(usedforsecurity=False)

        try:
            for path in (_SFO_PATH, _EXE_PATH):
                file = _file(rom.filesystem, path)
                remaining = min(file.size, _RA_MAX_FILE_SIZE)

                while remaining:
                    block = file.read(min(remaining, 0x10_0000))
                    if not block:
                        raise ValueError('Truncated UMD file')
                    digest.update(block)
                    remaining -= len(block)
        except (KeyError, OSError, ValueError):
            self.__value = 'Hashing failed: could not read PARAM.SFO or EBOOT.BIN'
            return

        self.__value = digest.hexdigest()

    @property
    def value(self: Self) -> str:
        return self.__value


class PSPDisc(OpticalROM, meta=_OpticalROMMeta, base=True):
    '''Base class for game UMDs. `track01` exposes the ISO 9660 filesystem.

       Standard hashes cover decoded image data, including raw sector framing for CD-style CHDs.
       UMD layer count is estimated from decoded size; a trimmed dual-layer disc may appear single-layer.'''
    __slots__ = ('__source', '__filesystem', '__parameters')

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            self.__source = self._load(open_file(path, skip_container_formats=skip_container_formats))
            self._disc_source = self.__source
            self.__filesystem, self.__parameters = _analyze(self.__source)
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a PSP game UMD image: {exc}') from exc

        self._parts['raw'] = self.__source.raw
        self._parts['data'] = ConcatenatedROMPart(tuple(self.__source.files.values()), name='ROM data')
        self._parts['track01'] = self.__filesystem
        self._parts['fs0'] = self.__filesystem

    @classmethod
    def _load(cls: type[PSPDisc], file: FileObjectInfo) -> DiscSource:
        raise NotImplementedError

    @classmethod
    def _match_format(
        cls: type[PSPDisc], file: Path | FileObjectInfo, *args: Any,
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
                    _analyze(cls._load(opened))
            else:
                _analyze(cls._load(file))
        except (FRITException, KeyError, NotImplementedError, OSError, ValueError):
            return FormatMatch.BAD_STRUCTURE

        return FormatMatch.FULL_MATCH if match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def filesystem(self: Self) -> ISO9660Image:
        '''The game UMD's ISO 9660 filesystem.'''
        return self.__filesystem

    @property
    def parameters(self: Self) -> frozendict[str, str | int | bytes]:
        '''Typed entries from PSP_GAME/PARAM.SFO, including title, disc ID, and version when present.'''
        return self.__parameters

    @property
    def serial(self: Self) -> str | None:
        value = self.__parameters.get('DISC_ID')
        return value if isinstance(value, str) and value else None

    @property
    def media(self: Self) -> OpticalMedia:
        size = self.__filesystem.size
        return OpticalMedia.UMD_SL if size <= OPTICAL_MEDIA_TYPES[OpticalMedia.UMD_SL].max_size else OpticalMedia.UMD_DL

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({'whole_disc': (self.filesystem,)})

    @property
    def _libretro_serial(self: Self) -> str | None:
        # RetroArch detect_system()/detect_psp_game() scan cooked sectors, rather than parsing PARAM.SFO.
        data = self.filesystem
        data.seek(0)
        contents = data.read(_LIBRETRO_SCAN_SIZE)

        if contents[0x8008:0x8010] != b'PSP GAME':
            return None

        match = _LIBRETRO_SERIAL.search(contents, 0, max(0, len(contents) - 5))
        return contents[match.start():match.start() + 10].split(b'\0', 1)[0].decode('latin-1') if match else None

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {'parameters': cast('InfoProp', self.parameters)}


class PSPISO(
    PSPDisc, meta=_OpticalROMMeta, name='Sony PlayStation Portable Disc Image (ISO)',
    id='sony-playstation-portable-iso',
    aliases=frozenset({'sony-psp-iso', 'playstation-portable-iso', 'psp-iso'}),
    file_extensions=frozenset({'.iso'}), platform=PLATFORM,
    media_types=(OpticalMedia.UMD_SL, OpticalMedia.UMD_DL), ra_hash=RAPSPHash, lr_crc=LibRetroSerial,
):
    '''PSP game UMD image containing cooked 2048-byte sectors.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PSPISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)


class PSPCHD(
    PSPDisc, meta=_OpticalROMMeta, name='Sony PlayStation Portable Disc Image (CHD)',
    id='sony-playstation-portable-chd',
    aliases=frozenset({'sony-psp-chd', 'playstation-portable-chd', 'psp-chd'}),
    file_extensions=frozenset({'.chd'}), platform=PLATFORM,
    media_types=(OpticalMedia.UMD_SL, OpticalMedia.UMD_DL), ra_hash=RAPSPHash, lr_crc=LibRetroSerial,
):
    '''PSP game UMD in DVD-style CHD format (`chdman createdvd`). Parent CHDs are unsupported.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PSPCHD], file: FileObjectInfo) -> DiscSource:
        file.file.seek(0)
        view = open_chd(file.file, name=file.path.name)

        if not isinstance(view, CHDDVD):
            raise ValueError('CHD is not a DVD-style UMD image')

        track = CUETrack(view, start=0, size=view.seek(0, 2), number=1, track_type=CUETrackType.MODE1_2048, file_name=file.path.name)
        return DiscSource(
            raw=ROMFile(file=file.unpatched_file, name=file.path.name), files=frozendict({file.path.name: view}),
            separate_files=False, tracks=(track,), libretro_source=str(file.path), lbas=(0,),
        )


class PSPCHDCD(
    PSPDisc, meta=_OpticalROMMeta, name='Sony PlayStation Portable Disc Image (CD-style CHD)',
    id='sony-playstation-portable-chd-cd',
    aliases=frozenset({'sony-psp-chd-cd', 'playstation-portable-chd-cd', 'psp-chd-cd'}),
    file_extensions=frozenset({'.chd'}), platform=PLATFORM,
    media_types=(OpticalMedia.UMD_SL, OpticalMedia.UMD_DL), ra_hash=RAPSPHash, lr_crc=LibRetroSerial,
):
    '''PSP game UMD in CD-style CHD format (`chdman createcd`), containing one Mode 1 data track.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PSPCHDCD], file: FileObjectInfo) -> DiscSource:
        return load_chd(file)


PLAYSTATION_PORTABLE: Final = CompoundROMFormat(
    name='Sony PlayStation Portable Disc Image', id='sony-playstation-portable',
    aliases=frozenset({'sony-psp', 'playstation-portable', 'psp'}), platform=PLATFORM,
    formats=(PSPCHD, PSPCHDCD, PSPISO),
)
