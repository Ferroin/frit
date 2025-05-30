# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format handling for pyrmtk.

   Most users will want to interact with this module through the REGISTRY
   object, which is a pyrmtk.types.format.AutodetectionRegistry that
   has all recognized formats registered to it by default.'''

from __future__ import annotations

from . import atari, gce, nintendo, sega
from .registry import REGISTRY

__all__ = (
    'atari',
    'gce',
    'nintendo',
    'sega',
    'REGISTRY',
)
