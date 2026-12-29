# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Sony PlayStation Portable game UMD images.

   ISO 9660 paths and executable signatures follow PPSSPP's Core/Loaders.cpp. PARAM.SFO layouts follow
   Core/ELF/ParamSFO.cpp in the same project (https://github.com/hrydgard/ppsspp). Game discs must contain
   PSP_GAME/PARAM.SFO and PSP_GAME/SYSDIR/EBOOT.BIN. Video and audio UMDs are handled by the UMD formats in
   frit.core.formats.media.umd instead. Disc images are also supported in PBP and NPDRM PBP containers, and homebrew
   in EBOOT.PBP files.
'''

import re
import struct

from typing import TYPE_CHECKING, cast
lazy import hashlib

lazy from pathlib import Path

lazy from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
lazy from cryptography.hazmat.primitives.cmac import CMAC

from ._pbp import LibRetroPBP, RAPSPPBPHash
from ..platform import Platform
from ...rom.base import ROM, CompoundROMFormat, ROMConverter, ROMFile, ROMFSDir, ROMFSFile, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import DeferredHash, LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.exceptions import BadHeader
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.helpers.executable.elf import ELF_MAGIC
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
from ...types.format import PRIORITY_DIRECTORY, PRIORITY_MULTI_FILE, FormatMatch, InvalidFormat
lazy from ._ciso import load_ciso
lazy from ._pbp import sections, write_pbp_header
lazy from .._plugin.psp import npdrm_keys
lazy from ...file import open_file, retain_opened_file
lazy from ...file.expansion import check_expanded_size
lazy from ...rom.fs.iso9660 import ISO9660Image
lazy from ...rom.helpers.executable.elf import EM_MIPS, ET_EXEC, PT_LOAD, InvalidELF, parse_elf
lazy from ...rom.helpers.sfo import parse_sfo
lazy from ...rom.optical.base import retain_disc_sources
lazy from ...rom.optical.block import BlockImage, block_disc_source, raw_part, read_at, read_extents
lazy from ...rom.optical.chd.content import open_chd_file
lazy from ...rom.optical.chd.dvd import CHDDVD
lazy from ...rom.optical.convert import open_output
lazy from ...rom.optical.cue import CUETrack, CUETrackType
lazy from ...rom.optical.isz import isz_capacity, load_isz
lazy from ...types.exceptions import FRITException
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Sequence
    from typing import Any, Final, Self

    from .._plugin.psp import NPDRMKeys
    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROMPart
    from ...rom.header.core import BaseHeader
    from ...rom.helpers.executable.elf import ELFHeader, ELFSegment
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

# Bounded decoder for the LZRC blocks in NPUMDIMG images.
#  The bitstream layout follows the decoder in PPSSPP Core/FileSystems/tlzrc.cpp.

class _RangeDecoder:
    __slots__ = ('data', 'offset', 'code', 'width')

    def __init__(self: Self, data: bytes) -> None:
        self.data = data
        self.offset = 5
        self.code = int.from_bytes(data[1:5], 'big')
        self.width = 0xffff_ffff

    def normalize(self: Self) -> None:
        if self.width < 0x0100_0000:
            if self.offset == len(self.data):
                raise ValueError('Truncated LZRC stream')
            self.width <<= 8
            self.code = ((self.code << 8) | self.data[self.offset]) & 0xffff_ffff
            self.offset += 1

    def bit(self: Self, model: bytearray, index: int) -> int:
        self.normalize()
        probability = model[index]
        split = (self.width >> 8) * probability
        probability -= probability >> 3
        if self.code < split:
            self.width = split
            model[index] = probability + 31
            return 1
        self.width -= split
        self.code -= split
        model[index] = probability
        return 0

    def tree(self: Self, model: bytearray, start: int, limit: int) -> int:
        node = 1
        while node < limit:
            node = 2 * node + self.bit(model, start + node)
        return node - limit

    def number(self: Self, model: bytearray, start: int, bits: int) -> int:
        value = 1
        for _ in range(min(2, max(0, bits - 3))):
            value = 2 * value + self.bit(model, start + 3)

        if bits > 5:
            self.normalize()
            for _ in range(bits - 5):
                self.width >>= 1
                value <<= 1
                if self.code < self.width:
                    value += 1
                else:
                    self.code -= self.width

        for index in range(min(bits, 3)):
            value = 2 * value + self.bit(model, start + index)
        return value


def decompress_lzrc(data: bytes, size: int) -> bytes:
    if len(data) < 5:
        raise ValueError('Truncated LZRC header')
    decoder = _RangeDecoder(data)
    context_shift = data[0]
    if context_shift & 0x80:
        if decoder.code != size or len(data) < size + 5:
            raise ValueError('Invalid stored LZRC block size')
        return data[5:size + 5]

    output = bytearray()
    literals = bytearray(b'\x80' * (8 * 256))
    match_flags = bytearray(b'\x80' * (8 * 8))
    lengths = bytearray(b'\x80' * (8 * 31))
    distance_bits = bytearray(b'\x80' * (7 * 39 + 51))
    distances = bytearray(b'\x80' * (44 * 8))
    state = 0
    previous = 0

    while True:
        if not decoder.bit(match_flags, state * 8):
            if len(output) == size:
                raise ValueError('LZRC block exceeds decoded size')
            state = max(0, state - 1)
            previous = decoder.tree(literals, ((previous >> context_shift) & 7) * 256, 256)
            output.append(previous)
            continue

        bits = 0
        while bits < 7 and decoder.bit(match_flags, state * 8 + bits + 1):
            bits += 1
        length = decoder.number(lengths, state * 31 + 4 * (bits - 1) + ((len(output) << (bits - 1)) & 3), bits) if bits else 1
        if length == 255:
            if len(output) != size:
                raise ValueError('Incorrect decoded LZRC block size')
            return bytes(output)

        start = bits * 39
        distance_width = decoder.tree(distance_bits, start + 7, 44) if length > 2 else decoder.tree(distance_bits, start, 8)
        distance = decoder.number(distances, distance_width * 8, distance_width)
        count = length + 1
        if distance > len(output) or len(output) + count > size:
            raise ValueError('Invalid LZRC back reference')

        pattern = output[-distance:][:count]
        output.extend((pattern * ((count + len(pattern) - 1) // len(pattern)))[:count])
        previous = output[-1]
        state = 6 + ((len(output) + 1) & 1)

# Fixed-key NPUMDIMG cryptography, following PPSSPP's ext/libkirk/amctrl.c.

def _xor(left: bytes, right: bytes) -> bytes:
    return (int.from_bytes(left) ^ int.from_bytes(right)).to_bytes(len(left))


def _decrypt(key: bytes, data: bytes, iv: bytes = bytes(16)) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return decryptor.update(data) + decryptor.finalize()


class NPUMDCipher:
    '''Derive and retain the BBCipher state for one disc.'''

    __slots__ = ('_key', '_prefix')

    def __init__(self: Self, header: bytes, keys: NPDRMKeys) -> None:
        mac_key, header_key, stream_key, mac_mask, prefix_mask, wrap_mask = keys
        mac = CMAC(algorithms.AES(mac_key))
        mac.update(header[:0xc0])
        unwrapped = _decrypt(mac_key, _decrypt(stream_key, header[0xc0:0xd0]))
        version = _xor(_xor(mac.finalize(), mac_mask), unwrapped)
        wrapped = _xor(_xor(header[0xa0:0xb0], version), wrap_mask)
        self._prefix = _xor(_decrypt(header_key, wrapped), prefix_mask)[:12]
        self._key = stream_key

    def decrypt(self: Self, data: bytes, seed: int) -> bytes:
        blocks = len(data) // 16
        if len(data) % 16 or seed + blocks > 0xffff_ffff:
            raise ValueError('Invalid encrypted NPUMDIMG block extent')

        iv = self._prefix + seed.to_bytes(4, 'little') if seed else bytes(16)
        counters = b''.join(self._prefix + counter.to_bytes(4, 'little') for counter in range(seed + 1, seed + blocks + 1))
        return _xor(data, _decrypt(self._key, counters, iv))


PLATFORM: Final = Platform.SONY_PLAYSTATION_PORTABLE
_NPUMD_BLOCK: Final = struct.Struct('<8I')
_SFO_PATH: Final = ('PSP_GAME', 'PARAM.SFO')
_EXE_PATH: Final = ('PSP_GAME', 'SYSDIR', 'EBOOT.BIN')
_MAX_SFO_SIZE: Final = 0x10_0000
_RA_MAX_FILE_SIZE: Final = 64 * 1024 * 1024
_LIBRETRO_SCAN_SIZE: Final = 300_000
_LIBRETRO_SERIAL: Final = re.compile(
    rb'(?:ULES|ULUS|ULJS|ULEM|ULUM|ULJM|UCES|UCUS|UCJS|UCAS|UCKS|ULKS|ULAS|'
    rb'NPEH|NPUH|NPJH|NPHH|NPEG|NPUG|NPJG|NPHG|NPEZ|NPUZ|NPJZ)-'
)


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
            with retain_opened_file(open_file(path, skip_container_formats=skip_container_formats)) as opened:
                self.__source = self._load(opened)
                self._disc_source = self.__source
                with retain_disc_sources(self.__source):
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
    converter=optical_converter('iso', 'sony-playstation-portable', 'chd', 'chd-cd', 'cso', 'npdrm', 'pbp', 'zso', 'isz'),
):
    '''PSP game UMD image containing cooked 2048-byte sectors.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PSPISO], file: FileObjectInfo) -> DiscSource:
        return load_iso(file, track_type=CUETrackType.MODE1_2048)


