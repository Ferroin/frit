# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format handling for pyrmtk.

   Most users will want to use the REGISTRY object to do format lookups
   instead of directly interacting with the format modules themselves.'''

from __future__ import annotations

from . import atari, gce, nintendo, sega
from ..registry import FORMAT_REGISTRY as REGISTRY

__all__ = (
    'REGISTRY',
    'atari',
    'gce',
    'nintendo',
    'sega',
)
