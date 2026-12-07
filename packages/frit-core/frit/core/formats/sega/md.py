# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Sega MegaDrive/Genesis/32X/Pico ROMs, and for Sega TeraDrive cartridges that boot the 68000 or x86 CPU.'''

import re

from enum import Flag, FlagBoundary, StrEnum, auto
from typing import TYPE_CHECKING, Final, Self, cast
lazy import os
lazy import struct

from .._platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5, RANotSupported
from ...rom.header.core import BaseHeader, FixedHeader, VariableHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus, parse_decode, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.cache import Cache
lazy from ...file import FileObjectInfo, FileSource, file_source
lazy from ...types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from ...types.file import ROBinary

_MD_CHECKSUM_CACHE: Final[Cache[FileSource, int]] = Cache(maxsize=256)

# Layouts of the 13 bytes following `(C)` in the copyright and release
# date field. Each alternative MUST total exactly 13 bytes so that the
# remainder of the header stays aligned. The first layout is the
# documented one. The others cover cartridges with longer or shorter
# publisher IDs, missing separators, numeric or four-letter months,
# or no date at all.
_MD_COPYRIGHT_LAYOUTS: Final = (
    rb'(?P<publisher>[A-Z0-9 -]{4})[ ](?P<year>[0-9]{4})(?P<month>[.,\0 ][A-Za-z? ]{3}|[A-Za-z]{4})',
    rb'(?P<publisher>T-[0-9]{3})(?P<year>[0-9]{4})(?P<month>[.,\0 ][A-Za-z]{3})',
    rb'(?P<publisher>T-[0-9]{3})[ ](?P<year>[0-9]{4})(?P<month>\.[0-9]{2})',
    rb'(?P<publisher>[A-Z0-9]{4})(?P<year>[0-9]{4})(?P<month>[.,\0 ][A-Za-z]{4})',
    rb'(?P<publisher>[A-Z0-9]{3})[ ](?P<year>[0-9]{4})(?P<month>[.,\0 ][A-Za-z]{4})',
    rb'(?P<publisher>[ A-Z0-9-]{5})[ ]{8}',
)
_MD_COPYRIGHT_REGEXES: Final = tuple(map(lambda x: re.compile(x, re.DOTALL), _MD_COPYRIGHT_LAYOUTS))
_MD_COPYRIGHT_PATTERN: Final = rb'(?:' + rb'|'.join(map(lambda x: re.sub(rb'\(\?P<\w+>', rb'(?:', x), _MD_COPYRIGHT_LAYOUTS)) + rb')'

MD_HEADER_REGEX: Final = re.compile(rb'''
(SEGA[ _][A-Z0-9 _]{11}|[ ]SEGA[ _][A-Z0-9 _]{10}) # SEGA text and system type, optionally shifted by 1 byte
(?:\(C\)''' + _MD_COPYRIGHT_PATTERN + rb'|' + _MD_COPYRIGHT_PATTERN + rb'''[ ]{3})
                           # Copyright sign, publisher ID, copyright year, and release month,
                           # or the same without the copyright sign, shifted left by 3 bytes
.{48}                      # Domestic game title (Shift-JIS)
.{48}                      # Overseas game title (Shift-JIS)
[\0 -~]{14}                # Software type, serial number, and revision (layout varies)
..                         # ROM checksum
.{16}                      # Device/feature support list (optional)
\0{4}                      # ROM start address
.{4}                       # ROM end address
.\xff\0{2}                 # RAM start address (high byte ignored)
.\xff{3}                   # RAM end address (high byte ignored)
([ ]{2}.{10}|RA.{10}|\0{12}) # Extra memory field
[ -~]{12}                  # Modem support
.{40}                      # Padding
.{3}                       # Region support code
.{13}                      # Padding
''', re.VERBOSE | re.DOTALL)

_MD_DEV_SUPPORT_REGEX: Final = re.compile(rb'[A-Z0-9 ]{16}')

_MD_SOFTWARE_TYPE_PREFIX_REGEX: Final = re.compile(rb'[A-Za-z]{2} ')

_MD_SYSTEM_TYPES: Final = (
    (b' MEGA DRIVE', 'MEGA_DRIVE'),
    (b' GENESIS', 'MEGA_DRIVE'),
    (b' 32X', 'SEGA32X'),
    (b' EVERDRIVE', 'EVERDRIVE'),
    (b' SSF', 'SSF'),
    (b' MEGAWIFI', 'MEGAWIFI'),
    (b' PICO', 'PICO'),
    (b' TERA68K', 'TERA68K'),
    (b' TERA286', 'TERA286'),
)

