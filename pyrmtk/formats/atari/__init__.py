# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for Atari ROMs.'''

from __future__ import annotations

from typing import Final

from .a2600 import Atari2600
from .a5200 import Atari5200
from .a7800 import A78Header, Atari7800

_formats: Final = frozenset({
    Atari2600,
    Atari5200,
    Atari7800,
})

__all__ = (
    'Atari2600',
    'Atari5200',
    'Atari7800',
    'A78Header',
)
