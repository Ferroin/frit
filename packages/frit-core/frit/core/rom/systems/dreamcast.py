# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Identification of Sega Dreamcast discs shared by the formats of several manufacturers.'''

import re

from typing import TYPE_CHECKING

lazy from ..optical.base import libretro_disc_suffix

if TYPE_CHECKING:
    from typing import Final


# Constants from detect_system() and detect_dc_game() in RetroArch (tasks/task_database_cue.c), and from
# lr_char_props and string_trim_whitespace_left() in libretro-common (string/stdstring.c).
_LIBRETRO_MAGIC: Final = (0x10, b'SEGA SEGAKATANA')
_LIBRETRO_SERIAL: Final = (0x50, 10)
_LIBRETRO_REGION: Final = 0x42
_LIBRETRO_SCAN_SIZE: Final = 0x5a
_LIBRETRO_SPACE: Final = b' \t\n\r'
_LIBRETRO_LEFT_SPACE: Final = b' \t\n\r\v\f'
_LIBRETRO_SPACES: Final = re.compile(rb'[ \t\n\r]+')
_LIBRETRO_UNPREFIXED_EXCEPTION: Final = b'MK-51053'


def _c_string(data: bytes) -> bytes:
    '''The bytes of a NUL-terminated C string.'''
    return data.split(b'\0', 1)[0]


def libretro_serial(data: bytes, name: str) -> str | None:
    '''Detect the serial number RetroArch's database scanner finds for a Dreamcast disc, including any disc suffix.

       `data` is the start of the first data track as stored in the disc image, and `name` is the name of the file
       it was read from, which selects the disc suffix as described for
       frit.core.rom.optical.base.libretro_disc_suffix(). This replicates detect_dc_game() in RetroArch, which is only
       used when detect_system() finds `SEGA SEGAKATANA` 16 bytes into the track. That is where the copy of the
       system ID in track 1 is located in tracks with full 2352-byte sectors, so None is returned for tracks with
       2048-byte sectors, which RetroArch identifies by CRC32 instead. Discs that RetroArch would identify as
       another system because of data matching an earlier entry in its list of magic numbers are not considered.

       The 10 bytes of the product number, at offset 0x50, are read as a C string, and the third area symbol is
       read from offset 0x42. None is returned if the product number starts with a NUL byte or a space. Otherwise,
       leading and trailing whitespace is removed, and each remaining run of whitespace is replaced by a hyphen.
       The result depends on how the product number starts:

       - For `T-`, product numbers with a single hyphen and more than 7 characters are reduced to their first 7
         characters, a hyphen, and their last 2 characters.
       - For `T` not followed by a hyphen, a hyphen is inserted after the `T`. If that leaves a single hyphen, the
         first 8 characters are used when there are at most 9, and otherwise the first 7 characters, a hyphen, and
         the last 3 characters. With more hyphens, the part before the last hyphen is followed by a
         hyphen and the last 2 characters.
       - For `HDR-`, product numbers with more hyphens lose the character before the last hyphen, and what
         follows that hyphen is replaced by the last 4 characters.
       - For `MK-`, product numbers of up to 8 characters lose that prefix and are limited to 5 characters, except
         for `MK-51053`, which is used as read, and for discs whose third area symbol is `E`, which keep the prefix
         and, if they have 8 characters, are followed by `-50`. Longer ones are reduced to their first 8
         characters, a hyphen, and their last 2 characters.
       - Any other product number is used as read, without a disc suffix.

       The disc suffix is appended in all but the last case.'''
    offset, magic = _LIBRETRO_MAGIC
    serial_offset, serial_size = _LIBRETRO_SERIAL

    if data[offset:offset + len(magic)] != magic or len(data) < _LIBRETRO_SCAN_SIZE:
        return None

    raw = _c_string(data[serial_offset:serial_offset + serial_size])

    if not raw or raw.startswith(b' '):
        return None

    raw = _LIBRETRO_SPACES.sub(b'-', raw.rstrip(_LIBRETRO_SPACE).lstrip(_LIBRETRO_LEFT_SPACE))
    length = len(raw)
    hyphens = raw.count(b'-')

    if raw.startswith(b'T-'):
        serial = raw if hyphens >= 2 or length <= 7 else raw[:7] + b'-' + raw[-2:]
    elif raw.startswith(b'T'):
        prefixed = b'T-' + raw[1:]

        if prefixed.count(b'-') >= 2:
            serial = prefixed[:prefixed.rindex(b'-')] + b'-' + prefixed[-2:]
        elif len(prefixed) <= 9:
            serial = prefixed[:8]
        else:
            serial = prefixed[:7] + b'-' + prefixed[-3:]
    elif raw.startswith(b'HDR-'):
        serial = raw[:raw.rindex(b'-') - 1] + b'-' + raw[-4:] if hyphens >= 2 else raw
    elif raw.startswith(b'MK-'):
        if length > 8:
            serial = raw[:8] + b'-' + raw[-2:]
        elif raw == _LIBRETRO_UNPREFIXED_EXCEPTION:
            serial = raw
        elif data[_LIBRETRO_REGION] == ord('E'):
            serial = raw + b'-50' if length == 8 else raw
        else:
            serial = raw[3:8]
    else:
        return raw.decode('latin-1')

    return serial.decode('latin-1') + libretro_disc_suffix(name)
