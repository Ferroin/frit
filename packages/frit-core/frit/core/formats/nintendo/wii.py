# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Nintendo Wii Optical Disc images in ISO, GCZ, CISO, WBFS, RVZ, WIA, and NFS formats, and for
   Wii digital titles in WAD format.'''

import io
import logging
import struct

from dataclasses import dataclass
from enum import IntEnum, StrEnum, unique
from typing import TYPE_CHECKING, cast
lazy import hashlib
lazy import os

lazy from pathlib import Path

from ._fst import _DiscFilesystem
from .wad import WiiFooter, WiiTMD, _aes_cbc_decrypt, _ContentFS
from ..platform import Platform
from ...rom.base import CompoundROMFormat, ROMFile, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import DeferredHash, LibRetroCRC, RANotSupported
from ...rom.optical.base import LibRetroDescriptorCRC, OpticalMedia, OpticalROM, UnscannedImageMixin, _OpticalROMMeta
from ...rom.optical.convert import optical_converter
from ...rom.optical.retroarch import LibRetroBareImage
from ...types.format import PRIORITY_DIRECTORY, PRIORITY_MULTI_FILE
lazy from .gamecube import _RA_MAX_HEADER_SIZE
lazy from .._plugin.wii import wii_keys
lazy from ...file import open_file, retain_loaded_resources, retain_opened_file
lazy from ...rom.helpers.executable.dol import parse_dol_header
lazy from ...rom.optical import retroarch
lazy from ...rom.optical.base import SiblingFiles
lazy from ...rom.optical.gcwii import (
    NFS_FIRST_FILE,
    NFS_KEY_PATH,
    WBFS_MAX_FILES,
    BlockStream,
    CISOFile,
    DiscImageError,
    GCZFile,
    NFSFile,
    WBFSFile,
    decrypt_wii_sectors,
    standard_disc_size,
)
lazy from ...rom.optical.isz import isz_capacity, isz_shared_names, load_isz_image
lazy from ...rom.optical.nkit import open_nkit, reject_nkit
lazy from ...rom.optical.rvz import WII_SECTOR_DATA_SIZE, WII_SECTOR_HEADER_SIZE, WII_SECTOR_SIZE, RVZDiscStream, RVZDiscType, RVZFile, open_image
lazy from ...types.cache import Cache
lazy from ...types.exceptions import FRITException
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import preserve_stream_position

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence
    from typing import Any, ClassVar, Final, Self

    from ...file import FileObjectInfo
    from ...file.node import Archive
    from ...file.patch import Patch
    from ...rom.base import ROM, ROMPart
    from ...types.file import ROBinary
    from ...types.info import InfoDict, InfoProp

_LOGGER: Final = logging.getLogger(__name__)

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
_APPLOADER_HEADER: Final = struct.Struct('>10s6xLLL4x')
_BOOT_INFO: Final = struct.Struct('>LL24xLLLL')
_BOOT_INFO_OFFSET: Final = 0x400
_APPLOADER_OFFSET: Final = 0x2440
_APPLOADER_HEADER_SIZE: Final = 0x20
_DOL_HEADER_SIZE: Final = 0xD8

_HASHES_DISABLED_OFFSET: Final = 0x60
_ENCRYPTION_DISABLED_OFFSET: Final = 0x61

#: The number of sectors decrypted at once by partition streams.
_DECRYPT_SECTORS: Final = 16
_LIBRETRO_PROBE_SIZE: Final = 0x440

_TICKET_KEY_OFFSET: Final = 0x1BF
_TICKET_TITLE_ID_OFFSET: Final = 0x1DC
_PART_DATA_OFFSET_FIELD: Final = 0x2B8
_PART_DATA_SIZE_FIELD: Final = 0x2BC
_PART_TMD_FIELDS: Final = 0x2A4
_PART_TMD_STRUCT: Final = struct.Struct('>II')

_DOL_OFFSET_FIELD: Final = 0x420

#: The limits of what rcheevos hashes of a Wii disc.
_RA_DISC_HEADER_SIZE: Final = 0x80
_RA_MAX_PARTITIONS: Final = 16
_RA_MAX_SECTORS: Final = 1024
#: The most data read at once when hashing DOL segments, whose sizes are not trusted.
_RA_READ_SIZE: Final = 0x10_0000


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


class _WiiPartitionStream:
    '''Seekable read-only ``ROBinary`` stream of the data of a Wii partition stored as on a disc.

       The data of each 0x8000-byte sector follows its 0x400-byte hash header, and is decrypted with AES-128-CBC using
       the title key of the partition, which is decrypted with `common_key`, and the IV stored in the encrypted hash
       header. If `common_key` is None, the data is stored unencrypted. If `hashed` is false, the data is stored
       contiguously, without hash headers or encryption.'''
    __slots__ = (
        '__weakref__',
        '__cache',
        '__data_offset',
        '__data_size',
        '__hashed',
        '__pos',
        '__source',
        '__title_key',
    )

    def __init__(self: Self, source: ROBinary, part_offset: int, common_key: bytes | None, *, hashed: bool = True) -> None:
        self.__source = source
        self.__hashed = hashed
        self.__title_key: bytes | None = None

        if hashed and common_key is not None:
            enc_title_key = _read_at(source, part_offset + _TICKET_KEY_OFFSET, 16)
            title_id = _read_at(source, part_offset + _TICKET_TITLE_ID_OFFSET, 8)
            self.__title_key = _aes_cbc_decrypt(common_key, title_id + bytes(8), enc_title_key)

        data_off4 = int.from_bytes(_read_at(source, part_offset + _PART_DATA_OFFSET_FIELD, 4), 'big')
        data_size4 = int.from_bytes(_read_at(source, part_offset + _PART_DATA_SIZE_FIELD, 4), 'big')
        self.__data_offset = part_offset + (data_off4 << 2)
        self.__data_size = ((data_size4 << 2) // WII_SECTOR_SIZE) * WII_SECTOR_DATA_SIZE if hashed else data_size4 << 2
        self.__pos = 0
        self.__cache = Cache[int, bytes](maxsize=4)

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

    def __batch(self: Self, index: int) -> bytes:
        '''The data of the sectors of a batch of `_DECRYPT_SECTORS` sectors.'''
        cached = self.__cache.get(index)
        if cached is not None:
            return cached

        first = index * _DECRYPT_SECTORS
        count = min(_DECRYPT_SECTORS, -(-self.__data_size // WII_SECTOR_DATA_SIZE) - first)
        raw = _read_at(self.__source, self.__data_offset + first * WII_SECTOR_SIZE, count * WII_SECTOR_SIZE)

        if self.__title_key is None:
            data = b''.join(raw[off + WII_SECTOR_HEADER_SIZE:off + WII_SECTOR_SIZE] for off in range(0, len(raw), WII_SECTOR_SIZE))
        else:
            data = decrypt_wii_sectors(self.__title_key, raw)

        self.__cache[index] = data
        return data

    def read(self: Self, size: int = -1) -> bytes:
        if self.__pos >= self.__data_size or size == 0:
            return b''

        end = self.__data_size if size < 0 else min(self.__data_size, self.__pos + size)

        if not self.__hashed:
            data = _read_at(self.__source, self.__data_offset + self.__pos, end - self.__pos)
            self.__pos = end
            return data

        batch_size = _DECRYPT_SECTORS * WII_SECTOR_DATA_SIZE
        out = bytearray()
        pos = self.__pos

        while pos < end:
            index, in_batch = divmod(pos, batch_size)
            batch = self.__batch(index)
            take = min(end - pos, len(batch) - in_batch)
            out.extend(batch[in_batch:in_batch + take])
            pos += take

        self.__pos = pos
        return bytes(out)


class _WiiPartitionFS(_DiscFilesystem):
    '''Read-only Wii partition filesystem parsed from its FST.'''
    __slots__ = ()

    FORMAT: ClassVar[str] = 'WiiFST'

    def __init__(self: Self, source: ROBinary) -> None:
        boot_bytes = _read_at(source, _BOOT_INFO_OFFSET, _BOOT_INFO.size)
        _, _, _, fst_offset, fst_size, _ = _BOOT_INFO.unpack(boot_bytes)
        super().__init__(source, fst_offset << 2, fst_size << 2, file_shift=2, encoding='utf-8')


class LibRetroWiiSerial(
    DeferredHash,
    name='Disc ID',
):
    '''Deferred hash for the libretro playlist ID of Wii disc images that RetroArch reads the serial number of.

       RetroArch's database scanner reads the serial number of WBFS, RVZ, WIA, and NKit ISO images from the start
       of the file as it is stored, and that of CISO images from the start of the disc they hold, as described for
       frit.core.rom.optical.retroarch.serial(). For Wii discs, this is the 6-character disc ID followed by the
       multi-disc suffix, recorded as `<serial>|serial`. RetroArch records no ID for images it finds no serial number
       in, so the value is then `Not Supported`.

       Other ISO images use frit.core.rom.optical.retroarch.LibRetroBareImage, as they are also detected by their
       contents with file extensions that RetroArch does not read the serial number for. For them, and for ISZ, GCZ, and
       NFS images, which RetroArch does not read, this is the derived libretro ID, and the serial number is read from the
       start of the disc, as it would be from an ISO image of it.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, WiiDisc):
            raise TypeError(f'LibRetroWiiSerial only supports WiiDisc, got {type(rom).__name__}')

        # RetroArch only decodes the first 0x440 bytes of CISO images. They hold everything that it uses of Wii
        # discs, so no more than that is decoded for the derived ID either.
        decoded = isinstance(rom, (WiiCISO, WiiGCZ, WiiISO, WiiNFS, WiiNKitGCZ))
        data, size = (rom['data'], _LIBRETRO_PROBE_SIZE) if decoded else (rom['raw'], retroarch.SCAN_SIZE)

        with preserve_stream_position(data):
            data.seek(0)
            serial = retroarch.serial(data.read(size), rom._libretro_source)

        self.__value = 'Not Supported' if serial is None else f'{serial}|serial'

    @property
    def value(self: Self) -> str:
        return self.__value


