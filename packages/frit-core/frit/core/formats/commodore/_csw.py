# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Detection of the Commodore ROM tape encoding in CSW pulse streams.

   The ROM tape routines of Commodore 8-bit computers follow the tape decoder
   of VICE. A pilot of short pulses precedes each block, whose bytes each
   start with a long and a medium pulse, followed by 8 bits, least
   significant first, and an odd parity bit. A short pulse followed by a
   medium one is a 0 bit, and a medium pulse followed by a short one is a 1
   bit, with long pulses read as medium ones. Every block starts with a
   synchronization countdown of 9 bytes, from $89 down to $81 for the first
   copy of the block and from $09 down to $01 for the second.

   The pulses are measured over whole square waves, while CSW pulse streams
   hold half-waves, so pairs of half-waves are read as pulses. The C64,
   VIC-20, and PET ROM routines share the pulse lengths of the C64, which
   are checked against the clock rates of both the C64 and the VIC-20, while
   the C16 and Plus/4 ROM routines use pulses about twice as long.'''

import re

from dataclasses import dataclass
from functools import reduce
from operator import xor
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final


@dataclass(frozen=True, slots=True)
class Timing:
    '''Pulse lengths of a family of ROM tape routines, in cycles of their tape timers, from VICE.'''
    #: Name of the machines using the pulse lengths.
    name: str
    #: Clock rates in Hz of the tape timers of the machines.
    clock_rates: tuple[int, ...]
    short: tuple[int, int]
    medium: tuple[int, int]
    long: tuple[int, int]

    def symbol(self: Timing, cycles: float) -> str:
        '''Return `S`, `M`, or `L` for a pulse of `cycles` cycles that is short, medium, or long, or `-` otherwise.'''
        for symbol, (low, high) in (('S', self.short), ('M', self.medium), ('L', self.long)):
            if low <= cycles <= high:
                return symbol
        return '-'


#: Pulse lengths of the supported ROM tape routines.
TIMINGS: Final = (
    Timing('C64 / VIC-20 / PET', (985248, 1108405), (288, 432), (440, 584), (592, 800)),
    Timing('C16 / Plus/4', (886724,), (288, 528), (560, 1056), (1200, 2112)),
)

#: Shortest pilot accepted by VICE.
_PILOT: Final = 32

#: Number of bytes in a synchronization countdown.
_COUNTDOWN: Final = 9

#: A pilot followed by a synchronization countdown, as pulse symbols. Pilots are only matched from their start, so
#: that runs of short pulses are scanned once.
_SYNC: Final = re.compile(f'(?<!S)S{{{_PILOT},}}((?:LM(?:S[ML]|[ML]S){{9}}){{{_COUNTDOWN}}})')


def _byte(symbols: str) -> int | None:
    '''Decode the symbols of one byte after its marker, or return None if its parity bit is wrong.'''
    bits = [int(symbols[index] != 'S') for index in range(0, 18, 2)]
    if bits[8] != 1 ^ reduce(xor, bits[:8]):
        return None
    return sum(bit << index for index, bit in enumerate(bits[:8]))


def _countdown(symbols: str) -> bool:
    '''Check that the symbols of 9 bytes hold a synchronization countdown.'''
    copy: int | None = None
    for index in range(_COUNTDOWN):
        value = _byte(symbols[index * 20 + 2:index * 20 + 20])
        if value is None:
            return False
        if copy is None:
            copy = value & 0x80
        if value != copy | (_COUNTDOWN - index):
            return False
    return True


def find_rom_tape(half_waves: Sequence[int], sample_rate: int) -> str | None:
    '''Return the name of the machines whose ROM tape routines recorded a block in a CSW pulse stream, or None.'''
    for timing in TIMINGS:
        for clock_rate in timing.clock_rates:
            scale = clock_rate / sample_rate
            symbols: dict[int, str] = {}
            for start in (0, 1):
                pulses = (half_waves[index] + half_waves[index + 1] for index in range(start, len(half_waves) - 1, 2))
                text = ''.join(
                    symbols.get(pulse) or symbols.setdefault(pulse, timing.symbol(pulse * scale)) for pulse in pulses
                )
                if any(_countdown(match[1]) for match in _SYNC.finditer(text)):
                    return timing.name
    return None
