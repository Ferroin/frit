# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the ROM file exception contract.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.exceptions',
    'frit.core.types.exceptions',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.file.exceptions import ROMFileException
from frit.core.types.exceptions import FRITException

if TYPE_CHECKING:
    from typing import Final


def test_rom_file_exception() -> None:
    with pytest.raises(FRITException, match='Invalid ROM file'):
        raise ROMFileException('Invalid ROM file')