class PSPISZ(
    PSPISO, meta=_OpticalROMMeta, name='Sony PlayStation Portable Disc Image (ISZ)',
    id='sony-playstation-portable-isz',
    aliases=frozenset({'sony-psp-isz', 'playstation-portable-isz', 'psp-isz'}),
    file_extensions=frozenset({'.isz'}),
    priority=PRIORITY_MULTI_FILE, platform=PLATFORM, multi_file=True,
    media_types=(OpticalMedia.UMD_SL, OpticalMedia.UMD_DL), ra_hash=RAPSPHash, lr_crc=LibRetroDescriptorCRC,
):
    '''UltraISO compressed image of the corresponding disc.

       RetroArch's database scanner does not decode ISZ images, so the libretro ID is the CRC32 of the ISZ file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PSPISZ], file: FileObjectInfo) -> DiscSource:
        return load_isz(file, max_size=isz_capacity(cls.META.media))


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
        return load_ciso(file, max_size=OPTICAL_MEDIA_TYPES[OpticalMedia.UMD_DL].max_size)


class PSPZSO(
    PSPDisc, meta=_OpticalROMMeta, name='Sony PlayStation Portable Disc Image (ZSO)',
    id='sony-playstation-portable-zso',
    aliases=frozenset({'sony-psp-zso', 'playstation-portable-zso', 'psp-zso'}),
    file_extensions=frozenset({'.zso'}), platform=PLATFORM,
    media_types=(OpticalMedia.UMD_SL, OpticalMedia.UMD_DL), ra_hash=RAPSPHash, lr_crc=LibRetroDescriptorCRC,
):
    '''PSP game UMD in ZISO format: the CSO layout with LZ4 blocks.

       RetroArch's database scanner does not decode ZSO images, so the libretro ID is the CRC32 of the whole file.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PSPZSO], file: FileObjectInfo) -> DiscSource:
        return load_ciso(file, max_size=OPTICAL_MEDIA_TYPES[OpticalMedia.UMD_DL].max_size, lz4=True)


