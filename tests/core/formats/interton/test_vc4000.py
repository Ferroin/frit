# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic tests for VC4000 raw dumps.

   Memory maps and instruction encodings:
   https://github.com/mamedev/mame/blob/master/src/mame/interton/vc4000.cpp
   https://github.com/mamedev/mame/blob/master/src/devices/cpu/s2650/s2650.cpp
   Heuristic thresholds and startup patterns are empirical, so their tests
   exercise the implementation policy rather than a format requirement.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats.interton',
    'frit.core.registry',
    'frit.core.types.format',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.interton import VC4000
from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


def _rom(hits: int = 32, size: int = 2048) -> bytes:
    '''Build only synthetic instructions and padding, without cartridge content.'''
    data = bytearray(size)
    data[:4] = b'\x20\x1b\x00\x17'
    code = b'\xcc\x17 ' * hits
    data[0x100:0x100 + len(code)] = code
    return bytes(data)


@pytest.mark.parametrize('extension', ('.bin',))
@pytest.mark.parametrize('size', (2048, 6144))
def test_detection(extension: str, size: int, tmp_path: Path) -> None:
    '''Hardware accesses MUST provide a heuristic match and registry detection.'''
    path = tmp_path / ('synthetic' + extension.upper())
    data = _rom(size=size)
    path.write_bytes(data)
    assert VC4000.file_match(path) == FormatMatch.HEURISTIC_MATCH
    assert tuple(x[0] for x in FORMAT_REGISTRY.detect_format(path)) == (VC4000,)
    rom = VC4000(path)
    assert rom['data'].read() == data
    assert rom.hashes['retroachievements_hash'] == rom.hashes['md5']
    assert rom.hashes['libretro_crc'] == f'{rom.hashes["crc32"]}|crc'
    assert not rom.headers


@pytest.mark.parametrize('hits', (0, 31))
def test_fallback(hits: int, tmp_path: Path) -> None:
    '''Unrecognized contents MUST retain an extension match.'''
    path = tmp_path / 'synthetic.bin'
    path.write_bytes(_rom(hits))
    assert VC4000.file_match(path) == FormatMatch.POSSIBLE_MATCH


def test_extension_required(tmp_path: Path) -> None:
    '''A raw dump with an unrelated extension MUST NOT be recognized.'''
    path = tmp_path / 'synthetic.unrelated'
    path.write_bytes(_rom())
    assert VC4000.file_match(path) == FormatMatch.NO_MATCH


@pytest.mark.parametrize('size, valid', ((2047, False), (2048, True), (6144, True), (6145, False)))
def test_size(size: int, valid: bool) -> None:
    '''Size bounds MUST accept unaligned programs within their range.'''
    assert (size in VC4000.META.file_size) is valid


def test_registration() -> None:
    '''The canonical ID and every requested alias MUST resolve to the format.'''
    for name in ('interton-vc4000',) + ('vc4000', 'vc4k'):
        assert FORMAT_REGISTRY[name] is VC4000


def test_unrelated_startup(tmp_path: Path) -> None:
    '''Hardware-like data with an unrelated startup MUST NOT be a heuristic match.'''
    data = bytearray(_rom())
    data[0] = 0xf3
    path = tmp_path / 'synthetic.bin'
    path.write_bytes(data)
    assert VC4000.file_match(path) == FormatMatch.POSSIBLE_MATCH
