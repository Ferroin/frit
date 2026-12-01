# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CHIP-8 family startup opcodes and ROM layout.

   https://github.com/chip-8/extensions
   https://johnearnest.github.io/Octo/docs/XO-ChipSpecification.html
'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.chip8.chip8 import CHIP8
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(('extension', 'data'), (
    ('.ch8', b'\x00\xe0\x12\x00\xff'),
    ('.sc8', b'\x00\xff\x00\xfd'),
    ('.xo8', b'\xf0\x00\x12\x34\xf3\x01'),
    ('.ch8', b'\x50\x10'),
    ('.xo8', b'\x50\x12'),
    ('.ch8', b'\x80\x07'),
    ('.ch8', b'\x90\x10'),
    ('.ch8', b'\xe0\x9e'),
    ('.ch8', b'\xf0\x07'),
    ('.xo8', b'\xf0\x02'),
    ('.xo8', b'\xf2\x01'),
    ('.ch8', b'\x12\x00'),
))
def test_chip8(extension: str, data: bytes, tmp_path: Path) -> None:
    path = tmp_path / f'program{extension}'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(CHIP8, FormatMatch.HEURISTIC_MATCH)]
    assert CHIP8(path)['data'].read() == data
    check_ids(CHIP8(path), data)


@pytest.mark.parametrize('data', (b'\xf0\x00', b'\xff\xff', b'\x00\x00', b'\x80\xf9', b'\x90\x13', b'\xe0\x6a', b'\x50\x11'))
def test_implausible_chip8(data: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'program.ch8'
    path.write_bytes(data)
    assert CHIP8.file_match(path) == FormatMatch.EXTENSION_MATCH


def test_chip8_detection_needs_extension(tmp_path: Path) -> None:
    path = tmp_path / 'program.ch8'
    path.write_bytes(b'\x00\xe0\x12\x00')
    assert CHIP8.file_match(path, ignore_extensions=True) == FormatMatch.NO_MATCH
