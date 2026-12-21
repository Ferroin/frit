# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Format classes for IBM ROMs.'''

from typing import TYPE_CHECKING

lazy from .pc import QCOW, QCOW2, VHD, PCExtendedDSK, PCMFMDisk, PCStandardDSK, PCTeleDisk, RawFloppy, RawHardDisk
lazy from .pcjr import PCjrCartridge

if TYPE_CHECKING:
    from typing import Final

__all__: Final = ('PCExtendedDSK', 'PCMFMDisk', 'PCStandardDSK', 'PCTeleDisk', 'PCjrCartridge', 'QCOW', 'QCOW2', 'RawFloppy', 'RawHardDisk', 'VHD')
