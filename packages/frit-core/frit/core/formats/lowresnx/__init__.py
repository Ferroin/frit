# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for LowRes NX.'''

from typing import TYPE_CHECKING

lazy from .lowresnx import LowResNX, LowResNXHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'LowResNXHeader',
    'LowResNX',
)
