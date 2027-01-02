# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the WIA and RVZ disc image reader.

   Every test runs both with frit.native.dolphin and as if it were not installed.'''

import struct

from typing import TYPE_CHECKING
lazy import hashlib
lazy import io
lazy import sys

import pytest

lazy from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from frit.core.rom.optical.rvz import (
    _LFG,
    RVZ_MAGIC,
    RVZ_MIN_CHUNK_SIZE,
    RVZ_VERSION,
    WII_SECTOR_DATA_SIZE,
    WII_SECTOR_HEADER_SIZE,
    WII_SECTOR_SIZE,
    RVZCompression,
    RVZDiscType,
    RVZError,
    RVZFile,
    open_image,
)
from tests.dolphin_images import WIA_CHUNK, build_wia, compress_payload, purge

if TYPE_CHECKING:
    from typing import Final


@pytest.fixture(autouse=True, params=('native', 'python'))
def native(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> bool:
    '''Run every test with frit.native.dolphin, and as if it were not installed.'''
    if request.param == 'python':
        monkeypatch.setitem(sys.modules, 'frit.native.dolphin', None)

    return bool(request.param == 'native')


def _build_rvz(
    *,
    disc_type: RVZDiscType = RVZDiscType.GAMECUBE,
    codec: RVZCompression = RVZCompression.NONE,
    chunk_size: int = RVZ_MIN_CHUNK_SIZE,
    iso_file_size: int = 0x20000,
    dhead: bytes = b'\x00' * 0x80,
    raw_regions: list[tuple[int, bytes, bool, bool]] | None = None,
    partitions: list[tuple[bytes, int, list[bytes], int, list[bytes], list[tuple[int, bytes]]]] | None = None,
    compr_data: bytes = b'',
) -> bytes:
    '''Build a minimal valid RVZ binary image in memory.'''
    raw_regions = raw_regions or []
    partitions = partitions or []

    blob = bytearray(0x48 + 0xDC)
    groups: list[tuple[int, int, int]] = []
    raw_entries: list[tuple[int, int, int, int]] = []
    part_entries_bytes = bytearray()

    def _align4() -> None:
        while len(blob) % 4:
            blob.append(0)

    for reg_off, reg_data, use_zero, use_lfg in raw_regions:
        # The stored data starts at reg_off rounded down to a multiple of 0x8000; the bytes before reg_off are filler here.
        stored = b'\xEE' * (reg_off % 0x8000) + reg_data
        start_grp = len(groups)
        n_grp = (len(stored) + chunk_size - 1) // chunk_size

        for g in range(n_grp):
            chunk = stored[g * chunk_size:(g + 1) * chunk_size]

            if use_zero:
                groups.append((0, 0, 0))
                continue

            if use_lfg:
                lfg_seed = bytes(range(68))
                packed = struct.pack('>I', 0x80000000 | len(chunk)) + lfg_seed
                packed_len = len(packed)
                payload = compress_payload(packed, codec, compr_data)
            else:
                packed_len = 0
                payload = compress_payload(chunk, codec, compr_data)

            _align4()
            off = len(blob)
            blob.extend(payload)
            size_field = len(payload) | (0x80000000 if codec is not RVZCompression.NONE else 0)
            groups.append((off >> 2, size_field, packed_len))

        raw_entries.append((reg_off, len(reg_data), start_grp, n_grp))

    def _add_partition_data(sectors_dec: list[bytes], exceptions: list[tuple[int, bytes]]) -> tuple[int, int]:
        '''Store decrypted partition data sectors, returning the index and number of their groups.'''
        start_grp = len(groups)
        sectors_per_grp = chunk_size // WII_SECTOR_SIZE
        n_grp = (len(sectors_dec) + sectors_per_grp - 1) // sectors_per_grp

        for g in range(n_grp):
            grp_secs = sectors_dec[g * sectors_per_grp:(g + 1) * sectors_per_grp]

            if all(sec == bytes(WII_SECTOR_DATA_SIZE) for sec in grp_secs) and not exceptions:
                groups.append((0, 0, 0))
                continue

            exc_buf = bytearray(struct.pack('>H', len(exceptions)))

            for exc_off, exc_hash in exceptions:
                exc_buf.extend(struct.pack('>H20s', exc_off, exc_hash))

            # The exception list is only padded to a multiple of 4 bytes in uncompressed groups.
            while codec is RVZCompression.NONE and len(exc_buf) % 4:
                exc_buf.append(0)

            payload = compress_payload(bytes(exc_buf) + b''.join(grp_secs), codec, compr_data)
            _align4()
            off = len(blob)
            blob.extend(payload)
            size_field = len(payload) | (0x80000000 if codec is not RVZCompression.NONE else 0)
            groups.append((off >> 2, size_field, 0))

        return start_grp, n_grp

    for part_key, pd0_sec, pd0_sectors_dec, pd1_sec, pd1_sectors_dec, exceptions in partitions:
        pd0_start_grp, pd0_n_grp = _add_partition_data(pd0_sectors_dec, [])
        pd1_start_grp, pd1_n_grp = _add_partition_data(pd1_sectors_dec, exceptions)
        pd0_bytes = struct.pack('>IIII', pd0_sec, len(pd0_sectors_dec), pd0_start_grp, pd0_n_grp)
        pd1_bytes = struct.pack('>IIII', pd1_sec, len(pd1_sectors_dec), pd1_start_grp, pd1_n_grp)
        part_entries_bytes.extend(part_key + pd0_bytes + pd1_bytes)

    part_off = 0
    part_hash = bytes(20)

    if partitions:
        _align4()
        part_off = len(blob)
        blob.extend(part_entries_bytes)
        part_hash = hashlib.sha1(part_entries_bytes, usedforsecurity=False).digest()

    raw_data_off = 0
    raw_data_size = 0

    if raw_entries:
        raw_table = b''.join(struct.pack('>QQII', *e) for e in raw_entries)
        raw_comp = compress_payload(raw_table, codec, compr_data)
        _align4()
        raw_data_off = len(blob)
        raw_data_size = len(raw_comp)
        blob.extend(raw_comp)

    group_off = 0
    group_size = 0

    if groups:
        grp_table = b''.join(struct.pack('>III', *g) for g in groups)
        grp_comp = compress_payload(grp_table, codec, compr_data)
        _align4()
        group_off = len(blob)
        group_size = len(grp_comp)
        blob.extend(grp_comp)

    disc_hdr = struct.pack(
        '>IIiI128sIIQ20sIQIIQIB7s',
        int(disc_type),
        int(codec),
        0,
        chunk_size,
        dhead,
        len(partitions),
        48 if partitions else 0,
        part_off,
        part_hash,
        len(raw_entries),
        raw_data_off,
        raw_data_size,
        len(groups),
        group_off,
        group_size,
        len(compr_data),
        compr_data.ljust(7, b'\x00'),
    )
    blob[0x48:0x48 + 0xDC] = disc_hdr
    disc_hash = hashlib.sha1(disc_hdr, usedforsecurity=False).digest()

    file_head_prefix = struct.pack(
        '>4sIII20sQQ',
        RVZ_MAGIC,
        RVZ_VERSION,
        RVZ_VERSION,
        0xDC,
        disc_hash,
        iso_file_size,
        len(blob),
    )
    file_head_hash = hashlib.sha1(file_head_prefix, usedforsecurity=False).digest()
    blob[0:0x48] = file_head_prefix + file_head_hash
    return bytes(blob)


@pytest.mark.parametrize(
    ('codec', 'compr_data'),
    [
        (RVZCompression.NONE, b''),
        (RVZCompression.BZIP2, b''),
        (RVZCompression.LZMA, bytes([(2 * 5 + 0) * 9 + 3]) + (1 << 20).to_bytes(4, 'little')),
        (RVZCompression.LZMA2, bytes([18])),
        (RVZCompression.ZSTD, b''),
    ],
)
def test_rvz_codecs_and_stream(codec: RVZCompression, compr_data: bytes) -> None:
    dhead = b'GALE01\x00\x00' + b'\x00' * 20 + b'\xc2\x33\x9f\x3d' + b'\x00' * (0x80 - 32)
    payload = b'TESTDATA' * (0x8000 // 8)
    raw = _build_rvz(
        disc_type=RVZDiscType.GAMECUBE,
        codec=codec,
        iso_file_size=0x20000,
        dhead=dhead,
        raw_regions=[(0x80, payload, False, False)],
        compr_data=compr_data,
    )
    rvz = RVZFile(io.BytesIO(raw))
    assert rvz.disc_type is RVZDiscType.GAMECUBE
    assert rvz.compression is codec
    assert rvz.chunk_size == RVZ_MIN_CHUNK_SIZE
    assert rvz.iso_file_size == 0x20000
    assert rvz.file_header.version == RVZ_VERSION
    assert rvz.disc_header.dhead == dhead
    assert len(rvz.raw_data) == 1
    # The region's stored data starts at offset 0, so it spans two chunks.
    assert len(rvz.groups) == 2

    stream = rvz.open_disc()
    assert stream.tell() == 0
    assert stream.read(0) == b''
    assert stream.read(0x80) == dhead
    assert stream.read(len(payload)) == payload
    # Gap after raw region returns zeroes
    assert stream.read(16) == bytes(16)
    # Seek CUR / END / read(-1)
    assert stream.seek(-16, io.SEEK_CUR) == 0x80 + len(payload)
    assert stream.seek(0, io.SEEK_END) == 0x20000
    assert stream.read(10) == b''
    stream.seek(0x80)
    assert stream.read(-1)[:8] == b'TESTDATA'


def _reference_lfg(seed: bytes, size: int) -> bytes:
    '''Generate RVZ junk data exactly as written in the PRNG algorithm section of Dolphin's docs/WiaAndRvz.md.'''
    buffer = list(struct.unpack('>17I', seed)) + [0] * (521 - 17)

    for i in range(17, 521):
        buffer[i] = ((buffer[i - 17] << 23) ^ (buffer[i - 16] >> 9) ^ buffer[i - 1]) & 0xFFFFFFFF

    def forward() -> None:
        for i in range(32):
            buffer[i] ^= buffer[i + 521 - 32]

        for i in range(32, 521):
            buffer[i] ^= buffer[i - 32]

    for _ in range(4):
        forward()

    out = bytearray()
    index = 0

    while len(out) < size:
        if index == 521:
            forward()
            index = 0

        word = buffer[index]
        out.extend(((word >> 24) & 0xFF, (word >> 18) & 0xFF, (word >> 8) & 0xFF, word & 0xFF))
        index += 1

    return bytes(out[:size])