def _ra_partition_data(disc: ROBinary, offset: int) -> Iterator[bytes]:
    '''Yield the data that rcheevos hashes for an unencrypted partition whose data starts at `offset`.

       This follows rc_hash_nintendo_disc_partition() in rcheevos (src/hash/rc_hash_disc.c) for Wii discs, which
       multiplies both the offsets and the sizes in the header of the boot DOL by 4.'''
    _, _, app_size, app_trailer = _APPLOADER_HEADER.unpack(_read_at(disc, offset + _APPLOADER_OFFSET, _APPLOADER_HEADER_SIZE))
    # The size is a 32-bit unsigned integer in rcheevos.
    header_size = (_APPLOADER_OFFSET + _APPLOADER_HEADER_SIZE + app_size + app_trailer) & 0xFFFF_FFFF
    yield _read_at(disc, offset, min(_RA_MAX_HEADER_SIZE, header_size))

    dol_offset = int.from_bytes(_read_at(disc, offset + _DOL_OFFSET_FIELD, 4), 'big') << 2

    for segment_offset, segment_size in parse_dol_header(_read_at(disc, offset + dol_offset, _DOL_HEADER_SIZE)):
        start = offset + (segment_offset << 2)
        end = start + (segment_size << 2)

        for position in range(start, end, _RA_READ_SIZE):
            yield _read_at(disc, position, min(_RA_READ_SIZE, end - position))


