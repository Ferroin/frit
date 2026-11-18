# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Nintendo Wii Optical Disc images.'''

import io
import struct

from dataclasses import dataclass
from enum import IntEnum, StrEnum, unique
from typing import TYPE_CHECKING, cast

lazy import hashlib

lazy from collections.abc import Mapping
lazy from pathlib import Path

lazy from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .wad import WiiFooter, WiiTMD, _ContentFS
from .._platform import Platform
from ...rom.base import CompoundROMFormat, ROMFile, ROMFSDir, ROMFSFile, ROMFSImage, ROMMedia
from ...rom.flat import FlatROM
from ...rom.fs._filesystem import _Children, _Directory, _Extent, _FilesystemFile, _Stream
from ...rom.hash import DeferredHash, LibRetroCRC, RARequiresEncryptionKey
from ...rom.optical import OpticalMedia, OpticalROM, _OpticalROMMeta, libretro_disc_suffix

lazy from .gamecube import _LIBRETRO_REGIONS, _RA_MAX_HEADER_SIZE, parse_dol_header
lazy from ...file import open_file
lazy from ...rom.rvz import WII_SECTOR_DATA_SIZE, WII_SECTOR_HEADER_SIZE, WII_SECTOR_SIZE, RVZDiscType, RVZError, RVZFile
lazy from ...types.exceptions import FRITException
lazy from ...types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...file.patch import Patch
    from ...rom.base import ROM, ROMPart
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

PLATFORM: Final = Platform.NINTENDO_WII

WII_MAGIC: Final = b'\x5d\x1c\x9e\xa3'
_WII_MAGIC_OFFSET: Final = 0x18
_GC_MAGIC_OFFSET: Final = 0x1C

WII_SL_SIZE: Final = 4_699_979_776

_PART_TABLE_OFFSET: Final = 0x40000
_REGION_OFFSET: Final = 0x4E000

_DISC_HEADER_STRUCT: Final = struct.Struct('>4s2sBBBB14x4s4s64s')
_PART_GROUP_STRUCT: Final = struct.Struct('>II')
_PART_ENTRY_STRUCT: Final = struct.Struct('>II')
_FST_ENTRY_STRUCT: Final = struct.Struct('>III')
_APPLOADER_HEADER: Final = struct.Struct('>10s6xLLL4x')
_BOOT_INFO: Final = struct.Struct('>LL24xLLLL')
_BOOT_INFO_OFFSET: Final = 0x400
_APPLOADER_OFFSET: Final = 0x2440
_APPLOADER_HEADER_SIZE: Final = 0x20
_DOL_HEADER_SIZE: Final = 0xD8

_TICKET_KEY_OFFSET: Final = 0x1BF
_TICKET_TITLE_ID_OFFSET: Final = 0x1DC
_PART_DATA_OFFSET_FIELD: Final = 0x2B8
_PART_DATA_SIZE_FIELD: Final = 0x2BC


@unique
class WiiRegion(StrEnum):
    '''Enumeration of the region codes at offset 0x4E000 of a Wii disc.'''
    __slots__ = ()
    NTSC_J = 'NTSC-J'
    NTSC_U = 'NTSC-U'
    PAL = 'PAL'
    NTSC_K = 'NTSC-K'
    UNKNOWN = 'Unknown'


_REGIONS: Final = frozendict({
    0: WiiRegion.NTSC_J,
    1: WiiRegion.NTSC_U,
    2: WiiRegion.PAL,
    4: WiiRegion.NTSC_K,
})


class WiiPartitionType(IntEnum):
    '''Standard Wii disc partition types.'''
    DATA = 0
    UPDATE = 1
    CHANNEL = 2


@dataclass(frozen=True, slots=True)
class _PartitionInfo:
    offset: int
    part_type: int


@dataclass(frozen=True, slots=True)
class _DiscInfo:
    header: frozendict[str, InfoProp]
    region: WiiRegion
    partitions: tuple[_PartitionInfo, ...]
    disc_size: int


def _read_at(file: ROBinary, offset: int, size: int) -> bytes:
    file.seek(offset)
    data = file.read(size)

    if len(data) < size:
        raise ValueError(f'Truncated Wii disc data at offset {offset:#x}')

    return data


def _stream_size(file: ROBinary) -> int:
    file.seek(0, io.SEEK_END)
    return file.tell()


