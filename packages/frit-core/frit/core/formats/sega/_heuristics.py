# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared helpers for heuristic detection of Z80-based Sega cartridge dumps.

   The SG-1000, the SC-3000, and the Master System share their
   processor, the place their cartridges are mapped at, and the ports
   of their video and sound hardware, so dumps for them look alike.
   They are told apart here by traits of programs written for the
   Master System, which has a different video mode, more RAM, and
   hardware for paging memory that the older systems lack.

   The opcodes, patterns, and limits used here were chosen by examining
   dumps of commercial cartridges. They are not documented properties
   of any of the formats, and both false positives and false negatives
   are possible.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'itertools',
    're',
    'typing',
)

import re

from itertools import islice
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

# The part of a dump that is inspected. Cartridges without paging
# hardware cannot be larger than this, and the code that sets up the
# hardware is within it for those that have paging hardware.
SCAN_SIZE: Final = 0xc000

# Minimum number of Master System traits for a dump to be considered a
# Master System program. Dumps with fewer traits, but more than none,
# are too ambiguous to assign to either kind of system.
MIN_SMS_TRAITS: Final = 2

# Opcodes plausible as the first instruction at the reset address,
# which is the start of the dump: DI, the prefix of IM, LD SP, JP, JR,
# and LD BC.
_ENTRY_OPCODES: Final = frozenset({b'\xf3', b'\xed', b'\x31', b'\xc3', b'\x18', b'\x01'})

# Accesses to the data ($BE) and control ($BF) ports of the VDP, either
# through IN and OUT with an immediate port, or by loading the port
# into C for the instructions that take it from there.
_VDP_ACCESS: Final = re.compile(rb'[\xd3\xdb][\xbe\xbf]|\x0e[\xbe\xbf]')

# Minimum number of VDP port accesses needed for a match.
_MIN_VDP_HITS: Final = 8

# Bytes with bit 2 set, which enables mode 4 in VDP register 0.
_MODE_4: Final = b'[' + b''.join(map(lambda x: re.escape(bytes((x,))), filter(lambda x: x & 0x04, range(0x100)))) + b']'

# Traits of Master System programs, as pairs of a pattern and the
# minimum number of matches needed for the trait to be present.
_SMS_TRAITS: Final = (
    # Stores of A or HL to the paging registers at $FFFC-$FFFF.
    (re.compile(rb'[\x22\x32][\xfc-\xff]\xff'), 2),
    # Writes to the memory control ($3E) and I/O control ($3F) ports.
    (re.compile(rb'\xd3[\x3e\x3f]'), 2),
    # Immediate writes to the VDP control port that select one of the
    # registers 8 to 10 or the color RAM, which only exist in mode 4.
    (re.compile(rb'\x3e[\x88-\x8a\xc0]\xd3\xbf'), 1),
    # Tables of VDP register values paired with register numbers that
    # enable mode 4 or that include the registers 8 to 10.
    (re.compile(_MODE_4 + rb'\x80.\x81.\x82.\x83|.\x88.\x89.\x8a', re.DOTALL), 1),
    # LD SP with an address at the top of the 8 KiB of RAM ($DFF0-$E000).
    (re.compile(rb'\x31(?:[\xf0-\xff]\xdf|\x00\xe0)'), 1),
)


def _has_matches(pattern: re.Pattern[bytes], data: bytes, count: int) -> bool:
    '''Check whether `pattern` matches at least `count` times in `data`, stopping early once it does.'''
    return len(tuple(islice(pattern.finditer(data), count))) == count


def looks_like_sega_z80(data: bytes) -> bool:
    '''Heuristically check whether data looks like a program for a Z80-based Sega system.

       This checks that the data starts with a plausible first
       instruction, and that the code accesses the ports of the VDP.'''
    return data[:1] in _ENTRY_OPCODES and _has_matches(_VDP_ACCESS, data, _MIN_VDP_HITS)


def count_sms_traits(data: bytes) -> int:
    '''Count the traits of Master System programs that are present in data.'''
    return sum(map(lambda x: _has_matches(x[0], data, x[1]), _SMS_TRAITS))
