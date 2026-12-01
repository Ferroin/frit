# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''GW simulator archive structure and entry point.

   https://github.com/libretro/gw-libretro/blob/master/gwrom/gwrom.c
   https://github.com/libretro/gw-libretro/blob/master/gwlua/gwlua.c
'''

from typing import TYPE_CHECKING
lazy from bz2 import compress
lazy from hashlib import shake_256
lazy from io import BytesIO

import pytest

from frit.core.file import SharedFileView, open_file
from frit.core.formats.madrigal.mgw import MGW, MGWHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy import frit.core.formats.madrigal.mgw as mgw

lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.header.exceptions import BadHeader

if TYPE_CHECKING:
    from pathlib import Path


def _entry(name: bytes, data: bytes) -> bytes:
    block = bytearray(512)
    block[:len(name)] = name
    block[0x7c:0x88] = f'{len(data):011o}'.encode() + b'\0'
    return bytes(block) + data + bytes(-len(data) % 512)


@pytest.mark.parametrize('compressed', (False, True))
def test_mgw(compressed: bool, tmp_path: Path) -> None:
    # Stock GW bundles use TAR v7 with the header checksum unset.
    archive = _entry(b'main.bs', b'script') + _entry(b'image.rle', b'graphics') + bytes(1024)
    data = compress(archive) if compressed else archive
    path = tmp_path / 'game.mgw'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(MGW, FormatMatch.FULL_MATCH)]
    rom = MGW(path)
    check_ids(rom, data)
    assert rom.headers[MGWHeader.META.name]['Members'].value == ['main.bs', 'image.rle']
    assert rom['data'].read() == data

    renamed = tmp_path / 'game.dat'
    renamed.write_bytes(data)
    assert MGW.file_match(renamed) == FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize('failure', ('missing', 'empty', 'length', 'name', 'too-short', 'alignment', 'trailer', 'bz2'))
def test_invalid_mgw(failure: str, tmp_path: Path) -> None:
    archive = _entry(b'main.bs', b'script') + bytes(1024)
    match failure:
        case 'missing':
            data = _entry(b'info.txt', b'other') + bytes(1024)
        case 'empty':
            data = _entry(b'main.bs', b'') + bytes(1024)
        case 'length':
            data = archive[:0x7c] + b'X' + archive[0x7d:]
        case 'name':
            data = archive[:5] + b'\x1f' + archive[6:]
        case 'too-short':
            data = archive[:-1024]
        case 'alignment':
            data = archive[:-1]
        case 'trailer':
            data = archive[:-1] + b'\x01'
        case _:
            data = b'BZh9' + bytes(12)
    path = tmp_path / 'bad.mgw'
    path.write_bytes(data)
    assert MGW.file_match(path) == FormatMatch.BAD_STRUCTURE



@pytest.mark.parametrize('compressed', (False, True))
def test_mgw_size_limit(compressed: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _entry(b'main.bs', b'script') + bytes(1024)
    data = compress(archive) if compressed else archive
    monkeypatch.setattr(mgw, '_LIMIT', 1024)
    with pytest.raises(BadHeader):
        MGWHeader(BytesIO(data))


def test_unrelated_bzip2_probe_bounds_input(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / 'unrelated.dat'
    path.write_bytes(compress(shake_256(b'MGW probe').digest(2 * 1024 * 1024)))
    read = SharedFileView.read
    bytes_read = 0

    def count_read(view: SharedFileView, size: int = -1) -> bytes:
        nonlocal bytes_read
        data = read(view, size)
        bytes_read += len(data)
        return data

    with open_file(path) as info:
        monkeypatch.setattr(SharedFileView, 'read', count_read)
        assert MGW.file_match(info) == FormatMatch.NO_MATCH
        assert 0 < bytes_read <= 1024 * 1024
