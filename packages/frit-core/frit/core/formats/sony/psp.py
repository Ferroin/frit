# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Sony PlayStation Portable game UMD images.

   ISO 9660 paths and executable signatures follow PPSSPP's Core/Loaders.cpp. PARAM.SFO layouts follow
   Core/ELF/ParamSFO.cpp in the same project (https://github.com/hrydgard/ppsspp). Game discs must contain
   PSP_GAME/PARAM.SFO and PSP_GAME/SYSDIR/EBOOT.BIN; video and audio UMDs are not supported.
'''

import re
import struct

from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import zlib

lazy from itertools import pairwise
lazy from pathlib import Path

from ._pbp import LibRetroPBP, RAPSPPBPHash
from .._platform import Platform
from ...rom.base import ROM, CompoundROMFormat, ROMConverter, ROMFile, ROMFSDir, ROMFSFile, ROMMedia
from ...rom.hash import DeferredHash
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
    load_chd,
    load_iso,
)
from ...rom.optical.convert import optical_converter
lazy from ._lzrc import decompress_lzrc
lazy from ._npdrm import NPUMDCipher
lazy from ._pbp import BlockImage, raw_part, read_at, sections, write_pbp_header
lazy from ..._psp_plugin import npdrm_keys
lazy from ...file import open_file
lazy from ...rom.fs.iso9660 import ISO9660Image
lazy from ...rom.optical.chd.content import open_chd
lazy from ...rom.optical.chd.dvd import CHDDVD
lazy from ...rom.optical.convert import open_output
lazy from ...rom.optical.cue import CUETrack, CUETrackType
lazy from ...types.exceptions import FRITException
lazy from ...types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, Final, Self

    from ._npdrm import NPDRMKeys
    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROMPart
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

PLATFORM: Final = Platform.SONY_PLAYSTATION_PORTABLE
_CSO_HEADER: Final = struct.Struct('<4sIQIBB2x')
_CSO_INDEX: Final = struct.Struct('<I')
_CSO_STORED: Final = 0x8000_0000
_CSO_MAX_BLOCK: Final = 16 * 1024 * 1024
_NPUMD_BLOCK: Final = struct.Struct('<8I')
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
    converter=optical_converter('iso', 'sony-playstation-portable', 'chd', 'chd-cd', 'cso', 'npdrm', 'pbp'),
):
    '''PSP game UMD image containing cooked 2048-byte sectors.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PSPISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)


def _disc_source(file: FileObjectInfo, image: ROMPart) -> DiscSource:
    name = file.path.name
    track = CUETrack(image, start=0, size=image.size, number=1, track_type=CUETrackType.MODE1_2048, file_name=name)
    return DiscSource(
        raw=raw_part(file), files=frozendict({name: image}), separate_files=False,
        tracks=(track,), libretro_source=str(file.path), lbas=(0,),
    )


