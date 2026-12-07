# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for CHIP-8 / S-CHIP / XO-CHIP.'''

from typing import TYPE_CHECKING

lazy from .chip8 import CHIP8

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'CHIP8',
)
