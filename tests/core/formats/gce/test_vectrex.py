# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Vectrex startup title records follow the BIOS cartridge header format.

   https://www.chibiakumas.com/6809/vectrex.php
'''

from typing import TYPE_CHECKING, Any, cast
lazy from io import BytesIO

import pytest
lazy import yaml

lazy from frit.core.formats.gce.vectrex import Vectrex, VectrexHeader, _parse_vectrex_game_title
lazy from frit.core.rom.header.exceptions import BadHeader

if TYPE_CHECKING:
    from pathlib import Path

    from tests.core.formats.conftest import HeaderFactory


@pytest.mark.parametrize('lines, expected', (((), ''), ((b'ONE',), 'ONE'), ((b'FIRST', b'SECOND'), 'FIRST SECOND')))
def test_title_lines(lines: tuple[bytes, ...], expected: str, header_factory: HeaderFactory) -> None:
    '''Title rendering MUST join variable-length records and trim surrounding spaces.'''
    fields = frozendict({'Title Data': tuple(map(lambda line: frozendict({'Title Line': line}), lines))})
    assert _parse_vectrex_game_title(header_factory(fields)) == expected


def test_variable_header() -> None:
    '''The BIOS signature, music pointer, title coordinates, and terminators MUST parse together.'''
    raw = b'g GCE 2026\x80\x12\x34\xf8\x50\x00\x00HELLO\x80\0'
    header = VectrexHeader(BytesIO(raw))
    assert header['Game Title'].value == 'HELLO'
    assert header['Startup Music Address'].value == 0x1234


def test_variable_header_minimum() -> None:
    '''The Vectrex header MUST enforce its declared 19-byte minimum.'''
    prefix = b'g GCE\x80\x12\x34\xf8\x50\x00\x00'
    raw = prefix + b'TITLE\x80\0'
    assert len(raw) == VectrexHeader.META.min_size == 19
    assert VectrexHeader(BytesIO(raw))['Game Title'].value == 'TITLE'
    with pytest.raises(BadHeader, match='too short'):
        VectrexHeader(BytesIO(prefix + b'TEST\x80\0'))


@pytest.mark.parametrize('size, expected', (
    (1, True),
    (3671, True),
    (8 * 1024, True),
    (12 * 1024, True),
    (16 * 1024, True),
    (16 * 1024 + 1, False),
))
def test_cartridge_size_limit(size: int, expected: bool) -> None:
    '''Vectrex cartridge dumps MUST have no lower size limit and an upper limit of 16 KiB.'''
    assert (size in Vectrex.META.file_size) is expected


def test_yaml_title_lines(tmp_path: Path) -> None:
    '''Serializing a Vectrex ROM MUST include each title line entry of the header.'''
    raw = b'g GCE 2026\x80\x12\x34\xf8\x50\x00\x00HELLO\x80\xf8\x50\xf0\x00WORLD\x80\0'
    path = tmp_path / 'game.vec'
    path.write_bytes(raw.ljust(0x400, b'\0'))
    rom = Vectrex(path)
    header = cast(dict[str, Any], yaml.safe_load(rom.yaml))['headers'][VectrexHeader.META.name]
    title = header['fields']['Title Data']
    assert title == [
        {'Line Height': 248, 'Line Width': 80, 'Line Position Y': 0, 'Line Position X': 0, 'Title Line': '0x' + b'HELLO'.hex()},
        {'Line Height': 248, 'Line Width': 80, 'Line Position Y': -16, 'Line Position X': 0, 'Title Line': '0x' + b'WORLD'.hex()},
    ]
    assert header['data']['Game Title']['value'] == 'HELLO WORLD'