@pytest.mark.parametrize('seed', [bytes(range(68)), bytes(range(0xFF, 0xBB, -1))])
def test_rvz_lfg_matches_documented_algorithm(seed: bytes) -> None:
    # 3 full buffers plus a partial one, read in pieces that cross buffer boundaries.
    expected = _reference_lfg(seed, 3 * 521 * 4 + 7)
    assert _LFG(seed).generate(len(expected)) == expected

    lfg = _LFG(seed)
    assert lfg.generate(0) == b''
    assert b''.join(lfg.generate(n) for n in (1, 2082, 5, 2084, 2084)) == expected[:1 + 2082 + 5 + 2084 + 2084]


def test_rvz_lfg_and_zero_groups() -> None:
    seed = bytes(range(68))
    expected_lfg = _LFG(seed).generate(0x8000)

    # Mix literal + LFG chunk manually in a single packed stream
    raw = _build_rvz(
        codec=RVZCompression.ZSTD,
        iso_file_size=0x30000,
        raw_regions=[
            (0x80, bytes(0x8000), True, False),
            (0x10000, expected_lfg, False, True),
        ],
    )
    rvz = RVZFile(io.BytesIO(raw))
    stream = rvz.open_disc()
    stream.seek(0x80)
    assert stream.read(0x8000) == bytes(0x8000)
    stream.seek(0x10000)
    assert stream.read(0x8000) == expected_lfg

    # Also test literal chunk inside RVZ-packed stream
    lit_stream = struct.pack('>I', 5) + b'hello'
    from frit.core.rom.optical.rvz import _unpack_rvz
    assert _unpack_rvz(lit_stream, 0) == b'hello'


def test_rvz_wii_partitions_and_reencryption() -> None:
    part_key = bytes(range(16))
    pd0_dec = b'\xAA' * WII_SECTOR_DATA_SIZE
    sec0_dec = b'\x11' * WII_SECTOR_DATA_SIZE
    sec1_dec = b'\x22' * WII_SECTOR_DATA_SIZE
    exc_hash = b'\xFE' * 20

    raw = _build_rvz(
        disc_type=RVZDiscType.WII,
        codec=RVZCompression.ZSTD,
        iso_file_size=0x200000,
        partitions=[
            (part_key, 4, [pd0_dec], 5, [sec0_dec, sec1_dec], [(0, exc_hash)]),
            (part_key, 10, [], 10, [bytes(WII_SECTOR_DATA_SIZE)], []),
        ],
    )
    rvz = RVZFile(io.BytesIO(raw))
    assert rvz.disc_type is RVZDiscType.WII
    assert len(rvz.partitions) == 2

    # Decrypted partition stream, covering pd[0] and then pd[1]
    p_stream = rvz.open_partition_decrypted(0)
    assert p_stream.size == 3 * WII_SECTOR_DATA_SIZE
    assert p_stream.read(0) == b''
    assert p_stream.read(16) == b'\xAA' * 16
    p_stream.seek(WII_SECTOR_DATA_SIZE)
    assert p_stream.read(16) == b'\x11' * 16
    p_stream.seek(2 * WII_SECTOR_DATA_SIZE)
    assert p_stream.read(16) == b'\x22' * 16
    assert p_stream.seek(-16, io.SEEK_CUR) == 2 * WII_SECTOR_DATA_SIZE
    assert p_stream.seek(0, io.SEEK_END) == 3 * WII_SECTOR_DATA_SIZE
    assert p_stream.read(4) == b''
    p_stream.seek(0)
    assert p_stream.read(-1) == pd0_dec + sec0_dec + sec1_dec

    # All-zero partition group
    p1_stream = rvz.open_partition_decrypted(1)
    assert p1_stream.read(32) == bytes(32)

    # Reconstructed encrypted disc stream
    d_stream = rvz.open_disc()
    d_stream.seek(4 * WII_SECTOR_SIZE)
    # pd[0] holds partition data too, so its sectors are re-encrypted.
    pd0_sector = d_stream.read(WII_SECTOR_SIZE)
    pd0_decryptor = Cipher(algorithms.AES(part_key), modes.CBC(pd0_sector[0x3D0:0x3E0])).decryptor()
    assert pd0_decryptor.update(pd0_sector[WII_SECTOR_HEADER_SIZE:]) + pd0_decryptor.finalize() == pd0_dec
    d_stream.seek(5 * WII_SECTOR_SIZE)
    enc_sector = d_stream.read(WII_SECTOR_SIZE)
    assert len(enc_sector) == WII_SECTOR_SIZE

    # Verify we can decrypt the reconstructed encrypted sector back to sec0_dec!
    enc_hdr = enc_sector[:WII_SECTOR_HEADER_SIZE]
    enc_data = enc_sector[WII_SECTOR_HEADER_SIZE:]
    dec_hdr = Cipher(algorithms.AES(part_key), modes.CBC(bytes(16))).decryptor()
    hdr_plain = dec_hdr.update(enc_hdr) + dec_hdr.finalize()
    assert hdr_plain[:20] == exc_hash  # Exception applied!

    dec_dat = Cipher(algorithms.AES(part_key), modes.CBC(enc_hdr[0x3D0:0x3E0])).decryptor()
    dat_plain = dec_dat.update(enc_data) + dec_dat.finalize()
    assert dat_plain == sec0_dec


def test_rvz_partition_data_gap() -> None:
    # Sectors between pd[0] and pd[1] that neither covers read as zeroes in the decrypted partition stream.
    pd0_dec = b'\x33' * WII_SECTOR_DATA_SIZE
    pd1_dec = b'\x44' * WII_SECTOR_DATA_SIZE
    raw = _build_rvz(
        disc_type=RVZDiscType.WII,
        codec=RVZCompression.ZSTD,
        iso_file_size=0x200000,
        partitions=[(bytes(16), 4, [pd0_dec], 6, [pd1_dec], [])],
    )
    stream = RVZFile(io.BytesIO(raw)).open_partition_decrypted(0)
    assert stream.size == 3 * WII_SECTOR_DATA_SIZE
    assert stream.read(-1) == pd0_dec + bytes(WII_SECTOR_DATA_SIZE) + pd1_dec


def test_rvz_packed_raw_group() -> None:
    # rvz_packed_size is the size of the packed data, which decodes to the full chunk.
    seed = bytes(range(68))
    packed = struct.pack('>I', 0x100) + b'\x42' * 0x100 + struct.pack('>I', 0x80000000 | (RVZ_MIN_CHUNK_SIZE - 0x100)) + seed
    raw = bytearray(_build_rvz(iso_file_size=0x10000, raw_regions=[(0x8000, bytes(RVZ_MIN_CHUNK_SIZE), False, False)]))
    rvz = RVZFile(io.BytesIO(bytes(raw)))
    group = rvz.groups[0]
    raw[group.data_off:group.data_off + len(packed)] = packed
    rvz = RVZFile(io.BytesIO(bytes(raw)))
    object.__setattr__(rvz.groups[0], 'data_size', len(packed))
    object.__setattr__(rvz.groups[0], 'rvz_packed_size', len(packed))
    data = rvz.read_group_payload(0, RVZ_MIN_CHUNK_SIZE, data_offset=0x8000)
    assert data[:0x100] == b'\x42' * 0x100
    # The junk data starts 0x100 bytes past a multiple of 32 KiB, so the generator is advanced by 0x100 bytes first.
    assert data[0x100:] == _reference_lfg(seed, RVZ_MIN_CHUNK_SIZE)[0x100:]
    stream = rvz.open_disc()
    stream.seek(0x8000)
    assert stream.read(RVZ_MIN_CHUNK_SIZE) == data

    data = rvz.read_group_payload(0, RVZ_MIN_CHUNK_SIZE, data_offset=0x80)
    assert data[0x100:] == _reference_lfg(seed, 0x180 + RVZ_MIN_CHUNK_SIZE - 0x100)[0x180:]

    object.__setattr__(rvz.groups[0], 'rvz_packed_size', len(packed) - 1)
    with pytest.raises(RVZError, match='RVZ group 0 holds 332 bytes of packed data instead of 331'):
        rvz.read_group_payload(0, RVZ_MIN_CHUNK_SIZE, data_offset=0x80)


