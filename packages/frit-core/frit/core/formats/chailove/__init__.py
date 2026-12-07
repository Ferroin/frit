# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for ChaiLove.'''

from typing import TYPE_CHECKING

lazy from .chailove import ChaiLove, ChaiLoveHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'ChaiLoveHeader',
    'ChaiLove',
)