_MD_SERIAL_REGEX: Final = re.compile(rb'(?P<serial>.*?)(?:[- ,]+(?P<revision>[0-9]{2}))?[\0 ]*', re.DOTALL)

# No max size here, because the standard bank switching hardware could
# technically support up to 32 GiB of data.
MD_FILE_SIZE: Final = FileSizeConstraint(
    minimum=0x400,
)


class MDSystemType(StrEnum):
    '''Enumerable of system types for MD ROMs'''
    __slots__ = ()
    MEGA_DRIVE = 'Sega Mega Drive / Genesis'
    GENESIS = 'Sega Mega Drive / Genesis'
    SEGA32X = 'Sega 32X'
    EVERDRIVE = 'Sega Mega Drive / Genesis (with Everdrive extensions)'
    SSF = 'Sega Mega Drive / Genesis (with Mega Everdrive extensions)'
    MEGA_EVERDRIVE = 'Sega Mega Drive / Genesis (with Mega Everdrive extensions)'
    MEGAWIFI = 'Sega Mega Drive / Genesis (with Mega WiFi extensions)'
    PICO = 'Sega Pico'
    TERA68K = 'Sega Tera Drive (boot from 68k side)'
    TERA286 = 'Sega Tera Drive (boot from x86 side)'
    UNKNOWN = 'Unknown'


class MDSoftwareType(StrEnum):
    '''Enumerable of software types for MD ROMs'''
    __slots__ = ()
    GAME = 'Game'
    AID = 'Aid'
    TMSS_BOOT = 'Boot ROM (TMSS)'
    MCD_BOOT = 'Boot ROM (Mega CD)'
    UNKNOWN = 'Unknown'


class MDDevice(StrEnum):
    '''Flag enumerable of devices for device support field'''
    __slots__ = ()
    CONTROLLER_3_BUTTON = '3-button controller'
    CONTROLLER_6_BUTTON = '6-button controller'
    CONTROLLER_MASTER_SYSTEM = 'Master System controller'
    ANALOG_JOYSTICK = 'Analog joystick'
    MULTITAP = 'Multitap'
    LIGHTGUN = 'Lightgun'
    ACTIVATOR = 'Activator'
    MOUSE = 'Mouse'
    TRACKBALL = 'Trackball'
    TABLET = 'Tablet'
    PADDLE = 'Paddle'
    KEYBOARD = 'Keyboard or keypad'
    RS232 = 'RS-232'
    PRINTER = 'Printer'
    CDROM = 'CD-ROM (Mega CD)'
    FLOPPY = 'Floppy drive'
    DOWNLOAD = 'Download'


class MDRegion(Flag, boundary=FlagBoundary.STRICT):
    '''Flag enumeration of regions for MD ROMs

       Includes custom __str__() method for user-friendly output.'''
    __slots__ = ()
    JAPAN = 0x1
    INVALID = 0x2
    AMERICAS = 0x4
    EUROPE = 0x8

    def __str__(self: Self) -> str:
        return ', '.join(cast(str, x.name).capitalize() for x in self)


class MDModemRegion(Flag, boundary=FlagBoundary.STRICT):
    '''Flag enumeration of modem support regions for MD ROMs

       Includes custom __str__() method for user-friendly output.'''
    __slots__ = ()
    JAPAN = auto()
    JAPAN_MIC = auto()
    OVERSEAS = auto()
    OVERSEAS_MIC = auto()
    UNKNOWN = auto()

    def __str__(self: MDModemRegion) -> str:
        if self == MDModemRegion(0):
            return 'None'

        if MDModemRegion.UNKNOWN in self:
            return 'Unknown'

        if self == MDModemRegion.JAPAN:
            return 'Japan only (no mic)'
        elif self == (MDModemRegion.JAPAN | MDModemRegion.JAPAN_MIC):
            return 'Japan only (with mic)'
        elif self == MDModemRegion.OVERSEAS:
            return 'Overseas only (no mic)'
        elif self == (MDModemRegion.OVERSEAS | MDModemRegion.OVERSEAS_MIC):
            return 'Overseas only (with mic)'
        elif self == (MDModemRegion.JAPAN | MDModemRegion.OVERSEAS):
            return 'Japan (no mic) and Overseas (no mic)'
        elif self == (MDModemRegion.JAPAN | MDModemRegion.JAPAN_MIC | MDModemRegion.OVERSEAS):
            return 'Japan (with mic) and Overseas (no mic)'
        elif self == (MDModemRegion.JAPAN | MDModemRegion.OVERSEAS | MDModemRegion.OVERSEAS_MIC):
            return 'Japan (no mic) and Overseas (with mic)'
        elif self == (MDModemRegion.JAPAN | MDModemRegion.JAPAN_MIC | MDModemRegion.OVERSEAS | MDModemRegion.OVERSEAS_MIC):
            return 'Japan (with mic) and Overseas (with mic)'
        else:
            return 'Unknown'


