# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Intellivision dumps hold the 10-bit words of the cartridge ROMs as big-endian 16-bit words.

   The 10-bit width of cartridge ROMs (decles) and their storage as big-endian 16-bit words in BIN files:
   http://spatula-city.org/~im14u2c/intv/jzintv-1.0-beta3/doc/programming/memory_map.txt
   http://wiki.intellivision.us/index.php/CP1610
   https://github.com/libretro/FreeIntv#readme

   The number of words that have to use their upper two bits is not a documented property of the format, so its
   tests are based on the implementation.

   RetroAchievements identifies cartridges by the MD5 of the whole file:
   https://docs.retroachievements.org/developer-docs/game-identification.html
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.mattel',
    'frit.core.registry',
    'frit.core.types.format',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.mattel import Intellivision
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

# A 10-bit word that uses its upper two bits: MVII R0, the first word of a typical program.
_WIDE_WORD: Final = 0x2b8


def _build_rom(*, words: int = 0x1000, wide: int = 16, extra: tuple[tuple[int, int], ...] = ()) -> bytes:
    '''Build a synthetic dump of `words` words, of which `wide` use their upper two bits.

       Each entry of `extra` is the index of a word and the value to store in it.'''
    data = [index & 0xff for index in range(words)]
    data[:wide] = (_WIDE_WORD,) * wide

    for index, value in extra:
        data[index] = value

    return b''.join(map(lambda x: x.to_bytes(2, 'big'), data))


@pytest.mark.parametrize('ext', ('.int', '.bin'))
@pytest.mark.parametrize('extra', ((), ((0x800, 0x3ff),), ((0xfff, 0x100),)))
def test_heuristic(ext: str, extra: tuple[tuple[int, int], ...], tmp_path: Path) -> None:
    '''Dumps consisting of 10-bit words MUST be heuristic matches.'''
    path = tmp_path / f'game{ext}'
    path.write_bytes(_build_rom(extra=extra))
    assert Intellivision.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path))) == (Intellivision,)
    rom = Intellivision(path)
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'


@pytest.mark.parametrize('extra, wide', (
    (((0x800, 0x400),), 16),  # one word wider than 10 bits
    (((0xfff, 0xffff),), 16),  # a 16-bit word at the end
    (((0, 0x8000),), 16),  # a 16-bit word at the start
    ((), 15),  # too few words using their upper two bits
    ((), 0),  # only 8-bit values
))
def test_heuristic_rejected(extra: tuple[tuple[int, int], ...], wide: int, tmp_path: Path) -> None:
    '''Dumps failing any heuristic check MUST only match by extension.'''
    path = tmp_path / 'game.int'
    path.write_bytes(_build_rom(extra=extra, wide=wide))
    assert Intellivision.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert isinstance(Intellivision(path), Intellivision)


def test_little_endian_words(tmp_path: Path) -> None:
    '''Words stored in little-endian order MUST NOT be a heuristic match.'''
    data = _build_rom()
    path = tmp_path / 'game.int'
    path.write_bytes(bytes(data[index ^ 1] for index in range(len(data))))
    assert Intellivision.file_match(path) == FormatMatch.EXTENSION_MATCH


@pytest.mark.parametrize('size, expected', (
    (0x3fe, False),
    (0x400, True),
    (0x401, False),
    (0x2000, True),
    (0x2_0000, True),
    (0x2_0002, False),
))
def test_size_limits(size: int, expected: bool) -> None:
    '''Dumps MUST be a whole number of 16-bit words that fit in the address space of the processor.'''
    assert (size in Intellivision.META.file_size) is expected


def test_wrong_extension(tmp_path: Path) -> None:
    '''Dumps with another extension MUST NOT match, whatever they hold.'''
    path = tmp_path / 'game.rom'
    path.write_bytes(_build_rom())
    assert Intellivision.file_match(path) == FormatMatch.NO_MATCH
