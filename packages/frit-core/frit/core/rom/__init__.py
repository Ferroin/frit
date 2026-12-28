# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM data types for frit.'''

from typing import Final

lazy from .base import AuxiliaryFile, AuxiliaryRole, CanonicalData, CanonicalFile

__all__: Final = (
    'AuxiliaryFile',
    'AuxiliaryRole',
    'CanonicalData',
    'CanonicalFile',
)
