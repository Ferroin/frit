# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Pulse data of raw Commodore tape images in TAP format.

   TAP images follow the TAP chapter of the VICE file formats specification
   and the TAP reader of VICE. A 20-byte header holding the `C64-TAPE-RAW` or
   `C16-TAPE-RAW` signature, the version, the platform, the video standard, a
   reserved byte, and the 32-bit little-endian size of the pulse data is
   followed by the pulse data. Each byte of the pulse data is the length of a
   pulse in units of 8 cycles of the tape timer clock of the platform. In
   version 0, a 0 byte stands for a pulse longer than 255 units. From version
   1 on, a 0 byte is followed by the exact length of the pulse in cycles as a
   24-bit little-endian value. Version 2, used for C16 and Plus/4 tapes, stores
   half-waves rather than whole pulses in the same way.

   As in VICE, the pulse data runs to the end of the image whatever size the
   header gives.'''

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

#: Size of the header of TAP images.
HEADER_SIZE: Final = 0x14

#: Smallest amount of pulse data accepted by VICE.
MINIMUM_DATA: Final = 3

#: Highest known version.
LATEST_VERSION: Final = 2

#: Names of the platforms in the header.
PLATFORMS: Final = ('C64', 'VIC-20', 'C16 / Plus/4', 'PET', 'CBM-II C5x0', 'CBM-II C6x0 / C7x0')

#: Names of the video standards in the header.
VIDEO_STANDARDS: Final = ('PAL', 'NTSC', 'Old NTSC', 'PAL-N')

#: Tape timer clock rates in Hz of each platform and video standard, from VICE.
CLOCK_RATES: Final = frozendict({
    (0, 0): 985248,
    (0, 1): 1022730,
    (0, 2): 1022730,
    (0, 3): 1023440,
    (1, 0): 1108405,
    (1, 1): 1022727,
    (2, 0): 886724,
    (2, 1): 894886,
    (3, 0): 1000000,
    (3, 1): 1000000,
    (4, 0): 985248,
    (4, 1): 1022730,
    (5, 0): 2000000,
    (5, 1): 2000000,
})

#: Number of cycles in each unit of a pulse length byte.
_UNIT: Final = 8

#: Length in cycles assumed for the overflow pulses of version 0.
_OVERFLOW: Final = 0x100 * _UNIT

#: Size of the exact pulse lengths following 0 bytes from version 1 on.
_LONG_SIZE: Final = 3


def name(names: tuple[str, ...], value: int) -> str:
    '''Return the name of a platform or video standard, or the value if it is unknown.'''
    return names[value] if value < len(names) else f'Unknown ({value})'


def pulses(data: bytes, version: int) -> tuple[int, int]:
    '''Return the number of pulses or half-waves in pulse data and their total length in cycles.

       An exact pulse length cut off by the end of the data is ignored.'''
    if not version:
        return len(data), sum(data) * _UNIT + data.count(0) * _OVERFLOW
    count = cycles = position = 0
    while (zero := data.find(0, position)) != -1:
        count += zero - position
        cycles += sum(data[position:zero]) * _UNIT
        exact = data[zero + 1:zero + 1 + _LONG_SIZE]
        position = zero + 1 + _LONG_SIZE
        if len(exact) == _LONG_SIZE:
            count += 1
            cycles += int.from_bytes(exact, 'little')
    tail = data[position:]
    return count + len(tail), cycles + sum(tail) * _UNIT
