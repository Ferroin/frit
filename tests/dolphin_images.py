# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared builders for synthetic GameCube and Wii disc images and decrypted Wii partition sectors.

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
lazy from frit.core.formats.nintendo.wii import WII_MAGIC
lazy from frit.core.rom.optical.rvz import WII_SECTOR_DATA_SIZE

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

WIA_CHUNK: Final = 0x200000
NFS_TEST_KEY: Final = bytes(range(0x40, 0x50))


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


# Purely synthetic dummy key for unit tests only.
DUMMY_COMMON_KEY_HEX: Final = '00112233445566778899AABBCCDDEEFF'  # pragma: allowlist secret
DUMMY_COMMON_KEY: Final = bytes.fromhex(DUMMY_COMMON_KEY_HEX)
DUMMY_TITLE_KEY: Final = bytes.fromhex('FFEEDDCCBBAA99887766554433221100')
DUMMY_TITLE_ID: Final = b'RSTE01\x00\x00'

PART_OFFSET: Final = 0x50000
PART_DATA_REL_OFF: Final = 0x10000  # relative to PART_OFFSET -> 0x60000


IMAGE_SIZE: Final = 0x1_0000
DOL_OFFSET: Final = 0x8000
APPLOADER_BODY: Final = 0x100
APPLOADER_TRAILER: Final = 0x40
# Text segment 0 and data segment 0, as offsets from the start of the disc, where rcheevos reads them.
SEGMENTS: Final = ((0x9000, 0x300), (0xa000, 0x120))


def write_nfs(
    root: Path, disc: bytes, *, key: bool = True, name: str = 'hif_000000.nfs', directory: str = 'content', file_size: int | None = None,
) -> Path:
    '''Write the disc as an NFS image holding the blocks it does not leave empty, and the key of the title.

       If `file_size` is given, the image is split into files of that size, named as the files of an NFS image are.'''
    blocks = [disc[i:i + 0x8000].ljust(0x8000, b'\0') for i in range(0, len(disc), 0x8000)]
    used = [index for index, block in enumerate(blocks) if any(block)]
    ranges: list[tuple[int, int]] = []

    for index in used:
        if ranges and ranges[-1][0] + ranges[-1][1] == index:
            ranges[-1] = (ranges[-1][0], ranges[-1][1] + 1)
        else:
            ranges.append((index, 1))

    path = root / directory / name
    path.parent.mkdir(parents=True)
    data = nfs_header(ranges) + b''.join(nfs_block(NFS_TEST_KEY, index, blocks[index]) for index in used)
    size = len(data) if file_size is None else file_size

    for index, offset in enumerate(range(0, len(data), size)):
        path.with_name(name if index == 0 else f'hif_{index:06}.nfs').write_bytes(data[offset:offset + size])

    if key:
        (root / 'code').mkdir()
        (root / 'code' / 'htk.bin').write_bytes(NFS_TEST_KEY)

    return path