class PSPCHD(
    PSPDisc, meta=_OpticalROMMeta, name='Sony PlayStation Portable Disc Image (CHD)',
    id='sony-playstation-portable-chd',
    aliases=frozenset({'sony-psp-chd', 'playstation-portable-chd', 'psp-chd'}),
    file_extensions=frozenset({'.chd'}), platform=PLATFORM,
    media_types=(OpticalMedia.UMD_SL, OpticalMedia.UMD_DL), ra_hash=RAPSPHash, lr_crc=LibRetroSerial,
    converter=optical_converter('chd-dvd', 'sony-playstation-portable', 'chd-cd', 'cso', 'iso', 'isz', 'npdrm', 'pbp', 'zso', plugin_id='sony_psp'),
):
    '''PSP game UMD in DVD-style CHD format (`chdman createdvd`).'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[PSPCHD], file: FileObjectInfo) -> DiscSource:
        view = open_chd_file(file)

        if not isinstance(view, CHDDVD):
            raise ValueError('CHD is not a DVD-style UMD image')

        track = CUETrack(view, start=0, size=view.seek(0, 2), number=1, track_type=CUETrackType.MODE1_2048, file_name=file.path.name)
        return DiscSource(
            raw=ROMFile(file=file.unpatched_file, name=file.path.name), files=frozendict({file.path.name: view}),
            separate_files=False, tracks=(track,), libretro_source=str(file.path), lbas=(0,), chd=view.chd,
            exact=True,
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
    converter=ROMConverter({
        f'sony-playstation-portable-{source}': _convert_psp_pbp for source in ('chd', 'chd-cd', 'cso', 'iso', 'isz', 'npdrm', 'zso')
    }),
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
    check_expanded_size(size)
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

    def read_blocks(first: int, count: int) -> Iterator[bytes]:
        batch = blocks[first:first + count]
        extents = ((offset, length) for offset, length, _ in batch)
        for (offset, length, encrypted), data in zip(batch, read_extents(psar, extents), strict=True):
            if encrypted and cipher is not None:
                data = cipher.decrypt(data, offset >> 4)
            if length != block_size:
                check_expanded_size(block_size)
                data = decompress_lzrc(data, block_size)
            yield data

    image = BlockImage(read_blocks, block_size=block_size, size=size, name=file.path.name)
    return block_disc_source(file, image)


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
    id='sony-playstation-portable-eboot-pbp', priority=PRIORITY_DIRECTORY, file_extensions=frozenset({'.pbp'}), platform=PLATFORM,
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


_PSP_MIPS_MACHINE_MASK: Final = 0x00ff_0000
_PSP_MIPS_MACHINES: Final = frozenset({0x00a2_0000, 0x0084_0000})
_ET_SCE_PSP_PRX: Final = 0xffa0
_PSP_RAM_RANGES: Final = ((0x0880_0000, 0x0c00_0000), (0x8800_0000, 0x8c00_0000))
_SCE_MODULE_INFO_SIZE: Final = 52
_PSP_ENC_MAGIC: Final = b'~PSP'
_PSP_ENC_HEADER_SIZE: Final = 0x150


def _in_psp_ram(segment: ELFSegment) -> bool:
    end = segment.virtual_address + segment.memory_size
    return any(start <= segment.virtual_address and end <= limit for start, limit in _PSP_RAM_RANGES)


def _read_sce_module_info(file: ROBinary, offset: int) -> tuple[str, tuple[int, int], int] | None:
    with stream_lock(file):
        file.seek(offset)
        raw = file.read(_SCE_MODULE_INFO_SIZE)
    if len(raw) < _SCE_MODULE_INFO_SIZE:
        return None
    attrs, ver_minor, ver_major = struct.unpack_from('<HBB', raw, 0)
    name = raw[4:32].split(b'\0', 1)[0].decode('ascii', errors='replace').strip()
    return (name, (ver_major, ver_minor), attrs)


def _psp_elf_entry(header: BaseHeader) -> int:
    return cast(PSPELFHeader, header).elf.entry_point


def _psp_elf_name(header: BaseHeader) -> str:
    return cast(PSPELFHeader, header).module_name


def _psp_elf_version(header: BaseHeader) -> tuple[int, int] | None:
    return cast(PSPELFHeader, header).module_version


class PSPELFHeader(
    FixedHeader,
    name='PlayStation Portable ELF header',
    regex=re.compile(re.escape(ELF_MAGIC) + rb'.{48}', re.DOTALL),
    fields=(HeaderFieldMeta(name='ELF header', type=FieldType.FIXED_STRING, size=0x34),),
    data=(
        HeaderDataMeta(name='Entry Point', parser=_psp_elf_entry),
        HeaderDataMeta(name='Module Name', parser=_psp_elf_name),
        HeaderDataMeta(name='Module Version', parser=_psp_elf_version),
    ),
):
    '''ELF header and optional SceModuleInfo metadata of a PSP executable.'''
    __slots__ = ('_elf', '_module_name', '_module_version')

    @property
    def elf(self: Self) -> ELFHeader:
        '''Parsed ELF header.'''
        return self._elf

    @property
    def module_name(self: Self) -> str:
        '''Module name from SceModuleInfo, or empty if absent.'''
        return self._module_name

    @property
    def module_version(self: Self) -> tuple[int, int] | None:
        '''Module version (major, minor) from SceModuleInfo, or None if absent.'''
        return self._module_version

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)

        try:
            elf = parse_elf(file)
        except InvalidELF as error:
            raise BadHeader(str(error)) from error

        if (elf.bits, elf.byte_order, elf.type, elf.machine) != (32, 'little', ET_EXEC, EM_MIPS):
            raise BadHeader('Expected a 32-bit little-endian MIPS executable')
        if (elf.flags & _PSP_MIPS_MACHINE_MASK) not in _PSP_MIPS_MACHINES:
            raise BadHeader('ELF does not carry PSP Allegrex machine flags')

        load_segments = tuple(segment for segment in elf.segments if segment.type == PT_LOAD)
        if not load_segments or any(segment.memory_size and not _in_psp_ram(segment) for segment in load_segments):
            raise BadHeader('ELF load segment lies outside PSP RAM')

        module_name = ''
        module_version: tuple[int, int] | None = None
        modinfo_offset = load_segments[0].physical_address & 0x7fff_ffff
        if modinfo_offset:
            parsed = _read_sce_module_info(file, modinfo_offset)
            if parsed is not None:
                module_name, module_version, _ = parsed

        self._elf = elf
        self._module_name = module_name
        self._module_version = module_version


class PSPELF(
    FlatROM,
    name='Sony PlayStation Portable Executable (ELF)',
    id='sony-playstation-portable-elf',
    file_extensions=frozenset({'.elf'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(PSPELFHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A standalone PlayStation Portable executable in ELF format.'''
    __slots__ = ()


