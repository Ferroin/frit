# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''BytePusher memory image format tests.

   https://esolangs.org/wiki/BytePusher
'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.bytepusher.bytepusher import BytePusher
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize('extension', ('.bp', '.bytepusher'))
def test_bytepusher_valid(extension: str, tmp_path: Path) -> None:
    data = bytes((0x00, 0x00, 0x01, 0x23, 0x45, 0x02, 0x03, 0x04)) + b'\x00' * 16
    path = tmp_path / f'demo{extension}'
    path.write_bytes(data)

    assert FORMAT_REGISTRY.detect_format(path) == [(BytePusher, FormatMatch.EXTENSION_MATCH)]
    rom = BytePusher(path)
    assert rom['data'].read() == data
    header = rom.headers['BytePusher memory image header']
    assert header['Initial PC'].value == 0x012345
    assert header['Video Bank'].value == 0x02
    assert header['Audio Page'].value == 0x0304
    check_ids(rom, data)


def test_bytepusher_detection_needs_extension(tmp_path: Path) -> None:
    path = tmp_path / 'demo.bp'
    path.write_bytes(b'\x00' * 16)
    assert BytePusher.file_match(path, ignore_extensions=True) == FormatMatch.NO_MATCH

    wrong_ext = tmp_path / 'demo.bin'
    wrong_ext.write_bytes(b'\x00' * 16)
    assert BytePusher.file_match(wrong_ext) == FormatMatch.NO_MATCH


@pytest.mark.parametrize('size', (0, 7, 0x100_0001))
def test_bytepusher_size_limits(size: int, tmp_path: Path) -> None:
    path = tmp_path / 'bad.bp'
    with path.open('wb') as f:
        if size:
            f.seek(size - 1)
            f.write(b'\x00')
    assert BytePusher.file_match(path) == FormatMatch.NO_MATCH
