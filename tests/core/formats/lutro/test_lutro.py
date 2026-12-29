# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Lutro opens .lutro ZIP archives and loads main.lua or main.luac.

   https://github.com/libretro/libretro-lutro/blob/master/lutro.c

RetroArch's database scanner records .lutro packages as 00000000|crc
and uses the stored file's CRC32 for .love packages.

   https://github.com/libretro/RetroArch/blob/master/tasks/task_database.c
'''

from typing import TYPE_CHECKING
lazy from zipfile import ZipFile, ZipInfo
lazy from zlib import crc32

import pytest

from frit.core.formats.lutro.lutro import Lutro, LutroHeader
from frit.core.types.format import FormatMatch
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


def _write_package(path: Path, entry: str = 'main.lua') -> bytes:
    with ZipFile(path, 'w') as archive:
        archive.writestr(ZipInfo(entry), b'')
        archive.writestr(ZipInfo('readme.txt'), b'notes')
        archive.comment = b'original'
    return path.read_bytes()


@pytest.mark.parametrize(('suffix', 'use_sentinel'), (
    ('.lutro', True),
    ('.LUTRO', True),
    ('.love', False),
    ('.unregistered', False),
))
def test_lutro_libretro_crc(suffix: str, use_sentinel: bool, tmp_path: Path) -> None:
    path = tmp_path / f'game{suffix}'
    data = _write_package(path)
    assert Lutro.file_match(path) == (FormatMatch.STRUCTURE_MATCH if suffix == '.unregistered' else FormatMatch.FULL_MATCH)
    rom = Lutro(path)
    expected = '00000000|crc' if use_sentinel else f'{crc32(data):08X}|crc'
    assert rom.hashes['libretro_crc'] == expected


@pytest.mark.parametrize(('entry', 'suffix'), (('main.lua', '.love'), ('main.luac', '.lutro')))
def test_lutro_in_zip(entry: str, suffix: str, tmp_path: Path) -> None:
    inner = tmp_path / f'game{suffix}'
    data = _write_package(inner, entry)
    path = tmp_path / 'package.zip'
    with ZipFile(path, 'w') as archive:
        archive.write(inner, inner.name)
    assert FORMAT_REGISTRY.detect_format(path) == [(Lutro, FormatMatch.FULL_MATCH)]
    rom = Lutro(path)
    assert rom.headers[LutroHeader.META.name]['Members'].value == [entry, 'readme.txt']
    assert rom['data'].read() == data
    expected = '00000000|crc' if suffix == '.lutro' else f'{crc32(data):08X}|crc'
    assert rom.hashes['libretro_crc'] == expected


def test_love_libretro_crc_uses_stored_bytes(tmp_path: Path) -> None:
    path = tmp_path / 'game.love'
    data = _write_package(path)
    patch = tmp_path / 'comment.ips'
    patch.write_bytes(b'PATCH' + (len(data) - 1).to_bytes(3, 'big') + b'\x00\x01!EOF')

    rom = Lutro(path, patches=(patch,))
    assert rom['data'].read() == data[:-1] + b'!'
    assert rom.hashes['libretro_crc'] == f'{crc32(data):08X}|crc'


def test_damaged_lutro(tmp_path: Path) -> None:
    path = tmp_path / 'corrupt.lutro'
    path.write_bytes(b'PK\x03\x04' + bytes(32))
    assert Lutro.file_match(path) == FormatMatch.BAD_STRUCTURE
