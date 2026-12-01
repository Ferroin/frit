# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Ports of the serial number detection of RetroArch's database scanner, shared by formats of several platforms.

   These replicate detect_system(), intfstream_get_serial(), and the detect_*_game() functions they use in RetroArch
   (tasks/task_database_cue.c), which read the serial number from the start of a file or data track as it is stored.'''

import re

from typing import TYPE_CHECKING, Final, Self
lazy import zlib

from ...rom.hash import DeferredHash
lazy from ..nintendo import gamecube
lazy from ..sega import dreamcast, mcd, saturn
lazy from ..sony import ps1
lazy from ...rom.optical.base import OpticalROM, libretro_disc_suffix
lazy from ...util import preserve_stream_position

if TYPE_CHECKING:
    from ...rom.base import ROM

#: The largest amount of data any of the detectors reads, which is what detect_ps2_game() reads.
SCAN_SIZE: Final = 600_000

#: RetroArch's MAGIC_NUMBERS table, in order: system name, magic number, and offset. RetroArch compares only the
#: bytes before the first NUL byte of each magic number, so the trailing NUL byte of the CD-i magic number is omitted.
MAGIC_NUMBERS: Final = (
    ('Nintendo - GameCube', b'\xc2\x33\x9f\x3d', 0x1c),
    ('Nintendo - GameCube', b'\xc2\x33\x9f\x3d', 0x74),
    ('Nintendo - Wii', b'\x5d\x1c\x9e\xa3', 0x18),
    ('Nintendo - Wii', b'\x5d\x1c\x9e\xa3', 0x218),
    ('Nintendo - Wii', b'\x5d\x1c\x9e\xa3', 0x70),
    ('Sega - Dreamcast', b'SEGA SEGAKATANA', 0x10),
    ('Sega - Mega-CD - Sega CD', b'SEGADISCSYSTEM', 0x10),
    ('Sega - Saturn', b'SEGA SEGASATURN', 0x10),
    ('Sony - PlayStation', b'Sony Computer ', 0x24f8),
    ('Sony - PlayStation 2', b'PLAYSTATION', 0x9320),
    ('Sony - PlayStation 2', b'PLAYSTATION', 0x8008),
    ('Sony - PlayStation 2', b'           ', 0x8008),
    ('Sony - PlayStation Portable', b'PSP GAME', 0x8008),
    ('Philips - CD-i', b'\xff' * 10, 0x1),
)

_PS2_SCAN_SIZE: Final = 600_000
_PS2_SERIAL: Final = re.compile(
    rb'(?:SLPM|SLES|SCES|SLUS|SLPS|SCED|SCUS|SCPS|SCAJ|SLKA|SCKA|SLAJ|TCPS|KOEI|PBPX|PCPX|PAPX|SCCS|ALCH|TCES|CPCS|SLED|'
    rb'TLES|GUST|CF00|SCPN|SCPM|PSXC|SLPN|ULKS|LDTL|PKP2|WLFD|CZP2|HAKU|SRPM|MTP2|NMP2|ARZE|VUGJ|ARP2|ROSE)_',
)
_PSP_SCAN_SIZE: Final = 300_000
_PSP_SERIAL: Final = re.compile(
    rb'(?:ULES|ULUS|ULJS|ULEM|ULUM|ULJM|UCES|UCUS|UCJS|UCAS|UCKS|ULKS|ULAS|'
    rb'NPEH|NPUH|NPJH|NPHH|NPEG|NPUG|NPJG|NPHG|NPEZ|NPUZ|NPJZ)-',
)
_C_SPACE: Final = b' \t\n\v\f\r'


def detect_system(data: bytes) -> str | None:
    '''The system detect_system() detects for a file or data track starting with `data`, or None if it detects none.'''
    for system, magic, offset in MAGIC_NUMBERS:
        if data[offset:offset + len(magic)] == magic:
            return system
    return None


def ps2_serial(data: bytes) -> str | None:
    '''The serial number detect_ps2_game() finds in a file or data track starting with `data`, without any disc suffix.

       The first 600000 bytes, with the last of them replaced by a NUL byte, are scanned for the first string starting
       with a known serial number prefix, such as `SLUS_`. The 12 bytes from it are read as a C string, the underscore
       is replaced by a hyphen, the period in the forms `SLUS_123.45` and `SLPS_02.261` is removed, the string is cut
       to 10 characters, control characters 0x12 in the last two digits are replaced by `3`, and whitespace is removed.
       Bytes past the end of `data` are read as NUL bytes.'''
    disc = bytearray(data[:_PS2_SCAN_SIZE].ljust(_PS2_SCAN_SIZE, b'\0'))
    disc[-1] = 0
    # RetroArch only tries positions before the last 12 bytes, so the 5-byte prefix ends at most 4 bytes after them.
    match = _PS2_SERIAL.search(disc, 0, _PS2_SCAN_SIZE - 12 + 4)

    if match is None:
        return None

    raw = bytearray(disc[match.start():match.start() + 12].split(b'\0', 1)[0].ljust(13, b'\0'))
    raw[4] = 0x2d

    if raw[8] == 0x2e:
        raw[8:11] = bytes(raw[9:11]) + b'\0'
    elif raw[7] == 0x2e:
        raw[7:11] = bytes(raw[8:11]) + b'\0'
    else:
        raw[10] = 0

    for index in (8, 9):
        if raw[index] == 0x12:
            raw[index] = 0x33

    return bytes(c for c in raw.split(b'\0', 1)[0] if c not in _C_SPACE).decode('latin-1')


def psp_serial(data: bytes) -> str | None:
    '''The serial number detect_psp_game() finds in a file or data track starting with `data`, without any disc suffix.

       The first 300000 bytes are scanned for the first string starting with a known serial number prefix, such as
       `ULUS-`, that is followed by at least 5 more bytes, and the 10 bytes from it are read as a C string.'''
    data = data[:_PSP_SCAN_SIZE]
    match = _PSP_SERIAL.search(data, 0, max(0, len(data) - 5))

    if match is None:
        return None

    return data[match.start():match.start() + 10].split(b'\0', 1)[0].decode('latin-1')


def wii_serial(data: bytes) -> str | None:
    '''The serial number detect_wii_game() reads from a file starting with `data`, without any disc suffix.

       This is the 6-byte disc ID at the start of the file, or at offset 0x200 of WBFS files and 0x58 of RVZ and WIA
       files, read as a C string. None is returned if it starts with a NUL byte or a space.'''
    offset = 0x200 if data[:4] == b'WBFS' else 0x58 if data[:3] in {b'RVZ', b'WIA'} else 0
    game_id = data[offset:offset + 6].split(b'\0', 1)[0]

    if not game_id or game_id[0] == 0x20:
        return None

    return game_id.decode('latin-1')


def serial(data: bytes, name: str) -> str | None:
    '''The serial number intfstream_get_serial() reads from a file or data track starting with `data`.

       `name` is the name of the file it is read from, which gives the disc suffix described for
       frit.core.rom.optical.base.libretro_disc_suffix(). None is returned if RetroArch detects no system or no serial
       number, which it does not for CD-i discs.'''
    match detect_system(data):
        case 'Nintendo - GameCube':
            return gamecube.libretro_serial(data[:4].decode('latin-1'), name)
        case 'Nintendo - Wii':
            found = wii_serial(data)
        case 'Sega - Dreamcast':
            return dreamcast.libretro_serial(data, name)
        case 'Sega - Mega-CD - Sega CD':
            return mcd.libretro_serial(data, name)
        case 'Sega - Saturn':
            return saturn.libretro_serial(data, name)
        case 'Sony - PlayStation':
            found = ps1.libretro_serial(data)
        case 'Sony - PlayStation 2':
            found = ps2_serial(data)
        case 'Sony - PlayStation Portable':
            found = psp_serial(data)
        case _:
            found = None

    return None if found is None else found + libretro_disc_suffix(name)


class LibRetroBareImage(
    DeferredHash,
    name='Disc serial number of ISO images, or CRC32 of the file',
):
    '''Deferred hash for the libretro playlist ID of a disc image consisting of a single file with no descriptor.

       RetroArch's database scanner reads the serial number of files with the `.iso` extension as described for
       serial(), from the start of the file as it is stored, recording the ID as `<serial>|serial`, and records no ID
       for those it finds no serial number in, so the value is then `Not Supported`. It does not read files with other
       extensions, such as `.bin` and `.img`, as disc images, and identifies them by the CRC32 of the file, recorded as
       `<CRC32>|crc` with the CRC32 written as 8 uppercase hexadecimal digits.

       The Wii U and Xbox discs RetroArch also looks for in ISO images that have no other serial number are not
       considered, as no format using this hash holds them.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        if not isinstance(rom, OpticalROM):
            raise TypeError('LibRetroBareImage can only hash optical-media ROMs')

        data = rom['raw']
        name = rom._libretro_source

        with preserve_stream_position(data):
            data.seek(0)

            if name.lower().endswith('.iso'):
                found = serial(data.read(SCAN_SIZE), name)
                self.__value = 'Not Supported' if found is None else f'{found}|serial'
                return

            crc = 0
            while block := data.read(0x10_0000):
                crc = zlib.crc32(block, crc)

        self.__value = f'{crc:08X}|crc'

    @property
    def value(self: Self) -> str:
        return self.__value