def _psp_prx_encrypted(header: BaseHeader) -> bool:
    return cast(PSPPRXHeader, header).encrypted


def _psp_prx_name(header: BaseHeader) -> str:
    return cast(PSPPRXHeader, header).module_name


def _psp_prx_version(header: BaseHeader) -> tuple[int, int] | None:
    return cast(PSPPRXHeader, header).module_version


class PSPPRXHeader(
    FixedHeader,
    name='PlayStation Portable PRX header',
    regex=re.compile(rb'(?:' + re.escape(ELF_MAGIC) + rb'|' + re.escape(_PSP_ENC_MAGIC) + rb')'),
    fields=(HeaderFieldMeta(name='Magic', type=FieldType.FIXED_STRING, size=4),),
    data=(
        HeaderDataMeta(name='Encrypted', parser=_psp_prx_encrypted),
        HeaderDataMeta(name='Module Name', parser=_psp_prx_name),
        HeaderDataMeta(name='Module Version', parser=_psp_prx_version),
    ),
):
    '''Header of an unencrypted ELF or encrypted ~PSP PlayStation Portable PRX module.'''
    __slots__ = ('_encrypted', '_module_name', '_module_version')

    @property
    def encrypted(self: Self) -> bool:
        '''Whether the PRX module is wrapped in a ~PSP encrypted container.'''
        return self._encrypted

    @property
    def module_name(self: Self) -> str:
        '''Module name, or empty if absent.'''
        return self._module_name

    @property
    def module_version(self: Self) -> tuple[int, int] | None:
        '''Module version (major, minor), or None if absent.'''
        return self._module_version

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)
            file.seek(0)
            prefix = file.read(_PSP_ENC_HEADER_SIZE)

        if prefix.startswith(_PSP_ENC_MAGIC):
            if len(prefix) < _PSP_ENC_HEADER_SIZE:
                raise BadHeader('Truncated ~PSP header')
            ver_minor, ver_major = prefix[6], prefix[7]
            self._encrypted = True
            self._module_name = prefix[0x0a:0x26].split(b'\0', 1)[0].decode('ascii', errors='replace').strip()
            self._module_version: tuple[int, int] | None = (ver_major, ver_minor)
            return

        try:
            elf = parse_elf(file)
        except InvalidELF as error:
            raise BadHeader(str(error)) from error

        if (elf.bits, elf.byte_order, elf.type, elf.machine) != (32, 'little', _ET_SCE_PSP_PRX, EM_MIPS):
            raise BadHeader('Expected a 32-bit little-endian MIPS PSP PRX ELF module')

        module_name = ''
        module_version: tuple[int, int] | None = None
        load_segments = tuple(segment for segment in elf.segments if segment.type == PT_LOAD)
        if load_segments:
            modinfo_offset = load_segments[0].physical_address & 0x7fff_ffff
            if modinfo_offset:
                parsed = _read_sce_module_info(file, modinfo_offset)
                if parsed is not None:
                    module_name, module_version, _ = parsed

        self._encrypted = False
        self._module_name = module_name
        self._module_version = module_version


class PSPPRX(
    FlatROM,
    name='Sony PlayStation Portable Relocatable Module (PRX)',
    id='sony-playstation-portable-prx',
    file_extensions=frozenset({'.prx'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(PSPPRXHeader,),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A PlayStation Portable relocatable module in ELF or ~PSP PRX format.'''
    __slots__ = ()


PLAYSTATION_PORTABLE: Final = CompoundROMFormat(
    name='Sony PlayStation Portable Disc Image', id='sony-playstation-portable',
    aliases=frozenset({'sony-psp', 'playstation-portable', 'psp'}), platform=PLATFORM,
    formats=(PSPCHD, PSPCHDCD, PSPISO, PSPISZ, PSPCSO, PSPZSO, PSPPBP, PSPNPDRM, PSPEbootPBP),
)


#: The formats provided by this module.
FORMATS: Final = (
    PLAYSTATION_PORTABLE,
    PSPCHD,
    PSPCHDCD,
    PSPCSO,
    PSPEbootPBP,
    PSPELF,
    PSPISO,
    PSPISZ,
    PSPNPDRM,
    PSPPBP,
    PSPPRX,
    PSPZSO,
)
