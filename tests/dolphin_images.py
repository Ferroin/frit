# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Writers for synthetic GCZ, CISO, WBFS, NFS, and WIA GameCube and Wii disc images, shared between test modules.

   The images are built as described by Dolphin's readers for these formats (Source/Core/DiscIO/CompressedBlob.h and
   CompressedBlob.cpp for GCZ, CISOBlob.h and CISOBlob.cpp for CISO, WbfsBlob.h and WbfsBlob.cpp for WBFS, and NFSBlob.h
   and NFSBlob.cpp for NFS), and by Dolphin's WIA/RVZ documentation (docs/WiaAndRvz.md) for WIA.
'''

from typing import TYPE_CHECKING
lazy import bz2
lazy import compression.zstd
lazy import hashlib
lazy import lzma
lazy import struct
lazy import zlib

lazy from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from frit.core.rom.optical.rvz import RVZCompression, RVZDiscType

if TYPE_CHECKING:
    from typing import Final

WIA_CHUNK: Final = 0x200000


def sha1(data: bytes) -> bytes:
    return hashlib.sha1(data, usedforsecurity=False).digest()


def aes_cbc_encrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return encryptor.update(data) + encryptor.finalize()


def compress_payload(data: bytes, codec: RVZCompression, compr_data: bytes = b'') -> bytes:
    if codec is RVZCompression.NONE:
        return data
    elif codec is RVZCompression.BZIP2:
        return bz2.compress(data)
    elif codec is RVZCompression.LZMA:
        prop = compr_data[0]
        pb = prop // 45
        rem = prop % 45
        lp = rem // 9
        lc = rem % 9
        dict_size = int.from_bytes(compr_data[1:5], 'little')
        return lzma.compress(
            data,
            format=lzma.FORMAT_RAW,
            filters=[{'id': lzma.FILTER_LZMA1, 'lc': lc, 'lp': lp, 'pb': pb, 'dict_size': dict_size}],
        )
    elif codec is RVZCompression.LZMA2:
        prop = compr_data[0]
        dict_size = 0xFFFFFFFF if prop == 40 else (2 | (prop & 1)) << (prop // 2 + 11)
        return lzma.compress(
            data,
            format=lzma.FORMAT_RAW,
            filters=[{'id': lzma.FILTER_LZMA2, 'dict_size': dict_size}],
        )
    elif codec is RVZCompression.ZSTD:
        return compression.zstd.compress(data)

    raise ValueError(codec)


def purge(data: bytes, prefix: bytes = b'') -> bytes:
    '''PURGE-compress data, storing each run of non-zero bytes as a segment, followed by the SHA-1 hash.'''
    body = bytearray(prefix)
    offset = 0

    while offset < len(data):
        if not data[offset]:
            offset += 1
            continue

        end = offset

        while end < len(data) and data[end]:
            end += 1

        body.extend(struct.pack('>II', offset, end - offset) + data[offset:end])
        offset = end

    return bytes(body) + sha1(bytes(body))


def wia_compress(data: bytes, codec: RVZCompression, compr_data: bytes, prefix: bytes = b'') -> bytes:
    if codec is RVZCompression.PURGE:
        return purge(data, prefix)

    return compress_payload(prefix + data, codec, compr_data)


def build_wia(
    *,
    disc_type: RVZDiscType = RVZDiscType.GAMECUBE,
    codec: RVZCompression = RVZCompression.NONE,
    compr_data: bytes = b'',
    chunk_size: int = WIA_CHUNK,
    raw: bytes = b'',
    partition: tuple[bytes, int, list[bytes], list[tuple[int, bytes]]] | None = None,
    iso_file_size: int = 0x400000,
    version_compatible: int = 0x00090000,
) -> bytes:
    '''Build a WIA image of a disc whose first `len(raw)` bytes are `raw`, and an optional Wii partition.

       The partition is given as its key, its first sector, its decrypted sectors, and the exceptions of its first
       exception list, and is stored as its pd[1] data entry.'''
    blob = bytearray(0x48 + 0xDC)
    groups: list[tuple[int, int]] = []

    def store(payload: bytes) -> None:
        blob.extend(bytes(-len(blob) % 4))
        groups.append((len(blob) >> 2, len(payload)))
        blob.extend(payload)

    raw_entries = b''

    if raw:
        n_groups = -(-len(raw) // chunk_size)

        for index in range(n_groups):
            chunk = raw[index * chunk_size:(index + 1) * chunk_size]

            if any(chunk):
                store(wia_compress(chunk, codec, compr_data))
            else:
                groups.append((0, 0))

        raw_entries = struct.pack('>QQII', 0x80, len(raw) - 0x80, 0, n_groups)

    part_entry = b''

    if partition is not None:
        key, first_sector, sectors, exceptions = partition
        exc_lists = bytearray(struct.pack('>H', len(exceptions)))

        for offset, value in exceptions:
            exc_lists.extend(struct.pack('>H20s', offset, value))

        for _ in range(chunk_size // WIA_CHUNK - 1):
            exc_lists.extend(struct.pack('>H', 0))

        data = b''.join(sectors)

        if codec in (RVZCompression.NONE, RVZCompression.PURGE):
            exc_lists.extend(bytes(-len(exc_lists) % 4))

        group_index = len(groups)

        if codec is RVZCompression.NONE:
            store(bytes(exc_lists) + data)
        else:
            store(wia_compress(data, codec, compr_data, bytes(exc_lists)))

        pd0 = struct.pack('>IIII', first_sector, 0, 0, 0)
        pd1 = struct.pack('>IIII', first_sector, len(sectors), group_index, 1)
        part_entry = key + pd0 + pd1

    def table(data: bytes) -> tuple[int, int]:
        if not data:
            return 0, 0

        payload = wia_compress(data, codec, compr_data)
        blob.extend(bytes(-len(blob) % 4))
        offset = len(blob)
        blob.extend(payload)
        return offset, len(payload)

    part_off = 0

    if part_entry:
        blob.extend(bytes(-len(blob) % 4))
        part_off = len(blob)
        blob.extend(part_entry)

    raw_off, raw_size = table(raw_entries)
    group_off, group_size = table(b''.join(struct.pack('>II', *group) for group in groups))
    disc_hdr = struct.pack(
        '>IIiI128sIIQ20sIQIIQIB7s',
        int(disc_type), int(codec), 0, chunk_size, raw[:0x80].ljust(0x80, b'\0'),
        1 if part_entry else 0, len(part_entry), part_off, sha1(part_entry),
        1 if raw else 0, raw_off, raw_size, len(groups), group_off, group_size,
        len(compr_data), compr_data.ljust(7, b'\0'),
    )
    blob[0x48:0x48 + 0xDC] = disc_hdr
    head = struct.pack('>4sIII20sQQ', b'WIA\x01', 0x01000000, version_compatible, 0xDC, sha1(disc_hdr), iso_file_size, len(blob))
    blob[0:0x48] = head + sha1(head)
    return bytes(blob)


def build_gcz(blocks: list[bytes], disc_size: int, block_size: int, *, stored: frozenset[int] = frozenset(), sub_type: int = 0) -> bytes:
    '''Build a GCZ image, storing the blocks in `stored` uncompressed and compressing the others with zlib.'''
    pointers: list[int] = []
    checksums: list[int] = []
    data = bytearray()

    for index, block in enumerate(blocks):
        payload = block if index in stored else zlib.compress(block, 9)
        pointers.append(len(data) | (1 << 63 if index in stored else 0))
        checksums.append(zlib.adler32(payload))
        data.extend(payload)

    header = struct.pack('<IIQQII', 0xB10BC001, sub_type, len(data), disc_size, block_size, len(blocks))
    return header + struct.pack(f'<{len(blocks)}Q', *pointers) + struct.pack(f'<{len(blocks)}I', *checksums) + bytes(data)


def build_ciso(blocks: dict[int, bytes], block_size: int) -> bytes:
    flags = bytearray(0x8000 - 8)
    data = bytearray()

    for index in sorted(blocks):
        flags[index] = 1
        data.extend(blocks[index])

    return b'CISO' + struct.pack('<I', block_size) + bytes(flags) + bytes(data)


WBFS_SHIFT: Final = 21
WBFS_SECTOR: Final = 1 << WBFS_SHIFT
WBFS_TABLE_SIZE: Final = -(-143_432 * 2 * 0x8000 // WBFS_SECTOR)


def build_wbfs(sectors: dict[int, bytes], *, hd_shift: int = 9, wbfs_shift: int = WBFS_SHIFT, discs: int = 1, extra: int = 0) -> bytes:
    '''Build a WBFS image holding one disc whose sectors are stored in order after the header sector.'''
    table = [0] * WBFS_TABLE_SIZE
    data = bytearray(WBFS_SECTOR)

    for position, index in enumerate(sorted(sectors), 1):
        table[index] = position
        data.extend(sectors[index].ljust(WBFS_SECTOR, b'\0'))

    data.extend(bytes(extra))
    data[0:0xD] = b'WBFS' + struct.pack('>IBB2xB', len(data) >> hd_shift, hd_shift, wbfs_shift, discs)
    # The disc information of the first disc starts with a copy of its disc header, followed by its block table.
    data[0x200:0x300] = sectors.get(0, b'')[:0x100].ljust(0x100, b'\0')
    data[0x300:0x300 + WBFS_TABLE_SIZE * 2] = struct.pack(f'>{WBFS_TABLE_SIZE}H', *table)
    return bytes(data)


def nfs_header(ranges: list[tuple[int, int]], *, count: int | None = None, magic: bytes = b'EGGS', end: bytes = b'SGGE') -> bytes:
    header = bytearray(0x200)
    header[0:0x14] = magic + struct.pack('>IIII', 1, 0, 0, len(ranges) if count is None else count)

    for index, (start, blocks) in enumerate(ranges):
        header[0x14 + index * 8:0x1C + index * 8] = struct.pack('>II', start, blocks)

    header[0x1FC:0x200] = end
    return bytes(header)


def nfs_block(key: bytes, index: int, data: bytes) -> bytes:
    '''Encrypt block `index` of an NFS image with its key, using the big endian index of the block as its IV.'''
    return aes_cbc_encrypt(key, bytes(8) + index.to_bytes(8, 'big'), data)
