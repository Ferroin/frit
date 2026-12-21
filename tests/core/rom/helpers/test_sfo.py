# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for PARAM.SFO reading and writing.'''

import struct

import pytest

from frit.core.rom.helpers.sfo import build_sfo, parse_sfo
from tests.core.formats.sony.psp_builder import SFO_ENTRIES, sfo


def test_sfo() -> None:
    values = parse_sfo(sfo())
    assert values == {key: (int.from_bytes(value, 'little') if kind == 0x0404 else
                            value[:-1].decode() if kind == 0x0204 else value) for key, kind, value in SFO_ENTRIES}
    assert parse_sfo(sfo(())) == {}


@pytest.mark.parametrize('data', (
    b'', b'\0PSF' + bytes(16), sfo()[:19],
    sfo((('KEY', 0x0204, b'no terminator'),)), sfo((('KEY', 0x0404, b'\0'),)),
    sfo((('KEY', 0x9999, b'\0'),)), sfo((('KEY', 0x0004, b''), ('KEY', 0x0004, b''))),
    sfo((('KEY', 0x0204, b'\xff\0'),)), sfo((('', 0x0004, b''),)),
))
def test_bad_sfo(data: bytes) -> None:
    with pytest.raises(ValueError):
        parse_sfo(data)


@pytest.mark.parametrize('offset,value', (
    (8, 0), (12, 0xffff), (16, 0xffff), (0x14, 0xffff), (0x18, 0xffff), (0x1c, 0xffff), (0x20, 0xffff),
))
def test_bad_sfo_offsets(offset: int, value: int) -> None:
    data = bytearray(sfo())
    struct.pack_into('<I', data, offset, value)
    with pytest.raises(ValueError):
        parse_sfo(bytes(data))


def test_build_sfo() -> None:
    encoded = build_sfo({'CATEGORY': 'ME', 'DISC_ID': 'SLUS00000', 'PARENTAL_LEVEL': 1})
    assert parse_sfo(encoded) == {'CATEGORY': 'ME', 'DISC_ID': 'SLUS00000', 'PARENTAL_LEVEL': 1}