class PSPCSO(
    PSPDisc, meta=_OpticalROMMeta, name='Sony PlayStation Portable Disc Image (CSO)',
    id='sony-playstation-portable-cso',
    aliases=frozenset({'sony-psp-cso', 'playstation-portable-cso', 'psp-cso'}),
    file_extensions=frozenset({'.cso'}), platform=PLATFORM,
    media_types=(OpticalMedia.UMD_SL, OpticalMedia.UMD_DL), ra_hash=RAPSPHash, lr_crc=LibRetroDescriptorCRC,
):
    '''PSP game UMD in CISO format, following maxcso's README_CSO.md.

       RetroArch's database scanner does not decode CSO images, so the libretro ID is the CRC32 of the whole file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PSPCSO], file: FileObjectInfo) -> DiscSource:
        stream = file.file
        magic, _, size, block_size, version, shift = _CSO_HEADER.unpack(read_at(stream, 0, _CSO_HEADER.size))
        maximum = OPTICAL_MEDIA_TYPES[OpticalMedia.UMD_DL].max_size
        if (magic != b'CISO' or version not in (0, 1) or shift > 31 or not 0 < size <= maximum or size % 2048
                or not 2048 <= block_size <= _CSO_MAX_BLOCK or block_size & (block_size - 1)):
            raise ValueError('Invalid or unsupported CSO header')

        count = (size + block_size - 1) // block_size
        table_size = (count + 1) * _CSO_INDEX.size
        table_end = _CSO_HEADER.size + table_size
        file_size = stream.seek(0, 2)
        if table_end > file_size:
            raise ValueError('Truncated CSO index')
        table = read_at(stream, _CSO_HEADER.size, table_size)
        offsets = tuple((entry & (_CSO_STORED - 1)) << shift for entry, in _CSO_INDEX.iter_unpack(table))
        if offsets[0] < table_end or offsets[-1] > file_size or any(a >= b for a, b in pairwise(offsets)):
            raise ValueError('Invalid CSO block offsets')

        def read_block(index: int) -> bytes:
            start, end = offsets[index:index + 2]
            expected = min(block_size, size - index * block_size)
            stored = table[index * _CSO_INDEX.size + 3] & 0x80
            if stored:
                if end - start < expected:
                    raise ValueError('Truncated stored CSO block')
                return read_at(stream, start, expected)

            # Alignment padding may be large. Feed the inflater incrementally and stop at the end of the stream.
            inflater = zlib.decompressobj(-zlib.MAX_WBITS)
            output = bytearray()
            try:
                while start < end and not inflater.eof:
                    length = min(end - start, 0x1_0000)
                    output += inflater.decompress(read_at(stream, start, length), block_size + 1 - len(output))
                    if len(output) > block_size:
                        raise ValueError('Oversized decoded CSO block')
                    start += length
            except zlib.error as exc:
                raise ValueError('Invalid CSO deflate stream') from exc
            if not inflater.eof or len(output) not in (expected, block_size):
                raise ValueError('Invalid decoded CSO block size')
            return bytes(output)

        image = BlockImage(read_block, block_size=block_size, size=size, name=file.path.name)
        return _disc_source(file, image)


class PSPCHD(
    PSPDisc, meta=_OpticalROMMeta, name='Sony PlayStation Portable Disc Image (CHD)',
    id='sony-playstation-portable-chd',
    aliases=frozenset({'sony-psp-chd', 'playstation-portable-chd', 'psp-chd'}),
    file_extensions=frozenset({'.chd'}), platform=PLATFORM,
    media_types=(OpticalMedia.UMD_SL, OpticalMedia.UMD_DL), ra_hash=RAPSPHash, lr_crc=LibRetroSerial,
    converter=optical_converter('chd-dvd', 'sony-playstation-portable', 'chd-cd', 'cso', 'iso', 'npdrm', 'pbp', plugin_id='sony_psp'),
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


def _convert_psp_pbp(rom: ROM, target: Path) -> None:
    assert isinstance(rom, PSPDisc)
    source = rom._conversion_source
    assert source is not None
    data = CDUserData(source.tracks[0])
    size = data.size
    if not 0 < size <= OPTICAL_MEDIA_TYPES[OpticalMedia.UMD_DL].max_size or size % 2048:
        raise InvalidFormat('UMD image must be a positive whole number of 2048-byte sectors within UMD capacity')

    sfo = _file(rom.filesystem, _SFO_PATH).read()
    sectors = size // 2048
    sectors_per_block = 16
    block_size = sectors_per_block * 2048
    block_count = (sectors + sectors_per_block - 1) // sectors_per_block
    table_offset = 0x100
    data_offset = table_offset + block_count * _NPUMD_BLOCK.size

    header = bytearray(table_offset)
    header[:8] = b'NPUMDIMG'
    struct.pack_into('<I', header, 0x0c, sectors_per_block)
    struct.pack_into('<I', header, 0x64, sectors - 1)
    struct.pack_into('<I', header, 0x6c, table_offset)

    with open_output(target) as output:
        write_pbp_header(output, sfo)
        output.write(header)
        for index in range(block_count):
            output.write(_NPUMD_BLOCK.pack(0, 0, 0, 0, data_offset + index * block_size, block_size, 4, 0))
        data.seek(0)
        while block := data.read(block_size):
            output.write(block.ljust(block_size, b'\0'))


class PSPPBP(
    PSPDisc, meta=_OpticalROMMeta, name='Sony PlayStation Portable Disc Image (PBP)',
    id='sony-playstation-portable-pbp', file_extensions=frozenset({'.pbp'}), platform=PLATFORM,
    media_types=(OpticalMedia.UMD_SL, OpticalMedia.UMD_DL), ra_hash=RAPSPPBPHash, lr_crc=LibRetroPBP,
    converter=ROMConverter({f'sony-playstation-portable-{source}': _convert_psp_pbp for source in ('chd', 'chd-cd', 'cso', 'iso', 'npdrm')}),
):
    '''PSP PBP with a plaintext NPUMDIMG header and unencrypted ISO blocks.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PSPPBP], file: FileObjectInfo) -> DiscSource:
        return _load_npumd(file, None)