def _ra_disc_data(rom: WiiDisc) -> Iterator[bytes]:
    '''Yield the data of a Wii disc that rcheevos hashes, in order.

       This follows rc_hash_wii_disc() in rcheevos (src/hash/rc_hash_disc.c). It reads the data of a partition from the
       offset in the partition header without adding the offset of the partition, so that is done here as well.
       Raises ValueError for discs that rcheevos does not hash, and for discs that do not hold all of the data.'''
    disc = rom._disc_file
    partitions = rom._partitions

    if not 0 < len(partitions) <= _RA_MAX_PARTITIONS:
        raise ValueError(f'RetroAchievements does not hash Wii discs with {len(partitions)} partitions')

    header = bytearray(_read_at(disc, 0, _RA_DISC_HEADER_SIZE))

    if isinstance(rom, WiiNFS):
        # NFS images store partitions decrypted, which Dolphin indicates by changing the disc header it provides.
        header[_ENCRYPTION_DISABLED_OFFSET] = 1

    yield bytes(header)
    yield _read_at(disc, _REGION_OFFSET, 4)

    for part in partitions:
        if part.part_type == WiiPartitionType.UPDATE:
            continue

        tmd_size, tmd_offset4 = _PART_TMD_STRUCT.unpack(_read_at(disc, part.offset + _PART_TMD_FIELDS, _PART_TMD_STRUCT.size))
        yield _read_at(disc, part.offset + (tmd_offset4 << 2), min(tmd_size, WII_SECTOR_DATA_SIZE))

        data_offset = int.from_bytes(_read_at(disc, part.offset + _PART_DATA_OFFSET_FIELD, 4), 'big') << 2
        data_size = int.from_bytes(_read_at(disc, part.offset + _PART_DATA_SIZE_FIELD, 4), 'big') << 2

        if header[_ENCRYPTION_DISABLED_OFFSET]:
            yield from _ra_partition_data(disc, data_offset)
            continue

        for sector in range(min(data_size // WII_SECTOR_SIZE, _RA_MAX_SECTORS)):
            yield _read_at(disc, data_offset + sector * WII_SECTOR_SIZE + WII_SECTOR_HEADER_SIZE, WII_SECTOR_DATA_SIZE)


class RAWiiHash(
    DeferredHash,
    name='RetroAchievements',
):
    '''Deferred hash computing the RetroAchievements hash of a Wii disc.

       The hash covers the disc header, the region code, and the title metadata and start of the data of each partition
       other than update partitions. Partitions are hashed as they are stored on the disc, so encrypted partitions do
       not need the common key. The value is `Not Supported` if the image does not hold all of the hashed data.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = 'Not Supported'

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, WiiDisc):
            raise TypeError(f'RAWiiHash only supports WiiDisc, got {type(rom).__name__}')

        digest = hashlib.md5(usedforsecurity=False)

        try:
            with preserve_stream_position(rom._disc_file):
                for data in _ra_disc_data(rom):
                    digest.update(data)
        except ValueError:
            self.__value = 'Not Supported'
            return

        self.__value = digest.hexdigest()

    @property
    def value(self: Self) -> str:
        return self.__value


class WiiDisc(
    OpticalROM,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for Nintendo Wii Optical Disc images.'''
    __slots__ = (
        '__disc',
        '__file',
    )

    def __init__(self: Self, path: Path, /, *, skip_container_formats: Collection[str] = (), **kwargs: Any) -> None:
        super().__init__(path, skip_container_formats=skip_container_formats)

        try:
            opened = open_file(path, skip_container_formats=skip_container_formats)
            with retain_opened_file(opened):
                self.__file, files = self._load_files(opened, report=True)
                with retain_loaded_resources(self.__file, *(stream for _, stream in files), borrowed=(opened.file, opened.unpatched_file)):
                    self.__disc = _analyze(self.__file)
        except (FRITException, NotImplementedError, OSError, ValueError) as exc:
            raise InvalidFormat(f'{path} is not a Wii disc image: {exc}') from exc

        self._parts['raw'] = ROMFile(file=opened.unpatched_file, name=path.name)

        for index, (name, stream) in enumerate(files, 1):
            self._parts[f'file{index:02}'] = ROMFile(file=stream, name=name)

        self._parts['data'] = ROMFile(file=self.__file, name='ROM data')
        self._parts['track01'] = ROMFile(file=self.__file, name='Track 01')

        for idx, (_, dec_stream) in enumerate(self._open_decrypted_partitions(opened)):
            try:
                self._parts[f'fs{idx}'] = _WiiPartitionFS(dec_stream)
            except (OSError, ValueError):
                continue

    @classmethod
    def _load(cls: type[WiiDisc], file: FileObjectInfo) -> ROBinary:
        '''Return the decoded disc data of an image opened by frit.core.file.open_file().'''
        raise NotImplementedError

    @classmethod
    def _load_files(
        cls: type[WiiDisc], file: FileObjectInfo, *, report: bool = False,
    ) -> tuple[ROBinary, tuple[tuple[str, ROBinary], ...]]:
        '''Return the decoded disc data of an image opened by frit.core.file.open_file(), and any other files it uses.

           The other files are given as pairs of their names and data, leaving out the file that was opened. Problems
           that do not prevent the image from being read are logged as warnings only if `report` is True, so that
           they are reported when a ROM is loaded but not when files are checked against the format. The default
           implementation returns the data returned by _load() and no other files.'''
        return cls._load(file), ()

    def _open_decrypted_partitions(self: Self, opened: FileObjectInfo) -> list[tuple[int, ROBinary]]:
        raise NotImplementedError

    @property
    def _partitions(self: Self) -> tuple[_PartitionInfo, ...]:
        return self.__disc.partitions

    @property
    def _disc_file(self: Self) -> ROBinary:
        '''The decoded data of the disc.'''
        return self.__file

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
    def _whole_hash_data(self: Self) -> ROMPart | None:
        if isinstance(self.__file, BlockStream) and not self.__file.complete:
            return None
        return self._hash_data

    @property
    def header(self: Self) -> frozendict[str, InfoProp]:
        '''The parsed Wii disc header.'''
        return self.__disc.header

    @property
    def game_id(self: Self) -> str:
        '''The six-character game ID (game code + maker code).'''
        return cast(str, self.__disc.header['game_code']) + cast(str, self.__disc.header['maker_code'])

    @property
    def serial(self: Self) -> str | None:
        '''The four-character game code if it consists of ASCII letters and digits.'''
        code = cast(str, self.__disc.header['game_code'])
        return code if code.isascii() and code.isalnum() else None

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


def _open_disc_partitions(
    disc: ROBinary, partitions: Sequence[_PartitionInfo], common_key: bytes | None, *, encrypted: bool = True,
) -> list[tuple[int, ROBinary]]:
    '''Open the partitions of a disc that stores them as on a disc, as described for _WiiPartitionStream.

       Discs that disable hashes or encryption in their disc header, and the discs of images that store them
       decrypted, which `encrypted` indicates, are read without decryption. Other discs are only read if the common
       key is available.'''
    flags = _read_at(disc, _HASHES_DISABLED_OFFSET, 2)
    hashed = flags[0] == 0
    encrypted = encrypted and hashed and flags[1] == 0

    if encrypted and common_key is None:
        return []

    return [
        (part.part_type, _WiiPartitionStream(disc, part.offset, common_key if encrypted else None, hashed=hashed))
        for part in partitions
    ]


class _EncryptedWiiDisc(
    WiiDisc,
    meta=_OpticalROMMeta,
    base=True,
):
    '''Base class for images of Wii discs that store the encrypted partitions of the disc as is.

       The common key of the `nintendo_wii` plugin loaded by the active plugin manager is captured as partition streams are
       opened during construction. Existing objects and their derived title keys are unaffected by subsequent plugin
       configuration changes or unloading.'''
    __slots__ = ()

    def _open_decrypted_partitions(self: Self, opened: FileObjectInfo) -> list[tuple[int, ROBinary]]:
        return _open_disc_partitions(self._disc_file, self._partitions, wii_keys()[0])


class WiiISO(
    _EncryptedWiiDisc,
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
    lr_crc=LibRetroBareImage,
    libretro_derived_id=LibRetroWiiSerial,
    converter=optical_converter('disc', 'nintendo-wii', 'ciso', 'gcz', 'nfs', 'rvz', 'wbfs', 'wia', 'isz', 'nkit-iso', 'nkit-gcz'),
):
    '''Nintendo Wii Optical Disc images in ISO format.

       RetroArch's database scanner only reads the disc ID of images with the `.iso` extension, so the libretro ID is
       the CRC32 of the file for others, such as `.gcm`. The derived libretro ID is always the disc ID.'''
    __slots__ = ()

    @property
    def libretro_derived_id_first(self: Self) -> bool:
        # The libretro ID is only the CRC32 of the whole file if RetroArch does not read the image.
        return not retroarch.is_iso_name(self._libretro_source)

    @classmethod
    def _load(cls: type[WiiISO], file: FileObjectInfo) -> ROBinary:
        return reject_nkit(file.file)


class WiiISZ(
    UnscannedImageMixin,
    WiiISO,
    meta=_OpticalROMMeta,
    name='Nintendo Wii Optical Disc Image (ISZ)',
    id='nintendo-wii-isz',
    aliases=frozenset({
        'wii-isz',
    }),
    file_extensions=frozenset({'.isz'}),
    priority=PRIORITY_MULTI_FILE,
    platform=PLATFORM,
    multi_file=True,
    media_types=(
        OpticalMedia.WOD_SL,
        OpticalMedia.WOD_DL,
    ),
    ra_hash=RAWiiHash,
    lr_crc=LibRetroDescriptorCRC,
    libretro_derived_id=LibRetroWiiSerial,
):
    '''UltraISO compressed image of the corresponding disc.

       RetroArch's database scanner does not decode ISZ images, so the libretro ID is the CRC32 of the ISZ file.
       The derived libretro ID is that of the disc.'''
    __slots__ = ()

    @property
    def _shared_names(self: Self) -> Mapping[str, str]:
        return isz_shared_names(self.path.name, self._separate_names)

    @classmethod
    def _load(cls: type[WiiISZ], file: FileObjectInfo) -> ROBinary:
        return load_isz_image(file, max_size=isz_capacity(cls.META.media))[0]

    @classmethod
    def _load_files(
        cls: type[WiiISZ], file: FileObjectInfo, *, report: bool = False,
    ) -> tuple[ROBinary, tuple[tuple[str, ROBinary], ...]]:
        return load_isz_image(file, max_size=isz_capacity(cls.META.media))


class WiiGCZ(
    UnscannedImageMixin,
    _EncryptedWiiDisc,
    meta=_OpticalROMMeta,
    name='Nintendo Wii Optical Disc Image (GCZ)',
    id='nintendo-wii-gcz',
    aliases=frozenset({
        'wii-gcz',
    }),
    file_extensions=frozenset({
        '.gcz',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.WOD_SL,
        OpticalMedia.WOD_DL,
    ),
    ra_hash=RAWiiHash,
    lr_crc=LibRetroDescriptorCRC,
    libretro_derived_id=LibRetroWiiSerial,
):
    '''Nintendo Wii Optical Disc images in Dolphin's GCZ format.

       RetroArch's database scanner does not decode GCZ images, so the libretro ID is the CRC32 of the GCZ file. The
       derived libretro ID is the disc ID of the disc.'''
    __slots__ = ()
    _CANONICAL_IMAGE = True

    @classmethod
    def _load(cls: type[WiiGCZ], file: FileObjectInfo) -> ROBinary:
        return reject_nkit(GCZFile(file.file).open_disc())


class WiiCISO(
    _EncryptedWiiDisc,
    meta=_OpticalROMMeta,
    name='Nintendo Wii Optical Disc Image (CISO)',
    id='nintendo-wii-ciso',
    aliases=frozenset({
        'wii-ciso',
    }),
    file_extensions=frozenset({
        '.ciso',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.WOD_SL,
        OpticalMedia.WOD_DL,
    ),
    ra_hash=RAWiiHash,
    lr_crc=LibRetroWiiSerial,
):
    '''Nintendo Wii Optical Disc images in CISO format.

       CISO images do not record the size of the disc, so it is read as the smallest Wii Optical Disc that holds all
       of the data in the image.'''
    __slots__ = ()

    @classmethod
    def _load(cls: type[WiiCISO], file: FileObjectInfo) -> ROBinary:
        ciso = CISOFile(file.file)
        return ciso.open_disc(standard_disc_size(ciso.used_size, ciso.block_size, wii=True))


def _wbfs_file_name(name: str, index: int) -> str:
    '''The name of file `index` of the split WBFS image that has a file named `name`.

       As for Dolphin, the names differ only in their last character, which is the index of the file, or `s` for the
       first file. The case of the name is kept.'''
    first = 'S' if name[-4:-1].isupper() else 's'
    return name[:-1] + (first if index == 0 else str(index))


def _wbfs_file_index(name: str) -> int | None:
    '''The index of a file of a WBFS image in the image, from its name, or None if it is not named as one.'''
    extension = name[-5:].lower()

    if extension == '.wbfs':
        return 0

    if extension[:4] == '.wbf' and extension[4] in '123456789':
        return int(extension[4])

    return None


class WiiWBFS(
    _EncryptedWiiDisc,
    meta=_OpticalROMMeta,
    name='Nintendo Wii Optical Disc Image (WBFS)',
    id='nintendo-wii-wbfs',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'wii-wbfs',
    }),
    file_extensions=frozenset({
        '.wbfs',
        *(f'.wbf{index}' for index in range(1, 10)),
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.WOD_SL,
        OpticalMedia.WOD_DL,
    ),
    ra_hash=RAWiiHash,
    lr_crc=LibRetroWiiSerial,
):
    '''Nintendo Wii Optical Disc images in WBFS format.

       WBFS images do not record the size of the disc, so it is read as the smallest Wii Optical Disc that holds all
       of the data in the image.

       As for Dolphin, an image may be split into several files: the `.wbfs` file, which holds the WBFS header, and
       files with the same name but the extensions `.wbf1` through `.wbf9`, which are found next to it in order until
       one is missing. Files that are found after a missing one, or that lie entirely beyond the end of the image
       that the WBFS header gives, are ignored with a warning. `file01` and onwards are the files of the image other
       than the one that was opened. An image opened from one of its later files is read from its `.wbfs` file, with
       a warning. If the files hold less data than the WBFS header gives, as when some of them are missing, the image
       is still read with a warning, and the data that is missing is unavailable: reading it raises an error.'''
    __slots__ = ()

    @property
    def primary_path(self: Self) -> Path:
        '''The path of the `.wbfs` file of the image, which differs from the path used to load it when that is a later file.'''
        name = self.path.name
        return self.path if _wbfs_file_index(name) in {0, None} else self.path.with_name(_wbfs_file_name(name, 0))

    @property
    def _shared_names(self: Self) -> Mapping[str, str]:
        # The names of all files of the image have the same length, as only their last characters differ.
        name = self.path.name
        shared = len(self.path.stem) if _wbfs_file_index(name) is None else len(name) - 5
        return frozendict((file, file[shared:]) for file in (name, *self._separate_names))

    @classmethod
    def _primary_member(cls: type[WiiWBFS], archive: Archive) -> str | None:
        '''Return the only `.wbfs` file in an archive, or None if there is not exactly one.'''
        members = tuple(filter(lambda x: not x.endswith('/') and _wbfs_file_index(Path(x).name) == 0, archive.members))
        return members[0] if len(members) == 1 else None

    @classmethod
    def _load(cls: type[WiiWBFS], file: FileObjectInfo) -> ROBinary:
        return cls._load_files(file)[0]

    @classmethod
    def _load_files(
        cls: type[WiiWBFS], file: FileObjectInfo, *, report: bool = False,
    ) -> tuple[ROBinary, tuple[tuple[str, ROBinary], ...]]:
        name = file.path.name
        opened = _wbfs_file_index(name)
        files: list[tuple[str, ROBinary | None]] = []
        ignored: list[str] = []

        if opened is None:
            files.append((name, None))
        else:
            siblings = SiblingFiles(file.path.parent, file.node.skip_container_formats)
            first = _wbfs_file_name(name, 0)

            if opened != 0:
                if report:
                    _LOGGER.warning(f'{name} is not the first file of a split WBFS image, reading the image from {first}')

                try:
                    files.append((first, siblings[first]))
                except KeyError as exc:
                    raise DiscImageError(f'Missing WBFS image file: {first}') from exc
            else:
                files.append((name, None))

            for index in range(1, WBFS_MAX_FILES):
                part = _wbfs_file_name(name, index)

                if index == opened:
                    files.append((part, None))
                    continue

                try:
                    files.append((part, siblings[part]))
                except KeyError:
                    if report:
                        later = (_wbfs_file_name(name, x) for x in range(index + 1, WBFS_MAX_FILES))
                        ignored.extend(x for x in later if x == name or x in siblings)

                    break

        wbfs = WBFSFile(tuple(file.file if stream is None else stream for _, stream in files))
        unused = [part for part, _ in files[wbfs.file_count:]]
        del files[wbfs.file_count:]

        if name in unused:
            raise DiscImageError(f'{name} is not used by the WBFS image {files[0][0]}')

        if report and (ignored := unused + ignored):
            _LOGGER.warning(f'Ignoring files that are not used by the WBFS image {files[0][0]}: {", ".join(ignored)}')

        if report and wbfs.missing_size:
            _LOGGER.warning(
                f'WBFS image {files[0][0]} is missing {wbfs.missing_size} bytes of data, which are unavailable: '
                f'{_wbfs_file_name(name, len(files))} is missing, or a file of the image is truncated',
            )

        others = tuple((part, stream) for part, stream in files if stream is not None)
        return wbfs.open_disc(standard_disc_size(wbfs.used_size, wbfs.sector_size, wii=True)), others


def _open_rvz_partitions(image: RVZFile, partitions: Sequence[_PartitionInfo]) -> list[tuple[int, ROBinary]]:
    '''Open the decrypted partitions of a WIA or RVZ image, typed as in the partition table of the disc.'''
    return [
        (partitions[idx].part_type if idx < len(partitions) else WiiPartitionType.DATA, image.open_partition_decrypted(idx))
        for idx in range(len(image.partitions))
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
    converter=optical_converter(
        'rvz', 'nintendo-wii', 'ciso', 'gcz', 'iso', 'isz', 'nfs', 'wbfs', 'wia', 'nkit-iso', 'nkit-gcz',
        plugin_id='nintendo_wii',
    ),
):
    '''Nintendo Wii Optical Disc images in RVZ format.'''
    __slots__ = ()
    _CANONICAL_IMAGE = True

    @classmethod
    def _load(cls: type[WiiRVZ], file: FileObjectInfo) -> ROBinary:
        return open_image(file.file, wia=False, disc_type=RVZDiscType.WII).open_disc()

    def _open_decrypted_partitions(self: Self, opened: FileObjectInfo) -> list[tuple[int, ROBinary]]:
        # The image opened by _load() is reused, as opening it again parses its headers and tables a second time.
        image = cast(RVZDiscStream, self._disc_file).image
        if image.partitions:
            return _open_rvz_partitions(image, self._partitions)
        return _open_disc_partitions(self._disc_file, self._partitions, wii_keys()[0])


class WiiWIA(
    WiiDisc,
    meta=_OpticalROMMeta,
    name='Nintendo Wii Optical Disc Image (WIA)',
    id='nintendo-wii-wia',
    aliases=frozenset({
        'wii-wia',
    }),
    file_extensions=frozenset({
        '.wia',
    }),
    platform=PLATFORM,
    media_types=(
        OpticalMedia.WOD_SL,
        OpticalMedia.WOD_DL,
    ),
    ra_hash=RAWiiHash,
    lr_crc=LibRetroWiiSerial,
):
    '''Nintendo Wii Optical Disc images in WIA format.'''
    __slots__ = ()
    _CANONICAL_IMAGE = True

    @classmethod
    def _load(cls: type[WiiWIA], file: FileObjectInfo) -> ROBinary:
        return open_image(file.file, wia=True, disc_type=RVZDiscType.WII).open_disc()

    def _open_decrypted_partitions(self: Self, opened: FileObjectInfo) -> list[tuple[int, ROBinary]]:
        return _open_rvz_partitions(cast(RVZDiscStream, self._disc_file).image, self._partitions)


def _open_nfs(file: FileObjectInfo) -> tuple[NFSFile, tuple[tuple[str, ROBinary], ...]]:
    '''Open the NFS image whose first file is `file`, returning it and its other files.

       As for Dolphin, the first file must be named `hif_000000.nfs` and be in a directory named `content`, and the key
       is read from the `code/htk.bin` file next to that directory. The other files are given as pairs of their names
       relative to the directory of the first file and their data: the later `hif_NNNNNN.nfs` files in order, followed
       by `../code/htk.bin`.'''
    if file.path.name != NFS_FIRST_FILE or file.path.parent.name != 'content':
        raise DiscImageError(f'NFS images must start with content/{NFS_FIRST_FILE}')

    skip = file.node.skip_container_formats
    siblings = SiblingFiles(file.path.parent, skip)
    count = NFSFile.file_count(file.file)

    try:
        files = [(name, siblings[name]) for name in (f'hif_{index:06}.nfs' for index in range(1, count))]
        # An archive may itself be named `content`, so the directory above it is only used if it is not outside of the archive.
        key_path = Path(os.path.normpath(siblings.path(f'../{NFS_KEY_PATH}')))
        key_file = SiblingFiles(key_path.parent.parent, skip)[NFS_KEY_PATH]
    except KeyError as exc:
        raise DiscImageError(f'Missing NFS image file: {exc.args[0]}') from exc

    nfs = NFSFile((file.file, *(stream for _, stream in files)), _read_at(key_file, 0, 16))
    return nfs, (*files, (f'../{NFS_KEY_PATH}', key_file))


class WiiNFS(
    UnscannedImageMixin,
    WiiDisc,
    meta=_OpticalROMMeta,
    name='Nintendo Wii Optical Disc Image (NFS)',
    id='nintendo-wii-nfs',
    priority=PRIORITY_MULTI_FILE,
    aliases=frozenset({
        'wii-nfs',
    }),
    file_extensions=frozenset({
        '.nfs',
    }),
    multi_file=True,
    platform=PLATFORM,
    media_types=(
        OpticalMedia.WOD_SL,
        OpticalMedia.WOD_DL,
    ),
    ra_hash=RAWiiHash,
    lr_crc=LibRetroDescriptorCRC,
    libretro_derived_id=LibRetroWiiSerial,
):
    '''Nintendo Wii Optical Disc images in the NFS format of Wii titles released for the Wii U.

       NFS images do not record the size of the disc, so it is read as the smallest Wii Optical Disc that holds all of
       the data in the image. Their Wii partitions are stored decrypted, so the data of the disc does not match that
       of an ISO image of the same disc, and the partitions are read without the common key.

       `file01` and onwards are the other files of the image, as described for _open_nfs(): the later
       `hif_NNNNNN.nfs` files, followed by the `htk.bin` file holding the key of the title. An archive holds an NFS
       image if it holds exactly one `content/hif_000000.nfs` file.

       RetroArch's database scanner does not read NFS images, so the libretro ID is the CRC32 of the first file of the
       image. The derived libretro ID is the disc ID.'''
    __slots__ = ()

    @classmethod
    def _primary_member(cls: type[WiiNFS], archive: Archive) -> str | None:
        '''Return the only `content/hif_000000.nfs` file in an archive, or None if there is not exactly one.'''
        first = f'content/{NFS_FIRST_FILE}'
        members = tuple(filter(lambda x: x == first or x.endswith(f'/{first}'), archive.members))
        return members[0] if len(members) == 1 else None

    @classmethod
    def _load(cls: type[WiiNFS], file: FileObjectInfo) -> ROBinary:
        return cls._load_files(file)[0]

    @classmethod
    def _load_files(
        cls: type[WiiNFS], file: FileObjectInfo, *, report: bool = False,
    ) -> tuple[ROBinary, tuple[tuple[str, ROBinary], ...]]:
        nfs, files = _open_nfs(file)
        return nfs.open_disc(standard_disc_size(nfs.used_size, WII_SECTOR_SIZE, wii=True)), files

    def _open_decrypted_partitions(self: Self, opened: FileObjectInfo) -> list[tuple[int, ROBinary]]:
        return _open_disc_partitions(self._disc_file, self._partitions, None, encrypted=False)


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
    FlatROM, name='Nintendo Wii digital distribution archive in WAD format', id='nintendo-wii-wad', priority=PRIORITY_DIRECTORY,
    aliases=frozenset({'wii-wad'}), file_extensions=frozenset({'.wad'}), platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,), headers=(WiiTMD, WiiFooter), ra_hash=_WADHash, lr_crc=LibRetroCRC,
):
    '''Installable Wii titles with optional encrypted content access.'''
    __slots__ = ()

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        tmd = cast(WiiTMD, self.headers['Title Metadata'])
        file = self._parts['patched']
        ticket = _read_at(file, tmd.layout.ticket, 0x1F2)
        index = ticket[0x1F1]
        keys = wii_keys()
        if index < len(keys) and (key := keys[index]) is not None:
            iv = ticket[0x1DC:0x1E4] + bytes(8)
            title_key = _aes_cbc_decrypt(key, iv, ticket[0x1BF:0x1CF])
            self._parts['fs0'] = _ContentFS(file, tmd.layout.data, tmd.layout.data_size, tmd.fields, title_key)


class WiiNKitISO(
    _EncryptedWiiDisc,
    meta=_OpticalROMMeta,
    name='Nintendo Wii Optical Disc Image (NKit ISO)',
    id='nintendo-wii-nkit-iso',
    aliases=frozenset({'wii-nkit-iso'}),
    file_extensions=frozenset({'.nkit.iso'}),
    platform=PLATFORM,
    ra_hash=RANotSupported,
    lr_crc=LibRetroWiiSerial,
    media_types=(OpticalMedia.WOD_SL, OpticalMedia.WOD_DL),
):
    '''Nintendo Wii disc images in NKit ISO format.'''

    __slots__ = ()

    @classmethod
    def _load(cls: type[WiiNKitISO], file: FileObjectInfo) -> ROBinary:
        return open_nkit(file.file, wii=True, gcz=False, common_key=wii_keys()[0])


class WiiNKitGCZ(
    UnscannedImageMixin,
    _EncryptedWiiDisc,
    meta=_OpticalROMMeta,
    name='Nintendo Wii Optical Disc Image (NKit GCZ)',
    id='nintendo-wii-nkit-gcz',
    aliases=frozenset({'wii-nkit-gcz'}),
    file_extensions=frozenset({'.nkit.gcz'}),
    platform=PLATFORM,
    ra_hash=RANotSupported,
    lr_crc=LibRetroDescriptorCRC,
    libretro_derived_id=LibRetroWiiSerial,
    media_types=(OpticalMedia.WOD_SL, OpticalMedia.WOD_DL),
):
    '''Nintendo Wii disc images in NKit GCZ format.

       RetroArch's database scanner does not decode GCZ images, so the libretro ID is the CRC32 of the GCZ file. The
       derived libretro ID is the disc ID of the disc.'''

    __slots__ = ()

    @classmethod
    def _load(cls: type[WiiNKitGCZ], file: FileObjectInfo) -> ROBinary:
        return open_nkit(file.file, wii=True, gcz=True, common_key=wii_keys()[0])


NINTENDO_WII: Final = CompoundROMFormat(
    name='Nintendo Wii Optical Disc Image',
    id='nintendo-wii',
    aliases=frozenset({
        'wii',
    }),
    platform=PLATFORM,
    formats=(
        WiiISO,
        WiiISZ,
        WiiNKitISO,
        WiiNKitGCZ,
        WiiRVZ,
        WiiGCZ,
        WiiWIA,
        WiiCISO,
        WiiWBFS,
        WiiNFS,
    ),
)


#: The formats provided by this module.
FORMATS: Final = (
    NINTENDO_WII,
    WiiCISO,
    WiiGCZ,
    WiiISO,
    WiiISZ,
    WiiNKitISO,
    WiiNKitGCZ,
    WiiNFS,
    WiiRVZ,
    WiiWAD,
    WiiWBFS,
    WiiWIA,
)
