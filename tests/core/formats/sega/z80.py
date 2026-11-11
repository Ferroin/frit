# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Builders for synthetic dumps of Z80-based Sega cartridges.

   The code in them follows the hardware documentation of SMS Power:

   - the Z80 starts execution at $0000, where cartridges are mapped:
     https://www.smspower.org/Development/Mappers
   - the VDP data port is $BE and its control port is $BF, the memory control port is $3E, and the I/O control port is $3F:
     https://www.smspower.org/Development/Port3E
     https://www.smspower.org/Development/Port3F
   - a write of $80 plus a register number to the VDP control port after a value sets that register, a write of $C0
     after an address selects the color RAM, and the color RAM, bit 2 of register 0, and registers 8 to 10 belong to
     mode 4, which the TMS9918A of the SG-1000 and SC-3000 lacks:
     https://www.smspower.org/uploads/Development/msvdp-20021112.txt
   - the Sega mapper is controlled through $FFFC-$FFFF, the SG-1000 has 1 KiB of RAM at $C000, and the Master System
     has 8 KiB of RAM at $C000-$DFFF:
     https://www.smspower.org/Development/MemoryMap

   Opcodes are those of the Zilog Z80 CPU User Manual (UM0080).
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import Final

# DI; IM 1; LD SP,$C400
STARTUP: Final = b'\xf3\xed\x56\x31\x00\xc4'

# LD A,$00; OUT ($BF),A; LD A,$40; OUT ($BF),A (set the VDP address to $0000 for writing).
_SET_ADDRESS: Final = b'\x3e\x00\xd3\xbf\x3e\x40\xd3\xbf'

# OUT ($BE),A; IN A,($BE); IN A,($BF); LD C,$BE; LD C,$BF
_OTHER_ACCESSES: Final = b'\xd3\xbe\xdb\xbe\xdb\xbf\x0e\xbe\x0e\xbf'

# Code with eight accesses to the VDP ports, of every kind that the heuristics recognize.
VDP_CODE: Final = _SET_ADDRESS + _OTHER_ACCESSES + b'\xd3\xbe'

# Code with seven accesses to the VDP ports.
SHORT_VDP_CODE: Final = _SET_ADDRESS + _OTHER_ACCESSES

# LD (nn),A and LD (nn),HL to each kind of register of the Sega mapper.
MAPPER_A: Final = b'\x32\xfc\xff'
MAPPER_HL: Final = b'\x22\xfe\xff'

# OUT (n),A to the memory control and I/O control ports.
MEMORY_CONTROL: Final = b'\xd3\x3e'
IO_CONTROL: Final = b'\xd3\x3f'

# LD A,n; OUT ($BF),A selecting VDP registers 8 and 10, and the color RAM.
REGISTER_8: Final = b'\x3e\x88\xd3\xbf'
REGISTER_10: Final = b'\x3e\x8a\xd3\xbf'
COLOR_RAM: Final = b'\x3e\xc0\xd3\xbf'

# Tables of register values and register selections: registers 0 to 3 with mode 4 enabled, the same without it, and
# registers 8 to 10.
MODE_4_TABLE: Final = b'\x06\x80\xa0\x81\xff\x82\xff\x83'
TMS_TABLE: Final = b'\x02\x80\xa0\x81\x0e\x82\xff\x83'
EXTRA_TABLE: Final = b'\x00\x88\x00\x89\xff\x8a'

# LD SP,nn with the highest and lowest addresses at the top of the RAM of the Master System, and with one below them.
STACK_E000: Final = b'\x31\x00\xe0'
STACK_DFF0: Final = b'\x31\xf0\xdf'
STACK_DFEF: Final = b'\x31\xef\xdf'

# One instance of every trait that distinguishes Master System programs.
SMS_TRAITS: Final = (
    MAPPER_A + MAPPER_HL,
    MEMORY_CONTROL + IO_CONTROL,
    REGISTER_8,
    MODE_4_TABLE,
    STACK_DFF0,
)


def build_rom(size: int, *, startup: bytes = STARTUP, code: bytes = VDP_CODE, offset: int = 0x100) -> bytes:
    '''Build a dump of `size` bytes of NOPs with `startup` at the reset address and `code` at `offset`.'''
    data = bytearray(size)
    data[0:len(startup)] = startup
    data[offset:offset + len(code)] = code

    return bytes(data)
