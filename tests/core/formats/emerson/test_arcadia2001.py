# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic tests for Arcadia2001 raw dumps.

   Memory maps and instruction encodings:
   https://github.com/mamedev/mame/blob/master/src/mame/arcadia/arcadia.cpp
   https://github.com/mamedev/mame/blob/master/src/devices/cpu/s2650/s2650.cpp
   Heuristic thresholds and startup patterns are empirical, so their tests
   exercise the implementation policy rather than a format requirement.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.emerson',
    'frit.core.registry',
    'frit.core.types.format',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.emerson import Arcadia2001
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def _rom(hits: int = 32, size: int = 2048) -> bytes:
    '''Build only synthetic instructions and padding, without cartridge content.'''
    data = bytearray(size)
    data[:4] = b'\x20\x1b\x00\x17'
    code = b'\xcc\x18 ' * hits
    data[0x100:0x100 + len(code)] = code
    return bytes(data)


@pytest.mark.parametrize('extension', ('.bin',))
@pytest.mark.parametrize('size', (2048, 32768))
def test_detection(extension: str, size: int, tmp_path: Path) -> None:
    '''Hardware accesses MUST provide a heuristic match and registry detection.'''
    path = tmp_path / ('synthetic' + extension.upper())
    data = _rom(size=size)
    path.write_bytes(data)
    assert Arcadia2001.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert tuple(x[0] for x in FORMAT_REGISTRY.detect_format(path)) == (Arcadia2001,)
    rom = Arcadia2001(path)
    assert rom['data'].read() == data
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'
    assert not rom.headers


@pytest.mark.parametrize('hits', (0, 31))
def test_fallback(hits: int, tmp_path: Path) -> None:
    '''Unrecognized contents MUST retain an extension match.'''
    path = tmp_path / 'synthetic.bin'
    path.write_bytes(_rom(hits))
    assert Arcadia2001.file_match(path) == FormatMatch.POSSIBLE_MATCH


def test_extension_required(tmp_path: Path) -> None:
    '''A raw dump with an unrelated extension MUST NOT be recognized.'''
    path = tmp_path / 'synthetic.unrelated'
    path.write_bytes(_rom())
    assert Arcadia2001.file_match(path) == FormatMatch.NO_MATCH


@pytest.mark.parametrize('size, valid', ((2047, False), (2048, True), (32768, True), (32769, False)))
def test_size(size: int, valid: bool) -> None:
    '''Size bounds MUST accept unaligned programs within their range.'''
    assert (size in Arcadia2001.META.file_size) is valid


def test_registration() -> None:
    '''The canonical ID and every requested alias MUST resolve to the format.'''
    for name in ('emerson-arcadia2001',) + ('arcadia2001', 'arcadia'):
        assert FORMAT_REGISTRY[name] is Arcadia2001


def test_unrelated_startup(tmp_path: Path) -> None:
    '''Hardware-like data with an unrelated startup MUST NOT be a heuristic match.'''
    data = bytearray(_rom())
    data[0] = 0xf3
    path = tmp_path / 'synthetic.bin'
    path.write_bytes(data)
    assert Arcadia2001.file_match(path) == FormatMatch.POSSIBLE_MATCH
