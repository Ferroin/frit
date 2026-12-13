# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Timex cartridge fixtures based on the libspectrum DCK layout.'''

from typing import TYPE_CHECKING

import pytest

from frit.core.registry import FORMAT_REGISTRY
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids

if TYPE_CHECKING:
    from pathlib import Path


def test_dck_reports_banks_and_page_types(tmp_path: Path) -> None:
    path = tmp_path / 'example.dck'
    descriptors = b'\0\x02\x01' + bytes(6)
    exrom = b'\xfe\x03' + bytes(7)
    data = descriptors + bytes(8192) + exrom + bytes(8192)
    path.write_bytes(data)
    fmt = FORMAT_REGISTRY.formats['timex-ts2068-dck']
    assert FORMAT_REGISTRY.match(fmt, path) == FormatMatch.HEURISTIC_MATCH
    rom = fmt(path)
    check_ids(rom, data)
    assert rom.info['banks'] == [
        {'type': 'DOCK', 'pages': ('ROM', 'Empty RAM', *('Absent',) * 6)},
        {'type': 'EXROM', 'pages': ('RAM', *('Absent',) * 7)},
    ]


@pytest.mark.parametrize('data', (
    b'\x01' + bytes(8),
    b'\0\x04' + bytes(7),
    b'\xff\x02' + bytes(7 + 8191),
    bytes(10),
))
def test_dck_rejects_invalid_bank_records(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / 'example.dck'
    path.write_bytes(data)
    fmt = FORMAT_REGISTRY.formats['timex-ts2068-dck']
    assert FORMAT_REGISTRY.match(fmt, path) == FormatMatch.BAD_STRUCTURE
