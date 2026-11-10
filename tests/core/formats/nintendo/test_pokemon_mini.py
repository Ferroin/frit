# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats.nintendo.pokemon_mini'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.nintendo.pokemon_mini',
    'frit.core.types.format',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.nintendo.pokemon_mini import PokemonMini
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

ROMS: Final = (
    '6shades.min',
    'popscrol.min',
)


@pytest.mark.romtest
@pytest.mark.parametrize('n', ROMS)
def test_PokemonMini_file_match(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that PokemonMini.file_match() identifies valid ROMs.'''
    assert PokemonMini.file_match(get_test_data(n)) is FormatMatch.FULL_MATCH


@pytest.mark.romtest
@pytest.mark.parametrize('n', ROMS)
def test_PokemonMini_instantiate(n: str, get_test_data: Callable[[str], Path]) -> None:
    '''Test that creating PokemonMini ROM instances works.'''
    PokemonMini(get_test_data(n))


def _write_mini(tmp_path: Path, title: bytes, game_id: bytes = b'TEST') -> Path:
    '''Write a minimal Pokemon Mini ROM with the given 12-byte game title field and 4-byte game ID.'''
    data = bytearray(0x4000)
    data[0x2100:0x2102] = b'MN'
    data[0x21a4:0x21ac] = b'NINTENDO'
    data[0x21ac:0x21b0] = game_id
    data[0x21b0:0x21bc] = title
    data[0x21bc:0x21be] = b'2P'
    path = tmp_path / 'game.min'
    path.write_bytes(data)
    return path


# Half-width katakana titles are not covered by external header documentation, so these cases follow the implementation.
@pytest.mark.parametrize('title, expected', (
    (b'TEST GAME\0\0\0', 'TEST GAME'),
    (b'\xcb\xdf\xc1\xad\xb0\xd0\xc6\0\0\0\0\0', '\uff8b\uff9f\uff81\uff6d\uff70\uff90\uff86'),
    (b'MINI \xce\xdf\xb9\xd3\xdd\0\0', 'MINI \uff8e\uff9f\uff79\uff93\uff9d'),
    (b'TEST GAME\xff\xff\xff', 'TEST GAME'),
    (b'TEST GAME \xff\xff', 'TEST GAME'),
    (b'\xcb\xdf\xc1\xad\xff\xff\xff\xff\xff\xff\xff\xff', '\uff8b\uff9f\uff81\uff6d'),
))
def test_katakana_titles(title: bytes, expected: str, tmp_path: Path) -> None:
    '''Game titles MUST accept ASCII and half-width katakana, decoded as Shift-JIS.'''
    path = _write_mini(tmp_path, title)
    assert PokemonMini.file_match(path) == FormatMatch.FULL_MATCH
    assert PokemonMini(path).headers['Pokemon Mini cartridge header']['Game Title'].value == expected


@pytest.mark.parametrize('title', (b'\x80TEST\0\0\0\0\0\0\0', b'TEST\xe0\0\0\0\0\0\0\0'))
def test_invalid_title_bytes(title: bytes, tmp_path: Path) -> None:
    '''Game titles containing bytes outside ASCII and half-width katakana MUST NOT match.'''
    assert PokemonMini.file_match(_write_mini(tmp_path, title)) == FormatMatch.BAD_STRUCTURE


# NUL-padded game IDs are not covered by external header documentation, so these cases follow the implementation.
@pytest.mark.parametrize('game_id, expected', (
    (b'TEST', 'TEST'),
    (b'TES\0', 'TES'),
    (b'TE\0\0', 'TE'),
))
def test_nul_padded_game_id(game_id: bytes, expected: str, tmp_path: Path) -> None:
    '''Game IDs MUST accept NUL bytes in their final two bytes.'''
    path = _write_mini(tmp_path, b'TEST GAME\0\0\0', game_id)
    assert PokemonMini.file_match(path) == FormatMatch.FULL_MATCH
    assert PokemonMini(path).headers['Pokemon Mini cartridge header']['Game ID'].value == expected


@pytest.mark.parametrize('game_id', (b'T\0\0\0', b'\0\0TE', b'TE\0S'))
def test_invalid_game_id(game_id: bytes, tmp_path: Path) -> None:
    '''Game IDs with NUL bytes outside of trailing padding in the final two bytes MUST NOT match.'''
    assert PokemonMini.file_match(_write_mini(tmp_path, b'TEST GAME\0\0\0', game_id)) == FormatMatch.BAD_STRUCTURE