def _parse_header(data: bytes) -> frozendict[str, InfoProp]:
    if len(data) < _DISC_HEADER_STRUCT.size:
        raise ValueError('Truncated Wii disc header')

    game_code, maker_code, disc_num, version, audio_streaming, stream_buf, wii_magic, gc_magic, raw_name = (
        _DISC_HEADER_STRUCT.unpack_from(data, 0)
    )

    if wii_magic != WII_MAGIC or gc_magic != b'\x00\x00\x00\x00':
        raise ValueError('Not a Nintendo Wii Optical Disc')

    game_name = raw_name.split(b'\x00', 1)[0].decode('utf-8', errors='replace')
    return frozendict({
        'game_code': game_code.decode('ascii', errors='replace'),
        'maker_code': maker_code.decode('ascii', errors='replace'),
        'disc_number': disc_num,
        'version': version,
        'audio_streaming': bool(audio_streaming),
        'stream_buffer_size': stream_buf,
        'game_name': game_name,
    })


def _parse_partition_table(file: ROBinary, disc_size: int) -> tuple[_PartitionInfo, ...]:
    if disc_size < _PART_TABLE_OFFSET + 32:
        raise ValueError('Wii disc image too small for partition table')

    table_data = _read_at(file, _PART_TABLE_OFFSET, 32)
    partitions: list[_PartitionInfo] = []

    for grp in range(4):
        n_part, tbl_off4 = _PART_GROUP_STRUCT.unpack_from(table_data, grp * 8)

        if n_part == 0:
            continue

        tbl_off = tbl_off4 << 2

        if n_part > 256 or tbl_off + n_part * 8 > disc_size:
            raise ValueError('Invalid Wii partition group table')

        entries_data = _read_at(file, tbl_off, n_part * 8)

        for idx in range(n_part):
            part_off4, part_type = _PART_ENTRY_STRUCT.unpack_from(entries_data, idx * 8)
            part_off = part_off4 << 2

            if part_off >= disc_size:
                raise ValueError('Wii partition offset outside disc image')

            partitions.append(_PartitionInfo(offset=part_off, part_type=part_type))

    return tuple(partitions)


def _analyze(file: ROBinary) -> _DiscInfo:
    disc_size = _stream_size(file)
    header = _parse_header(_read_at(file, 0, _DISC_HEADER_STRUCT.size))
    partitions = _parse_partition_table(file, disc_size)

    if disc_size < _REGION_OFFSET + 4:
        raise ValueError('Wii disc image too small for region setting')

    region_code = int.from_bytes(_read_at(file, _REGION_OFFSET, 4), 'big')
    region = _REGIONS.get(region_code, WiiRegion.UNKNOWN)

    return _DiscInfo(
        header=header,
        region=region,
        partitions=partitions,
        disc_size=disc_size,
    )


def _aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return decryptor.update(data) + decryptor.finalize()


