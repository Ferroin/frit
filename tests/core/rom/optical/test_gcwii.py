# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.optical.gcwii.

   The images are built as described by Dolphin's readers for these formats (Source/Core/DiscIO/CompressedBlob.h and
   CompressedBlob.cpp for GCZ, CISOBlob.h and CISOBlob.cpp for CISO, WbfsBlob.h and WbfsBlob.cpp for WBFS, and NFSBlob.h
   and NFSBlob.cpp for NFS), and the Wii sector layout follows the description of Wii discs on WiiBrew
   (https://wiibrew.org/wiki/Wii_disc). Every test runs both with frit.native.dolphin and as if it were not installed.
'''

import io
import struct

from typing import TYPE_CHECKING
lazy import sys
lazy import zlib

lazy from hashlib import shake_256

import pytest

from tests.dolphin_images import WBFS_SECTOR, WBFS_TABLE_SIZE, aes_cbc_encrypt, build_ciso, build_gcz, build_wbfs, nfs_block, nfs_header
lazy from frit.core.rom.optical.gcwii import (
    GAMECUBE_DISC_SIZE,
    WII_DL_DISC_SIZE,
    WII_SL_DISC_SIZE,
    BlockStream,
    CISOFile,
    DiscImageError,
    GCZFile,
    NFSFile,
    WBFSFile,
    decrypt_nfs_blocks,
    decrypt_wii_sectors,
    standard_disc_size,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final, Self

NFS_MAX_FILE_SIZE: Final = 0xFA0_0000


@pytest.fixture(autouse=True, params=('native', 'python'))
def native(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[bool]:
    '''Run each test with frit.native.dolphin, and as if it were not installed.'''
    if request.param == 'python':
        monkeypatch.setitem(sys.modules, 'frit.native.dolphin', None)

    yield request.param == 'native'


def test_standard_disc_size() -> None:
    assert standard_disc_size(0, 0x8000, wii=False) == GAMECUBE_DISC_SIZE
    # The last block may extend past the end of the disc.
    assert standard_disc_size(GAMECUBE_DISC_SIZE + 0x1000, 0x200000, wii=False) == GAMECUBE_DISC_SIZE
    assert standard_disc_size(WII_SL_DISC_SIZE, 0x8000, wii=True) == WII_SL_DISC_SIZE
    assert standard_disc_size(WII_SL_DISC_SIZE + 0x10000, 0x8000, wii=True) == WII_DL_DISC_SIZE

    with pytest.raises(DiscImageError, match='more than fit on a disc'):
        standard_disc_size(GAMECUBE_DISC_SIZE + 0x8000, 0x8000, wii=False)


def test_block_stream() -> None:
    reads: list[int] = []

    def read_block(index: int) -> bytes | None:
        reads.append(index)
        return None if index == 1 else bytes([index]) * 4

    stream = BlockStream(10, 4, read_block)
    assert stream._overlap_hashing is False
    assert stream.size == 10
    assert stream.read(0) == b''
    assert stream.read() == b'\0' * 4 + b'\0' * 4 + b'\x02\x02'
    assert stream.read(1) == b''
    assert stream.seek(-3, io.SEEK_END) == 7
    assert stream.seek(1, io.SEEK_CUR) == 8
    assert stream.read(5) == b'\x02\x02'
    assert stream.tell() == 10
    assert reads == [0, 1, 2]

    with pytest.raises(ValueError, match='Invalid whence'):
        stream.seek(0, 99)

    with pytest.raises(ValueError, match='Negative seek'):
        stream.seek(-1)


def test_block_stream_pads_short_blocks_and_evicts() -> None:
    reads: list[int] = []

    def read_block(index: int) -> bytes:
        reads.append(index)
        return b'\x01'

    stream = BlockStream(40, 4, read_block)
    assert stream.read(4) == b'\x01\0\0\0'

    for index in range(10):
        stream.seek(index * 4)
        stream.read(1)

    stream.seek(0)
    stream.read(1)
    assert reads == [0, *range(1, 10), 0]


def _gcz_header(**fields: int) -> bytes:
    values = {'magic': 0xB10BC001, 'sub_type': 0, 'compressed': 0, 'disc': 0x4000, 'block': 0x4000, 'blocks': 1} | fields
    return struct.pack('<IIQQII', *values.values())


def testbuild_gcz() -> None:
    blocks = [shake_256(bytes([index])).digest(0x4000) for index in range(3)]
    image = GCZFile(io.BytesIO(build_gcz(blocks, 0xA000, 0x4000, stored=frozenset({1}), sub_type=1)))
    assert image.sub_type == 1
    assert image.disc_size == 0xA000
    assert image.block_size == 0x4000

    stream = image.open_disc()
    assert stream.read() == b''.join(blocks)[:0xA000]


@pytest.mark.parametrize(('data', 'message'), [
    (b'short', 'Truncated GCZ header'),
    (_gcz_header(magic=0) + bytes(12), 'Invalid GCZ magic'),
    (_gcz_header(blocks=0), 'has no blocks'),
    (_gcz_header(block=0), 'has no blocks'),
    (_gcz_header(disc=0x4001) + bytes(12), 'disc size exceeds'),
    (_gcz_header(compressed=1) + bytes(12), 'extends beyond the end'),
    (_gcz_header(blocks=2) + bytes(12), 'Truncated GCZ block table'),
    (_gcz_header(compressed=4) + struct.pack('<QI', 8, 0) + bytes(4), 'Invalid GCZ block pointer'),
    (_gcz_header(compressed=4) + struct.pack('<QI', 1 << 63, 0) + bytes(4), 'has the wrong size'),
])
def test_gcz_rejects_malformed_images(data: bytes, message: str) -> None:
    with pytest.raises(DiscImageError, match=message):
        GCZFile(io.BytesIO(data))


def test_gcz_rejects_bad_blocks() -> None:
    good = build_gcz([bytes(0x4000)], 0x4000, 0x4000)
    bad_checksum = bytearray(good)
    bad_checksum[0x20 + 8] ^= 1
    with pytest.raises(DiscImageError, match='checksum mismatch'):
        GCZFile(io.BytesIO(bytes(bad_checksum))).read_block(0)

    def with_payload(payload: bytes) -> GCZFile:
        header = _gcz_header(compressed=len(payload))
        return GCZFile(io.BytesIO(header + struct.pack('<QI', 0, zlib.adler32(payload)) + payload))

    with pytest.raises(DiscImageError, match='is corrupt'):
        with_payload(b'not zlib data').read_block(0)

    with pytest.raises(DiscImageError, match='does not decompress to a whole block'):
        with_payload(zlib.compress(bytes(0x100))).read_block(0)

    file = io.BytesIO(good)
    truncated = GCZFile(file)
    file.truncate(len(good) - 1)
    with pytest.raises(DiscImageError, match='Truncated GCZ block 0'):
        truncated.read_block(0)


def testbuild_ciso() -> None:
    image = CISOFile(io.BytesIO(build_ciso({0: b'\x01' * 0x10, 3: b'\x03' * 0x10}, 0x10)))
    assert image.block_size == 0x10
    assert image.used_size == 0x40
    assert image.read_block(1) is None
    assert image.read_block(0x10000) is None

    stream = image.open_disc(0x48)
    assert not stream.complete
    assert image.open_disc(0x10).complete
    assert stream.read() == b'\x01' * 0x10 + bytes(0x20) + b'\x03' * 0x10 + bytes(8)

    assert CISOFile(io.BytesIO(build_ciso({}, 0x10))).used_size == 0


@pytest.mark.parametrize(('data', 'message'), [
    (b'CISO', 'Truncated CISO header'),
    (b'CISX' + bytes(0x7FFC), 'Invalid CISO magic'),
    (b'CISO' + bytes(0x7FFC), 'Invalid CISO block size'),
    (b'CISO' + struct.pack('<I', 0x10) + b'\x02' + bytes(0x7FF7), 'Invalid CISO block map'),
    (build_ciso({0: b''}, 0x10), 'extends beyond the end'),
])
def test_ciso_rejects_malformed_images(data: bytes, message: str) -> None:
    with pytest.raises(DiscImageError, match=message):
        CISOFile(io.BytesIO(data))


def testbuild_wbfs() -> None:
    image = WBFSFile((io.BytesIO(build_wbfs({0: b'\x01' * 4, 2: b'\x02' * 4})),))
    assert image.sector_size == WBFS_SECTOR
    assert image.missing_size == 0
    assert image.used_size == 3 * WBFS_SECTOR
    assert image.read_block(1) is None
    assert image.read_block(WBFS_TABLE_SIZE) is None

    stream = image.open_disc(4 * WBFS_SECTOR)
    assert not stream.complete
    assert image.open_disc(WBFS_SECTOR).complete
    assert stream.read(4) == b'\x01' * 4
    stream.seek(WBFS_SECTOR)
    assert stream.read(4) == bytes(4)
    stream.seek(2 * WBFS_SECTOR)
    assert stream.read(5) == b'\x02' * 4 + b'\0'

    assert WBFSFile((io.BytesIO(build_wbfs({})),)).used_size == 0


def _split(data: bytes, *offsets: int) -> tuple[io.BytesIO, ...]:
    '''Split the data of a WBFS image into files at the given offsets.'''
    bounds = (0, *offsets, len(data))
    return tuple(io.BytesIO(data[start:end]) for start, end in zip(bounds, bounds[1:], strict=False))


def test_wbfs_split_image() -> None:
    '''The files of a split image MUST be read as their concatenated data, even where a sector spans two files.'''
    sectors = {0: b'\x01' * WBFS_SECTOR, 1: bytes(range(256)) * (WBFS_SECTOR // 256), 3: b'\x03' * 4}
    data = build_wbfs(sectors)
    # The header sector is followed by disc sectors 0, 1, and 3, so the second file starts within disc sector 1.
    image = WBFSFile(_split(data, 2 * WBFS_SECTOR + 0x123, 3 * WBFS_SECTOR, 3 * WBFS_SECTOR + 1))
    assert image.missing_size == 0
    assert image.used_size == 4 * WBFS_SECTOR

    for index in range(4):
        assert image.read_block(index) == WBFSFile((io.BytesIO(data),)).read_block(index)

    assert image.open_disc(2 * WBFS_SECTOR).complete


def test_wbfs_extra_files() -> None:
    '''Files at the end that lie entirely beyond the WBFS partition MUST be ignored, but not data beyond it in a file that is used.'''
    data = build_wbfs({0: b'\x01' * 4, 1: b'\x02' * 4})
    files = _split(data, WBFS_SECTOR)
    assert WBFSFile(files).file_count == 2

    image = WBFSFile((*files, io.BytesIO(b'extra'), io.BytesIO()))
    assert (image.file_count, image.missing_size) == (2, 0)
    assert image.read_block(1) == b'\x02' * 4 + bytes(WBFS_SECTOR - 4)

    # The second file is needed for the end of the partition, so it is not left over from another image.
    with pytest.raises(DiscImageError, match='does not match the size of the image'):
        WBFSFile((*_split(data + b'extra', WBFS_SECTOR), io.BytesIO(b'extra')))


def test_wbfs_missing_files() -> None:
    '''Images whose files hold less data than the WBFS partition MUST be read, with the missing sectors unavailable.'''
    data = build_wbfs({0: b'\x01' * 4, 1: b'\x02' * 4, 2: b'\x03' * 4})
    # Only the header sector, disc sector 0, and half of disc sector 1 are held by the files.
    image = WBFSFile(_split(data[:2 * WBFS_SECTOR + WBFS_SECTOR // 2], WBFS_SECTOR))
    assert image.missing_size == len(data) - 2 * WBFS_SECTOR - WBFS_SECTOR // 2
    assert image.used_size == 3 * WBFS_SECTOR
    assert image.read_block(0) == b'\x01' * 4 + bytes(WBFS_SECTOR - 4)
    assert image.open_disc(WBFS_SECTOR).complete
    assert not image.open_disc(2 * WBFS_SECTOR).complete

    for index in (1, 2):
        with pytest.raises(DiscImageError, match=f'WBFS sector {index} is stored in a missing file'):
            image.read_block(index)

    stream = image.open_disc(3 * WBFS_SECTOR)
    assert stream.read(4) == b'\x01' * 4
    stream.seek(WBFS_SECTOR)
    with pytest.raises(DiscImageError, match='missing file'):
        stream.read(4)


class _ShortFile(io.BytesIO):
    '''A file that reports a larger size than the data it returns when read.'''
    __slots__ = ()

    def seek(self: Self, offset: int, whence: int = io.SEEK_SET) -> int:
        position = super().seek(offset, whence)
        return position + 0x10 if whence == io.SEEK_END else position


def test_wbfs_short_read() -> None:
    data = build_wbfs({0: b'\x01' * 4})
    image = WBFSFile((io.BytesIO(data[:WBFS_SECTOR]), _ShortFile(data[WBFS_SECTOR:-0x10])))

    with pytest.raises(DiscImageError, match='Truncated WBFS sector 0'):
        image.read_block(0)


def test_wbfs_rejects_malformed_images() -> None:
    def check(data: bytes, message: str) -> None:
        with pytest.raises(DiscImageError, match=message):
            WBFSFile((io.BytesIO(data),))

    with pytest.raises(DiscImageError, match='has no files'):
        WBFSFile(())

    with pytest.raises(DiscImageError, match='at most 10 files'):
        WBFSFile(_split(build_wbfs({}), *range(1, 11)))

    check(b'WBFS', 'Truncated WBFS header')
    check(b'WBFX' + build_wbfs({})[4:], 'Invalid WBFS magic')
    check(build_wbfs({}, hd_shift=8), 'Invalid WBFS sector sizes')
    check(build_wbfs({}, hd_shift=22), 'Invalid WBFS sector sizes')
    check(build_wbfs({}, wbfs_shift=64), 'Invalid WBFS sector sizes')
    check(build_wbfs({}) + bytes(0x200), 'does not match the size of the image')
    check(build_wbfs({}, wbfs_shift=14), 'smaller than Wii sectors')
    check(build_wbfs({}, discs=0), 'holds no disc')

    beyond = bytearray(build_wbfs({}))
    beyond[0x300:0x302] = struct.pack('>H', 5)
    check(bytes(beyond), 'beyond the end of the image')

    header = bytearray(0x200)
    header[0:0xD] = b'WBFS' + struct.pack('>IBB2xB', 1, 9, 15, 1)
    check(bytes(header), 'Truncated WBFS sector table')


class _SparseFile:
    '''A read-only file of the given size holding zeroes except for the given chunks.'''
    __slots__ = ('__chunks', '__pos', '__size')

    def __init__(self: Self, size: int, chunks: dict[int, bytes]) -> None:
        self.__size = size
        self.__chunks = chunks
        self.__pos = 0

    def seek(self: Self, offset: int, whence: int = io.SEEK_SET) -> int:
        self.__pos = offset if whence == io.SEEK_SET else self.__size + offset
        return self.__pos

    def tell(self: Self) -> int:
        return self.__pos

    def read(self: Self, size: int = -1) -> bytes:
        end = self.__size if size < 0 else min(self.__size, self.__pos + size)
        out = bytearray(max(0, end - self.__pos))

        for start, data in self.__chunks.items():
            lo, hi = max(start, self.__pos), min(start + len(data), end)

            if lo < hi:
                out[lo - self.__pos:hi - self.__pos] = data[lo - start:hi - start]

        self.__pos = max(self.__pos, end)
        return bytes(out)


NFS_KEY: Final = bytes(range(16, 32))


def test_nfs() -> None:
    plain = {index: shake_256(bytes([index])).digest(0x8000) for index in (0, 1, 4)}
    ranges = [(0, 2), (4, 1)]
    stored = b''.join(nfs_block(NFS_KEY, index, plain[index]) for index in (0, 1, 4))
    first = io.BytesIO(nfs_header(ranges) + stored)
    assert NFSFile.file_count(first) == 1

    image = NFSFile([first], NFS_KEY)
    assert image.used_size == 5 * 0x8000
    assert image.read_block(2) is None

    stream = image.open_disc(6 * 0x8000)
    assert not stream.complete
    assert stream.read() == plain[0] + plain[1] + bytes(0x10000) + plain[4] + bytes(0x8000)


def test_nfs_spanning_files() -> None:
    # The last block of each file has its last 0x200 bytes stored at the start of the next file.
    per_file = NFS_MAX_FILE_SIZE // 0x8000
    blocks = per_file + 1
    last = shake_256(b'last block of the first file').digest(0x8000)
    after = shake_256(b'first block of the second file').digest(0x8000)
    last_enc = nfs_block(NFS_KEY, per_file - 1, last)
    after_enc = nfs_block(NFS_KEY, per_file, after)
    header = nfs_header([(0, blocks)])
    first = _SparseFile(NFS_MAX_FILE_SIZE, {0: header, 0x200 + (per_file - 1) * 0x8000: last_enc[:-0x200]})
    second = _SparseFile(0x8200, {0: last_enc[-0x200:] + after_enc})
    assert NFSFile.file_count(first) == 2

    image = NFSFile([first, second], NFS_KEY)
    assert image.read_block(per_file - 1) == last
    assert image.read_block(per_file) == after

    # Files larger than the maximum size are only read up to it, so data past it is missing.
    oversized = _SparseFile(NFS_MAX_FILE_SIZE + 0x8200, {0: header})
    with pytest.raises(DiscImageError, match='missing data'):
        NFSFile([oversized], NFS_KEY).read_block(per_file)

    with pytest.raises(DiscImageError, match='missing data'):
        NFSFile([oversized, _SparseFile(0x100, {})], NFS_KEY).read_block(per_file)


def test_nfs_header_limits() -> None:
    # Only the 61 ranges that fit in the header are used, whatever the count says.
    header = nfs_header([(index, 0) for index in range(61)], count=100)
    assert NFSFile.file_count(io.BytesIO(header)) == 1
    assert NFSFile([io.BytesIO(header)], NFS_KEY).used_size == 60 * 0x8000


@pytest.mark.parametrize(('files', 'key', 'message'), [
    ([], NFS_KEY, 'has no files'),
    ([b''], b'', 'Invalid NFS key length'),
    ([b'EGGS'], NFS_KEY, 'Truncated NFS header'),
    ([nfs_header([], magic=b'EGGX')], NFS_KEY, 'Invalid NFS magic'),
    ([nfs_header([], end=b'SGGX')], NFS_KEY, 'Invalid NFS magic'),
    ([nfs_header([(0, 1)])], NFS_KEY, 'missing data'),
])
def test_nfs_rejects_malformed_images(files: list[bytes], key: bytes, message: str) -> None:
    with pytest.raises(DiscImageError, match=message):
        NFSFile([io.BytesIO(data) for data in files], key)


def test_nfs_file_count_rejects_bad_magic() -> None:
    with pytest.raises(DiscImageError, match='Invalid NFS magic'):
        NFSFile.file_count(io.BytesIO(nfs_header([], magic=b'EGGX')))


def test_decrypt_nfs_blocks() -> None:
    plain = shake_256(b'NFS').digest(2 * 0x8000)
    data = nfs_block(NFS_KEY, 7, plain[:0x8000]) + nfs_block(NFS_KEY, 8, plain[0x8000:])
    assert decrypt_nfs_blocks(NFS_KEY, data, 7) == plain
    assert decrypt_nfs_blocks(NFS_KEY, b'', 0) == b''


@pytest.mark.parametrize(('key', 'data', 'first'), [
    (b'', b'', 0),
    (NFS_KEY, bytes(0x10), 0),
    (NFS_KEY, b'', -1),
])
def test_decrypt_nfs_blocks_rejects_invalid_arguments(key: bytes, data: bytes, first: int) -> None:
    with pytest.raises(DiscImageError, match='Invalid NFS decryption arguments'):
        decrypt_nfs_blocks(key, data, first)


def test_decrypt_wii_sectors() -> None:
    key = bytes(range(16))
    payloads = [shake_256(bytes([index])).digest(0x7C00) for index in range(2)]
    sectors = b''
    for index, payload in enumerate(payloads):
        header = aes_cbc_encrypt(key, bytes(16), shake_256(bytes([0x80 + index])).digest(0x400))
        sectors += header + aes_cbc_encrypt(key, header[0x3D0:0x3E0], payload)

    assert decrypt_wii_sectors(key, sectors) == b''.join(payloads)
    assert decrypt_wii_sectors(key, b'') == b''


@pytest.mark.parametrize(('key', 'data'), [
    (b'', b''),
    (bytes(16), bytes(0x7C00)),
])
def test_decrypt_wii_sectors_rejects_invalid_arguments(key: bytes, data: bytes) -> None:
    with pytest.raises(DiscImageError, match='Invalid Wii sector decryption arguments'):
        decrypt_wii_sectors(key, data)


def test_tgc_read_block_without_patch_overlap() -> None:
    '''Reading a TGC block past the patched header and FST MUST return the unpatched disc data.'''
    from frit.core.rom.optical.tgc import open_tgc

    base = 0x8000
    fst = base + 0x1000
    fst_size = 12
    dol = base + 0x800
    disc_size = 0x1_0000 + 0x1000
    tgc = bytearray(base + disc_size)
    struct.pack_into('>10I', tgc, 0, 0xAE0F38A2, 0, base, 0, fst, fst_size, fst_size, dol, 0, base)
    tgc[fst:fst + 12] = struct.pack('>III', 0x0100_0000, 0, 1)
    tgc[base + 0x1_0000:base + 0x1_0000 + 8] = b'TAIL_TGC'

    stream = open_tgc(io.BytesIO(tgc))
    stream.seek(0x1_0000)
    assert stream.read(8) == b'TAIL_TGC'
