# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Atari 8-bit computer ROM formats.

   The synthetic CAR images follow the Atari800 CART specification
   (DOC/cart.txt): 16-byte header starting with `CART`, big-endian
   32-bit cartridge type ID, big-endian 32-bit ROM checksum, and 4
   zero reserved bytes, followed by the raw cartridge ROM data.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.formats.atari.a8bit import ATARI_8BIT, Atari8BitCAR, Atari8BitCARHeader

if TYPE_CHECKING:
    from pathlib import Path


def _car(cart_type: int, payload: bytes, *, magic: bytes = b'CART', checksum: int | None = None) -> bytes:
    '''Build a synthetic Atari 8-bit CAR image.'''
    if checksum is None:
        checksum = sum(payload) & 0xffff_ffff
    header = magic + cart_type.to_bytes(4, 'big') + checksum.to_bytes(4, 'big') + b'\x00\x00\x00\x00'
    return header + payload


@pytest.mark.parametrize('cart_type, expected_name, size', (
    (1, 'Standard 8 KB cartridge', 8 * 1024),
    (2, 'Standard 16 KB cartridge', 16 * 1024),
    (18, 'Bounty Bob Strikes Back 40 KB cartridge', 40 * 1024),
    (21, 'Right slot 8 KB cartridge', 8 * 1024),
    (57, 'Standard 2 KB cartridge', 2 * 1024),
    (58, 'Standard 4 KB cartridge', 4 * 1024),
    (160, 'JRC64 cartridge (interleaved)', 64 * 1024),
))
def test_car_valid(cart_type: int, expected_name: str, size: int, tmp_path: Path) -> None:
    '''Valid Atari 8-bit CAR images MUST match and expose their parsed header metadata.'''
    payload = bytes(range(256)) * (size // 256)
    data = _car(cart_type, payload)
    path = tmp_path / 'game.car'
    path.write_bytes(data)

    assert Atari8BitCAR.file_match(path) == FormatMatch.FULL_MATCH
    assert ATARI_8BIT.file_match(path) == FormatMatch.FULL_MATCH

    rom = Atari8BitCAR(path)
    header = rom.headers['CAR Header']
    assert header['Cartridge Type ID'].value == cart_type
    assert header['Cartridge Type'].value == expected_name
    assert header['ROM Size'].value == size
    assert header['Checksum'].value == (sum(payload) & 0xffff_ffff)
    check_ids(rom, data)


@pytest.mark.parametrize('cart_type, payload_size, magic, expected', (
    (4, 32 * 1024, b'CART', FormatMatch.PARTIAL_STRUCTURE_MATCH),       # Atari 5200 type
    (19, 8 * 1024, b'CART', FormatMatch.PARTIAL_STRUCTURE_MATCH),       # Atari 5200 type
    (999, 8 * 1024, b'CART', FormatMatch.PARTIAL_STRUCTURE_MATCH),      # unknown type
    (1, 16 * 1024, b'CART', FormatMatch.PARTIAL_STRUCTURE_MATCH),       # payload size mismatch
    (1, 8 * 1024, b'NOPE', FormatMatch.BAD_STRUCTURE),                  # wrong magic
))
def test_car_rejected(cart_type: int, payload_size: int, magic: bytes, expected: FormatMatch, tmp_path: Path) -> None:
    '''CAR images with invalid magic, non-8-bit types, or mismatched sizes MUST NOT match.'''
    path = tmp_path / 'bad.car'
    path.write_bytes(_car(cart_type, b'\x00' * payload_size, magic=magic))
    assert Atari8BitCAR.file_match(path) == expected


def test_car_header_unknown_type_direct(tmp_path: Path) -> None:
    '''Atari8BitCARHeader MUST report unknown types and invalid size cleanly when parsed directly.'''
    path = tmp_path / 'unknown.car'
    path.write_bytes(_car(999, b'\x00' * (8 * 1024)))
    with path.open('rb') as f:
        header = Atari8BitCARHeader(f)
        assert not header['Cartridge Type ID'].valid
        assert header['Cartridge Type'].value == 'Unknown (999)'
        assert header['ROM Size'].value == 0
        assert not header['ROM Size'].valid