def test_rvz_group_size_mismatch_raises() -> None:
    raw = _build_rvz(iso_file_size=0x10000, raw_regions=[(0x8000, b'\x5A' * RVZ_MIN_CHUNK_SIZE, False, False)])
    rvz = RVZFile(io.BytesIO(raw))
    assert rvz.read_group_payload(0, RVZ_MIN_CHUNK_SIZE, data_offset=0x80) == b'\x5A' * RVZ_MIN_CHUNK_SIZE

    with pytest.raises(RVZError, match='holds 32768 bytes of data instead of 32769'):
        rvz.read_group_payload(0, RVZ_MIN_CHUNK_SIZE + 1, data_offset=0x80)

    # A partition group holding less data than its sectors require must raise instead of looping forever.
    raw = _build_rvz(
        disc_type=RVZDiscType.WII,
        chunk_size=2 * WII_SECTOR_SIZE,
        iso_file_size=0x200000,
        partitions=[(bytes(16), 4, [], 4, [b'\x11' * WII_SECTOR_DATA_SIZE], [])],
    )
    rvz = RVZFile(io.BytesIO(raw))
    object.__setattr__(rvz.partitions[0].pd1, 'n_sectors', 2)

    with pytest.raises(RVZError, match='partition group 0 holds 31744 bytes of data instead of 63488'):
        rvz.open_partition_decrypted(0).read(2 * WII_SECTOR_DATA_SIZE)


