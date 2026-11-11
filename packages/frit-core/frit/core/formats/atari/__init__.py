# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Atari ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

from .a2600 import Atari2600
from .a5200 import Atari5200
from .a7800 import A78Header, Atari7800
from .lynx import ATARI_LYNX, AtariLynxHeadered, AtariLynxHeaderless, LNXHeader

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'Atari2600',
    'Atari5200',
    'Atari7800',
    'A78Header',
    'ATARI_LYNX',
    'AtariLynxHeadered',
    'AtariLynxHeaderless',
    'LNXHeader',
)
