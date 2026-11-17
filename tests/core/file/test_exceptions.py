# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the ROM file exception contract.'''


lazy import pytest

lazy from frit.core.file.exceptions import ROMFileException
lazy from frit.core.types.exceptions import FRITException


def test_rom_file_exception() -> None:
    with pytest.raises(FRITException, match='Invalid ROM file'):
        raise ROMFileException('Invalid ROM file')
