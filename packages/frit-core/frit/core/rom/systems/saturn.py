# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Identification of Sega Saturn discs shared by the formats of several manufacturers.'''

from typing import TYPE_CHECKING

lazy from ..optical.base import libretro_disc_suffix

if TYPE_CHECKING:
    from typing import Final


# Constants from detect_system() and detect_sat_game() in RetroArch (tasks/task_database_cue.c), and from
# lr_char_props and string_trim_whitespace_left() in libretro-common (string/stdstring.c).
_LIBRETRO_MAGIC: Final = (0x10, b'SEGA SEGASATURN')
_LIBRETRO_SERIAL: Final = (0x30, 9)
_LIBRETRO_REGION: Final = 0x50
_LIBRETRO_SPACE: Final = b' \t\n\r'
_LIBRETRO_LEFT_SPACE: Final = b' \t\n\r\v\f'
_LIBRETRO_SUFFIXED_REGIONS: Final = frozenset(b'BTKAU')
_LIBRETRO_ID_SIZE: Final = 9


def _c_string(data: bytes) -> bytes:
    '''The bytes of a NUL-terminated C string.'''
    return data.split(b'\0', 1)[0]


def libretro_serial(data: bytes, name: str) -> str | None:
    '''Detect the serial number RetroArch's database scanner finds for a Saturn disc, including any disc suffix.

       `data` is the start of track 1 as stored in the disc image, and `name` is the name of the file it was read
       from, which selects the disc suffix as described for frit.core.rom.optical.base.libretro_disc_suffix(). This
       replicates detect_sat_game() in RetroArch, which is only used when detect_system() finds `SEGA SEGASATURN`
       16 bytes into the track. That is where it is located in tracks with full 2352-byte sectors, so None is
       returned for tracks with 2048-byte sectors, which RetroArch identifies by CRC32 instead. Discs that RetroArch
       would identify as another system because of data matching an earlier entry in its list of magic numbers are
       not considered.

       The first 9 bytes of the product number, at offset 0x30, are read as a C string, and the first area symbol
       is read from offset 0x50. None is returned if the product number starts with a NUL byte or a space.
       Otherwise, with leading and trailing whitespace removed, product numbers shorter than 2 characters are used
       as read. Longer ones depend on the area symbol:

       - For `B`, `T`, `K`, `A`, and `U`, product numbers starting with `MK-` have that prefix and any leading
         zeros following it removed, keeping at least one character. The disc suffix is appended.
       - For `E`, the first two characters are followed by the rest of the product number, without its last two
         characters if they are `-5` or `50`, limited to 9 characters, and then by `-50` and the disc suffix.
       - For `J`, the product number is used as read, followed by the disc suffix.
       - For any other area symbol, the product number is used as read, without a disc suffix.'''
    offset, magic = _LIBRETRO_MAGIC
    serial_offset, serial_size = _LIBRETRO_SERIAL

    if data[offset:offset + len(magic)] != magic or len(data) <= _LIBRETRO_REGION:
        return None

    raw = _c_string(data[serial_offset:serial_offset + serial_size])

    if not raw or raw.startswith(b' '):
        return None

    serial = raw.rstrip(_LIBRETRO_SPACE).lstrip(_LIBRETRO_LEFT_SPACE)
    region = data[_LIBRETRO_REGION]

    if len(serial) < 2:
        return serial.decode('latin-1')

    if region in _LIBRETRO_SUFFIXED_REGIONS:
        if serial.startswith(b'MK-'):
            number = serial[3:]
            stripped = number.lstrip(b'0')
            serial = stripped if stripped else number[-1:]
    elif region == ord('E'):
        rest = serial[2:-2] if serial.endswith((b'-5', b'50')) and len(serial) >= 4 else serial[2:]
        serial = serial[:2] + rest[:_LIBRETRO_ID_SIZE] + b'-50'
    elif region != ord('J'):
        return serial.decode('latin-1')

    return serial.decode('latin-1') + libretro_disc_suffix(name)
