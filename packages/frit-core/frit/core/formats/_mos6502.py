# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared helpers for heuristic detection of cartridge dumps for 6502-based platforms.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from re import Pattern
    from typing import Final

# Opcodes plausible as the first instruction at a reset vector: SEI,
# CLD, LDX #, LDY #, LDA #, JMP, and JSR.
ENTRY_OPCODES: Final = frozenset({0x78, 0xd8, 0xa2, 0xa0, 0xa9, 0x4c, 0x20})

# 6502 opcodes for zero page stores: STY, STA, and STX.
ZP_STORE: Final = rb'[\x84\x85\x86]'

# 6502 opcodes for absolute stores: STY, STA, and STX.
ABS_STORE: Final = rb'[\x8c\x8d\x8e]'


def read_vector(data: bytes, offset: int) -> int:
    '''Read a little endian 6502 vector at `offset` from the end of `data`.'''
    return data[-offset] | (data[-offset + 1] << 8)


def has_matches(pattern: Pattern[bytes], data: bytes, count: int) -> bool:
    '''Check whether `pattern` matches at least `count` times in `data`, stopping early once it does.'''
    hits = 0

    for _ in pattern.finditer(data):
        hits += 1

        if hits >= count:
            return True

    return False
