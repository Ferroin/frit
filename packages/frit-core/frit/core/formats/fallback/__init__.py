# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback format classes for file formats shared by ROM formats for several platforms.'''

from typing import TYPE_CHECKING

from .disc import GenericCCD, GenericCHD, GenericCUE, GenericISO9660, GenericMDS, GenericUDF

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'GenericCHD',
    'GenericCUE',
    'GenericCCD',
    'GenericMDS',
    'GenericISO9660',
    'GenericUDF',
)
