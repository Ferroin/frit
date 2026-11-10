# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Helpers shared between test modules.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.types.frozen',
    'io',
    'typing',
    'zipfile',
)

from io import BytesIO
from typing import TYPE_CHECKING, Final
from zipfile import ZipFile

from frit.core.types.frozen import frozendict

if TYPE_CHECKING:
    from collections.abc import Buffer, Callable
    from pathlib import Path
    from typing import Self


class ShortStream(BytesIO):
    __slots__ = ()

    def read(self: Self, size: int | None = -1, /) -> bytes:
        return super().read(1 if size is None or size < 0 else min(size, 1))

    def write(self: Self, data: Buffer, /) -> int:
        return super().write(bytes(data)[:1])


def ambiguous_archive(get_test_data: Callable[[str], Path], directory: Path) -> Path:
    '''Create a ZIP archive holding two homebrew ROMs, so that it has no default member.'''
    path = directory / 'roms.zip'

    with ZipFile(path, 'w') as archive:
        for name in ('240pee.nes', 'gb240p.gb'):
            archive.write(get_test_data(name), name)

    return path


# The logo that the boot ROM compares against 0x0104-0x0133, from Pan Docs, The Cartridge Header.
# https://gbdev.io/pandocs/The_Cartridge_Header.html
_GB_LOGO: Final = bytes.fromhex(
    'ceed6666cc0d000b03730083000c000d0008111f8889000edccc6ee6ddddd999bbbb67636e0eecccdddc999fbbb9333e'
)

# The strings referenced by the SDSC header of the synthetic Master System ROM.
SYNTHETIC_SMS_AUTHOR: Final = 'FRIT Test Author'
SYNTHETIC_SMS_NAME: Final = 'FRIT Test ROM'
SYNTHETIC_SMS_DESCRIPTION: Final = 'Synthetic ROM\nfor testing'


def _filler(size: int) -> bytearray:
    '''Return non-uniform filler data, so that reordered or shifted bytes are detectable.'''
    return bytearray(index * 7 % 251 for index in range(size))


def synthetic_gb_rom(cgb_flag: int) -> bytes:
    '''Build a 32 KiB Game Boy ROM with the given CGB flag and valid checksums.

       The layout follows Pan Docs, The Cartridge Header.'''
    data = _filler(0x8000)
    data[0x100:0x104] = b'\x00\xc3\x50\x01'  # Entry point: nop, then jp 0x0150.
    data[0x104:0x134] = _GB_LOGO
    data[0x134:0x143] = b'FRIT TEST'.ljust(0xf, b'\0')  # Title, with a zeroed manufacturer code.
    data[0x143] = cgb_flag
    data[0x144:0x14d] = bytes(9)  # No licensee, SGB support, mapper, or RAM, and a 32 KiB ROM.
    data[0x14d] = -sum(value + 1 for value in data[0x134:0x14d]) & 0xff
    data[0x14e:0x150] = bytes(2)
    data[0x14e:0x150] = (sum(data) & 0xffff).to_bytes(2, 'big')
    return bytes(data)


def synthetic_sms_rom() -> bytes:
    '''Build a 32 KiB Sega Master System ROM with an SDSC header and a valid checksum.

       The layout follows https://www.smspower.org/Development/ROMHeader and
       https://www.smspower.org/Development/SDSCHeader.'''
    data = _filler(0x8000)
    strings = (SYNTHETIC_SMS_AUTHOR, SYNTHETIC_SMS_NAME, SYNTHETIC_SMS_DESCRIPTION)
    pointers = []
    offset = 0x7f00

    for string in strings:
        encoded = string.encode('utf8') + b'\0'
        data[offset:offset + len(encoded)] = encoded
        pointers.append(offset.to_bytes(2, 'little'))
        offset += len(encoded)

    # Version 1.05, built on 2026-11-10, with the date stored as day, month, and little-endian year in BCD.
    data[0x7fe0:0x7ff0] = b'SDSC\x01\x05\x10\x11\x26\x20' + b''.join(pointers)
    # Product code 11234, version 0, region 4 (SMS export), and size code 0xc (32 KiB).
    data[0x7ff0:0x8000] = b'TMR SEGA' + bytes(4) + b'\x34\x12\x10\x4c'
    data[0x7ffa:0x7ffc] = (sum(data[:0x7ff0]) & 0xffff).to_bytes(2, 'little')
    return bytes(data)


# Synthetic ROMs available through the `get_test_data` fixture, for formats with no bundled homebrew ROM.
SYNTHETIC_ROMS: Final = frozendict({
    'synthetic-dmg.gb': lambda: synthetic_gb_rom(0x00),
    'synthetic-cgb.gbc': lambda: synthetic_gb_rom(0xc0),
    'synthetic.sms': synthetic_sms_rom,
})
