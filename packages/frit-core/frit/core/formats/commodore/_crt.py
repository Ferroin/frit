# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared parsing of VICE CRT cartridge images for Commodore 8-bit computers.

   CRT images start with a header of at least 64 bytes holding a 16-byte machine
   signature (such as `C64 CARTRIDGE` padded with spaces), the big-endian header
   length, the big-endian format version, the big-endian hardware type, the C64
   EXROM and GAME line states, a hardware subtype, and a 32-byte cartridge name
   padded with NUL bytes. The header is followed by CHIP packets, each holding a
   16-byte packet header (`CHIP`, packet length, chip type, bank number, load
   address, and ROM size, all big-endian) and the ROM data of one chip.

   The layout follows the CRT chapter of the VICE file formats specification.'''

import re

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ...rom.flat import FlatROM
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
lazy from ...util import file_size, new_output, preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from pathlib import Path
    from typing import Any, Final, Self

    from ...rom.base import ROM
    from ...rom.header.core import BaseHeader, FixedHeader, VariableHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary
    from ...types.info import InfoDict

#: Size of the CRT header written by current tools, and the smallest that leaves room for the cartridge name.
HEADER_SIZE: Final = 0x40
#: Size of the header of a CHIP packet.
CHIP_HEADER_SIZE: Final = 0x10
#: Header length recorded by some older images, which still place the first CHIP packet at offset 0x40.
_SHORT_HEADER_LENGTH: Final = 0x20
_CHIP_MAGIC: Final = b'CHIP'
_VERSIONS: Final = frozenset({0x0100, 0x0101, 0x0200})
_CHIP_TYPES: Final = ('ROM', 'RAM', 'Flash ROM', 'EEPROM')

#: The 16-byte signatures that start CRT images for each machine.
C64_SIGNATURE: Final = b'C64 CARTRIDGE   '
C128_SIGNATURE: Final = b'C128 CARTRIDGE  '
CBM2_SIGNATURE: Final = b'CBM2 CARTRIDGE  '
PLUS4_SIGNATURE: Final = b'PLUS4 CARTRIDGE '
VIC20_SIGNATURE: Final = b'VIC20 CARTRIDGE '


@dataclass(frozen=True, slots=True, kw_only=True)
class CRTChip:
    '''One CHIP packet of a CRT image.

       `offset` is the position of the ROM data of the chip in the image, and
       `size` is the number of bytes of ROM data.'''
    chip_type: int
    bank: int
    load_address: int
    offset: int
    size: int

    @property
    def info(self: Self) -> InfoDict:
        '''User-facing information about the chip.'''
        return {
            'chip_type': _CHIP_TYPES[self.chip_type] if self.chip_type < len(_CHIP_TYPES) else f'Unknown ({self.chip_type})',
            'bank': self.bank,
            'load_address': self.load_address,
            'size': self.size,
        }


def chips_offset(header_length: int) -> int:
    '''Return the offset of the first CHIP packet for the header length recorded in a CRT header.'''
    return HEADER_SIZE if header_length == _SHORT_HEADER_LENGTH else header_length


def read_chips(source: ROBinary) -> tuple[CRTChip, ...]:
    '''Read the CHIP packets of a CRT image, raising ValueError if they do not exactly fill the rest of the image.

       Packets must start with `CHIP`, record a packet length covering at least
       their header and ROM data, and lie entirely within the image.'''
    with stream_lock(source), preserve_stream_position(source):
        size = file_size(source)
        source.seek(0x10)
        offset = chips_offset(int.from_bytes(source.read(4), 'big'))
        if offset < HEADER_SIZE or offset > size:
            raise ValueError('Invalid CRT header length')
        chips = []
        while offset < size:
            source.seek(offset)
            header = source.read(CHIP_HEADER_SIZE)
            if len(header) != CHIP_HEADER_SIZE or header[:4] != _CHIP_MAGIC:
                raise ValueError(f'Missing CHIP packet at offset 0x{offset:x}')
            length = int.from_bytes(header[0x4:0x8], 'big')
            rom_size = int.from_bytes(header[0xe:0x10], 'big')
            if length < CHIP_HEADER_SIZE + rom_size or offset + length > size:
                raise ValueError(f'Invalid length of CHIP packet at offset 0x{offset:x}')
            chips.append(CRTChip(
                chip_type=int.from_bytes(header[0x8:0xa], 'big'),
                bank=int.from_bytes(header[0xa:0xc], 'big'),
                load_address=int.from_bytes(header[0xc:0xe], 'big'),
                offset=offset + CHIP_HEADER_SIZE,
                size=rom_size,
            ))
            offset += length
        if not chips:
            raise ValueError('CRT image holds no CHIP packets')
        return tuple(chips)


def _validate_header_length(length: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the CRT header length leaves room for the name and lies within the file.'''
    offset = chips_offset(length)
    if HEADER_SIZE <= offset <= file_size(file):
        return (True, '')
    return (False, f'Invalid CRT header length 0x{length:x}')


def _validate_version(version: int) -> ValidationStatus:
    '''Validate that the CRT version is one defined by the specification.'''
    if version in _VERSIONS:
        return (True, '')
    return (False, f'Unsupported CRT version {version >> 8}.{version & 0xff:02d}')


def _parse_name(header: BaseHeader) -> str:
    '''Decode the NUL-padded cartridge name.'''
    raw = header.fields.get_value(bytes, 'Cartridge Name')
    return raw.split(b'\0', 1)[0].decode('latin-1').rstrip(' ')


