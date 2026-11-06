# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''File name parsing logic for frit.'''

__lazy_modules__: Final = (
    'frit.file.naming._base',
    'typing',
)

from typing import Final

from . import nointro, redump, tosec
from ._base import _REGISTRY as REGISTRY

__all__: Final = (
    'REGISTRY',
    'nointro',
    'redump',
    'tosec',
)
