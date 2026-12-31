# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''The synthetic ROMs that the files in `tests/data/trim/` were trimmed from.

   Only the used data of each ROM is built. The full dump is that data, padded to the full size.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self

lazy from tests.helpers import SYNTHETIC_NDS_ICON, _filler, gbatek_crc16, synthetic_cci, synthetic_gba_rom, synthetic_nds_rom

if TYPE_CHECKING:
    from collections.abc import Callable

_KIB: Final = 1024
_MIB: Final = 1024 * _KIB

# The end of the DSi data, which follows the data for the Nintendo DS.
_DSI_END: Final = 0x1_2000


@dataclass(kw_only=True, frozen=True, slots=True)
class TrimROM:
    '''The used data of a ROM, and the size and padding byte of its full dump.'''
    build: Callable[[], bytes]
    size: int
    byte: int = 0xff

    def full(self: Self) -> bytes:
        return self.build().ljust(self.size, bytes((self.byte,)))


def _data(size: int) -> bytes:
    '''Return data without any byte that could be padding.'''
    return bytes(value or 1 for value in _filler(size))


def _gba(number: int) -> bytes:
    '''Build a Game Boy Advance ROM whose used data does not end at a multiple of 4 bytes, and differs for each number.'''
    header = synthetic_gba_rom(0xc0)
    return header + bytes((number,)) + _data(0x5000 - len(header))


def _nds(unit_code: int, game_code: bytes, capacity: int, *, dsi: bool = False) -> bytes:
    '''Build a Nintendo DS ROM with a signature for download play, followed by DSi data if asked for.'''
    used = SYNTHETIC_NDS_ICON + 0xa00
    data = bytearray(synthetic_nds_rom(unit_code, game_code, 0 if dsi else None)[:used])
    data[:0x00c] = b'FRITTRIMTEST'  # A shorter title can make the file look like a Palm OS database.
    data[0x14] = capacity
    data[SYNTHETIC_NDS_ICON:SYNTHETIC_NDS_ICON + 2] = b'\x01\x00'  # The version of the icon and title data.
    if dsi:
        data[0x210:0x214] = _DSI_END.to_bytes(4, 'little')
    data[0x15e:0x160] = gbatek_crc16(bytes(data[:0x15e])).to_bytes(2, 'little')
    data += b'ac' + _data(0x86)
    return bytes(data + _data(_DSI_END - len(data))) if dsi else bytes(data)


def _cci(padding: int = 0) -> bytes:
    '''Build a Nintendo 3DS cartridge image whose partition ends in the given number of `FF` bytes.'''
    data = bytearray(synthetic_cci(128 * _MIB))
    data[0x4200:] = _data(len(data) - 0x4200 - padding) + b'\xff' * padding
    return bytes(data)


TRIM_ROMS: Final = frozendict({
    'gba-ff.gba': TrimROM(build=lambda: _gba(1), size=256 * _KIB),
    'gba-00.gba': TrimROM(build=lambda: _gba(2), size=256 * _KIB, byte=0x00),
    # Followed by both padding bytes, of which only the last are padding for FRIT.
    'gba-both.gba': TrimROM(build=lambda: _gba(3).ljust(0xc000, b'\0'), size=256 * _KIB),
    'ds.nds': TrimROM(build=lambda: _nds(0x00, b'ATEE', 3), size=_MIB),
    'ds-enhanced.nds': TrimROM(build=lambda: _nds(0x02, b'VTEE', 3, dsi=True), size=_MIB),
    'dsi.dsi': TrimROM(build=lambda: _nds(0x03, b'DTEE', 8, dsi=True), size=32 * _MIB),
    '3ds.cci': TrimROM(build=_cci, size=128 * _MIB),
    '3ds-tail.cci': TrimROM(build=lambda: _cci(0x300), size=128 * _MIB),
})
