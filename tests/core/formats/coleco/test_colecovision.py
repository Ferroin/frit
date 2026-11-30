# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ColecoVision cartridges start with the header that the BIOS starts them through.

   Layout of the header at $8000 (signature, RAM table pointers, start address, restart and interrupt vectors, and
   the title screen text at $8024 as two lines and a year separated by slashes), the two signatures, and the
   copyright ($1D) and trademark ($1E $1F) characters of the BIOS font:
   https://cdn.hackaday.io/files/1959548383695936/COLECOVISION%20CODING%20GUIDE.pdf
   https://8bitworkshop.com/docs/platforms/coleco/

   MegaCart maps the final 16 KiB bank at $8000 and supports up to 1 MiB:
   https://adamarchive.org/archive/Technical/MegaCart%20PCB%20FAQ%20v1.02%20(2013)%20(CollectorVision).pdf
   Activision maps the initial 16 KiB bank at $8000:
   https://github.com/libretro/blueMSX-libretro/blob/master/Src/Memory/romMapperActivisionPcb.c

   The plausibility check of the vectors is not a documented property of the format, so its tests are based on
   the implementation.

   RetroAchievements identifies cartridges by the MD5 of the whole file:
   https://docs.retroachievements.org/developer-docs/game-identification.html
'''

from typing import TYPE_CHECKING
lazy from io import BytesIO

import pytest

from frit.core.types.format import FormatMatch
lazy from frit.core.formats.coleco import ColecoVision, ColecoVisionHeader
lazy from frit.core.formats.coleco.colecovision import _parse_title, _parse_year
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from tests.core.formats.conftest import HeaderFactory

_TITLE_SCREEN: Final = b'\xaa\x55'
_NO_TITLE_SCREEN: Final = b'\x55\xaa'

# A jump instruction, as most cartridges hold in every vector.
_JP: Final = b'\xc3\x00\x80'

# Three bytes that are not the start of any instruction plausible in a vector.
_NOT_A_VECTOR: Final = b'\x3f\x02\x00'


def _build_rom(
    *,
    signature: bytes = _TITLE_SCREEN,
    start: int = 0x8040,
    vectors: tuple[bytes, ...] = (_JP,) * 8,
    title: bytes = b'PRESENTS/FRIT TEST\x1e\x1f/1984',
    size: int = 0x2000,
) -> bytes:
    '''Build a synthetic cartridge from the documented layout of the header.'''
    data = bytearray(b'\xff') * size
    data[0:0x2] = signature
    data[0x2:0xa] = b''.join(map(lambda x: x.to_bytes(2, 'little'), (0x7000, 0x7020, 0x7040, 0x7060)))
    data[0xa:0xc] = start.to_bytes(2, 'little')
    data[0xc:0x24] = b''.join(vectors)
    data[0x24:0x24 + len(title)] = title

    return bytes(data)


def test_header_fields() -> None:
    '''The pointers, start address, and vectors MUST be read from their documented offsets.'''
    header = ColecoVisionHeader(BytesIO(_build_rom(start=0x8123, vectors=(_JP,) * 7 + (b'\xed\x45\x00',))))
    assert header.fields['Sprite Name Table Address'] == 0x7000
    assert header.fields['Sprite Order Table Address'] == 0x7020
    assert header.fields['Work Buffer Address'] == 0x7040
    assert header.fields['Controller Map Address'] == 0x7060
    assert header.fields['RST 08h Vector'] == _JP
    assert header.fields['RST 38h Vector'] == _JP
    assert header.fields['NMI Vector'] == b'\xed\x45\x00'
    assert header['Start Address'].value == 0x8123
    assert header['Start Address'].valid is True
    assert len(header.raw) == 0x24


@pytest.mark.parametrize('title, expected, year', (
    (b'PRESENTS/FRIT TEST\x1e\x1f/1984', 'FRIT TEST™ PRESENTS', '1984'),
    (b'\x1d 1983 FRIT/TEST GAME/1983\xcd\x00\x80', 'TEST GAME © 1983 FRIT', '1983'),
    (b'/ONE LINE/1982', 'ONE LINE', '1982'),
    (b'\x1d\x001982 FRIT/TEST/1982', 'TEST © 1982 FRIT', '1982'),
))
def test_title_screen_text(title: bytes, expected: str, year: str) -> None:
    '''The title MUST be the upper line followed by the lower one, with the font characters mapped.'''
    header = ColecoVisionHeader(BytesIO(_build_rom(title=title)))
    assert header['Title Screen'].value is True
    assert header['Title'].value == expected
    assert header['Year'].value == year


@pytest.mark.parametrize('title', (b'NO SEPARATORS HERE', b'ONE/SEPARATOR', b'TWO/SEPARATORS/198', b'//1984'))
def test_title_screen_text_missing(title: bytes) -> None:
    '''Cartridges without text in the documented form MUST NOT report a title.'''
    header = ColecoVisionHeader(BytesIO(_build_rom(title=title + b'\xff' * 0x60)))
    assert header['Title Screen'].value is True
    assert header['Title'].value is None


def test_title_without_year(header_factory: HeaderFactory) -> None:
    '''Text that is cut off before its year MUST NOT report a title or a year.'''
    file = BytesIO(_build_rom(title=b'A/B/19', size=0x2a))
    header = header_factory({'Signature': _TITLE_SCREEN})
    assert _parse_title(header, file) is None
    assert _parse_year(header, file) is None


def test_no_title_screen() -> None:
    '''Cartridges that skip the title screen MUST NOT report a title, even if text follows the header.'''
    header = ColecoVisionHeader(BytesIO(_build_rom(signature=_NO_TITLE_SCREEN)))
    assert header['Title Screen'].value is False
    assert header['Title'].value is None
    assert header['Year'].value is None


@pytest.mark.parametrize('signature', (_TITLE_SCREEN, _NO_TITLE_SCREEN))
@pytest.mark.parametrize('ext, expected', (('.col', FormatMatch.FULL_MATCH), ('.bin', FormatMatch.STRUCTURE_MATCH)))
def test_detection(signature: bytes, ext: str, expected: FormatMatch, tmp_path: Path) -> None:
    '''Cartridges with either signature MUST be detected by their header, whatever their extension.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom(signature=signature))
    assert ColecoVision.file_match(path) == expected
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (ColecoVision,)
    rom = ColecoVision(path)
    assert rom.headers[ColecoVisionHeader.META.name]['Start Address'].value == 0x8040
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{str(rom.hashes["crc32"]).upper()}|crc'


