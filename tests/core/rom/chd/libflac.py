# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Detection of the system libFLAC for tests that need it.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.chd._flac_libflac',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.rom.chd._flac_libflac import load

if TYPE_CHECKING:
    from typing import Final


def _available() -> bool:
    try:
        load()
    except OSError:
        return False
    return True


LIBFLAC_AVAILABLE: Final = _available()

# Skips tests that use the real libFLAC when it cannot be found on the system.
requires_libflac: Final = pytest.mark.skipif(not LIBFLAC_AVAILABLE, reason='libFLAC not found on this system')