class _WiiISODecryptedPartitionStream:
    '''Seekable read-only ``ROBinary`` stream decrypting a Wii ISO partition using AES-128-CBC.'''
    __slots__ = (
        '__cache',
        '__data_offset',
        '__data_size',
        '__pos',
        '__source',
        '__title_key',
    )

    def __init__(self: Self, source: ROBinary, part_offset: int, common_key: bytes) -> None:
        self.__source = source
        enc_title_key = _read_at(source, part_offset + _TICKET_KEY_OFFSET, 16)
        title_id = _read_at(source, part_offset + _TICKET_TITLE_ID_OFFSET, 8)
        self.__title_key = _aes_cbc_decrypt(common_key, title_id + bytes(8), enc_title_key)

        data_off4 = int.from_bytes(_read_at(source, part_offset + _PART_DATA_OFFSET_FIELD, 4), 'big')
        data_size4 = int.from_bytes(_read_at(source, part_offset + _PART_DATA_SIZE_FIELD, 4), 'big')
        self.__data_offset = part_offset + (data_off4 << 2)
        self.__data_size = ((data_size4 << 2) // WII_SECTOR_SIZE) * WII_SECTOR_DATA_SIZE
        self.__pos = 0
        self.__cache: dict[int, bytes] = {}

    @property
    def size(self: Self) -> int:
        return self.__data_size

    def tell(self: Self) -> int:
        return self.__pos

    def seek(self: Self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            new_pos = offset
        elif whence == io.SEEK_CUR:
            new_pos = self.__pos + offset
        elif whence == io.SEEK_END:
            new_pos = self.__data_size + offset
        else:
            raise ValueError(f'Invalid whence value: {whence}')

        if new_pos < 0:
            raise ValueError('Negative seek position')

        self.__pos = new_pos
        return self.__pos

    def read(self: Self, size: int = -1) -> bytes:
        if self.__pos >= self.__data_size or size == 0:
            return b''

        if size < 0:
            size = self.__data_size - self.__pos
        else:
            size = min(size, self.__data_size - self.__pos)

        out = bytearray()
        pos = self.__pos
        end = pos + size

        while pos < end:
            sec_idx = pos // WII_SECTOR_DATA_SIZE
            in_sec = pos % WII_SECTOR_DATA_SIZE

            if sec_idx not in self.__cache:
                if len(self.__cache) >= 8:
                    self.__cache.clear()

                raw_sec = _read_at(self.__source, self.__data_offset + sec_idx * WII_SECTOR_SIZE, WII_SECTOR_SIZE)
                iv = raw_sec[0x3D0:0x3E0]
                self.__cache[sec_idx] = _aes_cbc_decrypt(self.__title_key, iv, raw_sec[WII_SECTOR_HEADER_SIZE:])

            sec_data = self.__cache[sec_idx]
            take = min(end - pos, WII_SECTOR_DATA_SIZE - in_sec)
            out.extend(sec_data[in_sec:in_sec + take])
            pos += take

        self.__pos = pos
        return bytes(out)


class _WiiPartitionFS(_Stream, ROMFSImage):
    '''Read-only Wii partition filesystem parsed from its FST.'''
    __slots__ = (
        '__children',
    )

    FORMAT: ClassVar[str] = 'WiiFST'

    def __init__(self: Self, source: ROBinary, *, name: str = '/') -> None:
        size = source.seek(0, io.SEEK_END)
        super().__init__(source, (_Extent(start=0, size=size),), name)
        boot_bytes = _read_at(source, _BOOT_INFO_OFFSET, _BOOT_INFO.size)
        _, _, _, fst_off4, fst_size4, _ = _BOOT_INFO.unpack(boot_bytes)
        fst_off = fst_off4 << 2
        fst_size = fst_size4 << 2
        fst_data = _read_at(source, fst_off, fst_size)

        if len(fst_data) < 12:
            raise ValueError('Truncated Wii FST')

        _, _, total_entries = _FST_ENTRY_STRUCT.unpack_from(fst_data, 0)
        str_table_off = total_entries * 12

        if total_entries == 0 or str_table_off > len(fst_data):
            raise ValueError('Invalid Wii FST entry count')

        str_table = fst_data[str_table_off:]

        def _get_name(name_off: int) -> str:
            end = str_table.find(b'\x00', name_off)
            raw = str_table[name_off:] if end < 0 else str_table[name_off:end]
            return raw.decode('utf-8', errors='replace')

        def _build_dir(start_idx: int, end_idx: int) -> list[tuple[str, ROMFSDir | ROMFSFile]]:
            entries: list[tuple[str, ROMFSDir | ROMFSFile]] = []
            idx = start_idx

            while idx < end_idx:
                flags_name, val1, val2 = _FST_ENTRY_STRUCT.unpack_from(fst_data, idx * 12)
                is_dir = bool(flags_name >> 24)
                entry_name = _get_name(flags_name & 0xFFFFFF)

                if is_dir:
                    sub_end = min(val2, end_idx)
                    sub_entries = _build_dir(idx + 1, sub_end)
                    entries.append((entry_name, _Directory(self, iter(sub_entries), entry_name)))
                    idx = max(idx + 1, sub_end)
                else:
                    file_off = val1 << 2
                    entries.append((entry_name, _FilesystemFile(source, self, (_Extent(start=file_off, size=val2),), entry_name)))
                    idx += 1

            return entries

        self.__children = _Children(iter(_build_dir(1, total_entries)))

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self.__children


def libretro_serial(game_code: str, path: Path) -> str | None:
    '''Return the LibRetro serial for a Wii disc, or ``None`` if not recognized.'''
    if len(game_code) != 4 or not game_code.isascii() or not game_code.isalnum():
        return None

    region = _LIBRETRO_REGIONS.get(game_code[3])

    if region is None:
        return None

    return f'RVL-{game_code}{libretro_disc_suffix(path.name)}-{region}'


class LibRetroWiiSerial(
    DeferredHash,
    name='LibRetro Serial',
):
    '''Deferred hash computing the LibRetro serial for Wii Optical Discs.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, WiiDisc):
            raise TypeError(f'LibRetroWiiSerial only supports WiiDisc, got {type(rom).__name__}')

        serial = libretro_serial(cast(str, rom.header['game_code']), rom.path)
        self.__value = f'{serial}|serial' if serial is not None else ''

    @property
    def value(self: Self) -> str:
        return self.__value


class RAWiiHash(
    RARequiresEncryptionKey,
    name='RetroAchievements',
):
    '''Deferred hash computing the RetroAchievements hash for a decrypted Wii disc partition.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value: str | None = None

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, WiiDisc):
            raise TypeError(f'RAWiiHash only supports WiiDisc, got {type(rom).__name__}')

        part = rom._data_partition

        if part is None:
            self.__value = None
            return

        _, _, app_size, app_trailer = _APPLOADER_HEADER.unpack(_read_at(part, _APPLOADER_OFFSET, _APPLOADER_HEADER_SIZE))
        hdr_size = min(_RA_MAX_HEADER_SIZE, _APPLOADER_OFFSET + _APPLOADER_HEADER_SIZE + app_size + app_trailer)

        digest = hashlib.md5(usedforsecurity=False)
        digest.update(_read_at(part, 0, hdr_size))

        dol_off4 = int.from_bytes(_read_at(part, 0x420, 4), 'big')
        dol_off = dol_off4 << 2
        dol_hdr = _read_at(part, dol_off, _DOL_HEADER_SIZE)

        for seg_off, seg_size in parse_dol_header(dol_hdr):
            if seg_size > 0:
                digest.update(_read_at(part, seg_off, seg_size))

        self.__value = digest.hexdigest()

    @property
    def value(self: Self) -> str:
        return super().value if self.__value is None else self.__value


class WiiDisc(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for Nintendo Wii Optical Disc images.'''
    __slots__ = (
        '__disc',
        '__file',
        '__partitions_dec',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            opened = open_file(path, skip_container_formats=skip_container_formats)
            self.__file = self._load(opened)
            self.__disc = _analyze(self.__file)
        except (FRITException, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a Wii disc image: {exc}') from exc

        self._parts['raw'] = ROMFile(file=opened.unpatched_file, name=path.name)
        self._parts['data'] = ROMFile(file=self.__file, name='ROM data')
        self._parts['track01'] = ROMFile(file=self.__file, name='Track 01')

        self.__partitions_dec: list[tuple[int, ROBinary]] = self._open_decrypted_partitions(opened)

        for idx, (_, dec_stream) in enumerate(self.__partitions_dec):
            try:
                self._parts[f'fs{idx}'] = _WiiPartitionFS(dec_stream)
            except (OSError, ValueError):
                continue

    @classmethod
    def _load(cls: type[WiiDisc], file: FileObjectInfo) -> ROBinary:
        raise NotImplementedError

    def _open_decrypted_partitions(self: Self, opened: FileObjectInfo) -> list[tuple[int, ROBinary]]:
        raise NotImplementedError

    @property
    def _partitions(self: Self) -> tuple[_PartitionInfo, ...]:
        return self.__disc.partitions

    @property
    def _data_partition(self: Self) -> ROBinary | None:
        for part_type, stream in self.__partitions_dec:
            if part_type == WiiPartitionType.DATA:
                return stream

        return None

    @classmethod
    def _match_format(
        cls: type[WiiDisc],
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
    def header(self: Self) -> frozendict[str, InfoProp]:
        '''The parsed Wii disc header.'''
        return self.__disc.header

    @property
    def game_id(self: Self) -> str:
        '''The six-character game ID (game code + maker code).'''
        return cast(str, self.__disc.header['game_code']) + cast(str, self.__disc.header['maker_code'])

    @property
    def serial(self: Self) -> str:
        '''The four-character game code from the disc header.'''
        return cast(str, self.__disc.header['game_code'])

    @property
    def region(self: Self) -> WiiRegion:
        '''The region of the Wii disc.'''
        return self.__disc.region

    @property
    def media(self: Self) -> OpticalMedia:
        '''Single-layer or dual-layer Wii Optical Disc based on apparent disc size.'''
        return OpticalMedia.WOD_DL if self.__disc.disc_size > WII_SL_SIZE else OpticalMedia.WOD_SL

    @property
    def disc_regions(self: Self) -> frozendict[str, tuple[ROMPart, ...]]:
        return frozendict({
            'whole_disc': (self._parts['track01'],),
        })

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'game_id': self.game_id,
            'region': self.region,
            'header': cast('InfoProp', self.header),
        }


class WiiISO(
    WiiDisc,
    meta=_OpticalROMMeta,
    name='Nintendo Wii Optical Disc Image (ISO)',
    id='nintendo-wii-iso',
    aliases=frozenset({
        'wii-iso',
    }),
    file_extensions=frozenset({
        '.iso',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.WOD_SL,
        OpticalMedia.WOD_DL,
    ),
    ra_hash=RAWiiHash,
    lr_crc=LibRetroWiiSerial,
):
    '''Nintendo Wii Optical Disc images in ISO format.

       The plugin's common key is captured as partition streams are opened during construction. Existing objects and their
       derived title keys are unaffected by subsequent plugin configuration changes or unloading.
       '''
    __slots__ = ()

    _common_key: ClassVar[bytes | None] = None

    @classmethod
    def _load(cls: type[WiiISO], file: FileObjectInfo) -> ROBinary:
        return file.file

    def _open_decrypted_partitions(self: Self, opened: FileObjectInfo) -> list[tuple[int, ROBinary]]:
        key = self._common_key
        if key is None:
            return []

        return [
            (part.part_type, _WiiISODecryptedPartitionStream(opened.file, part.offset, key))
            for part in self._partitions
        ]


class WiiRVZ(
    WiiDisc,
    meta=_OpticalROMMeta,
    name='Nintendo Wii Optical Disc Image (RVZ)',
    id='nintendo-wii-rvz',
    aliases=frozenset({
        'wii-rvz',
    }),
    file_extensions=frozenset({
        '.rvz',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.WOD_SL,
        OpticalMedia.WOD_DL,
    ),
    ra_hash=RAWiiHash,
    lr_crc=LibRetroWiiSerial,
):
    '''Nintendo Wii Optical Disc images in RVZ format.'''
    __slots__ = (
        '__rvz',
    )

    @classmethod
    def _load(cls: type[WiiRVZ], file: FileObjectInfo) -> ROBinary:
        rvz = RVZFile(file.file)

        if rvz.disc_type is not RVZDiscType.WII:
            raise RVZError(f'Not a Wii RVZ image: {rvz.disc_type}')

        return rvz.open_disc()

    def _open_decrypted_partitions(self: Self, opened: FileObjectInfo) -> list[tuple[int, ROBinary]]:
        rvz = RVZFile(opened.file)
        disc_parts = self._partitions
        result: list[tuple[int, ROBinary]] = []

        for idx, _ in enumerate(rvz.partitions):
            part_type = disc_parts[idx].part_type if idx < len(disc_parts) else WiiPartitionType.DATA
            result.append((part_type, rvz.open_partition_decrypted(idx)))

        return result


class _WADHash(DeferredHash, name='RetroAchievements'):
    '''Compute the rcheevos WiiWare hash over the padded TMD and encrypted content blocks.'''
    __slots__ = ('_value',)

    def __init__(self: Self) -> None:
        self._value = 'Not Supported'

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, WiiWAD):
            raise TypeError('WAD hashing requires a Wii WAD')
        source = rom['patched']
        if _read_at(source, 4, 2) != b'Is':
            return
        tmd = cast(WiiTMD, rom.headers['Title Metadata'])
        digest = hashlib.md5(usedforsecurity=False)
        digest.update(_read_at(source, tmd.offset, tmd.layout.data - tmd.offset))
        offset = tmd.layout.data
        for item in tmd.fields.get_sequence('Contents'):
            size = item.get_value(int, 'Size')
            encrypted = (size + 15) & -16
            digest.update(_read_at(source, offset, min(encrypted, 64 * 1024 * 1024)))
            offset += (size + 63) & -64
        self._value = digest.hexdigest()

    @property
    def value(self: Self) -> str:
        return self._value


class WiiWAD(
    FlatROM, name='Nintendo Wii digital distribution archive in WAD format', id='nintendo-wii-wad',
    aliases=frozenset({'wii-wad'}), file_extensions=frozenset({'.wad'}), platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,), headers=(WiiTMD, WiiFooter), ra_hash=_WADHash, lr_crc=LibRetroCRC,
):
    '''Installable Wii titles with optional encrypted content access.'''
    __slots__ = ()
    _keys: ClassVar[tuple[bytes | None, ...]] = ()

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        tmd = cast(WiiTMD, self.headers['Title Metadata'])
        file = self._parts['patched']
        ticket = _read_at(file, tmd.layout.ticket, 0x1F2)
        index = ticket[0x1F1]
        if index < len(self._keys) and (key := self._keys[index]) is not None:
            iv = ticket[0x1DC:0x1E4] + bytes(8)
            title_key = _aes_cbc_decrypt(key, iv, ticket[0x1BF:0x1CF])
            self._parts['fs0'] = _ContentFS(file, tmd, title_key)


NINTENDO_WII: Final = CompoundROMFormat(
    name='Nintendo Wii Optical Disc Image',
    id='nintendo-wii',
    aliases=frozenset({
        'wii',
    }),
    platform=PLATFORM,
    formats=(
        WiiISO,
        WiiRVZ,
    ),
)


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (
    WiiISO,
    WiiRVZ,
    WiiWAD,
    NINTENDO_WII,
)