class PSPNPDRM(
    PSPDisc, meta=_OpticalROMMeta, name='Sony PlayStation Portable Disc Image (NPDRM PBP)',
    id='sony-playstation-portable-npdrm',
    aliases=frozenset({'sony-psp-npdrm', 'playstation-portable-npdrm', 'psp-npdrm'}),
    file_extensions=frozenset({'.pbp'}), platform=PLATFORM,
    media_types=(OpticalMedia.UMD_SL, OpticalMedia.UMD_DL), ra_hash=RAPSPPBPHash, lr_crc=LibRetroPBP,
):
    '''PSP PBP with an encrypted NPUMDIMG header and stored or LZRC-compressed ISO blocks.'''
    __slots__ = ()

    @classmethod
    def file_match(cls: type[PSPNPDRM], file: Path | FileObjectInfo, *args: Any, **kwargs: Any) -> FormatMatch:
        # A plugin reload can change the result without changing the file.
        return cls._match_format(file, *args, **kwargs)

    @classmethod
    def _load(cls: type[PSPNPDRM], file: FileObjectInfo) -> DiscSource:
        keys = npdrm_keys()
        if keys is None:
            raise ValueError('NPDRM PBP requires configured PSP KIRK keys')
        return _load_npumd(file, keys)


def _load_npumd(file: FileObjectInfo, keys: NPDRMKeys | None) -> DiscSource:
    psar = sections(file.file)[-1]
    header = read_at(psar, 0, 0x100)
    if header[:8] != b'NPUMDIMG':
        raise ValueError('PBP has no NPUMDIMG archive')

    cipher = None
    if keys is not None:
        cipher = NPUMDCipher(header, keys)
        header = header[:0x40] + cipher.decrypt(header[0x40:0xa0], 0) + header[0xa0:]

    # Header fields and table scrambling follow PPSSPP's NPDRMDemoBlockDevice.
    sectors_per_block, = struct.unpack_from('<I', header, 0x0c)
    first, = struct.unpack_from('<I', header, 0x54)
    last, = struct.unpack_from('<I', header, 0x64)
    table_offset, = struct.unpack_from('<I', header, 0x6c)
    sectors = last - first + 1
    size = sectors * 2048
    if not 0 < size <= OPTICAL_MEDIA_TYPES[OpticalMedia.UMD_DL].max_size or not 0 < sectors_per_block <= 4096:
        raise ValueError('Invalid NPUMDIMG header')

    block_size = sectors_per_block * 2048
    table_size = ((sectors + sectors_per_block - 1) // sectors_per_block) * _NPUMD_BLOCK.size
    if table_offset < len(header) or table_offset + table_size > psar.size:
        raise ValueError('Invalid NPUMDIMG block table offset')

    blocks = []
    table = read_at(psar, table_offset, table_size)
    for mac0, mac1, mac2, mac3, offset, length, flags, reserved in _NPUMD_BLOCK.iter_unpack(table):
        offset ^= mac2 ^ mac3
        length ^= mac1 ^ mac2
        flags ^= mac0 ^ mac3
        reserved ^= mac0 ^ mac1
        encrypted = not flags & 4
        if reserved or (encrypted and cipher is None):
            raise ValueError('Unsupported or encrypted NPUMDIMG block')
        if offset < table_offset + table_size or not 0 < length <= block_size or offset + length > psar.size:
            raise ValueError('Invalid NPUMDIMG block extent')
        if encrypted and length % 16:
            raise ValueError('Unaligned encrypted NPUMDIMG block')
        blocks.append((offset, length, encrypted))

    def read_block(index: int) -> bytes:
        offset, length, encrypted = blocks[index]
        data = read_at(psar, offset, length)
        if encrypted and cipher is not None:
            data = cipher.decrypt(data, offset >> 4)
        return data if length == block_size else decompress_lzrc(data, block_size)

    image = BlockImage(read_block, block_size=block_size, size=size, name=file.path.name)
    return _disc_source(file, image)


def _homebrew_sections(file: ROBinary) -> tuple[tuple[ROMFile, ...], frozendict[str, str | int | bytes]]:
    parts = sections(file)
    sfo, executable, archive = parts[0], parts[6], parts[7]
    if sfo.size > _MAX_SFO_SIZE or executable.read(4) != b'\x7fELF':
        raise ValueError('PBP has no unencrypted PSP ELF executable')
    if archive.read(12).startswith((b'NPUMDIMG', b'PSISOIMG', b'PSTITLEIMG', b'\0PGD')):
        raise ValueError('PBP contains a disc or encrypted archive')

    parameters = parse_sfo(sfo.read())
    if parameters.get('CATEGORY') != 'MG':
        raise ValueError('PARAM.SFO does not describe a PSP memory stick game')

    sfo.seek(0)
    executable.seek(0)
    archive.seek(0)
    return parts, parameters


class PSPEbootPBP(
    ROM, name='Sony PlayStation Portable Homebrew (EBOOT.PBP)',
    id='sony-playstation-portable-eboot-pbp', file_extensions=frozenset({'.pbp'}), platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,), ra_hash=RAPSPPBPHash, lr_crc=LibRetroPBP, supports_softpatching=False,
):
    '''An EBOOT.PBP containing an unencrypted ELF homebrew executable.'''
    __slots__ = ('__parameters',)

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)
        try:
            with_file = open_file(path, skip_container_formats=skip_container_formats)
            try:
                parts, self.__parameters = _homebrew_sections(with_file.file)
                self._parts['raw'] = raw_part(with_file)
                self._parts['data'] = raw_part(with_file)
            except (FRITException, OSError, ValueError):
                with_file.close()
                raise
        except (FRITException, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a PSP homebrew EBOOT.PBP: {exc}') from exc

        self._parts.update((part.name, part) for part in parts if part.size)

    @classmethod
    def _match_format(
        cls: type[PSPEbootPBP], file: Path | FileObjectInfo, *args: Any,
        skip_container_formats: Collection[str] = (), ignore_extensions: bool = False, **kwargs: Any,
    ) -> FormatMatch:
        match = super()._match_format(file, skip_container_formats=skip_container_formats, ignore_extensions=ignore_extensions)
        if match is FormatMatch.UNDETECTABLE:
            return match

        try:
            if isinstance(file, Path):
                with open_file(file, skip_container_formats=skip_container_formats) as opened:
                    _homebrew_sections(opened.file)
            else:
                _homebrew_sections(file.file)
        except (FRITException, OSError, ValueError):
            return FormatMatch.BAD_STRUCTURE
        return FormatMatch.FULL_MATCH if match is FormatMatch.EXTENSION_MATCH else FormatMatch.STRUCTURE_MATCH

    @property
    def _hash_data(self: Self) -> ROMPart:
        return self._parts['data']

    @property
    def parameters(self: Self) -> frozendict[str, str | int | bytes]:
        '''Typed entries from the package PARAM.SFO.'''
        return self.__parameters

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {'parameters': cast('InfoProp', self.parameters)}


PLAYSTATION_PORTABLE: Final = CompoundROMFormat(
    name='Sony PlayStation Portable Disc Image', id='sony-playstation-portable',
    aliases=frozenset({'sony-psp', 'playstation-portable', 'psp'}), platform=PLATFORM,
    formats=(PSPCHD, PSPCHDCD, PSPISO, PSPCSO, PSPPBP, PSPNPDRM, PSPEbootPBP),
)


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (
    PLAYSTATION_PORTABLE,
    PSPCHD,
    PSPCHDCD,
    PSPCSO,
    PSPEbootPBP,
    PSPISO,
    PSPNPDRM,
    PSPPBP,
)
