# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic tests for MegaDuck raw dumps.

   Memory maps and instruction encodings:
   https://github.com/mamedev/mame/blob/master/src/mame/nintendo/gb.cpp
   https://github.com/mamedev/mame/blob/master/src/devices/cpu/s2650/s2650.cpp
   Heuristic thresholds and startup patterns are empirical, so their tests
   exercise the implementation policy rather than a format requirement.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.welback',
    'frit.core.registry',
    'frit.core.types.format',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.welback import MegaDuck
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def _rom(hits: int = 8, size: int = 16384) -> bytes:
    '''Build only synthetic instructions and padding, without cartridge content.'''
    data = bytearray(size)
    data[:4] = b'\xf3\xc3\x00\x01'
    code = b'\xe0\x10' * hits
    data[0x100:0x100 + len(code)] = code
    return bytes(data)


@pytest.mark.parametrize('extension', ('.bin', '.cb'))
@pytest.mark.parametrize('size', (16384, 131072))
def test_detection(extension: str, size: int, tmp_path: Path) -> None:
    '''Hardware accesses MUST provide a heuristic match and registry detection.'''
    path = tmp_path / ('synthetic' + extension.upper())
    data = _rom(size=size)
    path.write_bytes(data)
    assert MegaDuck.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert tuple(x[0] for x in FORMAT_REGISTRY.detect_format(path)) == (MegaDuck,)
    rom = MegaDuck(path)
    assert rom['data'].read() == data
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'
    assert not rom.headers


@pytest.mark.parametrize('hits', (0, 7))
def test_fallback(hits: int, tmp_path: Path) -> None:
    '''Unrecognized contents MUST retain an extension match.'''
    path = tmp_path / 'synthetic.bin'
    path.write_bytes(_rom(hits))
    assert MegaDuck.file_match(path) == FormatMatch.POSSIBLE_MATCH


def test_extension_required(tmp_path: Path) -> None:
    '''A raw dump with an unrelated extension MUST NOT be recognized.'''
    path = tmp_path / 'synthetic.unrelated'
    path.write_bytes(_rom())
    assert MegaDuck.file_match(path) == FormatMatch.NO_MATCH


@pytest.mark.parametrize('size, valid', ((16383, False), (16384, True), (131072, True), (131073, False)))
def test_size(size: int, valid: bool) -> None:
    '''Size bounds MUST accept unaligned programs within their range.'''
    assert (size in MegaDuck.META.file_size) is valid


def test_registration() -> None:
    '''The canonical ID and every requested alias MUST resolve to the format.'''
    for name in ('welback-megaduck',) + ('welback-cougarboy', 'megaduck', 'cougarboy'):
        assert FORMAT_REGISTRY[name] is MegaDuck


@pytest.mark.parametrize('prefix, expected', (
    (b'\xc3\x00\x01', True),
    (b'\xf3\x31\x00\xe0', True),
    (b'\xf3\xc3\x00\x80', False),
    (b'\xc3\x00\x40', False),
    (b'\x00\x00', False),
))
def test_reset(prefix: bytes, expected: bool, tmp_path: Path) -> None:
    '''Reset MUST look plausible and direct jumps MUST target mapped ROM.'''
    data = bytearray(_rom())
    data[:len(prefix)] = prefix
    path = tmp_path / 'synthetic.bin'
    path.write_bytes(data)
    match = FormatMatch.HEURISTIC_MATCH if expected else FormatMatch.POSSIBLE_MATCH
    assert MegaDuck.file_match(path) == match
