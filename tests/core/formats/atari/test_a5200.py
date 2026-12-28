# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Atari 5200 raw and CAR ROM formats.

   The synthetic raw ROMs used here follow the 5200 memory map from the
   Atari 5200 hardware documentation: cartridge ROM ending at $BFFF with
   the start address at $BFFE, GTIA at $C000, ANTIC at $D400, and POKEY
   at $E800.

   The synthetic CAR images follow the Atari800 CART specification:
   16-byte header starting with `CART`, big-endian 32-bit cartridge type
   ID, big-endian 32-bit ROM checksum, and 4 zero reserved bytes.'''

from typing import TYPE_CHECKING

import pytest

from tests.upstream_ids import check_ids
lazy from frit.core.formats.atari import a5200
lazy from frit.core.formats.atari.a5200 import ATARI_5200, Atari5200CAR, Atari5200Headerless
lazy from frit.core.types.format import FormatMatch
lazy from tests.helpers import canonical_files

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_SEI: Final = 0x78
_STA_NMIEN: Final = b'\x8d\x0e\xd4'
_STA_AUDCTL: Final = b'\x8d\x08\xe8'
_STA_COLBK: Final = b'\x8d\x1a\xc0'


def _rom(size: int, *, start: int = 0x8000, entry: int = _SEI, code: bytes = _STA_NMIEN + _STA_AUDCTL) -> bytes:
    '''Build a synthetic ROM with `entry` and `code` at its start address.'''
    data = bytearray(b'\xea') * size
    offset = start & (size - 1)
    body = bytes([entry]) + code
    data[offset:offset + len(body)] = body
    data[-2:] = start.to_bytes(2, 'little')
    return bytes(data)


def _car(cart_type: int, payload: bytes, *, magic: bytes = b'CART', checksum: int | None = None) -> bytes:
    '''Build a synthetic Atari 5200 CAR image.'''
    if checksum is None:
        checksum = sum(payload) & 0xffff_ffff
    header = magic + cart_type.to_bytes(4, 'big') + checksum.to_bytes(4, 'big') + b'\x00\x00\x00\x00'
    return header + payload


def _match(tmp_path: Path, data: bytes, name: str = 'game.a52') -> FormatMatch:
    path = tmp_path / name
    path.write_bytes(data)
    return Atari5200Headerless.file_match(path)


@pytest.mark.parametrize('size, start', (
    (4 * 1024, 0xb000),
    (8 * 1024, 0xa000),
    (16 * 1024, 0x8000),
    (16 * 1024, 0x4000),  # mirrored
    (32 * 1024, 0x4000),
    (32 * 1024, 0xbfe0),
))
@pytest.mark.parametrize('name', ('game.a52', 'game.bin'))
def test_heuristic(size: int, start: int, name: str, tmp_path: Path) -> None:
    '''ROMs that start properly and access the 5200 custom chips MUST be heuristic matches.'''
    data = _rom(size, start=start)
    assert _match(tmp_path, data, name) == FormatMatch.HEURISTIC_MATCH
    check_ids(Atari5200Headerless(tmp_path / name), data, ra_data=data)


@pytest.mark.parametrize('code', (
    _STA_NMIEN + _STA_COLBK,
    _STA_COLBK * 2,
    b'\xad\x0e\xd4\x2c\x0f\xe8',  # LDA and BIT
    b'\x9d\x00\xc0\x99\x0f\xd4',  # STA abs,X and abs,Y
))
def test_hardware_accesses(code: bytes, tmp_path: Path) -> None:
    '''Accesses to any of GTIA, ANTIC, and POKEY MUST count towards a heuristic match.'''
    assert _match(tmp_path, _rom(16 * 1024, code=code)) == FormatMatch.HEURISTIC_MATCH


@pytest.mark.parametrize('size, start, entry, code', (
    (16 * 1024, 0x3fff, _SEI, _STA_NMIEN * 2),        # start below cartridge space
    (16 * 1024, 0xc000, _SEI, _STA_NMIEN * 2),        # start above cartridge space
    (16 * 1024, 0x8000, 0xea, _STA_NMIEN * 2),        # implausible first instruction
    (16 * 1024, 0x8000, _SEI, _STA_NMIEN),            # a single hardware access
    (16 * 1024, 0x8000, _SEI, b'\x8d\x10\xd4' * 2),   # not an ANTIC register
    (16 * 1024, 0x8000, _SEI, b'\x8d\x20\xc0' * 2),   # not a GTIA register
    (12 * 1024, 0x8000, _SEI, _STA_NMIEN * 2),        # not a linear size
))
def test_rejected(size: int, start: int, entry: int, code: bytes, tmp_path: Path) -> None:
    '''ROMs failing any heuristic check MUST NOT be heuristic matches.'''
    data = bytearray(_rom(16 * 1024, start=start, entry=entry, code=code))[:size]
    data[-2:] = start.to_bytes(2, 'little')
    assert _match(tmp_path, bytes(data)) == FormatMatch.EXTENSION_MATCH


def test_zero_filled(tmp_path: Path) -> None:
    '''Zero-filled files MUST NOT be heuristic matches.'''
    assert _match(tmp_path, b'\0' * 16 * 1024) == FormatMatch.EXTENSION_MATCH


def test_compound_backwards_compat() -> None:
    '''The legacy Atari5200 attribute MUST resolve to ATARI_5200.'''
    assert a5200.Atari5200 is ATARI_5200
    with pytest.raises(AttributeError):
        _ = a5200.NoSuchFormat


@pytest.mark.parametrize('cart_type, expected_name, size', (
    (4, 'Standard 32 KiB', 32 * 1024),
    (6, 'Two chip 16 KiB', 16 * 1024),
    (7, 'Bounty Bob Strikes Back 40 KiB', 40 * 1024),
    (16, 'One chip 16 KiB', 16 * 1024),
    (19, 'Standard 8 KiB', 8 * 1024),
    (20, 'Standard 4 KiB', 4 * 1024),
    (71, 'Super Cart 64 KiB', 64 * 1024),
))
def test_car_valid(cart_type: int, expected_name: str, size: int, tmp_path: Path) -> None:
    '''Valid Atari 5200 CAR images MUST match, parse header fields, and convert to raw.'''
    payload = _rom(size) if size in {4 * 1024, 8 * 1024, 16 * 1024, 32 * 1024} else bytes(range(256)) * (size // 256)
    car_data = _car(cart_type, payload)
    path = tmp_path / 'game.car'
    path.write_bytes(car_data)

    assert Atari5200CAR.file_match(path) == FormatMatch.FULL_MATCH
    rom = Atari5200CAR(path)
    header = rom.headers['CAR Header']
    assert header['Cartridge Type ID'].value == cart_type
    assert header['Cartridge Type'].value == expected_name
    assert header['ROM Size'].value == size
    assert header['Checksum'].value == (sum(payload) & 0xffff_ffff)
    check_ids(rom, car_data, ra_data=car_data)
    assert canonical_files(rom) == {'.a52': payload}

    raw_path = tmp_path / 'out.a52'
    Atari5200Headerless.convert(rom, raw_path)
    assert raw_path.read_bytes() == payload


def test_car_rejects_non_5200_type(tmp_path: Path) -> None:
    '''CAR images with Atari 8-bit cartridge type IDs MUST NOT match Atari 5200 CAR.'''
    path = tmp_path / 'a8bit.car'
    path.write_bytes(_car(1, b'\x00' * (8 * 1024)))
    assert Atari5200CAR.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH


def test_car_rejects_size_mismatch(tmp_path: Path) -> None:
    '''CAR images whose payload size disagrees with the cartridge type MUST NOT match.'''
    path = tmp_path / 'badsize.car'
    path.write_bytes(_car(4, b'\x00' * (16 * 1024)))
    assert Atari5200CAR.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH


def test_car_rejects_bad_magic(tmp_path: Path) -> None:
    '''Files without the CART signature MUST NOT match Atari 5200 CAR.'''
    path = tmp_path / 'badmagic.car'
    path.write_bytes(_car(4, b'\x00' * (32 * 1024), magic=b'NOPE'))
    assert Atari5200CAR.file_match(path) == FormatMatch.BAD_STRUCTURE
