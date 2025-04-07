# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''File access interface for pyrmtk.

   This provides a high-level interface intended to operate consistently
   with how most emulators would interact with the ROM files.

   Archive handling is done via libarchive, and thus includes support
   the three major archive formats typically used with ROMs and emulators
   (ZIP, 7-ZIP, and RAR).'''


from __future__ import annotations

from .base import ROMFile
from .exceptions import ROMFileException

__all__ = (
    'ROMFileException',
    'ROMFile',
)