@pytest.mark.parametrize('signature', (b'\xaa\xaa', b'\x55\x55', b'\0\0', b'\xf3\xed'))
def test_bad_signature(signature: bytes, tmp_path: Path) -> None:
    '''Files without one of the two signatures MUST NOT match.'''
    path = tmp_path / 'game.col'
    path.write_bytes(_build_rom(signature=signature))
    assert ColecoVision.file_match(path) == FormatMatch.BAD_STRUCTURE


@pytest.mark.parametrize('start, expected', (
    (0x8000, FormatMatch.FULL_MATCH),
    (0xffff, FormatMatch.FULL_MATCH),
    (0x7fff, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (0x0000, FormatMatch.PARTIAL_STRUCTURE_MATCH),
))
def test_start_address(start: int, expected: FormatMatch, tmp_path: Path) -> None:
    '''A start address outside of the cartridge address space ($8000-$FFFF) MUST only be a partial match.'''
    path = tmp_path / 'game.col'
    path.write_bytes(_build_rom(start=start))
    assert ColecoVision.file_match(path) == expected


@pytest.mark.parametrize('vectors, expected', (
    ((b'\xc9\x00\x00', b'\xed\x4d\x00', b'\x18\x10\x00') + (_NOT_A_VECTOR,) * 5, FormatMatch.FULL_MATCH),
    ((b'\x00\x00\x00', b'\xff\xff\xff', _JP) + (_NOT_A_VECTOR,) * 5, FormatMatch.FULL_MATCH),
    ((_JP, _JP) + (_NOT_A_VECTOR,) * 6, FormatMatch.BAD_STRUCTURE),
    ((_NOT_A_VECTOR,) * 8, FormatMatch.BAD_STRUCTURE),
))
def test_vector_plausibility(vectors: tuple[bytes, ...], expected: FormatMatch, tmp_path: Path) -> None:
    '''Files with fewer than three plausible vectors MUST NOT match.'''
    path = tmp_path / 'game.col'
    path.write_bytes(_build_rom(vectors=vectors))
    assert ColecoVision.file_match(path) == expected


@pytest.mark.parametrize('size, expected', (
    (0x23, False),
    (0x24, True),
    (0x2000, True),
    (0x8000, True),
    (0x8001, True),
    (0x100000, True),
    (0x100001, False),
))
def test_size_limits(size: int, expected: bool) -> None:
    '''Dumps MUST hold a whole header and stay within the 1 MiB MegaCart limit.'''
    assert (size in ColecoVision.META.file_size) is expected


@pytest.mark.parametrize('size', (0x10000, 0x20000, 0x40000, 0x80000, 0x100000))
@pytest.mark.parametrize('last_bank', (False, True))
@pytest.mark.parametrize('signature', (_TITLE_SCREEN, _NO_TITLE_SCREEN))
def test_banked_detection(size: int, last_bank: bool, signature: bytes, tmp_path: Path) -> None:
    '''Banked dumps MUST parse the BIOS header and title from the bank mapped at $8000.'''
    offset = size - 0x4000 if last_bank else 0
    data = bytearray(b'\x3f') * size
    bank = _build_rom(size=0x4000, signature=signature)
    data[offset:offset + len(bank)] = bank
    path = tmp_path / 'banked.col'
    path.write_bytes(data)
    assert ColecoVision.file_match(path) == FormatMatch.FULL_MATCH
    rom = ColecoVision(path)
    header = rom.headers[ColecoVisionHeader.META.name]
    assert header.offset == offset
    assert header.raw == bank[:0x24]
    assert header['Start Address'].value == 0x8040
    assert header['Title'].value == ('FRIT TEST™ PRESENTS' if signature == _TITLE_SCREEN else None)
    assert header['Year'].value == ('1984' if signature == _TITLE_SCREEN else None)
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{str(rom.hashes["crc32"]).upper()}|crc'


def test_initial_header_precedence(tmp_path: Path) -> None:
    '''An initial header MUST take precedence over a signature in the final bank.'''
    data = bytearray(_build_rom(size=0x20000))
    data[-0x4000:] = _build_rom(size=0x4000, title=b'OTHER/LAST BANK/2026')
    path = tmp_path / 'banked.col'
    path.write_bytes(data)
    assert ColecoVision.file_match(path) == FormatMatch.FULL_MATCH
    header = ColecoVision(path).headers[ColecoVisionHeader.META.name]
    assert header.offset == 0
    assert header['Title'].value == 'FRIT TEST™ PRESENTS'


@pytest.mark.parametrize('size, offset, signature, vectors, start, expected', (
    (0x20000, 0x4000, _TITLE_SCREEN, (_JP,) * 8, 0x8040, FormatMatch.BAD_STRUCTURE),
    (0x8000, 0x4000, _TITLE_SCREEN, (_JP,) * 8, 0x8040, FormatMatch.BAD_STRUCTURE),
    (0x8001, 0, _TITLE_SCREEN, (_JP,) * 8, 0x8040, FormatMatch.BAD_STRUCTURE),
    (0x20001, 0x1c001, _TITLE_SCREEN, (_JP,) * 8, 0x8040, FormatMatch.BAD_STRUCTURE),
    (0x20000, 0x1c000, b'XX', (_JP,) * 8, 0x8040, FormatMatch.BAD_STRUCTURE),
    (0x20000, 0x1c000, _TITLE_SCREEN, (_NOT_A_VECTOR,) * 8, 0x8040, FormatMatch.BAD_STRUCTURE),
    (0x20000, 0x1c000, _TITLE_SCREEN, (_JP,) * 8, 0x7fff, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (0x100001, 0, _TITLE_SCREEN, (_JP,) * 8, 0x8040, FormatMatch.INVALID),
    (0x104000, 0x100000, _TITLE_SCREEN, (_JP,) * 8, 0x8040, FormatMatch.INVALID),
))
def test_banked_constraints(
    size: int, offset: int, signature: bytes, vectors: tuple[bytes, ...], start: int, expected: FormatMatch, tmp_path: Path,
) -> None:
    '''Banked detection MUST retain header validation, bank alignment, supported locations, and the size cap.'''
    data = bytearray(b'\x3f') * size
    header = _build_rom(signature=signature, vectors=vectors, start=start, size=0x100)
    data[offset:offset + len(header)] = header
    path = tmp_path / 'banked.col'
    path.write_bytes(data)
    assert ColecoVision.file_match(path) == expected