DEVICE_SUPPORT_MAP: Final = frozendict({
    ord('J'): MDDevice.CONTROLLER_3_BUTTON,
    ord('6'): MDDevice.CONTROLLER_6_BUTTON,
    ord('0'): MDDevice.CONTROLLER_MASTER_SYSTEM,
    ord('A'): MDDevice.ANALOG_JOYSTICK,
    ord('4'): MDDevice.MULTITAP,
    ord('G'): MDDevice.LIGHTGUN,
    ord('L'): MDDevice.ACTIVATOR,
    ord('M'): MDDevice.MOUSE,
    ord('B'): MDDevice.TRACKBALL,
    ord('T'): MDDevice.TABLET,
    ord('V'): MDDevice.PADDLE,
    ord('K'): MDDevice.KEYBOARD,
    ord('R'): MDDevice.RS232,
    ord('P'): MDDevice.PRINTER,
    ord('C'): MDDevice.CDROM,
    ord('F'): MDDevice.FLOPPY,
    ord('D'): MDDevice.DOWNLOAD,
})


def _md_system_text(header: BaseHeader) -> bytes:
    '''Get the normalized 16 bytes of the SEGA text and system type from a Sega MD cartridge header.

       Some cartridges start the SEGA text 1 byte late, and some use
       underscores in place of spaces. The text is realigned and underscores are replaced with
       spaces so the result can be handled like a standard header.'''
    raw = header.fields.get_value(bytes, 'Sega Logo') + header.fields.get_value(bytes, 'System Type')
    raw = raw[1:] + b' ' if raw.startswith(b' SEGA') else raw
    return raw.replace(b'_', b' ')


def _parse_md_sega_logo(header: BaseHeader) -> str:
    '''Parse the SEGA text from a Sega MD cartridge header.'''
    return _md_system_text(header)[:4].decode('ascii')


def _parse_md_system_type(header: BaseHeader) -> MDSystemType:
    '''Parse a Sega MD cartridge header system type value.

       Recognized system types MAY be followed by arbitrary trailing
       characters, provided they are separated from the system type by
       at least one space. Some cartridges place region codes there.'''
    sys_type = _md_system_text(header)[4:].rstrip()

    for name, member in _MD_SYSTEM_TYPES:
        if sys_type == name or sys_type.startswith(name + b' '):
            return MDSystemType[member]

    return MDSystemType.UNKNOWN


def _parse_md_software_type(header: BaseHeader) -> MDSoftwareType:
    '''Parse a Sega MD cartridge header software type value.'''
    f = header.fields.get_value(bytes, 'Serial Number')

    match f[0:0x2]:
        case b'GM':
            return MDSoftwareType.GAME
        case b'AI':
            return MDSoftwareType.AID
        case b'OS':
            return MDSoftwareType.TMSS_BOOT
        case b'BR':
            return MDSoftwareType.MCD_BOOT
        case _:
            return MDSoftwareType.UNKNOWN


def _split_md_serial(header: BaseHeader) -> re.Match[bytes]:
    '''Split a Sega MD cartridge header serial number into the serial and revision.

       Real cartridges do not consistently follow the documented
       `XX YYYYYYYY-ZZ` layout. The serial may be shorter or longer than
       eight characters, the revision may be separated by a space or
       comma instead of `-`, and the revision may be missing. If the
       field does not start with two letters followed by a space, it is
       treated as having no software type, and the whole field is
       parsed as the serial number and revision.'''
    f = header.fields.get_value(bytes, 'Serial Number')
    start = 3 if _MD_SOFTWARE_TYPE_PREFIX_REGEX.fullmatch(f[:3]) else 0
    return cast(re.Match[bytes], _MD_SERIAL_REGEX.fullmatch(f[start:]))


def _parse_md_serial(header: BaseHeader) -> str:
    '''Parse the serial number from a Sega MD cartridge header.'''
    return _split_md_serial(header)['serial'].decode('ascii').strip('\0 ')


def _parse_md_rom_version(header: BaseHeader) -> int | None:
    '''Parse the ROM version from a Sega MD cartridge header.

       Returns None if the header does not contain a two-digit revision.'''
    rev = _split_md_serial(header)['revision']
    return None if rev is None else int(rev.decode('ascii'))


