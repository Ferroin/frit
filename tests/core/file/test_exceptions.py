# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the ROM file exception contract.'''


lazy import pytest

lazy from frit.core.file.exceptions import ROMFileException
lazy from frit.core.types.exceptions import FRITException


def test_rom_file_exception() -> None:
    with pytest.raises(FRITException, match='Invalid ROM file'):
        raise ROMFileException('Invalid ROM file')


def test_format_errors_are_frit_and_value_errors() -> None:
    '''Format errors remain catchable as ValueError and enter FRIT's common error handling.'''
    from frit.core.rom.helpers.executable.elf import InvalidELF
    from frit.core.rom.helpers.riff import NotRIFF
    from frit.core.rom.optical.chd.content import CHDParentError
    from frit.core.rom.optical.gcwii import DiscImageError
    from frit.core.rom.optical.rvz import RVZError
    from frit.core.types.exceptions import FRITException

    for error in (NotRIFF, InvalidELF, DiscImageError, RVZError, CHDParentError):
        assert issubclass(error, FRITException) and issubclass(error, ValueError)
