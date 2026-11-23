# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats used by BizHawk.'''

from typing import Final

lazy from . import multidisk
lazy from .multidisk import BizHawkMultiDiskBundle

__all__: Final = ('BizHawkMultiDiskBundle', 'multidisk')
