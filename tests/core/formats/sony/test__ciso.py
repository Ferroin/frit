# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.sony._ciso.

   The CSO layout follows version 1 of the format in maxcso's README_CSO.md, and ZSO images follow PCSX2's
   pcsx2/CDVD/CsoFileReader.cpp. All image data is synthetic.
'''

from typing import TYPE_CHECKING
lazy import struct

import pytest

lazy from lz4.block import compress as lz4_compress

lazy from frit.core.file import open_file
lazy from frit.core.formats.sony._ciso import load_ciso
lazy from frit.core.rom.optical.cue import CUETrackType

from .ciso_builder import ciso

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

#: Five and a half 4 KiB blocks of compressible data that differs between sectors.
DATA: Final = b''.join(bytes((index,)) * 1024 + bytes(1024) for index in range(11))
MAX_SIZE: Final = 1 << 30


def _read(path: Path, *, lz4: bool, max_size: int = MAX_SIZE) -> bytes:
    with open_file(path) as opened:
        source = load_ciso(opened, max_size=max_size, lz4=lz4)
        image = source.files[path.name]
        image.seek(0)
        return image.read()


@pytest.mark.parametrize('lz4', (False, True))
@pytest.mark.parametrize('version', (0, 1))
@pytest.mark.parametrize(('shift', 'block_size'), ((0, 2048), (2, 4096), (11, 8192)))
def test_load(tmp_path: Path, lz4: bool, version: int, shift: int, block_size: int) -> None:
    '''Stored and compressed blocks MUST decode to the image data, including a partial final block.'''
    path = tmp_path / 'disc.bin'
    path.write_bytes(ciso(DATA, lz4=lz4, version=version, shift=shift, block_size=block_size))
    with open_file(path) as opened:
        source = load_ciso(opened, max_size=MAX_SIZE, lz4=lz4)
        image = source.files[path.name]
        assert image.seek(0, 2) == len(DATA)
        assert source.tracks[0].track_type is CUETrackType.MODE1_2048
        assert source.tracks[0].size == len(DATA)
        assert source.lbas == (0,)
        assert not source.separate_files
        source.raw.seek(0)
        assert source.raw.read() == path.read_bytes()
        image.seek(0)
        assert image.read() == DATA
        image.seek(len(DATA) - 3000)
        assert image.read() == DATA[-3000:]


@pytest.mark.parametrize('lz4', (False, True))
def test_full_final_block(tmp_path: Path, lz4: bool) -> None:
    '''A final block compressed with padding to the full block size MUST be accepted.'''
    data = DATA[:4096 + 2048]
    path = tmp_path / 'disc.bin'
    path.write_bytes(ciso(data.ljust(8192, b'\0'), lz4=lz4, stored=lambda index: False))
    contents = bytearray(path.read_bytes())
    struct.pack_into('<Q', contents, 0x08, len(data))
    path.write_bytes(contents)
    assert _read(path, lz4=lz4) == data


@pytest.mark.parametrize(('lz4', 'damage'), (
    (False, 'magic'),
    (True, 'magic'),
    (False, 'version'),
    (False, 'shift'),
    (False, 'empty'),
    (False, 'capacity'),
    (False, 'sectors'),
    (False, 'small-block'),
    (False, 'large-block'),
    (False, 'block-power'),
    (False, 'header'),
    (False, 'index'),
    (True, 'index'),
    (False, 'first-offset'),
    (False, 'last-offset'),
    (False, 'order'),
))
def test_invalid_structure(tmp_path: Path, lz4: bool, damage: str) -> None:
    '''Invalid headers and block indexes MUST be rejected when the image is loaded.'''
    data = bytearray(ciso(DATA, lz4=lz4, shift=0))
    max_size = MAX_SIZE
    match damage:
        case 'magic':
            data[:4] = b'CISO' if lz4 else b'ZISO'
        case 'version':
            data[0x14] = 2
        case 'shift':
            data[0x15] = 32
        case 'empty':
            struct.pack_into('<Q', data, 0x08, 0)
        case 'capacity':
            max_size = len(DATA) - 2048
        case 'sectors':
            struct.pack_into('<Q', data, 0x08, len(DATA) - 1)
        case 'small-block':
            struct.pack_into('<I', data, 0x10, 1024)
        case 'large-block':
            struct.pack_into('<I', data, 0x10, 32 * 1024 * 1024)
        case 'block-power':
            struct.pack_into('<I', data, 0x10, 6144)
        case 'header':
            del data[0x10:]
        case 'index':
            del data[0x20:]
        case 'first-offset':
            struct.pack_into('<I', data, 0x18, 0x8000_0018)
        case 'last-offset':
            struct.pack_into('<I', data, 0x18 + 6 * 4, len(data) + 1)
        case _:
            first, = struct.unpack_from('<I', data, 0x18 + 4)
            struct.pack_into('<I', data, 0x18 + 8, first)
    path = tmp_path / 'bad.bin'
    path.write_bytes(data)
    with open_file(path) as opened, pytest.raises(ValueError):
        load_ciso(opened, max_size=max_size, lz4=lz4)


def _replace_block(data: bytes, index: int, block: bytes, *, stored: bool = False) -> bytes:
    '''Replace block `index` of an image built with a shift of 0, moving the following blocks.'''
    start, end = (entry & 0x7fff_ffff for entry in struct.unpack_from('<2I', data, 0x18 + index * 4))
    count = len(DATA) // 4096 + 2
    offsets = list(struct.unpack_from(f'<{count}I', data, 0x18))
    delta = len(block) - (end - start)
    offsets[index] = start | (0x8000_0000 if stored else 0)
    offsets[index + 1:] = (entry + delta for entry in offsets[index + 1:])
    return data[:0x18] + struct.pack(f'<{count}I', *offsets) + data[0x18 + count * 4:start] + block + data[end:]


@pytest.mark.parametrize(('lz4', 'block', 'stored'), (
    (False, b'\x07', False),  # Invalid Deflate block type.
    (False, b'\x00\x00', False),  # Deflate stream ending without a final block.
    (False, b'\x01\x00\x00\xff\xff', False),  # Deflate stream decoding to no data.
    (False, b'\x01\x00\x20\xff\xdf' + bytes(0x2000), False),  # Deflate stream decoding to more than a block.
    (False, b'\x01\x00\x08\xff\xf7' + bytes(0x800), False),  # Deflate stream decoding to too few bytes.
    (False, bytes(4095), True),  # Truncated stored block.
    (True, bytes(4095), True),  # Truncated stored block.
    (True, b'\x40abcd', False),  # LZ4 block decoding to too few bytes.
    (True, b'\x1fa\x00\x00', False),  # Invalid LZ4 match offset.
))
def test_invalid_block(tmp_path: Path, lz4: bool, block: bytes, stored: bool) -> None:
    '''Invalid blocks MUST be rejected when they are read.'''
    data = ciso(DATA, lz4=lz4, shift=0, stored=lambda index: False)
    path = tmp_path / 'bad.bin'
    path.write_bytes(_replace_block(data, 1, block, stored=stored))
    with open_file(path) as opened:
        image = load_ciso(opened, max_size=MAX_SIZE, lz4=lz4).files[path.name]
        image.seek(0)
        assert image.read(4096) == DATA[:4096]
        with pytest.raises(ValueError):
            image.read(4096)


def test_lz4_padding(tmp_path: Path) -> None:
    '''LZ4 blocks MUST be read without the alignment padding that follows them, however large it is.'''
    data = ciso(DATA, lz4=True, shift=0, stored=lambda index: False)
    block = lz4_compress(DATA[4096:8192], store_size=False) + bytes(0x10_0000)
    path = tmp_path / 'padded.bin'
    path.write_bytes(_replace_block(data, 1, block))
    assert _read(path, lz4=True) == DATA
