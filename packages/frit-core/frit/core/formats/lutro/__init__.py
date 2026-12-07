# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for Lutro.'''

from typing import TYPE_CHECKING

lazy from .lutro import Lutro, LutroHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'LutroHeader',
    'Lutro',
)
