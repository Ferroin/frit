# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for VM Labs platforms.'''

from typing import TYPE_CHECKING

lazy from .nuon import (
    VM_LABS_NUON,
    VMLabsNUONBLES,
    VMLabsNUONBLESHeader,
    VMLabsNUONCOFF,
    VMLabsNUONCOFFHeader,
    VMLabsNUONROMDisk,
    VMLabsNUONROMDiskHeader,
)

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'VM_LABS_NUON',
    'VMLabsNUONBLES',
    'VMLabsNUONBLESHeader',
    'VMLabsNUONCOFF',
    'VMLabsNUONCOFFHeader',
    'VMLabsNUONROMDisk',
    'VMLabsNUONROMDiskHeader',
)
