# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''PyRMTK: The Advanced ROM Management Tool Kit

   A set of tools for managing all of your ROM files.'''

from __future__ import annotations

import sys

if not sys.version_info >= (3, 12):
    raise RuntimeError('PyRMTK requires Python 3.12 or newer.')

from . import file, formats
from .version import VERSION as __version__

__all__ = (
    'file',
    'formats',
    '__version__',
)