def build_gamecube_image(
    *,
    game_code: bytes = b'GTSE',
    region_code: int = 1,
    name: bytes = b'Test Game',
    apploader_body: int = APPLOADER_BODY,
    segments: tuple[tuple[int, int], ...] = SEGMENTS,
    size: int = IMAGE_SIZE,
) -> bytes:
    '''Build a synthetic GameCube disc image whose bytes outside the structures are a counting pattern.'''
    data = bytearray(bytes(range(256)) * (size // 256))
    # Disc header: game code, maker code, disc number, version, audio streaming, stream buffer size.
    data[0:0xa] = game_code + b'01' + bytes((1, 2, 1, 0xa))
    data[0xa:0x1c] = bytes(0x12)
    data[0x1c:0x20] = b'\xc2\x33\x9f\x3d'
    data[0x20:0x400] = name.ljust(0x3e0, b'\0')
    # Debug monitor offset and load address, reserved, DOL offset, FST offset, FST size, maximum FST size.
    data[0x400:0x430] = struct.pack('>LL24xLLLL', 0x1234, 0x8040_0000, DOL_OFFSET, 0xc000, 0x40, 0x80)
    data[0x458:0x45c] = region_code.to_bytes(4, 'big')
    # Apploader header: date, padding, entry point, size, trailer size, padding.
    data[0x2440:0x2460] = struct.pack('>10s6xLLL4x', b'2003/01/01', 0x8120_0000, apploader_body, APPLOADER_TRAILER)
    offsets = [0] * 18
    sizes = [0] * 18
    offsets[0], sizes[0] = segments[0]
    offsets[7], sizes[7] = segments[1]
    # DOL header: file offsets, load addresses, and sizes of the 7 text and 11 data segments.
    data[DOL_OFFSET:DOL_OFFSET + 0xd8] = struct.pack('>54L', *offsets, *([0x8000_3100] * 18), *sizes)
    # Root and nested directory entries end at the exclusive subtree index.
    fst = struct.pack('>9I', 0x01000000, 0, 3, 0x01000000, 0, 3, 5, 0xe001, 3) + b'data\0file.bin\0'
    data[0xc000:0xc040] = fst.ljust(0x40, b'\0')
    return bytes(data)


def build_decrypted_wii_partition_sectors() -> tuple[bytes, bytes]:
    '''Build 2 decrypted 0x7C00-byte Wii partition sectors containing boot, apploader, DOL, FST, and a file.'''
    buf = bytearray(2 * WII_SECTOR_DATA_SIZE)
    # Boot header
    buf[0:6] = b'RSTE01'
    buf[0x18:0x1C] = WII_MAGIC
    buf[0x20:0x29] = b'Test Wii\x00'

    # Boot info at 0x400: dol_off4, fst_off4, fst_size4
    dol_off = 0x3000
    fst_off = 0x4000
    file_off = 0x8000  # in sector 1!

    file_content = b'Hello Wii Filesystem!'

    # Build FST: root(0), dir "sys"(1), file "boot.txt"(2)
    str_table = b'sys\x00boot.txt\x00'
    fst_entries = (
        struct.pack('>III', 0x01000000, 0, 3)
        + struct.pack('>III', 0x01000000 | 0, 0, 3)
        + struct.pack('>III', 0x00000000 | 4, file_off >> 2, len(file_content))
    )
    fst_bytes = fst_entries + str_table

    buf[0x400:0x430] = struct.pack('>LL24xLLLL', 0, 0, dol_off >> 2, fst_off >> 2, len(fst_bytes) >> 2, 0x100)
    # The FST size is stored divided by 4, so the FST is padded to a multiple of 4 bytes.
    while len(fst_bytes) % 4:
        fst_bytes += b'\x00'
    buf[0x400:0x430] = struct.pack('>LL24xLLLL', 0, 0, dol_off >> 2, fst_off >> 2, len(fst_bytes) >> 2, 0x100)
    buf[fst_off:fst_off + len(fst_bytes)] = fst_bytes

    # Apploader at 0x2440
    app_body = 0x40
    app_trailer = 0x20
    buf[0x2440:0x2460] = struct.pack('>10s6xLLL4x', b'2007/01/01', 0x81200000, app_body, app_trailer)
    buf[0x2460:0x2460 + app_body + app_trailer] = b'\xAA' * (app_body + app_trailer)

    # DOL at 0x3000: text0 at 0x3400 size 0x100
    offsets = [0] * 18
    sizes = [0] * 18
    offsets[0] = 0x3400
    sizes[0] = 0x100
    buf[dol_off:dol_off + 0xD8] = struct.pack('>54L', *offsets, *([0x80003100] * 18), *sizes)
    buf[0x3400:0x3500] = b'\x55' * 0x100

    # The file is in sector 1, which starts at 0x7C00.
    buf[file_off:file_off + len(file_content)] = file_content

    sec0 = bytes(buf[:WII_SECTOR_DATA_SIZE])
    sec1 = bytes(buf[WII_SECTOR_DATA_SIZE:2 * WII_SECTOR_DATA_SIZE])
    return sec0, sec1


def build_minimal_wii_disc() -> bytes:
    '''Build the start of a Wii disc with game ID RSTE01, no partitions, and the NTSC-U region setting at 0x4E000.'''
    disc = bytearray(0x50000)
    disc[0:6] = b'RSTE01'
    disc[0x18:0x1C] = WII_MAGIC
    disc[0x20:0x29] = b'Test Wii\x00'
    disc[0x4E000:0x4E004] = struct.pack('>I', 1)
    return bytes(disc)


def write_split_wbfs(directory: Path, stem: str = 'game') -> list[Path]:
    '''Write a WBFS image holding build_minimal_wii_disc() split into a `.wbfs`, a `.wbf1`, and a `.wbf2` file.

       The files are split within the WBFS sector holding the disc, so all of them are needed to read it.'''
    data = build_wbfs({0: build_minimal_wii_disc()})
    bounds = (0, WBFS_SECTOR + 0x100, WBFS_SECTOR + 0x48000, len(data))
    paths = [directory / f'{stem}.{extension}' for extension in ('wbfs', 'wbf1', 'wbf2')]

    for path, start, end in zip(paths, bounds, bounds[1:], strict=False):
        path.write_bytes(data[start:end])

    return paths