def _parse_md_copyright_part(part: str) -> Callable[[BaseHeader], str | None]:
    '''Factory for parsers of parts of a Sega MD cartridge header copyright field.

       The 13 bytes following the `(C)` copyright sign, or the first 13
       bytes if the copyright sign is missing, are matched against each
       layout in `_MD_COPYRIGHT_LAYOUTS` in order, and the named part of the first matching layout is
       returned with separators and padding removed. None is returned if
       no layout matches or the matching layout lacks the part.'''
    def f(header: BaseHeader) -> str | None:
        field = header.fields.get_value(bytes, 'Copyright and Release Date')
        raw = field[3:] if field.startswith(b'(C)') else field[:13]

        for regex in _MD_COPYRIGHT_REGEXES:
            if (m := regex.fullmatch(raw)) is not None:
                value = m.groupdict()[part] if part in regex.groupindex else None
                return None if value is None else value.decode('ascii').strip('.,\0 ')

        return None

    return f


def _md_checksum(file: ROBinary) -> int:
    '''Compute the checksum of a MD ROM image.

       The checksum is a simple unsigned 16-bit sum of big-endian words from
       offset 0x200 onwards.

       Results are cached based on the source of the file, as described
       for frit.core.file.FileSource, so that the checksum of a file opened
       with open_file() is computed only once when it is checked against
       several formats. Files from other sources are never cached.'''
    source = file_source(file)

    if source is not None and (cached := _MD_CHECKSUM_CACHE.get(source)) is not None:
        return cached

    cur = file.tell()
    file.seek(0x200, os.SEEK_SET)

    data = memoryview(file.read(-1))

    # A sum of big-endian words is 256 times the sum of the high bytes plus
    # the sum of the low bytes. A trailing odd byte is added as a value.
    tail = data[-1] if len(data) % 2 else 0
    words = data[:len(data) - (len(data) % 2)]
    ret = ((sum(words[0::2]) << 8) + sum(words[1::2]) + tail) & 0xffff

    file.seek(cur, os.SEEK_SET)

    if source is not None:
        _MD_CHECKSUM_CACHE[source] = ret

    return ret


