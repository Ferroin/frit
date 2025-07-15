# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format handling for pyrmtk.

   Most users will want to use the pyrmtk.rom.registry module to do
   format lookups instead of interacting directly with pyrmtk.formats.'''

from __future__ import annotations

from . import atari, gce, nintendo, sega

__all__ = (
    'atari',
    'gce',
    'nintendo',
    'sega',
)
