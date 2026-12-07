# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for Handheld electronic games.'''

from typing import TYPE_CHECKING

lazy from .mgw import MGW, MGWHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'MGWHeader',
    'MGW',
)
