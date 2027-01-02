# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read WIA and Dolphin RVZ disc images and write RVZ images.

   RVZ is closely based on WIA, and both are read as described in Dolphin's WIA/RVZ documentation
   (docs/WiaAndRvz.md), which names the structures used here. The differences between them are handled by
   RVZFile, which reads both. The optional Rust extension accelerates RVZ packing and unpacking,
   WIA PURGE decoding, and Wii partition sector processing.'''

import io
import struct

from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import dataclass
from enum import IntEnum
from typing import TYPE_CHECKING, Final, Self, cast
lazy import bisect
lazy import bz2
lazy import compression.zstd
lazy import hashlib
lazy import lzma

lazy from concurrent.futures import ThreadPoolExecutor, wait
lazy from threading import Lock

lazy from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from ...types.exceptions import FRITException
lazy from ...file.expansion import LimitedExpansionReader, check_expanded_size
lazy from ...threads import get_max_threads, reserve_threads
lazy from ...types.cache import Cache

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from concurrent.futures import Future
    from typing import BinaryIO

    from ...types.file import ROBinary, ROBinaryFile

RVZ_MAGIC: Final[bytes] = b'RVZ\x01'
RVZ_VERSION: Final[int] = 0x01000000
WIA_MAGIC: Final[bytes] = b'WIA\x01'
WIA_VERSION: Final[int] = 0x01000000
WIA_FILE_HEAD_SIZE: Final[int] = 0x48
WIA_DISC_MIN_SIZE: Final[int] = 0xDC
WIA_RAW_DATA_SIZE: Final[int] = 24
RVZ_GROUP_SIZE: Final[int] = 12
WIA_GROUP_SIZE: Final[int] = 8
WIA_PART_DATA_SIZE: Final[int] = 16
WIA_PART_MIN_SIZE: Final[int] = 48
RVZ_MIN_CHUNK_SIZE: Final[int] = 0x8000
WIA_CHUNK_SIZE_UNIT: Final[int] = 0x200000
RVZ_DHEAD_SIZE: Final[int] = 0x80

WII_SECTOR_SIZE: Final[int] = 0x8000
WII_SECTOR_HEADER_SIZE: Final[int] = 0x400
WII_SECTOR_DATA_SIZE: Final[int] = 0x7C00
WII_SUBBLOCK_SIZE: Final[int] = 0x400
WII_SUBBLOCKS_PER_SECTOR: Final[int] = 31
WII_H0_COUNT: Final[int] = 31
WII_H1_COUNT: Final[int] = 8
WII_H2_COUNT: Final[int] = 8
WII_GROUP_SECTORS: Final[int] = 64
_WII_GROUP_TOTAL_SIZE: Final[int] = WII_GROUP_SECTORS * WII_SECTOR_SIZE
_READ_AHEAD_MAX_GROUPS: Final[int] = 4
_READ_AHEAD_BYTES: Final[int] = 8 * 1024 * 1024

type _GroupKey = tuple[str, int, int]

_LFG_SEED_SIZE: Final[int] = 17
_LFG_BUFFER_SIZE: Final[int] = 521
_LFG_J: Final[int] = 32
#: Junk data restarts at every multiple of this offset; see _unpack_rvz().
_LFG_RESTART_INTERVAL: Final[int] = 0x8000

_FILE_HEAD_STRUCT: Final = struct.Struct('>4sIII20sQQ20s')
_DISC_HEAD_STRUCT: Final = struct.Struct('>IIiI128sIIQ20sIQIIQIB7s')
_RAW_DATA_STRUCT: Final = struct.Struct('>QQII')
_GROUP_STRUCT: Final = struct.Struct('>III')
_WIA_GROUP_STRUCT: Final = struct.Struct('>II')
_PURGE_SEGMENT_STRUCT: Final = struct.Struct('>II')
_PURGE_HASH_SIZE: Final[int] = 20
_PART_DATA_STRUCT: Final = struct.Struct('>IIII')
_PART_HEAD_STRUCT: Final = struct.Struct('>16s16s16s')
_EXCEPT_ENTRY_STRUCT: Final = struct.Struct('>H20s')
_U32_STRUCT: Final = struct.Struct('>I')
_U16_STRUCT: Final = struct.Struct('>H')
_LFG_OUTPUT_STRUCT: Final = struct.Struct(f'>{_LFG_BUFFER_SIZE}I')


class RVZError(FRITException, ValueError):
    '''Raised when a WIA or RVZ image is malformed or unsupported.'''


class RVZDiscType(IntEnum):
    '''Disc types supported by WIA and RVZ.'''
    GAMECUBE = 1
    WII = 2


class RVZCompression(IntEnum):
    '''Compression codecs supported by WIA and RVZ.

       PURGE is only used by WIA, and ZSTD only by RVZ.'''
    NONE = 0
    PURGE = 1
    BZIP2 = 2
    LZMA = 3
    LZMA2 = 4
    ZSTD = 5


RVZ_DEFAULT_COMPRESSION: Final[RVZCompression] = RVZCompression.ZSTD
RVZ_DEFAULT_COMPRESSION_LEVEL: Final[int] = 5
RVZ_DEFAULT_CHUNK_SIZE: Final[int] = 0x20000

_RVZ_CODEC_NAMES: Final = frozendict({
    'none': RVZCompression.NONE,
    'bzip2': RVZCompression.BZIP2,
    'lzma': RVZCompression.LZMA,
    'lzma2': RVZCompression.LZMA2,
    'zstd': RVZCompression.ZSTD,
})

_WII_PART_TABLE_OFFSET: Final = 0x40000
_WII_PART_GROUP_STRUCT: Final = struct.Struct('>II')
_WII_PART_ENTRY_STRUCT: Final = struct.Struct('>II')
_WII_HASHES_DISABLED_OFFSET: Final = 0x60
_WII_TICKET_KEY_OFFSET: Final = 0x1BF
_WII_TICKET_TITLE_ID_OFFSET: Final = 0x1DC
_WII_PART_DATA_OFFSET_FIELD: Final = 0x2B8
_WII_PART_DATA_SIZE_FIELD: Final = 0x2BC


def validate_rvz_compression(value: object) -> RVZCompression:
    '''Validate and normalize an RVZ compression codec name or enum value.'''
    if isinstance(value, RVZCompression):
        if value is RVZCompression.PURGE:
            raise ValueError('PURGE compression is only supported for WIA images')
        return value
    if isinstance(value, str):
        codec = _RVZ_CODEC_NAMES.get(value.strip().lower())
        if codec is None:
            raise ValueError(f'Unknown or unsupported RVZ compression codec: {value!r}')
        return codec
    raise TypeError(f'RVZ compression must be a string or RVZCompression, not {value!r}')


def validate_rvz_chunk_size(value: object, *, name: str = 'rvz_block_size') -> int:
    '''Validate an RVZ block (chunk) size in bytes, which is called `name` in errors.'''
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f'{name} must be an integer, not {value!r}')
    if value < WIA_CHUNK_SIZE_UNIT:
        if value < RVZ_MIN_CHUNK_SIZE or value & (value - 1):
            raise ValueError(f'{name} below 2 MiB must be a power of two at least {RVZ_MIN_CHUNK_SIZE} bytes')
    elif value % WIA_CHUNK_SIZE_UNIT:
        raise ValueError(f'{name} at or above 2 MiB must be a multiple of {WIA_CHUNK_SIZE_UNIT} bytes')
    return value


# The parsed record types below are exposed by RVZFile. Keep their positional constructors for callers.
@dataclass(slots=True, frozen=True)
class RVZFileHeader:
    '''Parsed ``wia_file_head_t`` header.'''
    version: int
    version_compatible: int
    disc_size: int
    disc_hash: bytes
    iso_file_size: int
    wia_file_size: int


@dataclass(slots=True, frozen=True)
class RVZDiscHeader:
    '''Parsed ``wia_disc_t`` header.'''
    disc_type: RVZDiscType
    compression: RVZCompression
    compr_level: int
    chunk_size: int
    dhead: bytes
    n_part: int
    part_t_size: int
    part_off: int
    part_hash: bytes
    n_raw_data: int
    raw_data_off: int
    raw_data_size: int
    n_groups: int
    group_off: int
    group_size: int
    compr_data: bytes


@dataclass(slots=True, frozen=True)
class RVZRawDataEntry:
    '''Parsed ``wia_raw_data_t`` entry.'''
    raw_data_off: int
    raw_data_size: int
    group_index: int
    n_groups: int


@dataclass(slots=True, frozen=True)
class RVZGroupEntry:
    '''Parsed ``rvz_group_t`` entry, or ``wia_group_t`` entry of a WIA image.

       The groups of WIA images are always stored with the codec of the image, and never use RVZ packing.'''
    data_off: int
    compressed: bool
    data_size: int
    rvz_packed_size: int


@dataclass(slots=True, frozen=True)
class RVZPartitionDataEntry:
    '''Parsed ``wia_part_data_t`` entry.'''
    first_sector: int
    n_sectors: int
    group_index: int
    n_groups: int


@dataclass(slots=True, frozen=True)
class RVZPartitionEntry:
    '''Parsed ``wia_part_t`` entry.

       Both data entries hold decrypted partition data, starting at the
       start of the partition data with ``pd0``.'''
    part_key: bytes
    pd0: RVZPartitionDataEntry
    pd1: RVZPartitionDataEntry

    @property
    def data_entries(self: Self) -> tuple[RVZPartitionDataEntry, RVZPartitionDataEntry]:
        '''Return the ``pd[0]`` and ``pd[1]`` data entries.'''
        return (self.pd0, self.pd1)


class _LFG:
    '''Dolphin Lagged Fibonacci Generator (j=32, k=521) for RVZ packing.

       Each word of the buffer is output as the bytes `x >> 24`,
       `x >> 18`, `x >> 8`, and `x`, as described in Dolphin's WIA/RVZ
       documentation; note the shift of 18 rather than 16.'''
    __slots__ = (
        '__buffer',
        '__output',
        '__pos',
    )

    def __init__(self: Self, seed: bytes) -> None:
        if len(seed) != _LFG_SEED_SIZE * 4:
            raise RVZError(f'Invalid RVZ LFG seed length: {len(seed)}')

        buf = [0] * _LFG_BUFFER_SIZE
        buf[:_LFG_SEED_SIZE] = struct.unpack('>17I', seed)

        for i in range(_LFG_SEED_SIZE, _LFG_BUFFER_SIZE):
            buf[i] = ((buf[i - 17] << 23) ^ (buf[i - 16] >> 9) ^ buf[i - 1]) & 0xFFFFFFFF

        self.__buffer = buf

        for _ in range(3):
            self.__forward()

        self.__advance()

    def __forward(self: Self) -> None:
        buf = self.__buffer

        for i in range(_LFG_J):
            buf[i] ^= buf[i + _LFG_BUFFER_SIZE - _LFG_J]

        for i in range(_LFG_J, _LFG_BUFFER_SIZE):
            buf[i] ^= buf[i - _LFG_J]

    def __advance(self: Self) -> None:
        '''Advance the state by a full buffer length and prepare the output bytes for the new state.'''
        self.__forward()
        self.__output = _LFG_OUTPUT_STRUCT.pack(*((x & 0xFF00FFFF) | ((x >> 2) & 0x00FF0000) for x in self.__buffer))
        self.__pos = 0

    def skip(self: Self, size: int) -> None:
        '''Advance past the next `size` bytes of output without returning them.'''
        while size:
            if self.__pos == len(self.__output):
                self.__advance()

            take = min(size, len(self.__output) - self.__pos)
            self.__pos += take
            size -= take

    def generate(self: Self, size: int) -> bytes:
        '''Return the next `size` bytes of output.'''
        out = bytearray()

        while len(out) < size:
            if self.__pos == len(self.__output):
                self.__advance()

            take = min(size - len(out), len(self.__output) - self.__pos)
            out.extend(self.__output[self.__pos:self.__pos + take])
            self.__pos += take

        return bytes(out)


def _unpack_rvz(data: bytes, data_offset: int, expected_size: int | None = None) -> bytes:
    '''Decode RVZ-packed data, consuming all of `data`.

       `data_offset` is the offset of the decoded data: relative to the
       start of the disc for raw data, and relative to the start of the
       partition data, not counting hashes, for Wii partition data. Junk
       data generation depends on it, as junk data restarts every 32 KiB
       of the disc.'''
    if expected_size is not None:
        try:
            from frit.native.dolphin import DecodeError, unpack_rvz
        except ImportError:
            pass
        else:
            try:
                return unpack_rvz(data, data_offset, expected_size)
            except DecodeError as exc:
                raise RVZError(str(exc)) from exc

    out = bytearray()
    offset = 0
    total = len(data)

    while offset < total:
        if offset + 4 > total:
            raise RVZError('Truncated RVZ packed chunk header')

        (header,) = _U32_STRUCT.unpack_from(data, offset)
        offset += 4
        size = header & 0x7FFFFFFF

        if header & 0x80000000:
            seed_bytes = _LFG_SEED_SIZE * 4

            if offset + seed_bytes > total:
                raise RVZError('Truncated RVZ LFG seed')

            if expected_size is not None and size > expected_size - len(out):
                raise RVZError('RVZ packed data does not match its expected decoded size')

            lfg = _LFG(data[offset:offset + seed_bytes])
            offset += seed_bytes
            lfg.skip((data_offset + len(out)) % _LFG_RESTART_INTERVAL)
            out.extend(lfg.generate(size))
        else:
            if offset + size > total:
                raise RVZError('Truncated RVZ literal chunk')

            if expected_size is not None and size > expected_size - len(out):
                raise RVZError('RVZ packed data does not match its expected decoded size')

            out.extend(data[offset:offset + size])
            offset += size

    if expected_size is not None and len(out) != expected_size:
        raise RVZError('RVZ packed data does not match its expected decoded size')

    return bytes(out)


def _unpack_group(data: bytes, packed_size: int, data_offset: int, expected_size: int, description: str) -> bytes:
    '''Decode the RVZ-packed data of a group, which `packed_size` (the group's `rvz_packed_size`) gives the size of.'''
    check_expanded_size(expected_size)
    if len(data) != packed_size:
        raise RVZError(f'{description} holds {len(data)} bytes of packed data instead of {packed_size}')

    return _unpack_rvz(data, data_offset, expected_size)


def _decode_lzma1_filter(compr_data: bytes) -> dict[str, int]:
    '''Decode 5-byte LZMA1 properties into a Python ``lzma`` filter dict.'''
    if len(compr_data) < 5:
        raise RVZError('Missing LZMA1 properties in RVZ header')

    prop = compr_data[0]

    if prop >= 225:
        raise RVZError(f'Invalid LZMA1 property byte: {prop}')

    pb = prop // 45
    rem = prop % 45
    lp = rem // 9
    lc = rem % 9
    dict_size = int.from_bytes(compr_data[1:5], 'little')
    return {
        'id': lzma.FILTER_LZMA1,
        'lc': lc,
        'lp': lp,
        'pb': pb,
        'dict_size': dict_size,
    }


def _decode_lzma2_filter(compr_data: bytes) -> dict[str, int]:
    '''Decode 1-byte LZMA2 dictionary size property into a Python ``lzma`` filter dict.'''
    if not compr_data:
        dict_size = 8 * 1024 * 1024
    else:
        prop = compr_data[0]

        if prop > 40:
            raise RVZError(f'Invalid LZMA2 property byte: {prop}')
        elif prop == 40:
            dict_size = 0xFFFFFFFF
        else:
            dict_size = (2 | (prop & 1)) << (prop // 2 + 11)

    return {
        'id': lzma.FILTER_LZMA2,
        'dict_size': dict_size,
    }


def _unpack_purge(data: bytes, start: int, expected_size: int) -> bytes:
    '''Decode WIA PURGE-compressed data of the given decoded size.

       The ``wia_segment_t`` structs start at offset `start` of `data`, after any uncompressed exception lists, and
       are followed by the SHA-1 hash of everything before it, including the exception lists, which is checked.
       Bytes not covered by a segment are zeroes.'''
    check_expanded_size(expected_size)
    try:
        from frit.native.dolphin import CryptoError, DecodeError, unpack_purge
    except ImportError:
        pass
    else:
        try:
            return unpack_purge(data, start, expected_size)
        except (CryptoError, DecodeError) as exc:
            raise RVZError(str(exc)) from exc

    end = len(data) - _PURGE_HASH_SIZE

    if not 0 <= start <= end:
        raise RVZError('Truncated WIA PURGE data')

    out = bytearray(expected_size)
    offset = start
    written = 0

    while offset < end:
        if end - offset < _PURGE_SEGMENT_STRUCT.size:
            raise RVZError('Truncated WIA PURGE segment header')

        seg_offset, seg_size = _PURGE_SEGMENT_STRUCT.unpack_from(data, offset)
        offset += _PURGE_SEGMENT_STRUCT.size

        if seg_size > end - offset:
            raise RVZError('Truncated WIA PURGE segment')

        if seg_offset < written or seg_offset + seg_size > expected_size:
            raise RVZError('Invalid WIA PURGE segment')

        out[seg_offset:seg_offset + seg_size] = data[offset:offset + seg_size]
        offset += seg_size
        written = seg_offset + seg_size

    if hashlib.sha1(data[:end], usedforsecurity=False).digest() != data[end:]:
        raise RVZError('WIA PURGE data SHA-1 mismatch')

    return bytes(out)


def _decompress(data: bytes, codec: RVZCompression, compr_data: bytes, expected_size: int) -> bytes:
    '''Decode a payload, bounded by the configured limit and its format-specific maximum.'''
    if codec is RVZCompression.NONE:
        return data
    if codec is RVZCompression.PURGE:
        return _unpack_purge(data, 0, expected_size)

    source = io.BytesIO(data)
    decoder: bz2.BZ2File | lzma.LZMAFile | compression.zstd.ZstdFile
    if codec is RVZCompression.BZIP2:
        decoder = bz2.BZ2File(source)
    elif codec is RVZCompression.LZMA:
        decoder = lzma.LZMAFile(source, format=lzma.FORMAT_RAW, filters=[_decode_lzma1_filter(compr_data)])
    elif codec is RVZCompression.LZMA2:
        decoder = lzma.LZMAFile(source, format=lzma.FORMAT_RAW, filters=[_decode_lzma2_filter(compr_data)])
    elif codec is RVZCompression.ZSTD:
        decoder = compression.zstd.ZstdFile(source)
    else:  # pragma: no cover
        raise RVZError(f'Unsupported RVZ compression codec: {codec}')

    with LimitedExpansionReader(cast('ROBinaryFile', decoder)) as stream:
        result = stream.read(expected_size + 1)
    if len(result) > expected_size:
        raise RVZError('Oversized decompressed RVZ payload')
    return result


def _raw_data_start(entry: RVZRawDataEntry) -> int:
    '''Return the offset on the disc at which the data stored for a raw data entry starts.

       The stored data starts at `raw_data_off` rounded down to a multiple
       of 0x8000, as described in Dolphin's WIA/RVZ documentation. For
       example, the first entry normally has a `raw_data_off` of 0x80, but
       its data starts at offset 0 of the disc.'''
    return entry.raw_data_off - entry.raw_data_off % WII_SECTOR_SIZE


def _aes_cbc_encrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    '''Encrypt ``data`` using AES-128-CBC.'''
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return encryptor.update(data) + encryptor.finalize()


def _reconstruct_wii_sectors_python(
    part_key: bytes,
    decrypted_data: bytes,
    exceptions: Sequence[tuple[int, bytes]],
    n_sectors: int,
) -> bytes:
    '''Reconstruct encrypted 0x8000-byte Wii sectors from decrypted RVZ sector payloads.

       Hashes are calculated for a full group of WII_GROUP_SECTORS
       sectors, with the data of any sectors past `n_sectors` treated as
       zeroes, as described in Dolphin's WIA/RVZ documentation.'''
    expected_len = n_sectors * WII_SECTOR_DATA_SIZE

    if len(decrypted_data) < expected_len:
        decrypted_data = decrypted_data + bytes(expected_len - len(decrypted_data))

    zero_h0 = hashlib.sha1(bytes(WII_SUBBLOCK_SIZE), usedforsecurity=False).digest() * WII_H0_COUNT

    exc_by_sector: dict[int, list[tuple[int, bytes]]] = {}

    for exc_off, exc_hash in exceptions:
        sec_idx = exc_off // WII_SECTOR_HEADER_SIZE
        in_sec_off = exc_off % WII_SECTOR_HEADER_SIZE
        exc_by_sector.setdefault(sec_idx, []).append((in_sec_off, exc_hash))

    # Build raw sector headers (H0 + H1 + H2) for all sectors in this group.
    h0_list: list[bytes] = []

    for sec in range(n_sectors):
        sec_data = decrypted_data[sec * WII_SECTOR_DATA_SIZE:(sec + 1) * WII_SECTOR_DATA_SIZE]
        h0 = bytearray(WII_H0_COUNT * 20)

        for i in range(WII_SUBBLOCKS_PER_SECTOR):
            sub = sec_data[i * WII_SUBBLOCK_SIZE:(i + 1) * WII_SUBBLOCK_SIZE]
            h0[i * 20:(i + 1) * 20] = hashlib.sha1(sub, usedforsecurity=False).digest()

        h0_list.append(bytes(h0))

    h0_list.extend([zero_h0] * (WII_GROUP_SECTORS - n_sectors))
    h1_list = [
        b''.join(hashlib.sha1(h0, usedforsecurity=False).digest() for h0 in h0_list[subgrp * WII_H1_COUNT:(subgrp + 1) * WII_H1_COUNT])
        for subgrp in range(WII_H2_COUNT)
    ]
    h2 = b''.join(hashlib.sha1(h1, usedforsecurity=False).digest() for h1 in h1_list)

    out = bytearray(n_sectors * WII_SECTOR_SIZE)
    zero_iv = bytes(16)

    for sec in range(n_sectors):
        header = bytearray(WII_SECTOR_HEADER_SIZE)
        header[0:620] = h0_list[sec]
        header[640:800] = h1_list[sec // WII_H1_COUNT]
        header[832:992] = h2

        for in_sec_off, exc_hash in exc_by_sector.get(sec, ()):
            header[in_sec_off:in_sec_off + 20] = exc_hash

        enc_header = _aes_cbc_encrypt(part_key, zero_iv, bytes(header))
        sec_data = decrypted_data[sec * WII_SECTOR_DATA_SIZE:(sec + 1) * WII_SECTOR_DATA_SIZE]
        enc_data = _aes_cbc_encrypt(part_key, enc_header[0x3D0:0x3E0], sec_data)

        base = sec * WII_SECTOR_SIZE
        out[base:base + WII_SECTOR_HEADER_SIZE] = enc_header
        out[base + WII_SECTOR_HEADER_SIZE:base + WII_SECTOR_SIZE] = enc_data

    return bytes(out)


def _reconstruct_wii_sectors(
    part_key: bytes,
    decrypted_data: bytes,
    exceptions: Sequence[tuple[int, bytes]],
    n_sectors: int,
) -> bytes:
    '''Reconstruct a Wii hash group using the optional accelerator when possible.'''
    if len(part_key) != 16:
        raise RVZError('Invalid Wii partition key length')
    if not 0 <= n_sectors <= WII_GROUP_SECTORS:
        raise RVZError('Invalid Wii hash group sector count')

    active_exceptions = []
    for offset, digest in exceptions:
        sector, header_offset = divmod(offset, WII_SECTOR_HEADER_SIZE)
        if not 0 <= sector < n_sectors:
            continue
        if len(digest) != 20:
            raise RVZError('Invalid Wii hash exception length')
        if header_offset > WII_SECTOR_HEADER_SIZE - 20:
            raise RVZError('Wii hash exception lies outside a sector header')
        active_exceptions.append((offset, digest))

    try:
        from frit.native.dolphin import CryptoError, DecodeError, reconstruct_wii_sectors
    except ImportError:
        return _reconstruct_wii_sectors_python(part_key, decrypted_data, active_exceptions, n_sectors)

    packed_exceptions = b''.join(_EXCEPT_ENTRY_STRUCT.pack(offset, digest) for offset, digest in active_exceptions)

    try:
        return reconstruct_wii_sectors(part_key, decrypted_data, packed_exceptions, n_sectors)
    # The arguments are checked above, so this is only reached if the accelerator rejects them anyway.
    except (CryptoError, DecodeError) as exc:  # pragma: no cover
        raise RVZError(str(exc)) from exc


class RVZFile:
    '''Parser and random-access reader for WIA and Dolphin RVZ disc images.'''
    __slots__ = (
        '__disc_header',
        '__file',
        '__file_header',
        '__file_lock',
        '__groups',
        '__is_wia',
        '__partitions',
        '__raw_data',
    )

    def __init__(self: Self, f: ROBinary) -> None:
        self.__file = f
        self.__file_lock = Lock()
        f.seek(0)
        head_bytes = f.read(WIA_FILE_HEAD_SIZE)

        if len(head_bytes) != WIA_FILE_HEAD_SIZE:
            raise RVZError('Truncated RVZ file header')

        (
            magic,
            version,
            version_compatible,
            disc_size,
            disc_hash,
            iso_file_size,
            wia_file_size,
            file_head_hash,
        ) = _FILE_HEAD_STRUCT.unpack(head_bytes)

        if magic not in (RVZ_MAGIC, WIA_MAGIC):
            raise RVZError(f'Invalid RVZ magic: {magic!r}')

        check_expanded_size(iso_file_size)
        self.__is_wia: bool = magic == WIA_MAGIC
        kind = 'WIA' if self.__is_wia else 'RVZ'

        if version_compatible > (WIA_VERSION if self.__is_wia else RVZ_VERSION):
            raise RVZError(f'Unsupported {kind} compatible version: {version_compatible:#010x}')

        expected_head_hash = hashlib.sha1(head_bytes[:0x34], usedforsecurity=False).digest()

        if file_head_hash != expected_head_hash:
            raise RVZError('RVZ file header SHA-1 mismatch')

        if disc_size < WIA_DISC_MIN_SIZE:
            raise RVZError(f'Invalid RVZ disc header size: {disc_size}')

        self.__file_header = RVZFileHeader(
            version=version,
            version_compatible=version_compatible,
            disc_size=disc_size,
            disc_hash=disc_hash,
            iso_file_size=iso_file_size,
            wia_file_size=wia_file_size,
        )

        f.seek(WIA_FILE_HEAD_SIZE)
        disc_bytes = f.read(disc_size)

        if len(disc_bytes) != disc_size:
            raise RVZError('Truncated RVZ disc header')

        if hashlib.sha1(disc_bytes, usedforsecurity=False).digest() != disc_hash:
            raise RVZError('RVZ disc header SHA-1 mismatch')

        (
            disc_type_raw,
            compr_raw,
            compr_level,
            chunk_size,
            dhead,
            n_part,
            part_t_size,
            part_off,
            part_hash,
            n_raw_data,
            raw_data_off,
            raw_data_size,
            n_groups,
            group_off,
            group_size,
            compr_data_len,
            compr_data_buf,
        ) = _DISC_HEAD_STRUCT.unpack_from(disc_bytes, 0)

        try:
            disc_type = RVZDiscType(disc_type_raw)
        except ValueError as exc:
            raise RVZError(f'Unsupported RVZ disc type: {disc_type_raw}') from exc

        try:
            compression = RVZCompression(compr_raw)
        except ValueError as exc:
            raise RVZError(f'Unsupported {kind} compression codec: {compr_raw}') from exc

        if compression is (RVZCompression.ZSTD if self.__is_wia else RVZCompression.PURGE):
            raise RVZError(f'Unsupported {kind} compression codec: {compr_raw}')

        if self.__is_wia:
            if chunk_size == 0 or chunk_size % WIA_CHUNK_SIZE_UNIT:
                raise RVZError(f'Invalid WIA chunk size: {chunk_size}')
        elif chunk_size < WIA_CHUNK_SIZE_UNIT:
            # RVZ chunks smaller than 2 MiB must be powers of two, and larger ones multiples of 2 MiB, as for WIA.
            if chunk_size < RVZ_MIN_CHUNK_SIZE or chunk_size & (chunk_size - 1):
                raise RVZError(f'Invalid RVZ chunk size: {chunk_size}')
        elif chunk_size % WIA_CHUNK_SIZE_UNIT:
            raise RVZError(f'Invalid RVZ chunk size: {chunk_size}')

        if compr_data_len > 7:
            raise RVZError(f'Invalid RVZ compression data length: {compr_data_len}')

        self.__disc_header = RVZDiscHeader(
            disc_type=disc_type,
            compression=compression,
            compr_level=compr_level,
            chunk_size=chunk_size,
            dhead=dhead,
            n_part=n_part,
            part_t_size=part_t_size,
            part_off=part_off,
            part_hash=part_hash,
            n_raw_data=n_raw_data,
            raw_data_off=raw_data_off,
            raw_data_size=raw_data_size,
            n_groups=n_groups,
            group_off=group_off,
            group_size=group_size,
            compr_data=compr_data_buf[:compr_data_len],
        )

        self.__partitions = self.__read_partitions()
        self.__raw_data = self.__read_raw_data()
        self.__groups = self.__read_groups()

    def __read_partitions(self: Self) -> tuple[RVZPartitionEntry, ...]:
        dh = self.__disc_header

        if dh.n_part == 0:
            return ()

        if dh.part_t_size < WIA_PART_MIN_SIZE:
            raise RVZError(f'Invalid RVZ partition entry size: {dh.part_t_size}')

        total = dh.n_part * dh.part_t_size
        self.__file.seek(dh.part_off)
        raw = self.__file.read(total)

        if len(raw) != total:
            raise RVZError('Truncated RVZ partition table')

        if hashlib.sha1(raw, usedforsecurity=False).digest() != dh.part_hash:
            raise RVZError('RVZ partition table SHA-1 mismatch')

        entries: list[RVZPartitionEntry] = []

        for i in range(dh.n_part):
            off = i * dh.part_t_size
            part_key, pd0_bytes, pd1_bytes = _PART_HEAD_STRUCT.unpack_from(raw, off)
            pd0 = RVZPartitionDataEntry(*_PART_DATA_STRUCT.unpack(pd0_bytes))
            pd1 = RVZPartitionDataEntry(*_PART_DATA_STRUCT.unpack(pd1_bytes))
            entries.append(RVZPartitionEntry(part_key=part_key, pd0=pd0, pd1=pd1))

        return tuple(entries)

    def __read_raw_data(self: Self) -> tuple[RVZRawDataEntry, ...]:
        dh = self.__disc_header

        if dh.n_raw_data == 0:
            return ()

        self.__file.seek(dh.raw_data_off)
        compressed = self.__file.read(dh.raw_data_size)

        if len(compressed) != dh.raw_data_size:
            raise RVZError('Truncated RVZ raw data table')

        expected = dh.n_raw_data * WIA_RAW_DATA_SIZE
        raw = _decompress(compressed, dh.compression, dh.compr_data, expected)

        if len(raw) < expected:
            raise RVZError('Truncated decompressed RVZ raw data table')

        return tuple(
            RVZRawDataEntry(*_RAW_DATA_STRUCT.unpack_from(raw, i * WIA_RAW_DATA_SIZE))
            for i in range(dh.n_raw_data)
        )

    def __read_groups(self: Self) -> tuple[RVZGroupEntry, ...]:
        dh = self.__disc_header

        if dh.n_groups == 0:
            return ()

        self.__file.seek(dh.group_off)
        compressed = self.__file.read(dh.group_size)

        if len(compressed) != dh.group_size:
            raise RVZError('Truncated RVZ group table')

        entry_size = WIA_GROUP_SIZE if self.__is_wia else RVZ_GROUP_SIZE
        expected = dh.n_groups * entry_size
        raw = _decompress(compressed, dh.compression, dh.compr_data, expected)

        if len(raw) < expected:
            raise RVZError('Truncated decompressed RVZ group table')

        if self.__is_wia:
            compressed_groups = dh.compression is not RVZCompression.NONE
            return tuple(
                RVZGroupEntry(data_off=data_off4 << 2, compressed=compressed_groups, data_size=data_size, rvz_packed_size=0)
                for data_off4, data_size in _WIA_GROUP_STRUCT.iter_unpack(raw[:expected])
            )

        entries: list[RVZGroupEntry] = []

        for i in range(dh.n_groups):
            data_off4, data_size_raw, rvz_packed_size = _GROUP_STRUCT.unpack_from(raw, i * RVZ_GROUP_SIZE)
            entries.append(
                RVZGroupEntry(
                    data_off=data_off4 << 2,
                    compressed=bool(data_size_raw & 0x80000000),
                    data_size=data_size_raw & 0x7FFFFFFF,
                    rvz_packed_size=rvz_packed_size,
                )
            )

        return tuple(entries)

    @property
    def file_header(self: Self) -> RVZFileHeader:
        '''Return the parsed RVZ file header.'''
        return self.__file_header

    @property
    def is_wia(self: Self) -> bool:
        '''Whether the image is a WIA image rather than an RVZ image.'''
        return self.__is_wia

    @property
    def disc_header(self: Self) -> RVZDiscHeader:
        '''Return the parsed RVZ disc header.'''
        return self.__disc_header

    @property
    def disc_type(self: Self) -> RVZDiscType:
        '''Return the disc type (GameCube or Wii).'''
        return self.__disc_header.disc_type

    @property
    def compression(self: Self) -> RVZCompression:
        '''Return the compression codec used by the RVZ file.'''
        return self.__disc_header.compression

    @property
    def chunk_size(self: Self) -> int:
        '''Return the uncompressed chunk size in bytes.'''
        return self.__disc_header.chunk_size

    @property
    def iso_file_size(self: Self) -> int:
        '''Return the apparent uncompressed ISO size in bytes.'''
        return self.__file_header.iso_file_size

    @property
    def dhead(self: Self) -> bytes:
        '''Return the first 128 bytes of the disc image.'''
        return self.__disc_header.dhead

    @property
    def partitions(self: Self) -> tuple[RVZPartitionEntry, ...]:
        '''Return the parsed Wii partition table entries.'''
        return self.__partitions

    @property
    def raw_data(self: Self) -> tuple[RVZRawDataEntry, ...]:
        '''Return the parsed raw data region descriptors.'''
        return self.__raw_data

    @property
    def groups(self: Self) -> tuple[RVZGroupEntry, ...]:
        '''Return the parsed group descriptors.'''
        return self.__groups

    def read_group_payload(self: Self, group_index: int, expected_size: int, *, data_offset: int) -> bytes:
        '''Read, decompress, and unpack a single RVZ group payload.

           `data_offset` is the offset on the disc of the data the group
           holds, which RVZ unpacking requires.'''
        if group_index < 0 or group_index >= len(self.__groups):
            raise RVZError(f'RVZ group index out of range: {group_index}')

        grp = self.__groups[group_index]

        if grp.data_size == 0:
            return bytes(expected_size)

        with self.__file_lock:
            self.__file.seek(grp.data_off)
            raw = self.__file.read(grp.data_size)

        if len(raw) != grp.data_size:
            raise RVZError(f'Truncated RVZ group {group_index}')

        if grp.compressed:
            raw = _decompress(
                raw, self.__disc_header.compression, self.__disc_header.compr_data, grp.rvz_packed_size or expected_size,
            )

        if grp.rvz_packed_size:
            raw = _unpack_group(raw, grp.rvz_packed_size, data_offset, expected_size, f'RVZ group {group_index}')

        if len(raw) != expected_size:
            raise RVZError(f'RVZ group {group_index} holds {len(raw)} bytes of data instead of {expected_size}')

        return raw

    def read_decrypted_partition_group(
        self: Self,
        part_index: int,
        data_index: int,
        group_offset_idx: int,
    ) -> tuple[bytes, list[list[tuple[int, bytes]]], int]:
        '''Read a group of Wii partition data returning ``(decrypted_data, exception_lists, n_sectors)``.

           `data_index` selects the partition's ``pd[0]`` (0) or ``pd[1]``
           (1) data entry, and `group_offset_idx` the group within it.

           A group holds one exception list for each 2 MiB of disc data
           it covers, or one if it covers less, as described in Dolphin's
           WIA/RVZ documentation. The offsets in each list are relative
           to the start of the data it covers.'''
        part = self.__partitions[part_index]
        pd = part.data_entries[data_index]
        sectors_per_group = self.__disc_header.chunk_size // WII_SECTOR_SIZE
        rem_sectors = pd.n_sectors - group_offset_idx * sectors_per_group
        n_sectors = min(sectors_per_group, rem_sectors)
        data_offset = (pd.first_sector - part.pd0.first_sector + group_offset_idx * sectors_per_group) * WII_SECTOR_DATA_SIZE
        grp_idx = pd.group_index + group_offset_idx
        grp = self.__groups[grp_idx]

        n_lists = max(1, self.__disc_header.chunk_size // _WII_GROUP_TOTAL_SIZE)

        if grp.data_size == 0:
            return bytes(n_sectors * WII_SECTOR_DATA_SIZE), [[] for _ in range(n_lists)], n_sectors

        with self.__file_lock:
            self.__file.seek(grp.data_off)
            raw = self.__file.read(grp.data_size)

        if len(raw) != grp.data_size:
            raise RVZError(f'Truncated RVZ partition group {grp_idx}')

        purge = grp.compressed and self.__disc_header.compression is RVZCompression.PURGE

        # PURGE stores the exception lists uncompressed, so they are decompressed along with the data below.
        if grp.compressed and not purge:
            payload_size = grp.rvz_packed_size or n_sectors * WII_SECTOR_DATA_SIZE
            max_exceptions = n_lists * (2 + 0xFFFF * _EXCEPT_ENTRY_STRUCT.size)
            raw = _decompress(raw, self.__disc_header.compression, self.__disc_header.compr_data, payload_size + max_exceptions)

        exception_lists: list[list[tuple[int, bytes]]] = []
        exc_bytes = 0

        for _ in range(n_lists):
            if len(raw) < exc_bytes + 2:
                raise RVZError(f'Truncated RVZ exception list in group {grp_idx}')

            (n_exceptions,) = _U16_STRUCT.unpack_from(raw, exc_bytes)
            exc_bytes += 2

            if len(raw) < exc_bytes + n_exceptions * _EXCEPT_ENTRY_STRUCT.size:
                raise RVZError(f'Truncated RVZ exception entries in group {grp_idx}')

            exception_lists.append([
                _EXCEPT_ENTRY_STRUCT.unpack_from(raw, exc_bytes + i * _EXCEPT_ENTRY_STRUCT.size)
                for i in range(n_exceptions)
            ])
            exc_bytes += n_exceptions * _EXCEPT_ENTRY_STRUCT.size

        # The exception lists are only padded to a multiple of 4 bytes when they are stored uncompressed.
        if not grp.compressed or self.__disc_header.compression in (RVZCompression.NONE, RVZCompression.PURGE):
            exc_bytes = (exc_bytes + 3) & ~3

        payload = _unpack_purge(raw, exc_bytes, n_sectors * WII_SECTOR_DATA_SIZE) if purge else raw[exc_bytes:]

        if grp.rvz_packed_size:
            payload = _unpack_group(payload, grp.rvz_packed_size, data_offset, n_sectors * WII_SECTOR_DATA_SIZE, f'RVZ partition group {grp_idx}')

        if len(payload) != n_sectors * WII_SECTOR_DATA_SIZE:
            raise RVZError(
                f'RVZ partition group {grp_idx} holds {len(payload)} bytes of data instead of {n_sectors * WII_SECTOR_DATA_SIZE}'
            )

        return payload, exception_lists, n_sectors

    def read_partition_hash_group(
        self: Self,
        part_index: int,
        data_index: int,
        hash_group_idx: int,
    ) -> tuple[bytes, list[tuple[int, bytes]], int]:
        '''Read the data of one Wii hash group returning ``(decrypted_data, exceptions, n_sectors)``.

           A hash group is a group of WII_GROUP_SECTORS sectors (2 MiB of
           disc data) that share an H2 table. `hash_group_idx` selects one
           within the given data entry, which may be held by part of an RVZ
           group or by several of them, depending on the chunk size. The
           exception offsets are relative to the start of the hash group.'''
        pd = self.__partitions[part_index].data_entries[data_index]
        sectors_per_group = self.__disc_header.chunk_size // WII_SECTOR_SIZE
        n_sectors = min(WII_GROUP_SECTORS, pd.n_sectors - hash_group_idx * WII_GROUP_SECTORS)

        if sectors_per_group >= WII_GROUP_SECTORS:
            hash_groups_per_group = sectors_per_group // WII_GROUP_SECTORS
            group_offset_idx, list_idx = divmod(hash_group_idx, hash_groups_per_group)
            payload, exception_lists, _ = self.read_decrypted_partition_group(part_index, data_index, group_offset_idx)
            start = list_idx * WII_GROUP_SECTORS * WII_SECTOR_DATA_SIZE
            return payload[start:start + n_sectors * WII_SECTOR_DATA_SIZE], exception_lists[list_idx], n_sectors

        groups_per_hash_group = WII_GROUP_SECTORS // sectors_per_group
        data: list[bytes] = []
        exceptions: list[tuple[int, bytes]] = []

        for i in range(-(-n_sectors // sectors_per_group)):
            payload, exception_lists, _ = self.read_decrypted_partition_group(
                part_index, data_index, hash_group_idx * groups_per_hash_group + i,
            )
            data.append(payload)
            exceptions.extend((offset + i * sectors_per_group * WII_SECTOR_HEADER_SIZE, h) for offset, h in exception_lists[0])

        return b''.join(data), exceptions, n_sectors

    def open_disc(self: Self) -> RVZDiscStream:
        '''Return a seekable read-only stream of the full reconstructed disc image.'''
        return RVZDiscStream(self)

    def open_partition_decrypted(self: Self, part_index: int) -> RVZDecryptedPartitionStream:
        '''Return a seekable read-only stream of a Wii partition's decrypted payload data.'''
        if part_index < 0 or part_index >= len(self.__partitions):
            raise RVZError(f'Partition index out of range: {part_index}')

        return RVZDecryptedPartitionStream(self, part_index)


def open_image(f: ROBinary, *, wia: bool, disc_type: RVZDiscType) -> RVZFile:
    '''Open a WIA image if `wia` is set, or an RVZ image otherwise, of a disc of the given type.

       Raises RVZError if the file is not such an image.'''
    image = RVZFile(f)
    kind = 'WIA' if wia else 'RVZ'

    if image.is_wia is not wia:
        raise RVZError(f'Not a {kind} image')

    if image.disc_type is not disc_type:
        platform = 'GameCube' if disc_type is RVZDiscType.GAMECUBE else 'Wii'
        raise RVZError(f'Not a {platform} {kind} image: {image.disc_type}')

    return image


@dataclass(slots=True, kw_only=True)
class _GroupReadAhead:
    executor: ThreadPoolExecutor
    count: int
    stop: int
    pending: dict[_GroupKey, Future[bytes]]

    def discard(self: Self) -> None:
        running = [future for future in self.pending.values() if not future.cancel()]
        # Running jobs still count against the window until they finish.
        wait(running)
        self.pending.clear()


class RVZDiscStream:
    '''Seekable read-only ``ROBinary`` stream over a reconstructed RVZ disc image.'''
    _overlap_hashing = True
    __slots__ = (
        '__chunk_size',
        '__group_cache',
        '__pos',
        '__ahead',
        '__weakref__',
        '__regions',
        '__region_starts',
        '__rvz',
        '__size',
    )

    def __init__(self: Self, rvz: RVZFile) -> None:
        self.__rvz = rvz
        self.__size = rvz.iso_file_size
        self.__chunk_size = rvz.chunk_size
        self.__pos = 0
        self.__ahead: ContextVar[_GroupReadAhead | None] = ContextVar('frit_rvz_read_ahead', default=None)
        self.__group_cache = Cache[_GroupKey, bytes](maxsize=8)

        regions: list[tuple[int, int, str, int, int]] = []
        # (start, end, kind, index, offset on the disc of the start of the data stored in the region's groups)
        regions.append((0, min(RVZ_DHEAD_SIZE, self.__size), 'dhead', 0, 0))

        for idx, rd in enumerate(rvz.raw_data):
            if rd.raw_data_size > 0:
                regions.append((rd.raw_data_off, rd.raw_data_off + rd.raw_data_size, 'raw', idx, _raw_data_start(rd)))

        for p_idx, part in enumerate(rvz.partitions):
            if part.pd0.n_sectors > 0:
                s0 = part.pd0.first_sector * WII_SECTOR_SIZE
                e0 = s0 + part.pd0.n_sectors * WII_SECTOR_SIZE
                regions.append((s0, e0, 'pd0', p_idx, s0))

            if part.pd1.n_sectors > 0:
                s1 = part.pd1.first_sector * WII_SECTOR_SIZE
                e1 = s1 + part.pd1.n_sectors * WII_SECTOR_SIZE
                regions.append((s1, e1, 'pd1', p_idx, s1))

        regions.sort(key=lambda r: r[0])
        self.__regions = regions
        self.__region_starts = [r[0] for r in regions]

    @property
    def image(self: Self) -> RVZFile:
        '''The image the stream reconstructs the disc of.'''
        return self.__rvz

    def tell(self: Self) -> int:
        return self.__pos

    def seek(self: Self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            new_pos = offset
        elif whence == io.SEEK_CUR:
            new_pos = self.__pos + offset
        elif whence == io.SEEK_END:
            new_pos = self.__size + offset
        else:
            raise ValueError(f'Invalid whence value: {whence}')

        if new_pos < 0:
            raise ValueError('Negative seek position')

        if new_pos != self.__pos and (ahead := self.__ahead.get()) is not None:
            ahead.discard()

        self.__pos = new_pos
        return self.__pos

    @contextmanager
    def read_ahead(self: Self, *, stop: int | None = None, keep_threads: int = 0) -> Iterator[None]:
        '''Prefetch groups during a sequential scan.

        The scope joins its jobs before returning. `stop` is an optional
        exclusive disc offset for prefetch. `keep_threads` leaves slots in
        the process reader budget available for other work. Up to four
        groups with a total decoded size of at most 8 MiB are prefetched.
        Use the stream from one thread throughout the scope.
        '''
        end = self.__size if stop is None else min(stop, self.__size)
        group_size = max(self.__chunk_size, _WII_GROUP_TOTAL_SIZE if self.__rvz.partitions else 0)
        wanted = min(_READ_AHEAD_MAX_GROUPS, _READ_AHEAD_BYTES // group_size, get_max_threads() - 1 - keep_threads)
        if self.__ahead.get() is not None or wanted <= 0:
            yield
            return

        with reserve_threads(wanted) as reservation:
            if not reservation.count:
                yield
                return
            executor = ThreadPoolExecutor(max_workers=reservation.count, thread_name_prefix='frit-rvz')
            token = self.__ahead.set(_GroupReadAhead(executor=executor, count=reservation.count, stop=end, pending={}))
            try:
                yield
            finally:
                self.__ahead.reset(token)
                executor.shutdown(cancel_futures=True)

    _read_ahead = read_ahead

    def __decode_region_chunk(self: Self, key: _GroupKey) -> bytes:
        kind, idx, grp_off_idx = key
        if kind == 'raw':
            rd = self.__rvz.raw_data[idx]
            data_offset = _raw_data_start(rd) + grp_off_idx * self.__chunk_size
            expected = min(self.__chunk_size, rd.raw_data_off + rd.raw_data_size - data_offset)
            data = self.__rvz.read_group_payload(rd.group_index + grp_off_idx, expected, data_offset=data_offset)
        else:
            part = self.__rvz.partitions[idx]
            data_index = 0 if kind == 'pd0' else 1
            payload, exceptions, n_sectors = self.__rvz.read_partition_hash_group(idx, data_index, grp_off_idx)
            data = _reconstruct_wii_sectors(part.part_key, payload, exceptions, n_sectors)

        return data

    def __read_region_chunk(
        self: Self, key: _GroupKey, *, group_size: int, region_end: int, region_start: int,
    ) -> bytes:
        cached = self.__group_cache.get(key)
        ahead = self.__ahead.get()
        future = None
        if ahead is not None:
            future = ahead.pending.pop(key, None)
            kind, index, group = key
            stop = min(region_end, ahead.stop)
            last = min(group + ahead.count + 1, -(-(stop - region_start) // group_size))
            for next_group in range(group + 1, last):
                if len(ahead.pending) >= ahead.count:
                    break
                next_key = kind, index, next_group
                if next_key not in ahead.pending and next_key not in self.__group_cache:
                    ahead.pending[next_key] = ahead.executor.submit(copy_context().run, self.__decode_region_chunk, next_key)

        if cached is not None:
            return cached
        try:
            data = self.__decode_region_chunk(key) if future is None else future.result()
        except BaseException:
            if ahead is not None:
                ahead.discard()
            raise
        self.__group_cache[key] = data
        return data

    def read(self: Self, size: int = -1) -> bytes:
        if self.__pos >= self.__size or size == 0:
            return b''

        if size < 0:
            size = self.__size - self.__pos
        else:
            size = min(size, self.__size - self.__pos)

        out = bytearray()
        pos = self.__pos
        end = pos + size

        while pos < end:
            idx = bisect.bisect_right(self.__region_starts, pos) - 1

            if idx >= 0 and self.__regions[idx][0] <= pos < self.__regions[idx][1]:
                _, r_end, kind, r_idx, data_start = self.__regions[idx]
                take_end = min(end, r_end)

                if kind == 'dhead':
                    out.extend(self.__rvz.dhead[pos:take_end])
                    pos = take_end
                else:
                    # Partition data is reconstructed one hash group at a time, as hashes cover a whole hash group.
                    unit = self.__chunk_size if kind == 'raw' else _WII_GROUP_TOTAL_SIZE
                    grp_off_idx, in_grp = divmod(pos - data_start, unit)
                    chunk = self.__read_region_chunk(
                        (kind, r_idx, grp_off_idx), group_size=unit, region_end=r_end, region_start=data_start,
                    )
                    avail = min(take_end - pos, len(chunk) - in_grp)
                    out.extend(chunk[in_grp:in_grp + avail])
                    pos += avail
            else:
                next_start = self.__region_starts[idx + 1] if idx + 1 < len(self.__regions) else end
                gap_end = min(end, next_start)
                out.extend(bytes(gap_end - pos))
                pos = gap_end

        self.__pos = pos
        return bytes(out)


class RVZDecryptedPartitionStream:
    '''Seekable read-only ``ROBinary`` stream over a Wii partition's decrypted 0x7C00-byte sector payloads.

       The stream starts at the start of the partition data, which is the
       start of ``pd[0]``, and covers both of the partition's data entries.
       Sectors between them that neither covers read as zeroes.'''
    _overlap_hashing = True
    __slots__ = (
        '__weakref__',
        '__cache',
        '__entries',
        '__part_idx',
        '__pos',
        '__rvz',
        '__sectors_per_group',
        '__size',
    )

    def __init__(self: Self, rvz: RVZFile, part_idx: int) -> None:
        self.__rvz = rvz
        self.__part_idx = part_idx
        part = rvz.partitions[part_idx]
        first_sector = part.pd0.first_sector
        # (start, end, data index), in bytes of decrypted data relative to the start of the partition data
        self.__entries = tuple(
            (
                (pd.first_sector - first_sector) * WII_SECTOR_DATA_SIZE,
                (pd.first_sector - first_sector + pd.n_sectors) * WII_SECTOR_DATA_SIZE,
                data_index,
            )
            for data_index, pd in enumerate(part.data_entries)
            if pd.n_sectors
        )
        self.__size = max((end for _, end, _ in self.__entries), default=0)
        self.__sectors_per_group = rvz.chunk_size // WII_SECTOR_SIZE
        self.__pos = 0
        self.__cache = Cache[tuple[int, int], bytes](maxsize=8)

    @property
    def size(self: Self) -> int:
        return self.__size

    def tell(self: Self) -> int:
        return self.__pos

    def seek(self: Self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            new_pos = offset
        elif whence == io.SEEK_CUR:
            new_pos = self.__pos + offset
        elif whence == io.SEEK_END:
            new_pos = self.__size + offset
        else:
            raise ValueError(f'Invalid whence value: {whence}')

        if new_pos < 0:
            raise ValueError('Negative seek position')

        self.__pos = new_pos
        return self.__pos

    def read(self: Self, size: int = -1) -> bytes:
        if self.__pos >= self.__size or size == 0:
            return b''

        if size < 0:
            size = self.__size - self.__pos
        else:
            size = min(size, self.__size - self.__pos)

        group_data_size = self.__sectors_per_group * WII_SECTOR_DATA_SIZE
        out = bytearray()
        pos = self.__pos
        end = pos + size

        while pos < end:
            entry = next(((start, stop, index) for start, stop, index in self.__entries if start <= pos < stop), None)

            if entry is None:
                gap_end = min([end] + [start for start, _, _ in self.__entries if start > pos])
                out.extend(bytes(gap_end - pos))
                pos = gap_end
                continue

            start, stop, data_index = entry
            grp_idx, in_grp = divmod(pos - start, group_data_size)
            key = (data_index, grp_idx)

            payload = self.__cache.get(key)

            if payload is None:
                payload, _, _ = self.__rvz.read_decrypted_partition_group(self.__part_idx, data_index, grp_idx)
                self.__cache[key] = payload

            take = min(end, stop) - pos
            take = min(take, len(payload) - in_grp)
            out.extend(payload[in_grp:in_grp + take])
            pos += take

        self.__pos = pos
        return bytes(out)


def _lfg_backward(buf: list[int]) -> None:
    '''Invert one forward step of the Dolphin LFG state.'''
    for i in range(_LFG_BUFFER_SIZE - 1, _LFG_J - 1, -1):
        buf[i] ^= buf[i - _LFG_J]
    for i in range(_LFG_J - 1, -1, -1):
        buf[i] ^= buf[i + _LFG_BUFFER_SIZE - _LFG_J]


def _find_lfg_seed_python(block: bytes) -> bytes | None:
    '''Recover the 68-byte LFG seed if `block` (aligned to 0x8000) is Dolphin LFG junk data.'''
    if len(block) < _LFG_BUFFER_SIZE * 4 or len(block) > _LFG_RESTART_INTERVAL:
        return None

    state = [0] * _LFG_BUFFER_SIZE
    for i in range(_LFG_BUFFER_SIZE):
        b0, b1, b2, b3 = block[4 * i:4 * i + 4]
        if (b0 & 0x03) != (b1 >> 6):
            return None
        state[i] = (b0 << 24) | ((b1 & 0x3F) << 18) | (b2 << 8) | b3

    for _ in range(4):
        _lfg_backward(state)

    for i in range(_LFG_SEED_SIZE, _LFG_BUFFER_SIZE):
        expected = ((state[i - 17] << 23) ^ (state[i - 16] >> 9) ^ state[i - 1]) & 0xFFFFFFFF
        if (state[i] ^ expected) & 0xFFFCFE7F:
            return None

    state[0] &= 0xFFFCFFFF
    for k in range(1, _LFG_SEED_SIZE):
        i = k + 16
        bits = (state[i] ^ (state[i - 17] << 23) ^ state[i - 1]) & 0x0180
        state[k] = (state[k] & 0xFFFCFFFF) | (bits << 9)

    seed = struct.pack('>17I', *state[:_LFG_SEED_SIZE])
    if _LFG(seed).generate(len(block)) != block:
        return None
    return seed


_RVZ_JUNK_FLAG: Final = 0x8000_0000
_RVZ_MAX_LITERAL: Final = _RVZ_JUNK_FLAG - 1


def _append_rvz_literals(out: bytearray, data: memoryview, start: int, stop: int) -> None:
    for offset in range(start, stop, _RVZ_MAX_LITERAL):
        end = min(offset + _RVZ_MAX_LITERAL, stop)
        out.extend(_U32_STRUCT.pack(end - offset))
        out.extend(data[offset:end])


def _pack_rvz_python(data: bytes, data_offset: int) -> bytes | None:
    '''Pure-Python RVZ LFG junk-data packer. Returns None if no junk blocks are found.'''
    total = len(data)
    if total < _LFG_BUFFER_SIZE * 4:
        return None

    view = memoryview(data)
    offset = data_offset % _LFG_RESTART_INTERVAL
    pos = 0
    lit_start = 0
    out: bytearray | None = None

    while pos < total:
        cur_offset = (offset + pos) % _LFG_RESTART_INTERVAL
        block_len = min(_LFG_RESTART_INTERVAL - cur_offset, total - pos)
        if cur_offset == 0 and block_len >= _LFG_BUFFER_SIZE * 4:
            seed = _find_lfg_seed_python(data[pos:pos + block_len])
            if seed is not None:
                if out is None:
                    out = bytearray()
                _append_rvz_literals(out, view, lit_start, pos)
                out.extend(_U32_STRUCT.pack(_RVZ_JUNK_FLAG | block_len))
                out.extend(seed)
                pos += block_len
                lit_start = pos
                continue
        pos += block_len

    if out is None:
        return None
    _append_rvz_literals(out, view, lit_start, pos)
    return bytes(out)


def _pack_rvz(data: bytes, data_offset: int) -> bytes | None:
    '''Pack a group using RVZ LFG junk detection, using the native accelerator when available.'''
    try:
        from frit.native.dolphin import pack_rvz
    except ImportError:
        return _pack_rvz_python(data, data_offset)
    return pack_rvz(data, data_offset)


def _aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    '''Decrypt ``data`` using AES-128-CBC.'''
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return decryptor.update(data) + decryptor.finalize()


def _deconstruct_wii_sectors_python(part_key: bytes, encrypted_data: bytes) -> tuple[bytes, bytes]:
    '''Pure-Python inverse of _reconstruct_wii_sectors_python().

       Returns ``(decrypted_payload, packed_exceptions)`` for a hash group of up to 64 sectors.'''
    n_sectors = len(encrypted_data) // WII_SECTOR_SIZE
    if n_sectors == 0:
        return b'', b''

    zero_iv = bytes(16)
    headers: list[bytes] = []
    payload = bytearray(n_sectors * WII_SECTOR_DATA_SIZE)

    for sec in range(n_sectors):
        base = sec * WII_SECTOR_SIZE
        enc_hdr = encrypted_data[base:base + WII_SECTOR_HEADER_SIZE]
        enc_data = encrypted_data[base + WII_SECTOR_HEADER_SIZE:base + WII_SECTOR_SIZE]
        headers.append(_aes_cbc_decrypt(part_key, zero_iv, enc_hdr))
        payload[sec * WII_SECTOR_DATA_SIZE:(sec + 1) * WII_SECTOR_DATA_SIZE] = _aes_cbc_decrypt(
            part_key, enc_hdr[0x3D0:0x3E0], enc_data,
        )

    zero_h0 = hashlib.sha1(bytes(WII_SUBBLOCK_SIZE), usedforsecurity=False).digest() * WII_H0_COUNT
    h0_list: list[bytes] = []
    for sec in range(n_sectors):
        sec_data = payload[sec * WII_SECTOR_DATA_SIZE:(sec + 1) * WII_SECTOR_DATA_SIZE]
        h0 = bytearray(WII_H0_COUNT * 20)
        for i in range(WII_SUBBLOCKS_PER_SECTOR):
            sub = sec_data[i * WII_SUBBLOCK_SIZE:(i + 1) * WII_SUBBLOCK_SIZE]
            h0[i * 20:(i + 1) * 20] = hashlib.sha1(sub, usedforsecurity=False).digest()
        h0_list.append(bytes(h0))

    h0_list.extend([zero_h0] * (WII_GROUP_SECTORS - n_sectors))
    h1_list = [
        b''.join(hashlib.sha1(h0, usedforsecurity=False).digest() for h0 in h0_list[subgrp * WII_H1_COUNT:(subgrp + 1) * WII_H1_COUNT])
        for subgrp in range(WII_H2_COUNT)
    ]
    h2 = b''.join(hashlib.sha1(h1, usedforsecurity=False).digest() for h1 in h1_list)

    packed_exceptions = bytearray()
    for sec in range(n_sectors):
        hdr = headers[sec]
        exp_h0 = h0_list[sec]
        for j in range(WII_H0_COUNT):
            off = j * 20
            if hdr[off:off + 20] != exp_h0[off:off + 20]:
                packed_exceptions.extend(_EXCEPT_ENTRY_STRUCT.pack(sec * WII_SECTOR_HEADER_SIZE + off, hdr[off:off + 20]))
        exp_h1 = h1_list[sec // WII_H1_COUNT]
        for j in range(WII_H1_COUNT):
            off = 0x280 + j * 20
            if hdr[off:off + 20] != exp_h1[j * 20:(j + 1) * 20]:
                packed_exceptions.extend(_EXCEPT_ENTRY_STRUCT.pack(sec * WII_SECTOR_HEADER_SIZE + off, hdr[off:off + 20]))
        for j in range(WII_H2_COUNT):
            off = 0x340 + j * 20
            if hdr[off:off + 20] != h2[j * 20:(j + 1) * 20]:
                packed_exceptions.extend(_EXCEPT_ENTRY_STRUCT.pack(sec * WII_SECTOR_HEADER_SIZE + off, hdr[off:off + 20]))

    return bytes(payload), bytes(packed_exceptions)


def _deconstruct_wii_sectors(part_key: bytes, encrypted_data: bytes) -> tuple[bytes, bytes]:
    '''Decrypt a Wii hash group and extract hash exceptions, using the native accelerator when available.'''
    if len(part_key) != 16:
        raise RVZError('Invalid Wii partition key length')
    n_sectors, remainder = divmod(len(encrypted_data), WII_SECTOR_SIZE)
    if remainder:
        raise RVZError('Wii sector data is not a whole number of sectors')
    if n_sectors > WII_GROUP_SECTORS:
        raise RVZError('Invalid Wii hash group sector count')

    try:
        from frit.native.dolphin import CryptoError, DecodeError, deconstruct_wii_sectors
    except ImportError:
        return _deconstruct_wii_sectors_python(part_key, encrypted_data)

    try:
        return deconstruct_wii_sectors(part_key, encrypted_data)
    except (CryptoError, DecodeError) as exc:  # pragma: no cover
        raise RVZError(str(exc)) from exc


def _compression_params(codec: RVZCompression, level: int | None) -> tuple[int, bytes]:
    '''Return ``(compr_level, compr_data)`` for writing an RVZ disc header.'''
    if codec is RVZCompression.NONE:
        return 0, b''
    if codec is RVZCompression.BZIP2:
        return (9 if level is None else level), b''
    if codec is RVZCompression.LZMA:
        dict_size = 1 << 23
        prop = (2 * 5 + 0) * 9 + 3
        return (6 if level is None else level), bytes((prop,)) + dict_size.to_bytes(4, 'little')
    if codec is RVZCompression.LZMA2:
        return (6 if level is None else level), bytes((22,))
    if codec is RVZCompression.ZSTD:
        return (RVZ_DEFAULT_COMPRESSION_LEVEL if level is None else level), b''
    raise ValueError(f'Unsupported RVZ compression codec: {codec}')


def _compress_payload(data: bytes, codec: RVZCompression, level: int, compr_data: bytes) -> bytes:
    '''Compress `data` using the given RVZ codec and parameters.'''
    if codec is RVZCompression.NONE:
        return data
    if codec is RVZCompression.BZIP2:
        return bz2.compress(data, compresslevel=level)
    if codec is RVZCompression.LZMA:
        flt = _decode_lzma1_filter(compr_data)
        flt['preset'] = level
        return lzma.compress(data, format=lzma.FORMAT_RAW, filters=[flt])
    if codec is RVZCompression.LZMA2:
        flt = _decode_lzma2_filter(compr_data)
        flt['preset'] = level
        return lzma.compress(data, format=lzma.FORMAT_RAW, filters=[flt])
    if codec is RVZCompression.ZSTD:
        return compression.zstd.compress(data, level=level)
    raise ValueError(f'Unsupported RVZ compression codec: {codec}')


def _read_source_at(source: ROBinary, offset: int, size: int) -> bytes:
    '''Read exactly `size` bytes from `source` at `offset`, raising RVZError if truncated.'''
    source.seek(offset)
    data = source.read(size)
    if len(data) != size:
        raise RVZError(f'Truncated source disc image at offset {offset:#x}')
    return data


def _find_wii_partitions(source: ROBinary, iso_size: int, common_key: bytes) -> list[tuple[int, int, bytes]]:
    '''Discover encrypted Wii partitions as ``(data_offset, n_sectors, part_key)`` tuples.'''
    if iso_size < _WII_PART_TABLE_OFFSET + 32:
        return []
    flags = _read_source_at(source, _WII_HASHES_DISABLED_OFFSET, 2)
    if flags != b'\x00\x00':
        return []

    table = _read_source_at(source, _WII_PART_TABLE_OFFSET, 32)
    raw_parts: list[int] = []
    for grp in range(4):
        n_part, tbl_off4 = _WII_PART_GROUP_STRUCT.unpack_from(table, grp * 8)
        if n_part == 0:
            continue
        tbl_off = tbl_off4 << 2
        if n_part > 256 or tbl_off + n_part * 8 > iso_size:
            return []
        entries = _read_source_at(source, tbl_off, n_part * 8)
        for idx in range(n_part):
            part_off4, _ = _WII_PART_ENTRY_STRUCT.unpack_from(entries, idx * 8)
            raw_parts.append(part_off4 << 2)

    result: list[tuple[int, int, bytes]] = []
    for part_off in raw_parts:
        if part_off + _WII_PART_DATA_SIZE_FIELD + 4 > iso_size:
            continue
        enc_key = _read_source_at(source, part_off + _WII_TICKET_KEY_OFFSET, 16)
        title_id = _read_source_at(source, part_off + _WII_TICKET_TITLE_ID_OFFSET, 8)
        data_off4 = int.from_bytes(_read_source_at(source, part_off + _WII_PART_DATA_OFFSET_FIELD, 4), 'big')
        data_size4 = int.from_bytes(_read_source_at(source, part_off + _WII_PART_DATA_SIZE_FIELD, 4), 'big')
        data_offset = part_off + (data_off4 << 2)
        data_size = data_size4 << 2
        if (
            data_size > 0
            and data_offset % WII_SECTOR_SIZE == 0
            and data_size % WII_SECTOR_SIZE == 0
            and data_offset + data_size <= iso_size
        ):
            part_key = _aes_cbc_decrypt(common_key, title_id + bytes(8), enc_key)
            result.append((data_offset, data_size // WII_SECTOR_SIZE, part_key))

    result.sort(key=lambda item: item[0])
    for idx in range(len(result) - 1):
        if result[idx][0] + result[idx][1] * WII_SECTOR_SIZE > result[idx + 1][0]:
            return []
    return result


def _split_raw_regions(iso_size: int, partitions: Sequence[tuple[int, int, bytes]]) -> list[tuple[int, int]]:
    '''Return ``(start, end)`` intervals in ``[0x80, iso_size)`` not covered by decrypted partitions.'''
    if iso_size <= RVZ_DHEAD_SIZE:
        return []
    regions: list[tuple[int, int]] = []
    cursor = RVZ_DHEAD_SIZE
    for part_off, n_sectors, _ in partitions:
        if part_off > cursor:
            regions.append((cursor, part_off))
        cursor = max(cursor, part_off + n_sectors * WII_SECTOR_SIZE)
    if cursor < iso_size:
        regions.append((cursor, iso_size))
    return regions


def write_rvz(
    output: BinaryIO,
    source: ROBinary,
    *,
    disc_type: RVZDiscType,
    compression: RVZCompression | str = RVZ_DEFAULT_COMPRESSION,
    chunk_size: int = RVZ_DEFAULT_CHUNK_SIZE,
    compression_level: int | None = None,
    common_key: bytes | None = None,
) -> None:
    '''Write an RVZ disc image to `output` from the full disc stream `source`.'''
    codec = validate_rvz_compression(compression)
    chunk_size = validate_rvz_chunk_size(chunk_size)
    compr_level, compr_data = _compression_params(codec, compression_level)

    iso_size = source.seek(0, io.SEEK_END)
    source.seek(0)
    dhead = source.read(min(RVZ_DHEAD_SIZE, iso_size)).ljust(RVZ_DHEAD_SIZE, b'\0')

    partitions_spec = (
        _find_wii_partitions(source, iso_size, common_key)
        if disc_type is RVZDiscType.WII and common_key is not None
        else []
    )
    raw_regions = _split_raw_regions(iso_size, partitions_spec)

    header_space = WIA_FILE_HEAD_SIZE + WIA_DISC_MIN_SIZE
    output.seek(0)
    output.write(bytes(header_space))

    groups: list[tuple[int, int, int]] = []
    raw_entries: list[tuple[int, int, int, int]] = []
    part_entries_bytes = bytearray()

    def _write_aligned(data: bytes) -> int:
        pos = output.tell()
        pad = -pos % 4
        if pad:
            output.write(bytes(pad))
            pos += pad
        output.write(data)
        return pos

    def _store_group(payload: bytes, rvz_packed_size: int, *, exc_buf: bytes = b'') -> None:
        if codec is not RVZCompression.NONE:
            compressed = _compress_payload(exc_buf + payload, codec, compr_level, compr_data)
            if len(compressed) < len(exc_buf) + len(payload):
                off = _write_aligned(compressed)
                groups.append((off >> 2, len(compressed) | 0x80000000, rvz_packed_size))
                return
        if exc_buf:
            pad = -len(exc_buf) % 4
            if pad:
                exc_buf = exc_buf + bytes(pad)
        uncompressed = exc_buf + payload
        off = _write_aligned(uncompressed)
        groups.append((off >> 2, len(uncompressed), rvz_packed_size))

    zero_chunk = bytes(chunk_size)

    for reg_start, reg_end in raw_regions:
        disc_start = reg_start - (reg_start % WII_SECTOR_SIZE)
        start_grp = len(groups)
        n_grp = -(-(reg_end - disc_start) // chunk_size)
        for g in range(n_grp):
            off = disc_start + g * chunk_size
            size = min(chunk_size, reg_end - off)
            chunk = _read_source_at(source, off, size)
            if chunk == (zero_chunk if size == chunk_size else bytes(size)):
                groups.append((0, 0, 0))
                continue
            packed = _pack_rvz(chunk, off)
            if packed is None:
                _store_group(chunk, 0)
            else:
                _store_group(packed, len(packed))
        raw_entries.append((reg_start, reg_end - reg_start, start_grp, n_grp))

    sectors_per_grp = chunk_size // WII_SECTOR_SIZE
    for part_off, total_sectors, part_key in partitions_spec:
        first_sector = part_off // WII_SECTOR_SIZE
        start_grp = len(groups)
        n_grp = -(-total_sectors // sectors_per_grp)

        if sectors_per_grp < WII_GROUP_SECTORS:
            for hg_idx in range(-(-total_sectors // WII_GROUP_SECTORS)):
                hg_sec_start = hg_idx * WII_GROUP_SECTORS
                hg_n_sec = min(WII_GROUP_SECTORS, total_sectors - hg_sec_start)
                enc = _read_source_at(source, part_off + hg_sec_start * WII_SECTOR_SIZE, hg_n_sec * WII_SECTOR_SIZE)
                dec_hg, exc_hg = _deconstruct_wii_sectors(part_key, enc)
                exc_records = [
                    _EXCEPT_ENTRY_STRUCT.unpack_from(exc_hg, i)
                    for i in range(0, len(exc_hg), _EXCEPT_ENTRY_STRUCT.size)
                ]
                sub_groups = -(-hg_n_sec // sectors_per_grp)
                for sub in range(sub_groups):
                    sec_in_hg = sub * sectors_per_grp
                    sub_n_sec = min(sectors_per_grp, hg_n_sec - sec_in_hg)
                    sub_payload = dec_hg[sec_in_hg * WII_SECTOR_DATA_SIZE:(sec_in_hg + sub_n_sec) * WII_SECTOR_DATA_SIZE]
                    hdr_start = sec_in_hg * WII_SECTOR_HEADER_SIZE
                    hdr_end = (sec_in_hg + sub_n_sec) * WII_SECTOR_HEADER_SIZE
                    sub_excs = [
                        (exc_off - hdr_start, exc_hash)
                        for exc_off, exc_hash in exc_records
                        if hdr_start <= exc_off < hdr_end
                    ]
                    if not sub_excs and sub_payload == bytes(len(sub_payload)):
                        groups.append((0, 0, 0))
                        continue
                    exc_buf = bytearray(_U16_STRUCT.pack(len(sub_excs)))
                    for exc_off, exc_hash in sub_excs:
                        exc_buf.extend(_EXCEPT_ENTRY_STRUCT.pack(exc_off, exc_hash))
                    data_off = (hg_sec_start + sec_in_hg) * WII_SECTOR_DATA_SIZE
                    packed = _pack_rvz(sub_payload, data_off)
                    if packed is None:
                        _store_group(sub_payload, 0, exc_buf=bytes(exc_buf))
                    else:
                        _store_group(packed, len(packed), exc_buf=bytes(exc_buf))
        else:
            hash_groups_per_grp = sectors_per_grp // WII_GROUP_SECTORS
            for g in range(n_grp):
                grp_sec_start = g * sectors_per_grp
                payload_parts: list[bytes] = []
                exc_buf = bytearray()
                has_exceptions = False
                for hg in range(hash_groups_per_grp):
                    hg_sec = grp_sec_start + hg * WII_GROUP_SECTORS
                    if hg_sec >= total_sectors:
                        exc_buf.extend(_U16_STRUCT.pack(0))
                        continue
                    hg_n_sec = min(WII_GROUP_SECTORS, total_sectors - hg_sec)
                    enc = _read_source_at(source, part_off + hg_sec * WII_SECTOR_SIZE, hg_n_sec * WII_SECTOR_SIZE)
                    dec_hg, exc_hg = _deconstruct_wii_sectors(part_key, enc)
                    payload_parts.append(dec_hg)
                    exc_count = len(exc_hg) // _EXCEPT_ENTRY_STRUCT.size
                    if exc_count:
                        has_exceptions = True
                    exc_buf.extend(_U16_STRUCT.pack(exc_count))
                    exc_buf.extend(exc_hg)
                grp_payload = b''.join(payload_parts)
                if not has_exceptions and grp_payload == bytes(len(grp_payload)):
                    groups.append((0, 0, 0))
                    continue
                data_off = grp_sec_start * WII_SECTOR_DATA_SIZE
                packed = _pack_rvz(grp_payload, data_off)
                if packed is None:
                    _store_group(grp_payload, 0, exc_buf=bytes(exc_buf))
                else:
                    _store_group(packed, len(packed), exc_buf=bytes(exc_buf))

        pd0 = _PART_DATA_STRUCT.pack(first_sector, total_sectors, start_grp, n_grp)
        pd1 = _PART_DATA_STRUCT.pack(first_sector + total_sectors, 0, 0, 0)
        part_entries_bytes.extend(part_key + pd0 + pd1)

    part_off = 0
    if partitions_spec:
        part_off = _write_aligned(bytes(part_entries_bytes))
    # Dolphin checks the hash even if the table is empty, as for GameCube discs.
    part_hash = hashlib.sha1(part_entries_bytes, usedforsecurity=False).digest()

    raw_data_off = 0
    raw_data_size = 0
    if raw_entries:
        raw_table = b''.join(_RAW_DATA_STRUCT.pack(*entry) for entry in raw_entries)
        raw_comp = _compress_payload(raw_table, codec, compr_level, compr_data)
        raw_data_off = _write_aligned(raw_comp)
        raw_data_size = len(raw_comp)

    group_off = 0
    group_size = 0
    if groups:
        grp_table = b''.join(_GROUP_STRUCT.pack(*grp) for grp in groups)
        grp_comp = _compress_payload(grp_table, codec, compr_level, compr_data)
        group_off = _write_aligned(grp_comp)
        group_size = len(grp_comp)

    wia_file_size = output.seek(0, io.SEEK_END)
    disc_hdr = _DISC_HEAD_STRUCT.pack(
        int(disc_type),
        int(codec),
        compr_level,
        chunk_size,
        dhead,
        len(partitions_spec),
        WIA_PART_MIN_SIZE if partitions_spec else 0,
        part_off,
        part_hash,
        len(raw_entries),
        raw_data_off,
        raw_data_size,
        len(groups),
        group_off,
        group_size,
        len(compr_data),
        compr_data.ljust(7, b'\0'),
    )
    disc_hash = hashlib.sha1(disc_hdr, usedforsecurity=False).digest()
    file_head_prefix = struct.pack(
        '>4sIII20sQQ',
        RVZ_MAGIC,
        RVZ_VERSION,
        RVZ_VERSION,
        WIA_DISC_MIN_SIZE,
        disc_hash,
        iso_size,
        wia_file_size,
    )
    file_head_hash = hashlib.sha1(file_head_prefix, usedforsecurity=False).digest()
    output.seek(0)
    output.write(file_head_prefix + file_head_hash + disc_hdr)
