# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''LowRes NX source and cartridge ROM entries.

   https://lowresnx.inutilis.com/docs/manual.html
   https://github.com/timoinutilis/lowres-nx/blob/master/core/datamanager/data_manager.c
'''

from typing import TYPE_CHECKING

import pytest

from frit.core.formats.lowresnx.lowresnx import LowResNX, LowResNXHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


def test_lowres_nx_metadata(tmp_path: Path) -> None:
    path = tmp_path / 'program.nx'
    code = b"\xef\xbb\xbf'TITLE: Sample\r\n'AUTHOR: Example\r\nPRINT 42\r\n#1:PALETTE\r\n0 a\r\n#15:SOUND\r\nB0\r\n"
    path.write_bytes(code)
    assert FORMAT_REGISTRY.detect_format(path) == [(LowResNX, FormatMatch.FULL_MATCH)]
    rom = LowResNX(path)
    check_ids(rom, code)
    header = rom.headers[LowResNXHeader.META.name]
    assert header['Title'].value == 'Sample'
    assert header['Author'].value == 'Example'
    assert header['ROM Entries'].value == [1, 15]
    assert rom['data'].read() == code


@pytest.mark.parametrize(('data', 'suffix', 'result'), (
    (b'PRINT 42\n', '.nx', FormatMatch.FULL_MATCH),
    (b'PRINT 42\n', '.bas', FormatMatch.NO_MATCH),
    (b'GAMEPAD: enabled\nSPRITE: icon\nCELL: value\nTOUCHSCREEN: disabled\n', '.yaml', FormatMatch.NO_MATCH),
    (b'SPRITE config\nCELL display\n', '.txt', FormatMatch.NO_MATCH),
    (b'#0:Empty\n', '.dat', FormatMatch.NO_MATCH),
    (b'BG SCROLL 0,0 TO 19,15 STEP -1,0\n', '.bas', FormatMatch.STRUCTURE_MATCH),
    (b'GAMEPAD 1\n', '.bas', FormatMatch.STRUCTURE_MATCH),
    (b'#0:Data\n12\n34', '.dat', FormatMatch.STRUCTURE_MATCH),
    (b'An ordinary text file.\n', '.nx', FormatMatch.BAD_STRUCTURE),
    (b'PRINT 42\n#x:invalid\n00', '.nx', FormatMatch.BAD_STRUCTURE),
    (b'PRINT 42\n#15:One\nAB\n#15:Duplicate\n12', '.nx', FormatMatch.BAD_STRUCTURE),
    (b'#16:Outside range\n12', '.nx', FormatMatch.BAD_STRUCTURE),
    (b'#0:Bad data\nTHIS IS NOT HEX', '.nx', FormatMatch.BAD_STRUCTURE),
    (b'#0:Odd nibble\n1', '.nx', FormatMatch.BAD_STRUCTURE),
    (b'#0:Over 32 KiB\n' + b'AB' * 32769, '.nx', FormatMatch.BAD_STRUCTURE),
    (b'PRINT 42\n\x00', '.nx', FormatMatch.BAD_STRUCTURE),
))
def test_lowres_nx_structure(data: bytes, suffix: str, result: FormatMatch, tmp_path: Path) -> None:
    path = tmp_path / f'file{suffix}'
    path.write_bytes(data)
    assert LowResNX.file_match(path) == result
