# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Identification of Sega Mega-CD discs shared by the formats of several manufacturers.'''

from typing import TYPE_CHECKING

lazy from ..optical.base import libretro_disc_suffix

if TYPE_CHECKING:
    from typing import Final


# Constants from detect_system() and detect_scd_game() in RetroArch (tasks/task_database_cue.c), and from
# lr_char_props and string_trim_whitespace_left() in libretro-common (string/stdstring.c).
_LIBRETRO_MAGIC: Final = (0x10, b'SEGADISCSYSTEM')
_LIBRETRO_SERIAL: Final = (0x193, 11)
_LIBRETRO_REGION: Final = 0x200
_LIBRETRO_SPACE: Final = b' \t\n\r'
_LIBRETRO_LEFT_SPACE: Final = b' \t\n\r\v\f'


def libretro_serial(data: bytes, name: str) -> str | None:
    '''Detect the serial number RetroArch's database scanner finds for a Mega CD disc, including any disc suffix.

       `data` is the start of track 1 as stored in the disc image, and `name` is the name of the file it was read
       from, which selects the disc suffix as described for frit.core.rom.optical.base.libretro_disc_suffix(). This
       replicates detect_scd_game() in RetroArch, which is only used when detect_system() finds `SEGADISCSYSTEM`
       16 bytes into the track. That is where it is located in tracks with full 2352-byte sectors, so None is
       returned for tracks with 2048-byte sectors, which RetroArch identifies by CRC32 instead. Discs that
       RetroArch would identify as another system because of data matching an earlier entry in its list of magic
       numbers are not considered.

       The 11 bytes from offset 0x193, which hold the disc ID product code after its disc type, are read as a C
       string, and the first regional compatibility code is read from offset 0x200. With whitespace removed:

       - For product numbers starting with `T-`, the version after the last hyphen is removed, and is replaced by
         `-50` unless the first region code is `U` or `J`.
       - For product numbers starting with `G-`, the version after the last hyphen is removed.
       - For product numbers starting with `MK-`, the 4 characters following that prefix are used, followed by
         `-50` if the product code ends with `50`.

       The disc suffix is appended in those cases. Other product codes are used as read, with only leading and
       trailing whitespace removed, and without a disc suffix.'''
    offset, magic = _LIBRETRO_MAGIC
    serial_offset, serial_size = _LIBRETRO_SERIAL

    if data[offset:offset + len(magic)] != magic or len(data) <= _LIBRETRO_REGION:
        return None

    raw = data[serial_offset:serial_offset + serial_size].split(b'\0', 1)[0]
    region = data[_LIBRETRO_REGION:_LIBRETRO_REGION + 1]
    compact = bytes(c for c in raw if c not in _LIBRETRO_SPACE)
    suffix = libretro_disc_suffix(name)

    if compact.startswith(b'T-'):
        base = compact[:compact.rfind(b'-')]
        ret = base if region in (b'U', b'J') else base + b'-50'
    elif compact.startswith(b'G-'):
        ret = compact[:compact.rfind(b'-')]
    elif compact.startswith(b'MK-'):
        ret = compact[3:7] + b'-50' if compact.endswith(b'50') else compact[3:7]
    else:
        return raw.rstrip(_LIBRETRO_SPACE).lstrip(_LIBRETRO_LEFT_SPACE).decode('latin-1')

    return ret.decode('latin-1') + suffix
