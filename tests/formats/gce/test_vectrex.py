# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Vectrex startup title records follow the BIOS cartridge header format.

   https://www.chibiakumas.com/6809/vectrex.php
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.formats.gce.vectrex',
    'frit.types.frozen',
    'io',
    'pytest',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.formats.gce.vectrex import Vectrex, VectrexHeader, _parse_vectrex_game_title
from frit.types.frozen import frozendict

if TYPE_CHECKING:
    from typing import Final

    from tests.formats.conftest import HeaderFactory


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
