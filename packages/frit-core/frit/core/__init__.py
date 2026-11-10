# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''frit: Ferroin's ROM Inspection Tool

   A package to supplement existing ROM managers.

   This package is the core library, distributed as `frit-core`. The
   command-line interface is distributed separately as `frit-cli`,
   which provides the frit.cli package in the same namespace.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.version',
    'sys',
    'typing',
)

import sys

from typing import TYPE_CHECKING

if not sys.version_info >= (3, 14):
    raise RuntimeError('frit requires Python 3.14 or newer.')

from . import file, formats
from .version import VERSION as __version__

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'file',
    'formats',
    '__version__',
)
