# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for 3DO ROMs.'''

from typing import TYPE_CHECKING

from .threedo import THREEDO, ThreeDOCCD, ThreeDOCHD, ThreeDOCUE, ThreeDODisc, ThreeDOMDS, ThreeDOISO

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'THREEDO',
    'ThreeDOCHD',
    'ThreeDOCUE',
    'ThreeDOCCD',
    'ThreeDOMDS',
    'ThreeDODisc',
    'ThreeDOISO',
)
