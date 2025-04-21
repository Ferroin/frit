# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''File access interface for pyrmtk.

   This provides a high-level interface intended to operate consistently
   with how most emulators would interact with the ROM files.

   Archive and compression support is done in the pyrmtk.file.handler
   sub-package.'''


from __future__ import annotations

from .base import ROMFile, get_romfile
from .exceptions import ROMFileException
from .patch import InvalidPatch, InvalidSource, PatchError

__all__ = (
    'InvalidPatch',
    'InvalidSource',
    'PatchError',
    'ROMFile',
    'ROMFileException',
    'get_romfile',
)
