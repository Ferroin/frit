# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.rom.flat.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.file',
    'frit.formats.nintendo.gameboy',
    'frit.formats.sega.sms',
    'frit.rom.flat',
    'frit.types.format',
    'pytest',
    'shutil',
    'typing',
)

from shutil import copyfile
from typing import TYPE_CHECKING

import pytest

from frit.file import open_file
from frit.formats.nintendo.gameboy import GameBoyColor
from frit.formats.sega.sms import MasterSystem
from frit.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final

    from frit.rom.flat import FlatROM


@pytest.mark.parametrize('cls, name, expected', (
    (GameBoyColor, '240p.sms', FormatMatch.BAD_STRUCTURE),
    (MasterSystem, 'short.sms', FormatMatch.INVALID),
    (MasterSystem, '240p.sms', FormatMatch.FULL_MATCH),
))
def test_match_preserves_position(
    cls: type[FlatROM], name: str, expected: FormatMatch, get_test_data: Callable[[str], Path], tmp_path: Path,
) -> None:
    '''Format matching MUST restore the caller's file position whatever the result.'''
    path = tmp_path / name

    if name == 'short.sms':
        path.write_bytes(b'\0' * 1000)
    else:
        copyfile(get_test_data(name), path)

    info = open_file(path)
    info.file.seek(5)
    assert cls._match_format(info) == expected
    assert info.file.tell() == 5
