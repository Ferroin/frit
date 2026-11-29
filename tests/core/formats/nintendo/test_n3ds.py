# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for NCSD cartridge images and the Azahar Z3DS wrapper.'''

from typing import TYPE_CHECKING
lazy import struct

lazy from compression.zstd import CompressionParameter, compress, decompress

import pytest

lazy from frit.core.formats.nintendo.n3ds import Nintendo3DSCCI, Nintendo3DSZCCI
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch, InvalidFormat

if TYPE_CHECKING:
    from pathlib import Path


def _cci() -> bytes:
    data = bytearray(0x40200)
    data[0x100:0x104] = b'NCSD'
    struct.pack_into('<I', data, 0x104, 0x400)  # Advertised cartridge capacity exceeds this trimmed dump.
    struct.pack_into('<II', data, 0x120, 0x20, 0x100)
    data[0x18d] = 1
    data[0x4100:0x4104] = b'NCCH'
    data[0x3ff00:0x40100] = bytes(range(256)) * 2
    return bytes(data)


def _zcci(data: bytes, *, corrupt: bool = False) -> bytes:
    # Independently assemble the documented wrapper and seek table, including metadata and checksums.
    chunks = (data[:0x140], data[0x140:0x4200], data[0x4200:])
    frames = [compress(chunk, options={CompressionParameter.checksum_flag: 1}) for chunk in chunks]
    table = b''.join(
        struct.pack('<II', len(frame), len(chunk)) + frame[-4:] for frame, chunk in zip(frames, chunks, strict=True)
    )
    if corrupt:
        frames[-1] = bytes(len(frames[-1]))
    footer = struct.pack('<IBI', len(frames), 0x80, 0x8f92_eab1)
    payload = b''.join(frames) + struct.pack('<II', 0x184d_2a5e, len(table) + len(footer)) + table + footer
    metadata = b'\x01' + bytes(15)
    return struct.pack('<4s4sBBHIQQ', b'Z3DS', b'NCSD', 1, 0, 0x20, len(metadata), len(payload), len(data)) + metadata + payload


def test_round_trip(tmp_path: Path) -> None:
    data = _cci()
    original = tmp_path / 'game.3ds'
    compressed = tmp_path / 'game.zcci'
    restored = tmp_path / 'game.cci'
    original.write_bytes(data)

    cci_type = FORMAT_REGISTRY['nintendo-3ds-cci']
    zcci_type = FORMAT_REGISTRY['nintendo-3ds-zcci']
    assert cci_type is Nintendo3DSCCI
    assert zcci_type is Nintendo3DSZCCI
    assert cci_type.file_match(original) is FormatMatch.FULL_MATCH
    assert zcci_type.file_match(original) is FormatMatch.BAD_STRUCTURE
    cci = cci_type(original)
    assert zcci_type.convert(cci, compressed) is None
    assert zcci_type.file_match(compressed) is FormatMatch.FULL_MATCH
    assert cci_type.file_match(compressed) is FormatMatch.BAD_STRUCTURE

    packed = compressed.read_bytes()
    assert packed[:8] == b'Z3DSNCSD'
    assert decompress(packed[0x20:]) == data
    zcci = zcci_type(compressed)
    assert zcci.size == cci.size == len(data)
    assert zcci['raw'].read() == packed
    assert cci_type.convert(zcci, restored) is None
    assert restored.read_bytes() == data
    with pytest.raises(FileExistsError):
        cci_type.convert(zcci, restored)
    assert restored.read_bytes() == data


def test_seekable_frames_and_metadata(tmp_path: Path) -> None:
    data = _cci()
    path = tmp_path / 'game.z3ds'
    path.write_bytes(_zcci(data))
    assert Nintendo3DSZCCI.file_match(path) is FormatMatch.FULL_MATCH
    assert Nintendo3DSZCCI.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    rom = Nintendo3DSZCCI(path)
    view = rom['data']
    assert view.read() == data
    assert view.read() == b''
    view.seek(0x13f)
    assert view.read(0x4300) == data[0x13f:0x443f]
    view.seek(-0x110, 2)
    assert view.read() == data[-0x110:]


@pytest.mark.parametrize('offset', (0, 4, 8, 10, 12, 16, 24, -1, -5, -9, -20))
def test_invalid_zcci_header_or_index(tmp_path: Path, offset: int) -> None:
    path = tmp_path / 'bad.zcci'
    image = bytearray(_zcci(_cci()))
    image[offset] ^= 0x40
    path.write_bytes(image)
    assert Nintendo3DSZCCI.file_match(path) is FormatMatch.BAD_STRUCTURE
    with pytest.raises(InvalidFormat):
        Nintendo3DSZCCI(path)


@pytest.mark.parametrize('offset', (0x100, 0x104, 0x18e, 0x122, 0x4100))
def test_invalid_ncsd(tmp_path: Path, offset: int) -> None:
    path = tmp_path / 'bad.cci'
    image = bytearray(_cci())
    image[offset] ^= 0x40
    if offset == 0x104:
        image[0x104:0x108] = bytes(4)
    path.write_bytes(image)
    assert Nintendo3DSCCI.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_corrupt_later_frame_aborts_conversion(tmp_path: Path) -> None:
    path = tmp_path / 'bad.zcci'
    restored = tmp_path / 'game.cci'
    path.write_bytes(_zcci(_cci(), corrupt=True))
    rom = Nintendo3DSZCCI(path)
    rom['data'].seek(19)
    with pytest.raises(InvalidFormat, match='Invalid ZCCI frame'):
        Nintendo3DSCCI.convert(rom, restored)
    assert not restored.exists()
    assert rom['data'].tell() == 19