def _validate_md_checksum(value: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate a MD ROM image checksum.'''
    actual = _md_checksum(file)

    if value != actual:
        return (False, f'Checksum mismatch (expected: {value}, actual: {actual})')

    return (True, '')


def _parse_md_dev_support(header: BaseHeader) -> list[str] | None:
    '''Parse the device support list from a Sega MD cartridge header.

       The list is optional. If the field does not consist entirely of
       uppercase ASCII letters, digits, and spaces, the cartridge is
       treated as not providing a list, and None is returned.'''
    f = header.fields.get_value(bytes, 'Device Support')

    if _MD_DEV_SUPPORT_REGEX.fullmatch(f) is None:
        return None

    ret = []

    for item in f:
        if item == 0x20:
            continue

        ret.append(DEVICE_SUPPORT_MAP.get(item, f'Unknown ({item!r})'))

    return ret


def _validate_md_dev_support(value: list[str] | None) -> ValidationStatus:
    '''Validate the device support list from a Sega MD cartridge header'''
    if value is None:
        return (None, '')

    if any(tuple(map(lambda x: x.startswith('Unknown '), value))):
        return (False, 'Unknown device types in device support list')

    return (True, '')


def _parse_extra_mem(header: BaseHeader) -> str | None:
    '''Parse the extra memory information from a Sega MD cartridge header'''
    data = header.fields.get_value(bytes, 'Extra Memory')

    if data in {(b' ' * 12), b'  \0\0' + (b' ' * 8), (b'\0' * 12)}:
        return None

    if data.startswith(b'RA'):
        start, end = cast(tuple[int, int], struct.unpack('>II', data[0x4:]))
        addrs = f'from {start:#06X} to {end:#06X}'

        match data[0x2]:
            case 0xA0:
                return f'16-bit SRAM {addrs}'
            case 0xB0:
                return f'8-bit SRAM {addrs} (even addresses only)'
            case 0xB8:
                return f'8-bit SRAM {addrs} (odd addresses only)'
            case 0xE0:
                return f'16-bit NVRAM {addrs}'
            case 0xE8:
                return f'EEPROM {addrs}'
            case 0xF0:
                return f'8-bit NVRAM {addrs} (even addresses only)'
            case 0xF8:
                return f'8-bit NVRAM {addrs} (odd addresses only)'

    return f'Unknown ({data!r})'


def _parse_modem_game_id(header: BaseHeader) -> str | int | None:
    '''Parse modem support ID from a Sega MD header.'''
    data = header.fields.get_value(bytes, 'Modem Support')

    if data == (b' ' * 12):
        return None

    try:
        d = data.decode('ascii')

        if d.startswith('MO'):
            return int(d[0x6:0x8])
    except (UnicodeDecodeError, ValueError):
        pass

    return f'Unknown ({data!r})'


def _parse_modem_game_version(header: BaseHeader) -> str | int | None:
    '''Parse modem support version from a Sega MD header.'''
    data = header.fields.get_value(bytes, 'Modem Support')

    if data == (b' ' * 12):
        return None

    try:
        d = data.decode('ascii')

        if d.startswith('MO'):
            return int(d[9])
    except (UnicodeDecodeError, ValueError):
        pass

    return f'Unknown ({data!r})'


def _parse_modem_region(header: BaseHeader) -> MDModemRegion:
    '''Parse modem support region from a Sega MD header.'''
    data = header.fields.get_value(bytes, 'Modem Support')

    if data == (b' ' * 12):
        return MDModemRegion(0)

    if data.startswith(b'MO'):
        match data[0xa:0xc]:
            case b'00':
                return MDModemRegion.JAPAN
            case b'10':
                return MDModemRegion.JAPAN | MDModemRegion.JAPAN_MIC
            case b'20':
                return MDModemRegion.OVERSEAS
            case b'30':
                return MDModemRegion.OVERSEAS | MDModemRegion.OVERSEAS_MIC
            case b'40':
                return MDModemRegion.JAPAN | MDModemRegion.OVERSEAS
            case b'50':
                return MDModemRegion.JAPAN | MDModemRegion.JAPAN_MIC | MDModemRegion.OVERSEAS | MDModemRegion.OVERSEAS_MIC
            case b'60':
                return MDModemRegion.JAPAN | MDModemRegion.OVERSEAS | MDModemRegion.OVERSEAS_MIC
            case b'70':
                return MDModemRegion.JAPAN | MDModemRegion.JAPAN_MIC | MDModemRegion.OVERSEAS

    return MDModemRegion.UNKNOWN


def _parse_region(header: BaseHeader) -> MDRegion:
    '''Parse the region information from a Sega MD header.

       There are two possible formats for this three character bytestring:
       - ‘Old’ style, which uses the characters J, U, and E to
         represent Japan, the Americas, and Europe. They may be in any
         order in the field, and there may be spaces anywhere in the
         field as well.
       - ‘New’ style, which uses a single hexadecimal digit as an
         ASCII character to represent a bitfield of regions:
           - Bit 0 is Japan
           - Bit 1 is unused and ignored (many cartridges use `F` to
             indicate all regions)
           - Bit 2 is Americas
           - Bit 3 is Europe

       The questionable design of the new style means that a single `E`
       in the first character is ambiguous (Europe in the old style,
       Americas and Europe in the new style). It is always interpreted
       using the old style.

       As usual this field is padded with ASCII spaces. Any other bytes
       in the field are flagged as an invalid region.'''
    region = header.fields.get_value(bytes, 'Region Support')

    if region.endswith(b'  '):
        match chr(region[0]):
            case ' ':
                return MDRegion(0)
            case 'J':
                return MDRegion.JAPAN
            case 'U':
                return MDRegion.AMERICAS
            case 'E':
                return MDRegion.EUROPE
            case _:
                try:
                    return MDRegion(int(chr(region[0]), 16) & ~MDRegion.INVALID.value)
                except ValueError:
                    return MDRegion.INVALID
    else:
        ret = MDRegion(0)

        for char in region:
            match chr(char):
                case 'J':
                    ret |= MDRegion.JAPAN
                case 'U':
                    ret |= MDRegion.AMERICAS
                case 'E':
                    ret |= MDRegion.EUROPE
                case ' ':
                    pass
                case _:
                    ret |= MDRegion.INVALID

        return ret


def _validate_region(regions: MDRegion) -> ValidationStatus:
    '''Validate the region information for a Sega MD header.

       This is similar to validate_not_unknown(), but also rejects strings that include ‘Invalid’ and None values.'''
    if regions == MDRegion(0):
        return (False, 'No regions specified')

    if MDRegion.INVALID in regions:
        return (False, 'Invalid region specifier')

    return (True, '')


class MDHeader(
    FixedHeader,
    name='Sega Mega Drive / Genesis / 32X cartridge header',
    regex=MD_HEADER_REGEX,
    offset=0x100,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Sega Logo',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='System Type',
            type=FieldType.FIXED_STRING,
            size=12,
        ),
        HeaderFieldMeta(
            name='Copyright and Release Date',
            type=FieldType.FIXED_STRING,
            size=16,
        ),
        HeaderFieldMeta(
            name='Domestic Game Title',
            type=FieldType.FIXED_STRING,
            size=48,
        ),
        HeaderFieldMeta(
            name='Overseas Game Title',
            type=FieldType.FIXED_STRING,
            size=48,
        ),
        HeaderFieldMeta(
            name='Serial Number',
            type=FieldType.FIXED_STRING,
            size=14,
        ),
        HeaderFieldMeta(
            name='ROM Checksum',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldMeta(
            name='Device Support',
            type=FieldType.FIXED_STRING,
            size=16,
        ),
        HeaderFieldMeta(
            name='ROM Start Address',
            type=FieldType.INTEGER,
            size=4,
        ),
        HeaderFieldMeta(
            name='ROM End Address',
            type=FieldType.INTEGER,
            size=4,
        ),
        HeaderFieldMeta(
            name='RAM Start Address',
            type=FieldType.INTEGER,
            size=4,
        ),
        HeaderFieldMeta(
            name='RAM End Address',
            type=FieldType.INTEGER,
            size=4,
        ),
        HeaderFieldMeta(
            name='Extra Memory',
            type=FieldType.FIXED_STRING,
            size=12,
        ),
        HeaderFieldMeta(
            name='Modem Support',
            type=FieldType.FIXED_STRING,
            size=12,
        ),
        HeaderFieldMeta(
            name='Padding 1',
            type=FieldType.FIXED_STRING,
            size=40,
        ),
        HeaderFieldMeta(
            name='Region Support',
            type=FieldType.FIXED_STRING,
            size=3,
        ),
        HeaderFieldMeta(
            name='Padding 2',
            type=FieldType.FIXED_STRING,
            size=13,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Sega Logo',
            parser=_parse_md_sega_logo,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='System Type',
            parser=_parse_md_system_type,
            validator=validate_not_unknown,
            must_validate=True
        ),
        HeaderDataMeta(
            name='Publisher',
            parser=_parse_md_copyright_part('publisher'),
        ),
        HeaderDataMeta(
            name='Copyright Year',
            parser=_parse_md_copyright_part('year'),
        ),
        HeaderDataMeta(
            name='Release Month',
            parser=_parse_md_copyright_part('month'),
        ),
        HeaderDataMeta(
            name='Domestic Game Title',
            parser=parse_decode('shift_jis_2004', 'Domestic Game Title'),
        ),
        HeaderDataMeta(
            name='Overseas Game Title',
            parser=parse_decode('shift_jis_2004', 'Overseas Game Title'),
        ),
        HeaderDataMeta(
            name='Software Type',
            parser=_parse_md_software_type,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Serial Number',
            parser=_parse_md_serial,
        ),
        HeaderDataMeta(
            name='ROM Version',
            parser=_parse_md_rom_version,
        ),
        HeaderDataMeta(
            name='ROM Checksum',
            validator=_validate_md_checksum,
        ),
        HeaderDataMeta(
            name='Supported Devices',
            parser=_parse_md_dev_support,
            validator=_validate_md_dev_support,
        ),
        HeaderDataMeta(
            name='ROM Start Address',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='ROM End Address',
            validator=lambda x: (True, '') if x <= 0x3fffff else (False, 'ROM End Address too high'),
            must_validate=True,
        ),
        HeaderDataMeta(
            name='RAM Start Address',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='RAM End Address',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Extra Memory',
            parser=_parse_extra_mem,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Modem Game ID',
            parser=_parse_modem_game_id,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Modem Game Version',
            parser=_parse_modem_game_version,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Modem Region Support',
            parser=_parse_modem_region,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Region',
            parser=_parse_region,
            validator=_validate_region,
        ),
    ),
):
    '''Class for Mega Drive, Genesis, 32X, Pico, and TeraDrive ROM headers.

       The MD/Genesis and Pico used functionally identical internal
       hardware, and while their ROM cartridges were not physically
       compatible, they used an identical cartridge format with the only
       easy differentiation being the system type field.

       The 32X used a cartridge format that was physically compatible
       with the MD/Genesis, as well as utilizing the same cartridge
       header format.

       The TeraDrive, aside from being quite possibly the most insane
       thing Sega has ever designed, also used the same cartridge header,
       even for the ‘286 Side’ software.

       In all cases, the header consists of 256 bytes starting at offset
       0x100 in the file, right after the interrupt vectors for the m68k
       CPU in the MD/Genesis/Pico.

       This header consists of:

       - The exact four bytes SEGA in ASCII. This is strictly checked
         by the console hardware, and systems with TMSS lockout hardware
         will refuse to boot without this being present
       - 12 printable ASCII bytes indicating the system type
         A recognized system type MAY be followed by arbitrary characters
         after at least one space.
         Some cartridges start the SEGA text 1 byte late, leaving a
         leading space and an 11 byte system type, and some use
         underscores in place of spaces in the system type.
       - 16 bytes for the copyright and release date, consisting of:
           - 3 bytes for the ASCII copyright symbol
           - A four ASCII character publisher ID followed by a space
             (Sega-assigned third party IDs take the form `T-NN`)
           - A four digit copyright/release year, followed by a `.`
           - A 3 character release month
         Some cartridges separate the month with a space, comma, or NUL
         byte instead of a `.`, or use a four-letter month with no
         separator. Others use a three or five character publisher
         ID, omit the space after the publisher ID, use a numeric month,
         or contain no date at all. The accepted layouts are listed in
         `_MD_COPYRIGHT_LAYOUTS`. Some cartridges omit the copyright
         symbol, with the rest of the field shifted left by 3 bytes and
         padded with spaces.
       - 48 Shift-JIS encoded bytes for the ‘domestic’ (Japanese) title for the game
       - 48 Shift-JIS encoded bytes for the ‘overseas’ (International) title for the game
       - 14 bytes for the serial number, consisting of:
           - 2 ASCII bytes for the software type, followed by a space
           - 8 ASCII bytes for the serial number itself, followed by a `-`
           - 2 ASCII digits for the ROM revision
         Many cartridges deviate from this layout, using a shorter or
         longer serial number, a space or comma before the revision, or
         no revision at all. Some omit the software type entirely. Any
         14 printable ASCII or NUL bytes are accepted.
       - 2 bytes for the ROM checksum
       - 16 ASCII bytes for a list of supported peripherals and features
         This list is optional. Fields not consisting of uppercase ASCII
         letters, digits, and spaces are treated as not providing a list.
       - 4 bytes for the ROM start address in the memory map (always 0x00000000)
       - 4 bytes for the ROM end address in the memory map
       - 4 bytes for the RAM start address in the memory map (always 0x00FF0000)
       - 4 bytes for the RAM end address in the memory map (always 0x00FFFFFF)
         Only the low 24 bits of the RAM addresses are checked, since
         the 68000 ignores the high byte of addresses. Some cartridges
         use 0xFFFF0000 and 0xFFFFFFFF instead.
       - 12 bytes for information about extra memory on the cartridge
         A field filled with NUL bytes is treated the same as one filled
         with spaces, indicating no extra memory.
       - 12 bytes for information about modem support
         Any printable ASCII is accepted. Values other than spaces or
         the documented modem layout fail validation.
       - 40 bytes of padding
       - 3 bytes for information about supported regions
         Arbitrary bytes are accepted, but are treated as an invalid region.
       - 13 bytes of padding

       All padding in this format consists of ASCII space characters (0x20)

       When validating the header, this class checks that:
       - The exact bytes `SEGA` are present at the start of the header,
         or one byte after it
       - The copyright field matches an accepted layout, with or without
         the ASCII copyright symbol
       - The system type is a recognized value
       - The software type, serial number, and revision hold only
         printable ASCII characters or null bytes, and the modem support
         field only printable ASCII characters
       - The ROM end address is no larger than 0x003FFFFF (this is the
         max size of the ROM region of the memory map)
       - The ROM start address and the RAM start and end addresses are
         valid
       - The extra memory field is blank, zeroed, or starts with `RA`

       An unrecognized software type, an invalid ROM checksum, device
       support list, extra memory, or modem support field, or an invalid
       region only cause the corresponding data to fail validation, and
       do not prevent the header from matching.'''
    __slots__ = ()


class TMSSBoot(
    FlatROM,
    name='Sega TMSS Boot ROM',
    id='sega-tmss',
    aliases=frozenset({
        'tmss',
    }),
    file_extensions=frozenset({
        '.bin',
    }),
    platform=Platform.SEGA_MEGA_DRIVE,
    media_types=(ROMMedia.FIRMWARE,),
    headers=(
        MDHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=2048,
        maximum=2048,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for TMSS Boot ROM images.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
    ) -> FormatMatch:
        if headers[MDHeader.META.name]['Software Type'].value != MDSoftwareType.TMSS_BOOT:
            return FormatMatch.BAD_STRUCTURE

        return result


class MCDBoot(
    FlatROM,
    name='Sega Mega CD Boot ROM',
    id='sega-mcd-boot',
    aliases=frozenset({
        'mcd-boot',
    }),
    file_extensions=frozenset({
        '.bin',
    }),
    platform=Platform.SEGA_MEGA_CD,
    media_types=(ROMMedia.FIRMWARE,),
    headers=(
        MDHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=128 * 1024,
        maximum=128 * 1024,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Sega Mega CD Boot ROM images.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[MDHeader.META.name]['Software Type'].value != MDSoftwareType.MCD_BOOT:
            return FormatMatch.BAD_STRUCTURE

        return result


class MegaDrive(
    FlatROM,
    name='Sega Mega Drive / Genesis Cartridge Dump',
    id='sega-mega-drive',
    aliases=frozenset({
        'sega-md',
        'sega-genesis',
        'mega-drive',
        'genesis',
        'smd',
        'gen',
    }),
    file_extensions=frozenset({
        '.md',
        '.mdx',
        '.smd',
        '.sg',
        '.gen',
        '.68k',
    }),
    platform=Platform.SEGA_MEGA_DRIVE,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        MDHeader,
    ),
    file_size=MD_FILE_SIZE,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Mega Drive / Genesis format ROM images.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[MDHeader.META.name]['System Type'].value not in {
            MDSystemType.MEGA_DRIVE,
            MDSystemType.EVERDRIVE,
            MDSystemType.SSF,
            MDSystemType.MEGAWIFI,
        }:
            return FormatMatch.BAD_STRUCTURE

        return result


class Pico(
    FlatROM,
    name='Sega Pico Cartridge Dump',
    id='sega-pico',
    aliases=frozenset({
        'pico',
    }),
    file_extensions=frozenset({
        '.md',
        '.mdx',
        '.smd',
        '.sg',
        '.gen',
        '.68k',
    }),
    platform=Platform.SEGA_PICO,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        MDHeader,
    ),
    file_size=MD_FILE_SIZE,
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Sega Pico format ROM images.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[MDHeader.META.name]['System Type'].value != MDSystemType.PICO:
            return FormatMatch.BAD_STRUCTURE

        return result


class Sega32X(
    FlatROM,
    name='Sega 32X Cartridge Dump',
    id='sega-32x',
    aliases=frozenset({
        '32x',
    }),
    file_extensions=frozenset({
        '.32x',
    }),
    platform=Platform.SEGA_32X,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        MDHeader,
    ),
    file_size=MD_FILE_SIZE,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Sega 32X format ROM images.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[MDHeader.META.name]['System Type'].value != MDSystemType.SEGA32X:
            return FormatMatch.BAD_STRUCTURE

        return result


class TeraDrive68k(
    FlatROM,
    name='Sega TeraDrive Cartridge Dump (m68k boot)',
    id='sega-tera-drive-m68k',
    aliases=frozenset({
        'tera-drive-m68k',
        'sega-td-m68k',
    }),
    file_extensions=frozenset({
        '.68k',
    }),
    platform=Platform.SEGA_TERA_DRIVE,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        MDHeader,
    ),
    file_size=MD_FILE_SIZE,
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Sega TeraDrive format ROM images.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[MDHeader.META.name]['System Type'].value != MDSystemType.TERA68K:
            return FormatMatch.BAD_STRUCTURE

        return result


class TeraDrivex86(
    FlatROM,
    name='Sega TeraDrive Cartridge Dump (x86 boot)',
    id='sega-tera-drive-x86',
    aliases=frozenset({
        'tera-drive-x86',
        'sega-td-x86',
    }),
    file_extensions=frozenset({
        '.bin',
    }),
    platform=Platform.SEGA_TERA_DRIVE,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        MDHeader,
    ),
    file_size=MD_FILE_SIZE,
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for Sega TeraDrive format ROM images.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[MDHeader.META.name]['System Type'].value != MDSystemType.TERA286:
            return FormatMatch.BAD_STRUCTURE

        return result


TERA_DRIVE: Final = CompoundROMFormat(
    name='Sega Tera Drive Cartridge Dump',
    id='sega-tera-drive',
    aliases=frozenset({
        'sega-td',
        'td',
    }),
    platform=Platform.SEGA_TERA_DRIVE,
    formats=(
        TeraDrive68k,
        TeraDrivex86,
    ),
)


def __getattr__(name: str) -> CompoundROMFormat:
    '''Preserve the original public format name.'''
    if name == 'TeraDrive':
        return TERA_DRIVE

    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


#: The formats provided by this module.
FORMATS: Final = (
    Sega32X,
    MCDBoot,
    MegaDrive,
    Pico,
    TERA_DRIVE,
    TeraDrive68k,
    TeraDrivex86,
    TMSSBoot,
)
