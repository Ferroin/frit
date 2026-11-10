# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Version information for frit.

   VERSION is a user-friendly version string equivalent to frit.core.__version__.

   COMPAT is a tuple of major, minor, and patch release versions. Code
   looking to check for API compatibility should parse this instead
   of VERSION.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

VERSION: Final = '0.0.1'
COMPAT: Final = (0, 0, 1)

__all__: Final = (
    'COMPAT',
    'VERSION',
)