def header_fields() -> tuple[HeaderFieldMeta, ...]:
    '''Return the fields of the 64-byte CRT header.'''
    return (
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=0x10),
        HeaderFieldMeta(name='Header Length', type=FieldType.INTEGER, size=4, little_endian=False),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='Hardware Type ID', type=FieldType.INTEGER, size=2, little_endian=False),
        HeaderFieldMeta(name='EXROM Line', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='GAME Line', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Hardware Subtype', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Reserved', type=FieldType.FIXED_STRING, size=5),
        HeaderFieldMeta(name='Cartridge Name', type=FieldType.FIXED_STRING, size=0x20),
    )


def header_data(hardware_types: Mapping[int, str]) -> tuple[HeaderDataMeta, ...]:
    '''Return the data entries of a CRT header, validating hardware types against `hardware_types`.'''
    def validate_type(hardware_type: int) -> ValidationStatus:
        if hardware_type in hardware_types:
            return (True, '')
        return (False, f'{hardware_type} is not a recognized CRT hardware type')

    def parse_type(header: BaseHeader) -> str:
        hardware_type = header.fields.get_value(int, 'Hardware Type ID')
        return hardware_types.get(hardware_type, f'Unknown ({hardware_type})')

    return (
        HeaderDataMeta(name='Header Length', type=int, validator=_validate_header_length),
        HeaderDataMeta(name='Version', type=int, validator=_validate_version),
        HeaderDataMeta(name='Hardware Type ID', type=int, validator=validate_type),
        HeaderDataMeta(name='Hardware Type', parser=parse_type),
        HeaderDataMeta(name='Hardware Subtype', type=int),
        HeaderDataMeta(name='Cartridge Name', parser=_parse_name),
    )


def header_regex(signature: bytes) -> re.Pattern[bytes]:
    '''Return the regular expression matching the 64-byte CRT header of a machine.'''
    return re.compile(re.escape(signature) + rb'.{48}', re.DOTALL)


class CRTCartridge(FlatROM, base=True):
    '''Base class for VICE CRT cartridge images.

       The CHIP packets must exactly fill the image after the header. The
       `chips` property lists them in the order they are stored.'''
    __slots__ = ('_chips',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self._chips = read_chips(self._parts['patched'])

    @classmethod
    def _header_valid(cls: type[CRTCartridge], header: FixedHeader | VariableHeader, rom: ROBinary) -> bool | None:
        valid = super()._header_valid(header, rom)
        if valid is False:
            return False
        try:
            read_chips(rom)
        except ValueError:
            return False
        return True

    @property
    def chips(self: Self) -> tuple[CRTChip, ...]:
        '''The CHIP packets of the image, in the order they are stored.'''
        return self._chips

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {'chips': tuple(chip.info for chip in self._chips)}


def contiguous_chips(rom: ROM, base: int, sizes: Collection[int]) -> tuple[CRTChip, ...]:
    '''Return the CHIP packets of a generic CRT cartridge that hold one contiguous block of ROM starting at `base`.

       The image must be a generic cartridge (hardware type 0) whose chips are
       all in bank 0 and, sorted by load address, follow each other without gaps
       or overlaps from `base`, adding up to one of `sizes`. Raises ValueError
       otherwise.'''
    if not isinstance(rom, CRTCartridge):
        raise ValueError(f'{rom.META.id} is not a CRT cartridge image')
    header = next(iter(rom.headers.values()))
    if header['Hardware Type ID'].value != 0:
        raise ValueError('Only generic CRT cartridges hold a raw dump')
    chips = tuple(sorted(rom.chips, key=lambda c: c.load_address))
    address = base
    for chip in chips:
        if chip.bank or chip.load_address != address or not chip.size:
            raise ValueError('CRT image does not hold one contiguous block of ROM')
        address += chip.size
    if address - base not in sizes:
        raise ValueError(f'CRT image holds {address - base} bytes of ROM, which is not a raw dump size')
    return chips


def read_chips_data(rom: ROM, chips: Sequence[CRTChip]) -> bytes:
    '''Read and join the ROM data of `chips` from the patched data of `rom`.'''
    data = rom['patched']
    with stream_lock(data), preserve_stream_position(data):
        chunks = []
        for chip in chips:
            data.seek(chip.offset)
            chunks.append(data.read(chip.size))
        return b''.join(chunks)


def read_patched(rom: ROM) -> bytes:
    '''Read the whole patched data of `rom`.'''
    data = rom['patched']
    with stream_lock(data), preserve_stream_position(data):
        data.seek(0)
        return data.read()


def write_crt(
    target: Path,
    signature: bytes,
    chips: Sequence[tuple[int, int, bytes]],
    *,
    version: int,
    exrom: int = 0,
    game: int = 0,
) -> None:
    '''Write a CRT image of a generic cartridge with an empty name and one ROM CHIP packet per item of `chips`.

       Each item of `chips` holds the bank, the load address, and the ROM data
       of a chip.'''
    header = (
        signature
        + HEADER_SIZE.to_bytes(4, 'big')
        + version.to_bytes(2, 'big')
        + bytes((0, 0, exrom, game))
        + bytes(6 + 0x20)
    )
    with new_output(target) as out:
        out.write(header)
        for bank, address, data in chips:
            out.write(
                _CHIP_MAGIC
                + (CHIP_HEADER_SIZE + len(data)).to_bytes(4, 'big')
                + bytes(2)
                + bank.to_bytes(2, 'big')
                + address.to_bytes(2, 'big')
                + len(data).to_bytes(2, 'big')
                + data
            )
