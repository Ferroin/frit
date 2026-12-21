# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the shared 6502 cartridge heuristics.'''

import re

from frit.core.rom.heuristics.mos6502 import ABS_STORE, ENTRY_OPCODES, ZP_STORE, has_matches, read_vector


def test_read_vector() -> None:
    '''Vectors MUST be read as little-endian words counted from the end of the data.'''
    data = bytes(8) + b'\x00\xf0\x34\x12'
    assert read_vector(data, 2) == 0x1234
    assert read_vector(data, 4) == 0xf000


def test_has_matches() -> None:
    '''Matching MUST require at least the given number of matches.'''
    pattern = re.compile(ZP_STORE + rb'.')
    data = b'\x84\x10\x85\x20\x86\x30'
    assert has_matches(pattern, data, 3)
    assert not has_matches(pattern, data, 4)
    assert has_matches(re.compile(ABS_STORE), b'\x8d', 1)
    assert 0x78 in ENTRY_OPCODES
