# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the CCI image handling in frit.core.formats.microsoft.xbox.

   Expectations follow the CCI reader and writer in Team Resurgent's XboxToolkit
   (https://github.com/Team-Resurgent/XboxToolkit: XboxToolkit/CCIContainerReader.cs,
   XboxToolkit/Internal/Decoders/CCISectorDecoder.cs, and ConvertContainerToCCI() in XboxToolkit/ContainerUtility.cs).
   All images are synthetic.
'''

import struct

from typing import TYPE_CHECKING, Self
lazy import hashlib

lazy from io import BytesIO

import pytest

from lz4.block import compress as lz4_compress

from tests.xbox_images import build_cci, cci_block
lazy import frit.core.formats.microsoft.xbox as cci

lazy from frit.core.formats.microsoft.xbox import open_cci, split_part_name, write_cci
lazy from tests.helpers import LockCheckedStream

if TYPE_CHECKING:
    from typing import Final

SECTOR: Final = 0x800


def _noise(size: int) -> bytes:
    '''Incompressible deterministic data.'''
    return b''.join(hashlib.sha256(index.to_bytes(4, 'little')).digest() for index in range(size // 32))


DATA: Final = bytes(SECTOR) + b'pattern!' * 0x100 + _noise(SECTOR) + bytes(range(256)) * 8


def _read(image: bytes | list[bytes], max_size: int = 1 << 33) -> bytes:
    parts = [image] if isinstance(image, bytes) else image
    return open_cci([BytesIO(part) for part in parts], name='test.cci', max_size=max_size).read()


def test_round_trip() -> None:
    '''Compressed and stored blocks MUST decode to the original sectors.'''
    image = build_cci(DATA)
    # The incompressible sector is stored as is, with its index entry not flagged as compressed.
    index = struct.unpack_from('<5I', image, struct.unpack_from('<Q', image, 0x10)[0])
    assert [bool(entry & 0x8000_0000) for entry in index[:4]] == [True, True, False, True]

    assert _read(image) == DATA


def test_split_parts() -> None:
    '''The parts of a split image MUST be joined in order.'''
    assert _read([build_cci(DATA[:SECTOR * 3]), build_cci(DATA[SECTOR * 3:])]) == DATA
    image = open_cci([BytesIO(build_cci(DATA[:SECTOR])), BytesIO(build_cci(DATA[SECTOR:]))], name='x', max_size=len(DATA))
    image.seek(SECTOR - 4)
    assert image.read(8) == DATA[SECTOR - 4:SECTOR + 4]


def test_cci_coalesces_reads_within_each_part() -> None:
    class CountingStream(LockCheckedStream):
        __slots__ = ('reads',)

        def __init__(self: Self, data: bytes) -> None:
            super().__init__(data)
            self.reads = 0

        def read(self: Self, size: int | None = -1, /) -> bytes:
            self.reads += 1
            return super().read(size)

    parts = [CountingStream(build_cci(data)) for data in (DATA[:SECTOR * 2], DATA[SECTOR * 2:])]
    image = open_cci(parts, name='split.cci', max_size=len(DATA))
    for part in parts:
        part.reads = 0

    image.seek(11)
    assert image.read(len(DATA) - 17) == DATA[11:-6]
    assert image.read() == DATA[-6:]
    assert [part.reads for part in parts] == [1, 1]


def test_unflagged_short_block_is_compressed() -> None:
    '''XboxToolkit decodes any block that is not exactly 2048 bytes long, whether or not it is flagged.'''
    image = build_cci(DATA[:SECTOR], encode=lambda sector: (cci_block(sector)[0], False))
    assert _read(image) == DATA[:SECTOR]


def test_max_size() -> None:
    with pytest.raises(ValueError, match='exceeds disc capacity'):
        _read(build_cci(DATA), max_size=len(DATA) - 1)


def _header(**fields: int | bytes) -> bytes:
    image = bytearray(build_cci(DATA))
    values = dict(zip(
        ('magic', 'header_size', 'size', 'index', 'block_size', 'version', 'alignment', 'reserved'),
        struct.unpack_from('<4sIQQIBBH', image), strict=True,
    )) | fields
    image[:0x20] = struct.pack('<4sIQQIBBH', *values.values())
    return bytes(image)


@pytest.mark.parametrize(('image', 'message'), [
    (b'CCIM', 'Truncated CCI header'),
    (_header(magic=b'CISO'), 'Invalid or unsupported CCI header'),
    (_header(header_size=0x40), 'Invalid or unsupported CCI header'),
    (_header(block_size=0x1000), 'Invalid or unsupported CCI header'),
    (_header(version=2), 'Invalid or unsupported CCI header'),
    (_header(alignment=0), 'Invalid or unsupported CCI header'),
    (_header(size=0), 'Invalid or unsupported CCI header'),
    (_header(size=len(DATA) + 1), 'Invalid or unsupported CCI header'),
    (_header(index=0x10), 'CCI index outside file'),
    (_header(size=len(DATA) * 2), 'CCI index outside file'),
    (_header(index=0x24), 'Invalid CCI block offsets'),
])
def test_bad_header(image: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _read(image)


def test_reserved_field_ignored() -> None:
    assert _read(_header(reserved=0xffff)) == DATA


def _padded(compressed: bytes) -> bytes:
    padding = -(len(compressed) + 1) % 4
    return bytes((padding,)) + compressed + bytes(padding)


def _with_blocks(*blocks: bytes, compressed: bool = True, ends: tuple[int, ...] = ()) -> bytes:
    '''An image holding the given stored blocks, padded to 4 bytes, with the ends of some blocks overridden.'''
    body = bytearray()
    entries = []
    for block in blocks:
        entries.append((0x20 + len(body)) >> 2 | (0x8000_0000 if compressed else 0))
        body += block + bytes(-len(block) % 4)
    entries.append((0x20 + len(body)) >> 2)
    entries[1:1 + len(ends)] = [end >> 2 for end in ends]
    header = struct.pack('<4sIQQIBBH', b'CCIM', 0x20, SECTOR * len(blocks), 0x20 + len(body), SECTOR, 1, 2, 0)
    return header + bytes(body) + struct.pack(f'<{len(entries)}I', *entries)


@pytest.mark.parametrize(('image', 'message'), [
    (_with_blocks(b'\0\0\0\0', b'\0\0\0\0', ends=(0x20,)), 'Invalid CCI block offsets'),
    (_with_blocks(b'\0\0\0\0', b'\0\0\0\0', ends=(0x1000,)), 'Truncated CCI block'),
    (_with_blocks(b'\x03\0\0\0'), 'Invalid CCI block padding'),
    (_with_blocks(b'\0\xff\xff\xff'), 'Invalid CCI LZ4 block'),
    (_with_blocks(_padded(lz4_compress(bytes(0x400), store_size=False))), 'Invalid decoded CCI block size'),
])
def test_bad_block(image: bytes, message: str) -> None:
    '''Invalid blocks MUST raise ValueError when they are read.'''
    with pytest.raises(ValueError, match=message):
        _read(image)


def test_write_matches_xboxtoolkit() -> None:
    '''Written images MUST be laid out as ConvertContainerToCCI() lays them out.'''
    # Over 1 MiB of stored blocks, so that the output is written in several pieces.
    data = DATA + bytes(SECTOR) * 3 + _noise(0x10_0800)
    output = BytesIO()
    write_cci(BytesIO(data), output)

    assert output.getvalue() == build_cci(data)
    assert _read(output.getvalue()) == data


@pytest.mark.parametrize('data', [b'', bytes(SECTOR + 1)])
def test_write_bad_size(data: bytes) -> None:
    with pytest.raises(ValueError, match='whole number of 2048-byte blocks'):
        write_cci(BytesIO(data), BytesIO())


def test_write_truncated_source() -> None:
    class Short(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1, /) -> bytes:
            return super().read(size)[:-1]

    with pytest.raises(ValueError, match='Truncated CCI source data'):
        write_cci(Short(bytes(SECTOR)), BytesIO())


@pytest.mark.parametrize(('limit', 'blocks'), [(8, 1), (9, 1)])
def test_write_index_overflow(monkeypatch: pytest.MonkeyPatch, limit: int, blocks: int) -> None:
    '''Blocks, or the end of the last block, beyond the offsets the index can hold MUST be rejected.'''
    monkeypatch.setattr(cci, '_COMPRESSED', limit)

    with pytest.raises(ValueError, match='too large for its index'):
        write_cci(BytesIO(bytes(SECTOR) * blocks), BytesIO())


@pytest.mark.parametrize(('name', 'expected'), [
    ('Game.1.cci', ('Game', 1, '.cci')),
    ('Game (USA).12.CCI', ('Game (USA)', 12, '.CCI')),
    ('a.b.3.cci', ('a.b', 3, '.cci')),
    ('Game.cci', None),
    ('Game.x1.cci', None),
])
def test_split_part_name(name: str, expected: tuple[str, int, str] | None) -> None:
    assert split_part_name(name) == expected