@pytest.mark.parametrize('codec', [RVZCompression.NONE, RVZCompression.ZSTD])
def test_rvz_exception_list_padding(codec: RVZCompression) -> None:
    # A list with no exceptions is 2 bytes long, so whether padding follows it decides where the sector data starts.
    sector = bytes(range(256)) * (WII_SECTOR_DATA_SIZE // 256)
    raw = _build_rvz(
        disc_type=RVZDiscType.WII,
        codec=codec,
        iso_file_size=0x200000,
        partitions=[(bytes(16), 4, [], 4, [sector], [])],
    )
    rvz = RVZFile(io.BytesIO(raw))
    assert rvz.groups[0].compressed is (codec is not RVZCompression.NONE)
    assert rvz.read_decrypted_partition_group(0, 1, 0)[0] == sector


def test_rvz_exception_list_padding_for_uncompressed_group() -> None:
    # A group stored uncompressed in a compressed RVZ file has its exception list padded.
    sector = bytes(range(256)) * (WII_SECTOR_DATA_SIZE // 256)
    raw = bytearray(_build_rvz(
        disc_type=RVZDiscType.WII,
        codec=RVZCompression.ZSTD,
        iso_file_size=0x200000,
        partitions=[(bytes(16), 4, [], 4, [sector], [])],
    ))
    stored = struct.pack('>H', 0) + b'\x00\x00' + sector
    data_off = len(raw)
    raw.extend(stored)
    rvz = RVZFile(io.BytesIO(bytes(raw)))
    object.__setattr__(rvz.groups[0], 'data_off', data_off)
    object.__setattr__(rvz.groups[0], 'compressed', False)
    object.__setattr__(rvz.groups[0], 'data_size', len(stored))
    assert rvz.read_decrypted_partition_group(0, 1, 0)[0] == sector


def _decrypt_sector_header(key: bytes, sector: bytes) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.CBC(bytes(16))).decryptor()
    return decryptor.update(sector[:WII_SECTOR_HEADER_SIZE]) + decryptor.finalize()


def _sha1(data: bytes) -> bytes:
    return hashlib.sha1(data, usedforsecurity=False).digest()


def test_rvz_hashes_short_group_as_zero_padded() -> None:
    from frit.core.rom.optical.rvz import _reconstruct_wii_sectors

    # Hash layout per https://wiibrew.org/wiki/Wii_disc: H0 (31 hashes of 0x400-byte blocks) at 0x000, H1 (8 hashes of the
    # H0 tables of a subgroup's sectors) at 0x280, and H2 (8 hashes of the H1 tables of a group's subgroups) at 0x340.
    key = bytes(range(16))
    sectors = [bytes([i + 1]) * WII_SECTOR_DATA_SIZE for i in range(9)]
    enc = _reconstruct_wii_sectors(key, b''.join(sectors), [], len(sectors))
    assert len(enc) == 9 * WII_SECTOR_SIZE

    # The missing 55 sectors of the 64-sector group are hashed as if their data were zeroes.
    data = sectors + [bytes(WII_SECTOR_DATA_SIZE)] * (64 - len(sectors))
    h0 = [b''.join(_sha1(sec[i:i + 0x400]) for i in range(0, WII_SECTOR_DATA_SIZE, 0x400)) for sec in data]
    h1 = [b''.join(_sha1(h) for h in h0[i:i + 8]) for i in range(0, 64, 8)]
    h2 = b''.join(_sha1(h) for h in h1)

    for sec in range(9):
        header = _decrypt_sector_header(key, enc[sec * WII_SECTOR_SIZE:])
        assert header[0x000:0x26C] == h0[sec]
        assert header[0x280:0x320] == h1[sec // 8]
        assert header[0x340:0x3E0] == h2


def _expected_sector_headers(data: list[bytes], exceptions: list[tuple[int, bytes]]) -> list[bytes]:
    '''Compute the plaintext headers of a 64-sector hash group per https://wiibrew.org/wiki/Wii_disc.

       Missing sectors count as zeroes, and each exception replaces the 20 bytes at its offset, where each sector's
       header takes 0x400 bytes of offsets (Dolphin's docs/WiaAndRvz.md).'''
    full = data + [bytes(WII_SECTOR_DATA_SIZE)] * (64 - len(data))
    h0 = [b''.join(_sha1(sec[i:i + 0x400]) for i in range(0, WII_SECTOR_DATA_SIZE, 0x400)) for sec in full]
    h1 = [b''.join(_sha1(h) for h in h0[i:i + 8]) for i in range(0, 64, 8)]
    h2 = b''.join(_sha1(h) for h in h1)
    headers = []

    for sec in range(len(data)):
        header = bytearray(WII_SECTOR_HEADER_SIZE)
        header[0x000:0x26C] = h0[sec]
        header[0x280:0x320] = h1[sec // 8]
        header[0x340:0x3E0] = h2
        headers.append(header)

    for offset, value in exceptions:
        headers[offset // 0x400][offset % 0x400:offset % 0x400 + 20] = value

    return [bytes(h) for h in headers]


def _with_partition_group(raw: bytes, group_index: int, lists: list[list[tuple[int, bytes]]], data: bytes) -> RVZFile:
    '''Open an RVZ image with one partition group replaced by uncompressed data with the given exception lists.'''
    stored = bytearray()

    for exceptions in lists:
        stored.extend(struct.pack('>H', len(exceptions)))

        for offset, value in exceptions:
            stored.extend(struct.pack('>H20s', offset, value))

    stored.extend(bytes(-len(stored) % 4))
    stored.extend(data)
    rvz = RVZFile(io.BytesIO(raw + bytes(stored)))
    object.__setattr__(rvz.groups[group_index], 'data_off', len(raw))
    object.__setattr__(rvz.groups[group_index], 'data_size', len(stored))
    object.__setattr__(rvz.groups[group_index], 'compressed', False)
    return rvz


def _check_disc_partition(rvz: RVZFile, first_sector: int, key: bytes, sectors: list[bytes],
                          exceptions: list[tuple[int, bytes]]) -> None:
    stream = rvz.open_disc()
    stream.seek(first_sector * WII_SECTOR_SIZE)

    for group_start in range(0, len(sectors), 64):
        group = sectors[group_start:group_start + 64]
        group_exceptions = [(o - group_start * 0x400, h) for o, h in exceptions if group_start * 0x400 <= o < (group_start + 64) * 0x400]

        for sec, expected in enumerate(_expected_sector_headers(group, group_exceptions)):
            sector = stream.read(WII_SECTOR_SIZE)
            assert _decrypt_sector_header(key, sector) == expected
            decryptor = Cipher(algorithms.AES(key), modes.CBC(sector[0x3D0:0x3E0])).decryptor()
            assert decryptor.update(sector[WII_SECTOR_HEADER_SIZE:]) + decryptor.finalize() == group[sec]


def test_rvz_hash_groups_spanning_several_chunks() -> None:
    # With 64 KiB chunks, a hash group spans 32 RVZ groups, each with an exception list relative to its own first sector.
    key = bytes(range(16))
    sectors = [bytes([i + 1]) * WII_SECTOR_DATA_SIZE for i in range(5)]
    raw = _build_rvz(
        disc_type=RVZDiscType.WII,
        codec=RVZCompression.ZSTD,
        chunk_size=2 * WII_SECTOR_SIZE,
        iso_file_size=0x400000,
        partitions=[(key, 8, sectors, 72, [], [])],
    )
    assert len(RVZFile(io.BytesIO(raw)).groups) == 3
    rvz = _with_partition_group(raw, 1, [[(0x14, b'\xC1' * 20), (0x400, b'\xC2' * 20)]], b''.join(sectors[2:4]))

    # Group 1 starts at sector 2 of the hash group, so its offsets map to sectors 2 and 3.
    _check_disc_partition(rvz, 8, key, sectors, [(0x814, b'\xC1' * 20), (0xC00, b'\xC2' * 20)])


def test_rvz_several_hash_groups_per_chunk() -> None:
    # With 4 MiB chunks, an RVZ group holds two hash groups, and an exception list for each of them.
    key = bytes(range(16, 32))
    sectors = [bytes([i % 251 + 1]) * WII_SECTOR_DATA_SIZE for i in range(66)]
    raw = _build_rvz(
        disc_type=RVZDiscType.WII,
        codec=RVZCompression.ZSTD,
        chunk_size=0x400000,
        iso_file_size=0x800000,
        partitions=[(key, 0, sectors, 66, [], [])],
    )
    assert len(RVZFile(io.BytesIO(raw)).groups) == 1
    lists = [[(0x28, b'\xD1' * 20)], [(0x400, b'\xD2' * 20)]]
    rvz = _with_partition_group(raw, 0, lists, b''.join(sectors))

    payload, exception_lists, n_sectors = rvz.read_decrypted_partition_group(0, 0, 0)
    assert payload == b''.join(sectors)
    assert exception_lists == lists
    assert n_sectors == 66

    # The second list's offsets are relative to the second hash group, which starts at sector 64.
    _check_disc_partition(rvz, 0, key, sectors, [(0x28, b'\xD1' * 20), (0x10400, b'\xD2' * 20)])

    # An all-zero group still has an empty exception list for each hash group.
    object.__setattr__(rvz.groups[0], 'data_size', 0)
    assert rvz.read_decrypted_partition_group(0, 0, 0)[1] == [[], []]


def test_rvz_cache_eviction(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Touching a group protects it when a new group evicts the least recently used one.'''
    regions = [(0x80 + i * RVZ_MIN_CHUNK_SIZE, bytes([i]) * RVZ_MIN_CHUNK_SIZE, False, False) for i in range(10)]
    raw = _build_rvz(
        codec=RVZCompression.NONE,
        iso_file_size=0x80 + 10 * RVZ_MIN_CHUNK_SIZE,
        raw_regions=regions,
    )
    rvz = RVZFile(io.BytesIO(raw))
    read_payload = RVZFile.read_group_payload
    reads = []

    def count_read(self: RVZFile, group_index: int, expected_size: int, *, data_offset: int) -> bytes:
        reads.append(data_offset)
        return read_payload(self, group_index, expected_size, data_offset=data_offset)

    monkeypatch.setattr(RVZFile, 'read_group_payload', count_read)
    stream = rvz.open_disc()
    for i in (*range(8), 0, 8, 0, 1):
        stream.seek(0x80 + i * RVZ_MIN_CHUNK_SIZE)
        assert stream.read(4) == bytes([i]) * 4
    assert len(reads) == 10
    assert len(set(reads[:-1])) == 9
    assert reads[-1] == reads[1]


def test_rvz_read_ahead_respects_scan_end_and_seek(monkeypatch: pytest.MonkeyPatch) -> None:
    from threading import Event, get_ident

    from frit.core.threads import reserve_threads, set_max_threads

    unit = RVZ_MIN_CHUNK_SIZE
    data = b''.join(bytes([index]) * unit for index in range(8))
    image = RVZFile(io.BytesIO(_build_rvz(
        codec=RVZCompression.ZSTD,
        iso_file_size=unit + len(data),
        raw_regions=[(unit, data, False, False)],
    )))
    stream = image.open_disc()
    read_payload = RVZFile.read_group_payload
    caller = get_ident()
    next_group_started = Event()
    reads: list[tuple[int, int]] = []

    def record(self: RVZFile, index: int, size: int, *, data_offset: int) -> bytes:
        thread = get_ident()
        reads.append((index, thread))
        if index == 1 and thread != caller:
            next_group_started.set()
        return read_payload(self, index, size, data_offset=data_offset)

    monkeypatch.setattr(RVZFile, 'read_group_payload', record)
    set_max_threads(4)
    try:
        with stream.read_ahead(stop=3 * unit, keep_threads=2):
            stream.seek(unit)
            assert stream.read(unit) == data[:unit]
            assert next_group_started.wait(5)
            with reserve_threads(3) as reservation:
                assert reservation.count == 2
            assert stream.read(unit) == data[unit:2 * unit]
            assert sorted(index for index, _ in reads) == [0, 1]

            stream.seek(7 * unit)
            assert stream.read(unit) == data[6 * unit:7 * unit]
            assert (6, caller) in reads

        with reserve_threads(3) as reservation:
            assert reservation.count == 3
    finally:
        set_max_threads(None)


def test_rvz_read_ahead_defers_unused_group_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    from threading import Event

    from frit.core.threads import set_max_threads

    unit = RVZ_MIN_CHUNK_SIZE
    data = bytes(3 * unit)
    image = RVZFile(io.BytesIO(_build_rvz(
        codec=RVZCompression.ZSTD,
        iso_file_size=unit + len(data),
        raw_regions=[(unit, data, False, False)],
    )))
    read_payload = RVZFile.read_group_payload
    failure = Event()

    def fail_second(self: RVZFile, index: int, size: int, *, data_offset: int) -> bytes:
        if index == 1:
            failure.set()
            raise RVZError('damaged group')
        return read_payload(self, index, size, data_offset=data_offset)

    monkeypatch.setattr(RVZFile, 'read_group_payload', fail_second)
    set_max_threads(2)
    try:
        stream = image.open_disc()
        stream.seek(unit)
        with stream.read_ahead():
            assert stream.read(unit) == data[:unit]
            assert failure.wait(5)
            stream.seek(3 * unit)
            assert stream.read(unit) == data[:unit]

        stream.seek(unit)
        with stream.read_ahead():
            assert stream.read(unit) == data[:unit]
            with pytest.raises(RVZError, match='damaged group'):
                stream.read(unit)
        assert stream.tell() == 2 * unit
    finally:
        set_max_threads(None)


def test_copy_wii_rvz_reads_partition_groups_ahead(monkeypatch: pytest.MonkeyPatch) -> None:
    from threading import get_ident

    from frit.core.rom.base import ROMFile
    from frit.core.threads import set_max_threads
    from frit.core.util import copy_file_data

    sector = b'A' * WII_SECTOR_DATA_SIZE
    sectors = [sector] * 64 + [b'B' * WII_SECTOR_DATA_SIZE]
    unit = 64 * WII_SECTOR_SIZE
    image = RVZFile(io.BytesIO(_build_rvz(
        disc_type=RVZDiscType.WII,
        codec=RVZCompression.ZSTD,
        chunk_size=unit,
        iso_file_size=(1 + len(sectors)) * WII_SECTOR_SIZE,
        partitions=[(bytes(16), 1, sectors, 0, [], [])],
    )))
    expected = image.open_disc().read()
    read_partition = RVZFile.read_partition_hash_group
    reads: list[tuple[int, int]] = []

    def record(self: RVZFile, part: int, entry: int, index: int) -> tuple[bytes, list[tuple[int, bytes]], int]:
        reads.append((index, get_ident()))
        return read_partition(self, part, entry, index)

    monkeypatch.setattr(RVZFile, 'read_partition_hash_group', record)
    source = ROMFile(file=image.open_disc(), name='disc')
    output = io.BytesIO()
    set_max_threads(2)
    try:
        copy_file_data(source, output)
    finally:
        set_max_threads(None)

    assert output.getvalue() == expected
    assert source.tell() == 0
    assert len(reads) == 2
    assert (0, get_ident()) in reads
    assert any(group == 1 and thread != get_ident() for group, thread in reads)


def test_rvz_error_cases() -> None:
    with pytest.raises(RVZError, match='Truncated RVZ file header'):
        RVZFile(io.BytesIO(b'RVZ\x01'))

    with pytest.raises(RVZError, match='Invalid RVZ magic'):
        RVZFile(io.BytesIO(b'BAD!' + bytes(68)))

    valid = bytearray(_build_rvz())

    bad_ver = bytearray(valid)
    bad_ver[8:12] = struct.pack('>I', 0x02000000)
    with pytest.raises(RVZError, match='Unsupported RVZ compatible version'):
        RVZFile(io.BytesIO(bytes(bad_ver)))

    bad_hash = bytearray(valid)
    bad_hash[0x34] ^= 0xFF
    with pytest.raises(RVZError, match='file header SHA-1 mismatch'):
        RVZFile(io.BytesIO(bytes(bad_hash)))

    rvz = RVZFile(io.BytesIO(bytes(valid)))
    with pytest.raises(RVZError, match='group index out of range'):
        rvz.read_group_payload(99, 10, data_offset=0)
    with pytest.raises(RVZError, match='Partition index out of range'):
        rvz.open_partition_decrypted(0)

    stream = rvz.open_disc()
    with pytest.raises(ValueError, match='Invalid whence'):
        stream.seek(0, 99)
    with pytest.raises(ValueError, match='Negative seek'):
        stream.seek(-1)


def test_rvz_unit_helpers_and_validation_errors() -> None:
    from frit.core.rom.optical.rvz import _decode_lzma1_filter, _decode_lzma2_filter, _reconstruct_wii_sectors, _unpack_rvz

    with pytest.raises(RVZError, match='LFG seed length'):
        _LFG(b'short')

    with pytest.raises(RVZError, match='Truncated RVZ packed chunk header'):
        _unpack_rvz(b'\x00\x00', 0)
    with pytest.raises(RVZError, match='Truncated RVZ LFG seed'):
        _unpack_rvz(struct.pack('>I', 0x80000010) + b'\x00' * 4, 0)
    with pytest.raises(RVZError, match='Truncated RVZ literal chunk'):
        _unpack_rvz(struct.pack('>I', 10) + b'abc', 0)

    with pytest.raises(RVZError, match='Missing LZMA1 properties'):
        _decode_lzma1_filter(b'\x5d\x00')
    with pytest.raises(RVZError, match='Invalid LZMA1 property byte'):
        _decode_lzma1_filter(b'\xe1\x00\x00\x10\x00')

    assert _decode_lzma2_filter(b'')['dict_size'] == 8 * 1024 * 1024
    assert _decode_lzma2_filter(bytes([40]))['dict_size'] == 0xFFFFFFFF
    with pytest.raises(RVZError, match='Invalid LZMA2 property byte'):
        _decode_lzma2_filter(bytes([41]))

    # Short decrypted_data in _reconstruct_wii_sectors pads with zeroes
    enc = _reconstruct_wii_sectors(bytes(16), b'short', [], 1)
    assert len(enc) == WII_SECTOR_SIZE

    valid = bytearray(_build_rvz())

    # Helper to re-sign file_head_hash after modifying file_head
    def _resign_head(buf: bytearray) -> bytes:
        buf[0x34:0x48] = hashlib.sha1(buf[:0x34], usedforsecurity=False).digest()
        return bytes(buf)

    bad_dhash = bytearray(valid)
    bad_dhash[0x10] ^= 0xFF
    with pytest.raises(RVZError, match='disc header SHA-1 mismatch'):
        RVZFile(io.BytesIO(_resign_head(bad_dhash)))

    bad_dsz = bytearray(valid)
    bad_dsz[0x0C:0x10] = struct.pack('>I', 10)
    with pytest.raises(RVZError, match='disc header size'):
        RVZFile(io.BytesIO(_resign_head(bad_dsz)))

    trunc_disc = bytearray(valid)[:0x48 + 10]
    with pytest.raises(RVZError, match='Truncated RVZ disc header'):
        RVZFile(io.BytesIO(_resign_head(trunc_disc)))

    # Helper to resign disc_hash + file_head_hash after modifying disc_hdr
    def _resign_disc(buf: bytearray) -> bytes:
        buf[0x10:0x24] = hashlib.sha1(buf[0x48:0x48 + 0xDC], usedforsecurity=False).digest()
        return _resign_head(buf)

    for off, val, msg in (
        (0x48, 99, 'Unsupported RVZ disc type'),
        (0x4C, 99, 'Unsupported RVZ compression codec'),
        (0x54, 1024, 'Invalid RVZ chunk size'),
    ):
        b = bytearray(valid)
        b[off:off + 4] = struct.pack('>I', val)
        with pytest.raises(RVZError, match=msg):
            RVZFile(io.BytesIO(_resign_disc(b)))

    bad_cdlen = bytearray(valid)
    bad_cdlen[0x48 + 0xD4] = 8
    with pytest.raises(RVZError, match='compression data length'):
        RVZFile(io.BytesIO(_resign_disc(bad_cdlen)))


def test_rvz_partition_and_table_errors_and_cache() -> None:
    part_key = bytes(16)
    sectors = [bytes([i]) * WII_SECTOR_DATA_SIZE for i in range(10)]
    raw = _build_rvz(
        disc_type=RVZDiscType.WII,
        codec=RVZCompression.NONE,
        iso_file_size=0x200000,
        partitions=[(part_key, 4, [], 4, sectors, [])],
    )
    rvz = RVZFile(io.BytesIO(raw))
    ps = rvz.open_partition_decrypted(0)
    assert ps.tell() == 0
    # Trigger cache eviction (>8 groups) and seek error paths
    for i in range(10):
        ps.seek(i * WII_SECTOR_DATA_SIZE)
        assert ps.read(4) == bytes([i]) * 4
    with pytest.raises(ValueError, match='Invalid whence'):
        ps.seek(0, 99)
    with pytest.raises(ValueError, match='Negative seek'):
        ps.seek(-1)

    # Re-read same group (group 9, still cached) to hit cache in RVZDecryptedPartitionStream
    ps.seek(9 * WII_SECTOR_DATA_SIZE)
    assert ps.read(4) == bytes([9]) * 4

    # Test RVZ-packed pd1 group + raw_data_size == 0 + pd1.n_sectors == 0
    base = bytearray(_build_rvz(
        disc_type=RVZDiscType.WII,
        codec=RVZCompression.NONE,
        iso_file_size=0x200000,
        raw_regions=[(0x80, b'', True, False)],
        partitions=[(part_key, 4, [], 4, [], [])],
    ))
    rvz_zero_raw = RVZFile(io.BytesIO(bytes(base)))
    assert rvz_zero_raw.open_disc().read(4) == bytes(4)

    # Truncated group table error
    with pytest.raises(RVZError, match='Truncated RVZ group table'):
        RVZFile(io.BytesIO(raw[:-10]))

    # Table validation errors
    def _resign(buf: bytearray) -> bytes:
        buf[0x10:0x24] = hashlib.sha1(buf[0x48:0x48 + 0xDC], usedforsecurity=False).digest()
        buf[0x34:0x48] = hashlib.sha1(buf[:0x34], usedforsecurity=False).digest()
        return bytes(buf)

    b_ptsz = bytearray(raw)
    b_ptsz[0x48 + 0x94:0x48 + 0x98] = struct.pack('>I', 16)
    with pytest.raises(RVZError, match='partition entry size'):
        RVZFile(io.BytesIO(_resign(b_ptsz)))

    b_phash = bytearray(raw)
    b_phash[0x48 + 0xA0] ^= 0xFF
    with pytest.raises(RVZError, match='partition table SHA-1 mismatch'):
        RVZFile(io.BytesIO(_resign(b_phash)))

    b_poff = bytearray(raw)
    b_poff[0x48 + 0x98:0x48 + 0xA0] = struct.pack('>Q', len(raw))
    with pytest.raises(RVZError, match='Truncated RVZ partition table'):
        RVZFile(io.BytesIO(_resign(b_poff)))

    # Raw data table errors
    raw_rd = bytearray(_build_rvz(
        codec=RVZCompression.NONE,
        raw_regions=[(0x80, b'A' * RVZ_MIN_CHUNK_SIZE, False, False)],
    ))
    b_rdoff = bytearray(raw_rd)
    b_rdoff[0x48 + 0xB8:0x48 + 0xC0] = struct.pack('>Q', len(raw_rd))
    with pytest.raises(RVZError, match='Truncated RVZ raw data table'):
        RVZFile(io.BytesIO(_resign(b_rdoff)))

    b_rdcnt = bytearray(raw_rd)
    b_rdcnt[0x48 + 0xB4:0x48 + 0xB8] = struct.pack('>I', 99)
    with pytest.raises(RVZError, match='Truncated decompressed RVZ raw data table'):
        RVZFile(io.BytesIO(_resign(b_rdcnt)))

    b_gcnt = bytearray(raw_rd)
    b_gcnt[0x48 + 0xC4:0x48 + 0xC8] = struct.pack('>I', 99)
    with pytest.raises(RVZError, match='Truncated decompressed RVZ group table'):
        RVZFile(io.BytesIO(_resign(b_gcnt)))

    # Truncated group payload (data_off near EOF)
    rvz_ok = RVZFile(io.BytesIO(raw_rd))
    object.__setattr__(rvz_ok.groups[0], 'data_off', len(raw_rd) - 2)
    with pytest.raises(RVZError, match='Truncated RVZ group'):
        rvz_ok.read_group_payload(0, 10, data_offset=0)

    # pd1 exception / truncation errors + RVZ-packed pd1 (group 1 is non-zero)
    rvz_wii = RVZFile(io.BytesIO(raw))
    object.__setattr__(rvz_wii.groups[1], 'data_off', len(raw) - 2)
    with pytest.raises(RVZError, match='Truncated RVZ partition group'):
        rvz_wii.read_decrypted_partition_group(0, 1, 1)

    # Empty pd1 group (< 2 bytes)
    empty_grp_rvz = bytearray(_build_rvz(
        disc_type=RVZDiscType.WII,
        codec=RVZCompression.NONE,
        iso_file_size=0x200000,
        partitions=[(part_key, 4, [], 4, [bytes(1)], [])],
    ))
    rvz_e = RVZFile(io.BytesIO(bytes(empty_grp_rvz)))
    object.__setattr__(rvz_e.groups[0], 'data_size', 1)
    with pytest.raises(RVZError, match='Truncated RVZ exception list'):
        rvz_e.read_decrypted_partition_group(0, 1, 0)

    # Too many exceptions in header (> payload len)
    rvz_e2 = RVZFile(io.BytesIO(bytes(empty_grp_rvz)))
    object.__setattr__(rvz_e2.groups[0], 'data_size', 4)
    # Write n_exceptions = 10 into group 0
    bad_exc = bytearray(empty_grp_rvz)
    bad_exc[rvz_e2.groups[0].data_off:rvz_e2.groups[0].data_off + 2] = struct.pack('>H', 10)
    rvz_e3 = RVZFile(io.BytesIO(bytes(bad_exc)))
    object.__setattr__(rvz_e3.groups[0], 'data_size', 4)
    with pytest.raises(RVZError, match='Truncated RVZ exception entries'):
        rvz_e3.read_decrypted_partition_group(0, 1, 0)

    # RVZ-packed pd1
    lfg_seed = bytes(range(68))
    # pd[1] starts 4 sectors (0x1F000 bytes without hashes) into the partition data, 0x7000 bytes past a multiple of 32 KiB.
    expected_lfg = _reference_lfg(lfg_seed, 0x7000 + WII_SECTOR_DATA_SIZE)[0x7000:]
    packed_payload = struct.pack('>H', 0) + b'\x00\x00' + struct.pack('>I', 0x80000000 | WII_SECTOR_DATA_SIZE) + lfg_seed
    packed_rvz = bytearray(_build_rvz(
        disc_type=RVZDiscType.WII,
        codec=RVZCompression.NONE,
        iso_file_size=0x200000,
        partitions=[(part_key, 0, [], 4, [packed_payload], [])],
    ))
    rvz_p = RVZFile(io.BytesIO(bytes(packed_rvz)))
    # The payload starts with an empty literal chunk (the leading zero word), followed by the LFG chunk.
    object.__setattr__(rvz_p.groups[0], 'rvz_packed_size', len(packed_payload))
    dec, _, _ = rvz_p.read_decrypted_partition_group(0, 1, 0)
    assert dec == expected_lfg

    object.__setattr__(rvz_p.groups[0], 'rvz_packed_size', len(packed_payload) + 4)
    with pytest.raises(RVZError, match='partition group 0 holds 76 bytes of packed data instead of 80'):
        rvz_p.read_decrypted_partition_group(0, 1, 0)


# WIA images, built as described in Dolphin's WIA/RVZ documentation (docs/WiaAndRvz.md).

_LZMA_PROPS: Final = bytes([(2 * 5 + 0) * 9 + 3]) + (1 << 20).to_bytes(4, 'little')


_WIA_CODECS: Final = (
    (RVZCompression.NONE, b''),
    (RVZCompression.PURGE, b''),
    (RVZCompression.BZIP2, b''),
    (RVZCompression.LZMA, _LZMA_PROPS),
    (RVZCompression.LZMA2, bytes([18])),
)


@pytest.mark.parametrize(('codec', 'compr_data'), _WIA_CODECS)
def test_wia_raw_data(codec: RVZCompression, compr_data: bytes, native: bool) -> None:
    # The second chunk is all zeroes, and the third holds runs of zeroes between data for PURGE to skip.
    raw = bytes(range(256)) * (WIA_CHUNK // 256) + bytes(WIA_CHUNK) + (b'\0' * 7 + b'abc') * 100
    wia = RVZFile(io.BytesIO(build_wia(codec=codec, compr_data=compr_data, raw=raw, iso_file_size=len(raw) + 0x10)))
    assert wia.is_wia
    assert wia.compression is codec
    assert all(group.rvz_packed_size == 0 for group in wia.groups)
    assert open_image(io.BytesIO(build_wia(raw=raw)), wia=True, disc_type=RVZDiscType.GAMECUBE).is_wia
    assert wia.open_disc().read() == raw + bytes(0x10)


@pytest.mark.parametrize(('codec', 'compr_data', 'chunk_size'), [
    *((codec, compr_data, WIA_CHUNK) for codec, compr_data in _WIA_CODECS),
    (RVZCompression.PURGE, b'', 2 * WIA_CHUNK),
])
def test_wia_wii_partition(codec: RVZCompression, compr_data: bytes, chunk_size: int, native: bool) -> None:
    key = bytes(range(16))
    sectors = [b'\x11' * WII_SECTOR_DATA_SIZE, bytes(WII_SECTOR_DATA_SIZE), b'\0\x22' * (WII_SECTOR_DATA_SIZE // 2)]
    exceptions = [(0x14, b'\xFE' * 20), (0x400, b'\xFD' * 20)]
    wia = RVZFile(io.BytesIO(build_wia(
        disc_type=RVZDiscType.WII, codec=codec, compr_data=compr_data, chunk_size=chunk_size,
        partition=(key, 8, sectors, exceptions), iso_file_size=0x100000,
    )))
    assert wia.open_partition_decrypted(0).read() == b''.join(sectors)
    _check_disc_partition(wia, 8, key, sectors, exceptions)


def test_wia_rejects_bad_purge_hash(native: bool) -> None:
    raw = bytearray(build_wia(codec=RVZCompression.PURGE, raw=b'\x01' * 0x100))
    group = RVZFile(io.BytesIO(bytes(raw))).groups[0]
    raw[group.data_off + group.data_size - 1] ^= 1

    stream = RVZFile(io.BytesIO(bytes(raw))).open_disc()
    # The first 0x80 bytes are read from the disc header, not the group.
    stream.seek(0x80)

    with pytest.raises(RVZError, match='PURGE data SHA-1 mismatch'):
        stream.read(1)


@pytest.mark.parametrize(('data', 'start', 'message'), [
    (b'short', 0, 'Truncated WIA PURGE data'),
    (purge(b''), 1, 'Truncated WIA PURGE data'),
    (purge(b'', b'\0' * 4), 0, 'Truncated WIA PURGE segment header'),
    (struct.pack('>II', 0, 5) + _sha1(struct.pack('>II', 0, 5)), 0, 'Truncated WIA PURGE segment$'),
    (purge(b'', struct.pack('>II', 4, 1) + b'a' + struct.pack('>II', 2, 1) + b'b'), 0, 'Invalid WIA PURGE segment'),
    (purge(b'', struct.pack('>II', 7, 2) + b'ab'), 0, 'Invalid WIA PURGE segment'),
])
def test_wia_rejects_malformed_purge_data(data: bytes, start: int, message: str, native: bool) -> None:
    from frit.core.rom.optical.rvz import _unpack_purge

    with pytest.raises(RVZError, match=message):
        _unpack_purge(data, start, 8)


def test_wia_validation(native: bool) -> None:
    def resign(data: bytes, offset: int, value: bytes) -> bytes:
        buf = bytearray(data)
        buf[offset:offset + len(value)] = value
        buf[0x10:0x24] = _sha1(bytes(buf[0x48:0x48 + 0xDC]))
        buf[0x34:0x48] = _sha1(bytes(buf[:0x34]))
        return bytes(buf)

    wia = build_wia(raw=b'\x01' * 0x100)

    with pytest.raises(RVZError, match='Unsupported WIA compatible version'):
        RVZFile(io.BytesIO(build_wia(version_compatible=0x01000001)))

    with pytest.raises(RVZError, match='Unsupported WIA compression codec: 5'):
        RVZFile(io.BytesIO(resign(wia, 0x4C, struct.pack('>I', 5))))

    with pytest.raises(RVZError, match='Unsupported RVZ compression codec: 1'):
        RVZFile(io.BytesIO(resign(_build_rvz(), 0x4C, struct.pack('>I', 1))))

    for chunk_size in (0, 0x100000, 0x300000):
        with pytest.raises(RVZError, match='Invalid WIA chunk size'):
            RVZFile(io.BytesIO(resign(wia, 0x54, struct.pack('>I', chunk_size))))

    # Chunk sizes are multiples of 2 MiB, which need not be powers of two.
    assert RVZFile(io.BytesIO(resign(wia, 0x54, struct.pack('>I', 0x600000)))).chunk_size == 0x600000

    with pytest.raises(RVZError, match='Not a RVZ image'):
        open_image(io.BytesIO(wia), wia=False, disc_type=RVZDiscType.GAMECUBE)

    with pytest.raises(RVZError, match='Not a WIA image'):
        open_image(io.BytesIO(_build_rvz()), wia=True, disc_type=RVZDiscType.GAMECUBE)

    with pytest.raises(RVZError, match='Not a Wii WIA image'):
        open_image(io.BytesIO(wia), wia=True, disc_type=RVZDiscType.WII)

    with pytest.raises(RVZError, match='Not a GameCube RVZ image'):
        open_image(io.BytesIO(_build_rvz(disc_type=RVZDiscType.WII)), wia=False, disc_type=RVZDiscType.GAMECUBE)


@pytest.mark.parametrize(('chunk_size', 'valid'), [
    (0x4000, False),
    (0x8000, True),
    (0x18000, False),
    (0x100000, True),
    (0x200000, True),
    (0x300000, False),
    (0x600000, True),
])
def test_rvz_chunk_sizes(chunk_size: int, valid: bool) -> None:
    '''RVZ chunks MUST be powers of two of at least 32 KiB below 2 MiB, and multiples of 2 MiB otherwise (docs/WiaAndRvz.md).'''
    buf = bytearray(_build_rvz())
    buf[0x54:0x58] = struct.pack('>I', chunk_size)
    buf[0x10:0x24] = _sha1(bytes(buf[0x48:0x48 + 0xDC]))
    buf[0x34:0x48] = _sha1(bytes(buf[:0x34]))

    if valid:
        assert RVZFile(io.BytesIO(bytes(buf))).chunk_size == chunk_size
    else:
        with pytest.raises(RVZError, match='Invalid RVZ chunk size'):
            RVZFile(io.BytesIO(bytes(buf)))


@pytest.mark.parametrize(('packed', 'size'), [
    (struct.pack('>I', 0x80000009) + bytes(68), 8),
    (struct.pack('>I', 9) + bytes(9), 8),
    (struct.pack('>I', 4) + bytes(4), 8),
])
def test_rvz_unpack_size_mismatch(packed: bytes, size: int) -> None:
    '''Packed data MUST decode to exactly its expected size, with or without frit.native.dolphin.'''
    from frit.core.rom.optical.rvz import _unpack_rvz

    with pytest.raises(RVZError, match='does not match its expected decoded size'):
        _unpack_rvz(packed, 0, size)


def test_rvz_reconstruction_exception_at_header_end() -> None:
    from frit.core.rom.optical.rvz import _reconstruct_wii_sectors, _reconstruct_wii_sectors_python

    key, data = bytes(range(16)), b'\x11' * WII_SECTOR_DATA_SIZE
    active = [(0x3EC, b'\xAA' * 20)]
    # A partial group does not emit the header for sector 1.
    actual = _reconstruct_wii_sectors(key, data, [*active, (0x400, bytes(20))], 1)
    assert actual == _reconstruct_wii_sectors_python(key, data, active, 1)
    assert len(actual) == WII_SECTOR_SIZE


@pytest.mark.parametrize(('key', 'exceptions', 'count', 'error'), (
    (bytes(24), [], 1, 'Invalid Wii partition key length'),
    (bytes(16), [], -1, 'Invalid Wii hash group sector count'),
    (bytes(16), [], 65, 'Invalid Wii hash group sector count'),
    (bytes(16), [(0, bytes(19))], 1, 'Invalid Wii hash exception length'),
    (bytes(16), [(0x3ED, bytes(20))], 1, 'outside a sector header'),
    (bytes(16), [(0x3FC, bytes(20))], 1, 'outside a sector header'),
))
def test_rvz_reconstruction_invalid(
    key: bytes, exceptions: list[tuple[int, bytes]], count: int, error: str,
) -> None:
    from frit.core.rom.optical.rvz import _reconstruct_wii_sectors

    with pytest.raises(RVZError, match=error):
        _reconstruct_wii_sectors(key, b'', exceptions, count)


@pytest.mark.parametrize(('key', 'length', 'error'), (
    (bytes(24), 0, 'Invalid Wii partition key length'),
    (bytes(16), 1, 'not a whole number of sectors'),
    (bytes(16), 65 * WII_SECTOR_SIZE, 'Invalid Wii hash group sector count'),
))
def test_rvz_deconstruction_invalid(key: bytes, length: int, error: str) -> None:
    from frit.core.rom.optical.rvz import _deconstruct_wii_sectors

    with pytest.raises(RVZError, match=error):
        _deconstruct_wii_sectors(key, bytes(length))


def test_rvz_python_literal_runs_are_split(monkeypatch: pytest.MonkeyPatch) -> None:
    from frit.core.rom.optical import rvz

    # Use a small literal limit to exercise splitting before and after a junk block.
    limit = 16
    prefix = b'A' * (limit + 1)
    suffix = b'B' * (limit + 2)
    seed = bytes(68)
    junk = rvz._LFG(seed).generate(rvz._LFG_RESTART_INTERVAL)
    data = prefix + junk + suffix
    offset = rvz._LFG_RESTART_INTERVAL - len(prefix)
    monkeypatch.setattr(rvz, '_RVZ_MAX_LITERAL', limit)

    expected = (
        struct.pack('>I', limit) + prefix[:limit] + struct.pack('>I', 1) + prefix[limit:]
        + struct.pack('>I', 0x80000000 | len(junk)) + seed
        + struct.pack('>I', limit) + suffix[:limit] + struct.pack('>I', 2) + suffix[limit:]
    )
    assert rvz._pack_rvz_python(data, offset) == expected


@pytest.mark.parametrize('codec', [
    RVZCompression.NONE,
    RVZCompression.BZIP2,
    RVZCompression.LZMA,
    RVZCompression.LZMA2,
    RVZCompression.ZSTD,
])
@pytest.mark.parametrize('chunk_size', [0x8000, 0x20000, 0x200000])
def test_write_rvz_gamecube_roundtrip(codec: RVZCompression, chunk_size: int) -> None:
    '''write_rvz() MUST round-trip GameCube discs with junk, zero, and literal blocks for all codecs and chunk sizes.'''
    from frit.core.rom.optical.rvz import write_rvz

    dhead = b'GALE01\x00\x00' + b'\x00' * 20 + b'\xc2\x33\x9f\x3d' + b'\x00' * (0x80 - 32)
    seed = bytes(range(68))
    junk = _LFG(seed).generate(0x8000)
    # Build an image with header + literal data + LFG junk + zero block + trailing partial block.
    disc = bytearray(dhead + b'GAME_DATA_BLOCK_' * ((0x8000 - 0x80) // 16))
    disc.extend(junk)
    disc.extend(bytes(0x8000))
    disc.extend(b'END!' * 256)
    if chunk_size >= 0x200000:
        # Ensure at least one full group and one partial group for 2 MiB chunk size.
        disc.extend(junk * 64)

    out = io.BytesIO()
    write_rvz(out, io.BytesIO(bytes(disc)), disc_type=RVZDiscType.GAMECUBE, compression=codec, chunk_size=chunk_size)

    out.seek(0)
    rvz = RVZFile(out)
    assert rvz.disc_type is RVZDiscType.GAMECUBE
    assert rvz.compression is codec
    assert rvz.chunk_size == chunk_size
    assert rvz.iso_file_size == len(disc)
    assert rvz.open_disc().read() == bytes(disc)
    # Dolphin checks the hash of the partition table, at offset 0xA0 of the disc header, even if there are no partitions.
    assert out.getvalue()[0xE8:0xFC] == hashlib.sha1(b'', usedforsecurity=False).digest()


@pytest.mark.parametrize('chunk_size', [0x8000, 0x20000, 0x200000, 0x400000])
def test_write_rvz_wii_partitions_and_exceptions(chunk_size: int) -> None:
    '''write_rvz() MUST decrypt Wii partitions, preserve hash exceptions, and round-trip identically.'''
    from frit.core.rom.optical.rvz import _reconstruct_wii_sectors_python, write_rvz

    common_key = bytes(range(16))
    title_id = b'RSTE01\x00\x00'
    title_key = bytes(range(0x10, 0x20))
    enc_title_key = Cipher(algorithms.AES(common_key), modes.CBC(title_id + bytes(8))).encryptor()
    enc_key_bytes = enc_title_key.update(title_key) + enc_title_key.finalize()

    part_off = 0x50000
    data_rel = 0x10000  # 0x60000, aligned to 0x8000
    n_sectors = 66 if chunk_size >= 0x200000 else 6
    part_dec = bytearray(n_sectors * WII_SECTOR_DATA_SIZE)
    part_dec[:0x400] = b'PART' * 0x100
    # Include an LFG junk block inside a sector payload (aligned to 0x8000 within partition data).
    part_dec[0x8000:0x10000] = _LFG(bytes(range(68))).generate(0x8000)

    disc_size = part_off + data_rel + n_sectors * WII_SECTOR_SIZE + 0x8000
    disc = bytearray(disc_size)
    disc[0:6] = b'RSTE01'
    disc[0x18:0x1C] = b'\x5d\x1c\x9e\xa3'
    # Partition table at 0x40000: 1 partition in group 0 at 0x40020.
    disc[0x40000:0x40008] = struct.pack('>II', 1, 0x40020 >> 2)
    disc[0x40020:0x40028] = struct.pack('>II', part_off >> 2, 0)
    # Partition ticket + data offset/size.
    disc[part_off + 0x1BF:part_off + 0x1CF] = enc_key_bytes
    disc[part_off + 0x1DC:part_off + 0x1E4] = title_id
    disc[part_off + 0x2B8:part_off + 0x2C0] = struct.pack('>II', data_rel >> 2, (n_sectors * WII_SECTOR_SIZE) >> 2)

    # Reconstruct sectors in 64-sector hash groups, with an exception in the first sector.
    excs = [(20, b'\xDE\xAD\xBE\xEF' * 5)]
    for hg_start in range(0, n_sectors, 64):
        hg_count = min(64, n_sectors - hg_start)
        hg_dec = bytes(part_dec[hg_start * WII_SECTOR_DATA_SIZE:(hg_start + hg_count) * WII_SECTOR_DATA_SIZE])
        hg_enc = _reconstruct_wii_sectors_python(title_key, hg_dec, excs if hg_start == 0 else [], hg_count)
        dest = part_off + data_rel + hg_start * WII_SECTOR_SIZE
        disc[dest:dest + len(hg_enc)] = hg_enc

    out = io.BytesIO()
    write_rvz(
        out,
        io.BytesIO(bytes(disc)),
        disc_type=RVZDiscType.WII,
        compression=RVZCompression.ZSTD,
        chunk_size=chunk_size,
        common_key=common_key,
    )
    out.seek(0)
    rvz = RVZFile(out)
    assert len(rvz.partitions) == 1
    assert rvz.open_disc().read() == bytes(disc)

    # Without common_key, Wii disc is stored as raw_data and still round-trips identically.
    out_raw = io.BytesIO()
    write_rvz(out_raw, io.BytesIO(bytes(disc)), disc_type=RVZDiscType.WII, compression=RVZCompression.NONE)
    out_raw.seek(0)
    rvz_raw = RVZFile(out_raw)
    assert len(rvz_raw.partitions) == 0
    assert rvz_raw.open_disc().read() == bytes(disc)


def test_write_rvz_validation_errors() -> None:
    '''write_rvz() MUST reject invalid codecs, chunk sizes, and truncated sources.'''
    from frit.core.rom.optical.rvz import validate_rvz_chunk_size, validate_rvz_compression, write_rvz

    with pytest.raises(ValueError, match='PURGE'):
        validate_rvz_compression(RVZCompression.PURGE)
    with pytest.raises(ValueError, match='Unknown'):
        validate_rvz_compression('invalid')
    with pytest.raises(TypeError, match='RVZCompression'):
        validate_rvz_compression(123)
    with pytest.raises(TypeError, match='integer'):
        validate_rvz_chunk_size(True)
    with pytest.raises(ValueError, match='power of two'):
        validate_rvz_chunk_size(0x18000)
    with pytest.raises(ValueError, match='multiple'):
        validate_rvz_chunk_size(0x300000)

    with pytest.raises(RVZError, match='Truncated'):
        from frit.core.rom.optical.rvz import _read_source_at

        _read_source_at(io.BytesIO(b'abc'), 0, 10)
    assert validate_rvz_compression('ZSTD') is RVZCompression.ZSTD
    assert validate_rvz_chunk_size(0x20000) == 0x20000
    out_empty = io.BytesIO()
    write_rvz(out_empty, io.BytesIO(b'\x00' * 0x80), disc_type=RVZDiscType.GAMECUBE)
    assert RVZFile(io.BytesIO(out_empty.getvalue())).iso_file_size == 0x80


@pytest.mark.parametrize('table', ('short-disc', 'disabled-hashes', 'out-of-bounds', 'truncated-partition', 'overlap'))
def test_write_rvz_falls_back_for_unusable_wii_partition_table(table: str) -> None:
    '''A Wii image with unusable partition metadata can still round-trip as raw data.'''
    from frit.core.rom.optical.rvz import write_rvz

    # WiiBrew's Wii disc layout gives table and data offsets in four-byte units.
    disc = bytearray(0x98000 if table != 'short-disc' else 0x10000)
    disc[:6] = b'RSTE01'
    disc[0x18:0x1c] = b'\x5d\x1c\x9e\xa3'
    match table:
        case 'disabled-hashes':
            disc[0x60] = 1
        case 'out-of-bounds':
            struct.pack_into('>II', disc, 0x40000, 2, (len(disc) - 8) >> 2)
        case 'truncated-partition':
            struct.pack_into('>II', disc, 0x40000, 1, 0x40020 >> 2)
            struct.pack_into('>II', disc, 0x40020, (len(disc) - 4) >> 2, 0)
        case 'overlap':
            struct.pack_into('>II', disc, 0x40000, 2, 0x40020 >> 2)
            for index, partition in enumerate((0x50000, 0x60000)):
                struct.pack_into('>II', disc, 0x40020 + 8 * index, partition >> 2, index)
                struct.pack_into('>II', disc, partition + 0x2b8, (0x80000 - partition) >> 2, 0x10000 >> 2)

    output = io.BytesIO()
    write_rvz(
        output, io.BytesIO(disc), disc_type=RVZDiscType.WII, compression=RVZCompression.NONE, common_key=bytes(16),
    )
    output.seek(0)
    result = RVZFile(output)
    assert not result.partitions
    assert result.open_disc().read() == disc


@pytest.mark.parametrize('budget', ('caller-only', 'reserved'))
def test_rvz_read_ahead_falls_back_without_worker_slots(budget: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from frit.core.rom.optical import rvz
    from frit.core.threads import get_max_threads, reserve_threads, set_max_threads

    unit = RVZ_MIN_CHUNK_SIZE
    data = b''.join(bytes((index,)) * unit for index in range(1, 5))
    image = RVZFile(io.BytesIO(_build_rvz(iso_file_size=unit + len(data), raw_regions=[(unit, data, False, False)])))

    def unexpected_executor(**_options: object) -> None:
        pytest.fail('Read-ahead started workers without thread slots')

    monkeypatch.setattr(rvz, 'ThreadPoolExecutor', unexpected_executor)
    previous = get_max_threads()
    set_max_threads(1 if budget == 'caller-only' else 2)
    try:
        with reserve_threads(1) as reservation:
            assert reservation.count == int(budget == 'reserved')
            stream = image.open_disc()
            stream.seek(unit)
            with stream.read_ahead():
                assert stream.read(unit + 5) == data[:unit + 5]
                assert stream.read() == data[unit + 5:]
    finally:
        set_max_threads(previous)


def test_rvz_python_helpers_and_writer_edge_cases() -> None:
    '''Cover oversized decompression, LFG/Wii Python helpers, unsupported codecs, and Wii writer padding/multi-hash-group paths.'''
    import compression.zstd
    import hashlib

    from typing import cast

    from frit.core.rom.optical.rvz import (
        _LFG,
        RVZCompression,
        RVZDiscType,
        RVZError,
        _compress_payload,
        _compression_params,
        _decompress,
        _deconstruct_wii_sectors_python,
        _find_lfg_seed_python,
        _find_wii_partitions,
        _split_raw_regions,
        write_rvz,
    )
    from tests.dolphin_images import aes_cbc_encrypt

    # 1. Oversized decompressed payload.
    comp = compression.zstd.compress(b'A' * 32)
    with pytest.raises(RVZError, match='Oversized decompressed RVZ payload'):
        _decompress(comp, RVZCompression.ZSTD, b'', 16)

    # 2. _find_lfg_seed_python short block and mismatched tail byte.
    assert _find_lfg_seed_python(b'short') is None
    seed = bytes(range(68))
    good_lfg = bytearray(_LFG(seed).generate(0x8000))
    good_lfg[-1] ^= 0xFF
    assert _find_lfg_seed_python(bytes(good_lfg)) is None

    # 3. _deconstruct_wii_sectors_python empty and H1/H2 exceptions.
    assert _deconstruct_wii_sectors_python(bytes(16), b'') == (b'', b'')
    key = bytes(range(16))
    payload = bytes(0x7C00)
    h0 = hashlib.sha1(bytes(0x400), usedforsecurity=False).digest() * 31
    bad_hdr = bytearray(0x400)
    bad_hdr[:len(h0)] = h0
    bad_hdr[0x280] ^= 0xFF  # H1 mismatch
    bad_hdr[0x340] ^= 0xFF  # H2 mismatch
    enc_hdr = aes_cbc_encrypt(key, bytes(16), bytes(bad_hdr))
    enc_data = aes_cbc_encrypt(key, enc_hdr[0x3D0:0x3E0], payload)
    dec, exc = _deconstruct_wii_sectors_python(key, enc_hdr + enc_data)
    assert dec == payload
    assert len(exc) >= 44

    # 4. Unsupported codec in _compression_params and _compress_payload.
    bad_codec = cast('RVZCompression', 99)
    with pytest.raises(ValueError, match='Unsupported RVZ compression codec'):
        _compression_params(bad_codec, None)
    with pytest.raises(ValueError, match='Unsupported RVZ compression codec'):
        _compress_payload(b'x', bad_codec, 0, b'')

    # 5. _split_raw_regions when part_off == cursor (0x80).
    assert _split_raw_regions(0x80 + 0x8000, [(0x80, 1, key)]) == []

    # 6. _find_wii_partitions with 2 valid partitions + 1 zero-size partition, and write_rvz with NONE + 4 MiB chunk.
    common_key = bytes(range(16, 32))
    iso = bytearray(0x8_0000)
    # Partition table at 0x40000: 3 partitions in group 0 at 0x40020.
    struct.pack_into('>II', iso, 0x40000, 3, 0x40020 >> 2)
    p1_off, p2_off, p3_off = 0x5_0000, 0x6_0000, 0x7_0000
    struct.pack_into('>II', iso, 0x40020, p1_off >> 2, 0)
    struct.pack_into('>II', iso, 0x40028, p2_off >> 2, 0)
    struct.pack_into('>II', iso, 0x40030, p3_off >> 2, 0)

    # p1: valid 1-sector partition at 0x58000 (data_off = 0x8000, data_size = 0x8000).
    title_id = b'TEST0001'
    enc_title_key = aes_cbc_encrypt(common_key, title_id + bytes(8), key)
    iso[p1_off + 0x1BF:p1_off + 0x1CF] = enc_title_key
    iso[p1_off + 0x1DC:p1_off + 0x1E4] = title_id
    struct.pack_into('>II', iso, p1_off + 0x2B8, 0x8000 >> 2, 0x8000 >> 2)
    iso[p1_off + 0x8000:p1_off + 0x10000] = enc_hdr + enc_data

    # p2: valid 1-sector partition at 0x68000 with 0 exceptions (clean hashes -> pad=2 in _store_group).
    iso[p2_off + 0x1BF:p2_off + 0x1CF] = enc_title_key
    iso[p2_off + 0x1DC:p2_off + 0x1E4] = title_id
    struct.pack_into('>II', iso, p2_off + 0x2B8, 0x8000 >> 2, 0x8000 >> 2)
    clean_payload = b'\xAA' * 0x7C00
    clean_h0 = hashlib.sha1(b'\xAA' * 0x400, usedforsecurity=False).digest() * 31
    zero_h0 = hashlib.sha1(bytes(0x400), usedforsecurity=False).digest() * 31
    h0_all = [clean_h0] + [zero_h0] * 63
    h1_all = [b''.join(hashlib.sha1(h, usedforsecurity=False).digest() for h in h0_all[g * 8:(g + 1) * 8]) for g in range(8)]
    h2_all = b''.join(hashlib.sha1(h, usedforsecurity=False).digest() for h in h1_all)
    clean_hdr = bytearray(0x400)
    clean_hdr[:len(clean_h0)] = clean_h0
    clean_hdr[0x280:0x280 + len(h1_all[0])] = h1_all[0]
    clean_hdr[0x340:0x340 + len(h2_all)] = h2_all
    c_enc_hdr = aes_cbc_encrypt(key, bytes(16), bytes(clean_hdr))
    c_enc_data = aes_cbc_encrypt(key, c_enc_hdr[0x3D0:0x3E0], clean_payload)
    iso[p2_off + 0x8000:p2_off + 0x10000] = c_enc_hdr + c_enc_data

    # p3: zero data_size (skipped by _find_wii_partitions).
    struct.pack_into('>II', iso, p3_off + 0x2B8, 0x8000 >> 2, 0)

    parts = _find_wii_partitions(io.BytesIO(iso), len(iso), common_key)
    assert len(parts) == 2

    # write_rvz with NONE compression and 4 MiB chunk_size (2 hash groups per chunk) covers pad=0, hg_sec >= total_sectors, and packed is None.
    out = io.BytesIO()
    write_rvz(
        out, io.BytesIO(iso), disc_type=RVZDiscType.WII,
        compression=RVZCompression.NONE, chunk_size=2 * 64 * 0x8000, common_key=common_key,
    )
    assert out.tell() > 0

    # write_rvz with NONE compression and 2 MiB chunk_size (1 hash group per chunk) covers exc_buf pad=2.
    out2 = io.BytesIO()
    write_rvz(
        out2, io.BytesIO(iso), disc_type=RVZDiscType.WII,
        compression=RVZCompression.NONE, chunk_size=64 * 0x8000, common_key=common_key,
    )
    assert out2.tell() > 0
