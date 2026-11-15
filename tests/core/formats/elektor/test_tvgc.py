# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''TVC layout tests based on MAME's quickload reader:
   https://github.com/mamedev/mame/blob/master/src/mame/interton/vc4000.cpp

   The marker is followed by two big-endian addresses and the payload.
   Address plausibility checks intentionally allow expanded configurations.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.elektor',
    'frit.core.formats.elektor.tvgc',
    'frit.core.registry',
    'frit.core.types.format',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.elektor import TVGamesComputer
from frit.core.formats.elektor.tvgc import TVCHeader
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def _program(start: int = 0x900, execution: int = 0x900, size: int = 8) -> bytes:
    '''Build a minimal synthetic program with independently encoded addresses.'''
    return b'\x02' + start.to_bytes(2, 'big') + execution.to_bytes(2, 'big') + b'\xc0' * size


@pytest.mark.parametrize('start, execution, size', (
    (0x900, 0x900, 8),
    (0x8c1, 0x900, 0x100),
    (0x900, 0x1fff, 0x1700),  # expanded program extending through the PVI area
    (0x7fff, 0x7fff, 1),  # last byte of the address space
))
def test_program(start: int, execution: int, size: int, tmp_path: Path) -> None:
    '''A valid TVC MUST expose addresses, full-file hashes, and headerless data.'''
    path = tmp_path / 'synthetic.TVC'
    data = _program(start, execution, size)
    path.write_bytes(data)
    assert TVGamesComputer.file_match(path) == FormatMatch.FULL_MATCH
    assert tuple(x[0] for x in FORMAT_REGISTRY.detect_format(path)) == (TVGamesComputer,)
    rom = TVGamesComputer(path)
    assert isinstance(rom.copier_header, TVCHeader)
    assert rom.copier_header['Load Address'].value == start
    assert rom.copier_header['Execution Address'].value == execution
    assert rom.headers_ok is True
    assert rom['data'].read() == data[5:]
    assert rom['raw'].read() == data
    assert rom.info['rom_size'] == size
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'


@pytest.mark.parametrize('start, execution, size', (
    (0x900, 0x8ff, 8),
    (0x900, 0x908, 8),
    (0x7fff, 0x7fff, 2),
    (0x8000, 0x8000, 1),
))
def test_invalid_addresses(start: int, execution: int, size: int, tmp_path: Path) -> None:
    '''Invalid addresses MUST produce a partial header match.'''
    path = tmp_path / 'synthetic.tvc'
    path.write_bytes(_program(start, execution, size))
    assert TVGamesComputer.file_match(path) == FormatMatch.PARTIAL_STRUCTURE_MATCH
    assert TVGamesComputer(path).headers_ok is False


@pytest.mark.parametrize('data', (b'', b'\x02', b'\x02\x09\x00\x09\x00', b'\x03\x09\x00\x09\x00x'))
def test_bad_header(data: bytes, tmp_path: Path) -> None:
    '''Truncated or empty programs and invalid markers MUST NOT match.'''
    path = tmp_path / 'synthetic.tvc'
    path.write_bytes(data)
    assert TVGamesComputer.file_match(path) < FormatMatch.NO_MATCH


def test_registration() -> None:
    '''The canonical ID and requested aliases MUST resolve to TVC support.'''
    for name in ('elektor-tv-games-computer', 'elektor-tvgc', 'tvgc'):
        assert FORMAT_REGISTRY[name] is TVGamesComputer


@pytest.mark.parametrize('extension', ('.bin', '.int', '.unrelated'))
@pytest.mark.parametrize('execution', (0x900, 0x800))
def test_extension_required(extension: str, execution: int, tmp_path: Path) -> None:
    '''A one-byte marker MUST NOT identify unrelated file extensions unless ignore_extensions is True.'''
    path = tmp_path / ('synthetic' + extension)
    path.write_bytes(_program(execution=execution))
    expected = FormatMatch.STRUCTURE_MATCH if execution == 0x900 else FormatMatch.PARTIAL_STRUCTURE_MATCH
    assert TVGamesComputer.file_match(path) == FormatMatch.NO_MATCH
    assert TVGamesComputer.file_match(path, ignore_extensions=True) == expected
