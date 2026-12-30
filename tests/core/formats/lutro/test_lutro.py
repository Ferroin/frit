# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Lutro opens .lutro and .love ZIP archives and loads main.lua or main.luac.

   https://github.com/libretro/libretro-lutro/blob/master/lutro.c

RetroArch's database scanner records .lutro packages as 00000000|crc
and uses the stored file's CRC32 for .love packages.

   https://github.com/libretro/RetroArch/blob/master/tasks/task_database.c
'''

from typing import TYPE_CHECKING
lazy from zipfile import ZipFile, ZipInfo

import pytest

from frit.core.formats.lutro.lutro import Lutro, LutroHeader
from frit.core.types.format import FormatMatch
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFile
lazy from frit.core.rom.hash import verify_recorded_hashes
lazy from tests.upstream_ids import check_ids, libretro_crc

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
    expected = '00000000|crc' if use_sentinel else libretro_crc(data)
    assert rom.hashes['libretro_crc'] == expected
    assert rom.hashes['libretro_derived_id'] == '00000000|crc'
    assert not rom.libretro_derived_id_first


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
    expected = '00000000|crc' if suffix == '.lutro' else libretro_crc(data)
    assert rom.hashes['libretro_crc'] == expected


def test_love_libretro_crc_uses_patched_bytes(tmp_path: Path) -> None:
    path = tmp_path / 'game.love'
    data = _write_package(path)
    patch = tmp_path / 'comment.ips'
    patch.write_bytes(b'PATCH' + (len(data) - 1).to_bytes(3, 'big') + b'\x00\x01!EOF')

    rom = Lutro(path, patches=(patch,))
    patched = data[:-1] + b'!'
    assert rom['data'].read() == patched
    check_ids(rom, patched)


@pytest.mark.parametrize('in_zip', (False, True), ids=('already-computed', 'zip-recorded'))
def test_love_libretro_crc_reuses_whole_file_crc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, in_zip: bool) -> None:
    path = tmp_path / 'game.love'
    data = _write_package(path)
    if in_zip:
        path = tmp_path / 'package.zip'
        with ZipFile(path, 'w') as archive:
            archive.writestr('game.love', data)

    rom = Lutro(path)
    if not in_zip:
        assert rom.hashes['crc32'] is not None

    def unexpected_read(_part: ROMFile, _size: int = -1) -> bytes:
        pytest.fail('libretro CRC read ROM bytes despite an available CRC32')

    monkeypatch.setattr(ROMFile, 'read', unexpected_read)
    with verify_recorded_hashes(False):
        check_ids(rom, data)


def test_damaged_lutro(tmp_path: Path) -> None:
    path = tmp_path / 'corrupt.lutro'
    path.write_bytes(b'PK\x03\x04' + bytes(32))
    assert Lutro.file_match(path) == FormatMatch.BAD_STRUCTURE
