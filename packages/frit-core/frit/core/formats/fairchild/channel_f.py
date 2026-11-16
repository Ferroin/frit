# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Fairchild Channel F ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.types.frozen',
    'frit.core.util',
    'itertools',
    'os',
    're',
    'typing',
)

import os
import re

from itertools import islice
from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.frozen import frozendict
from ...util import file_size

if TYPE_CHECKING:
    from typing import Final

    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

PLATFORM: Final = Platform.FAIRCHILD_CHANNEL_F

# The address at which a cartridge is mapped, which follows the BIOS.
_CARTRIDGE_BASE: Final = 0x0800

# The size of the address space of the F8.
_ADDRESS_SPACE: Final = 0x1_0000

# The size of the smallest ROM chip used by cartridges.
_MIN_ROM_SIZE: Final = 0x400

# The byte that the BIOS requires at the start of a cartridge before it
# passes control to it.
_CARTRIDGE_MARKER: Final = 0x55

# PI (call) and JMP instructions with a target below $2000, which is
# where the BIOS and the cartridges without additional hardware are
# mapped. Addresses of the F8 are big-endian.
_CALL_OR_JUMP: Final = re.compile(rb'[\x28\x29][\x00-\x1f]')

# Minimum number of such instructions needed for a match.
_MIN_CALL_OR_JUMP_HITS: Final = 16


def _looks_like_channel_f(data: bytes) -> bool:
    '''Heuristically check whether data looks like a Channel F ROM.

       Cartridges are mapped right after the BIOS of the console, at
       $0800. The BIOS only passes control to a cartridge, at $0802,
       if its first byte is 0x55. A single byte is too little to
       recognize a cartridge by, so this additionally checks that the
       data holds several F8 call and jump instructions that target
       the area in which the BIOS and the cartridge are mapped.

       The required number of instructions and the range of their
       targets were chosen by examining dumps of commercial
       cartridges. They are not documented properties of the format.'''
    return data[0] == _CARTRIDGE_MARKER and len(tuple(islice(_CALL_OR_JUMP.finditer(data), _MIN_CALL_OR_JUMP_HITS))) == _MIN_CALL_OR_JUMP_HITS


class ChannelF(
    FlatROM,
    name='Fairchild Channel F Cartridge Dump',
    id='fairchild-channel-f-raw',
    aliases=frozenset({
        'channel-f-raw',
        'channelf-raw',
        'chf-raw',
    }),
    file_extensions=frozenset({
        '.chf',
        '.bin',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=_MIN_ROM_SIZE,
        maximum=_ADDRESS_SPACE - _CARTRIDGE_BASE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Fairchild Channel F format ROMs.

       These are raw dumps of the cartridge ROM, which is mapped at
       $0800 and can extend up to the end of the address space, and
       are at least 1 KiB in size. The
       only structure they have is their first byte, which the BIOS of
       the console requires to be 0x55 and which is too little to
       recognize them by.

       Files with a matching extension are additionally checked
       heuristically for that byte and for call and jump instructions
       that target the area in which the BIOS and the cartridge are
       mapped, reporting FormatMatch.HEURISTIC_MATCH if the check
       passes. The number of instructions and the range of their
       targets were chosen by examining dumps of commercial cartridges.

       Images in the Videocart image format, which also use the `.chf`
       extension but start with a `CHANNEL F` signature, are handled by
       the Videocart class.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[ChannelF], file: ROBinary, size: int) -> bool:
        return _looks_like_channel_f(file.read(size))


VIDEOCART_HEADER_REGEX: Final = re.compile(rb'CHANNEL F {7}.{17}', re.DOTALL)

# Size of the fixed part of the file header, which ends with the length
# of the name of the Videocart that follows it.
_FIXED_HEADER_SIZE: Final = 0x21

# The file header and every packet are zero-padded to multiples of this.
_ALIGNMENT: Final = 0x10

# Size of the header of a packet.
_PACKET_HEADER_SIZE: Final = 0x10

_PACKET_SIGNATURE: Final = b'CHIP'

# The only major version of the format that is defined.
_KNOWN_MAJOR_VERSION: Final = 1

_HARDWARE_TYPES: Final = frozendict({
    0x0000: 'Videocart',
    0x0001: 'Videocart 10 (Maze)',
    0x0002: 'Videocart 18 (Hangman)',
    0x0003: 'ROM+RAM (With 3853)',
    0x0004: 'SABA Videoplay 20',
    0x0005: 'Flashcart',
})

# Chip types, mapped to their names and whether packets of them carry data.
_CHIP_TYPES: Final = frozendict({
    0x0000: ('ROM', True),
    0x0001: ('RAM', False),
    0x0002: ('LED', True),
    0x0003: ('NVRAM', True),
})


def _align(size: int) -> int:
    '''Round a size up to the alignment of the header and the packets.'''
    return -(-size // _ALIGNMENT) * _ALIGNMENT


def _parse_version(header: BaseHeader) -> str:
    '''Parse the format version, whose high byte is the major version.'''
    v = header.fields.get_value(int, 'Format Version')

    return f'{v >> 8}.{v & 0xff:02d}'


def _validate_version(version: str) -> ValidationStatus:
    '''Validate that the major version of the format is known.'''
    if int(version.split('.', 1)[0]) == _KNOWN_MAJOR_VERSION:
        return (True, '')

    return (False, 'Unknown major version')


def _parse_hardware_type(header: BaseHeader) -> str:
    '''Parse the hardware type of the cartridge.'''
    v = header.fields.get_value(int, 'Hardware Type')

    return _HARDWARE_TYPES.get(v, f'Unknown ({v:#06x})')


def _read_name(header: BaseHeader, file: ROBinary) -> bytes:
    '''Read the encoded name of the Videocart, which follows the fixed part of the header.'''
    length = header.fields.get_value(int, 'Name Length')
    file.seek(_FIXED_HEADER_SIZE, os.SEEK_SET)

    return file.read(length)


def _parse_name(header: BaseHeader, file: ROBinary) -> str:
    '''Parse the name of the Videocart.'''
    return _read_name(header, file).decode('utf-8', errors='replace')


def _validate_name(_name: str, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the name of the Videocart is complete and valid UTF-8.'''
    raw = _read_name(header, file)

    if len(raw) != header.fields.get_value(int, 'Name Length'):
        return (False, 'Name is truncated')

    try:
        raw.decode('utf-8')
    except UnicodeDecodeError:
        return (False, 'Name is not valid UTF-8')

    return (True, '')


def _validate_header_length(length: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the header length is aligned, covers the name, and fits in the file.'''
    if length % _ALIGNMENT:
        return (False, 'Header length is not a multiple of 16')

    if length < _FIXED_HEADER_SIZE + header.fields.get_value(int, 'Name Length'):
        return (False, 'Header length does not cover the name')

    if length > file_size(file):
        return (False, 'Header length exceeds the file size')

    return (True, '')


def _walk_packets(header: BaseHeader, file: ROBinary) -> tuple[list[str], str]:
    '''Walk the packets that follow the file header.

       Returns descriptions of the packets that could be read, and a
       description of the first problem found, which is empty if there
       is none.'''
    packets: list[str] = []
    size = file_size(file)
    pos = header.fields.get_value(int, 'Header Length')

    if pos >= size:
        return (packets, 'No packets present')

    while pos < size:
        file.seek(pos, os.SEEK_SET)
        raw = file.read(_PACKET_HEADER_SIZE)

        if len(raw) < _PACKET_HEADER_SIZE:
            return (packets, f'Truncated packet header at {pos:#x}')

        if raw[0x0:0x4] != _PACKET_SIGNATURE:
            return (packets, f'Missing packet signature at {pos:#x}')

        length = int.from_bytes(raw[0x4:0x8], 'little')
        chip = int.from_bytes(raw[0x8:0xa], 'little')
        bank = int.from_bytes(raw[0xa:0xc], 'little')
        address = int.from_bytes(raw[0xc:0xe], 'little')
        mem_size = int.from_bytes(raw[0xe:0x10], 'little')

        if chip not in _CHIP_TYPES:
            return (packets, f'Unknown chip type {chip:#06x} at {pos:#x}')

        name, has_data = _CHIP_TYPES[chip]
        packets.append(f'{name} at ${address:04X}, {mem_size:#x} bytes, bank {bank}')
        with_data = _PACKET_HEADER_SIZE + _align(mem_size)

        # Packets without data are allowed to declare a length that
        # includes the size of their memory region, as the bin2chf
        # converter of the format writes them that way without writing
        # any data, so they always end after their header.
        if length != with_data and (has_data or length != _PACKET_HEADER_SIZE):
            return (packets, f'Invalid packet length {length:#x} at {pos:#x}')

        if address + mem_size > _ADDRESS_SPACE:
            return (packets, f'Memory region exceeds the address space at {pos:#x}')

        length = length if has_data else _PACKET_HEADER_SIZE

        if pos + length > size:
            return (packets, f'Truncated packet at {pos:#x}')

        pos += length

    return (packets, '')


def _parse_packets(header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse descriptions of the packets that follow the file header.'''
    return _walk_packets(header, file)[0]


def _validate_packets(_packets: list[str], header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the structure of the packets that follow the file header.'''
    if header.fields.get_value(int, 'Header Length') > file_size(file):
        return (None, '')

    error = _walk_packets(header, file)[1]

    return (not error, error)


class VideocartHeader(
    FixedHeader,
    name='Videocart image file header',
    regex=VIDEOCART_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Signature',
            type=FieldType.FIXED_STRING,
            size=16,
        ),
        HeaderFieldMeta(
            name='Header Length',
            type=FieldType.INTEGER,
            size=4,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Format Version',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Hardware Type',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.FIXED_STRING,
            size=8,
        ),
        HeaderFieldMeta(
            name='Name Length',
            type=FieldType.INTEGER,
            size=1,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Signature',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Header Length',
            validator=_validate_header_length,
        ),
        HeaderDataMeta(
            name='Format Version',
            parser=_parse_version,
            validator=_validate_version,
        ),
        HeaderDataMeta(
            name='Hardware Type',
            parser=_parse_hardware_type,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Name',
            parser=_parse_name,
            validator=_validate_name,
        ),
        HeaderDataMeta(
            name='Packets',
            parser=_parse_packets,
            validator=_validate_packets,
        ),
    ),
):
    '''Class for the file headers of Videocart images.

       The file header consists of the following fields, with all
       integers being little-endian:

       - the signature ‘CHANNEL F’, padded with spaces to 16 bytes;
       - the length of the file header as a 32-bit integer, which is
         a multiple of 16 as the header is zero-padded, and which may
         cover extra data after the name that is ignored;
       - the version of the format as a 16-bit integer, with the major
         version in the high byte and the minor version in the low byte;
       - the hardware type of the cartridge as a 16-bit integer;
       - 8 reserved bytes;
       - the length of the name of the Videocart as an 8-bit integer,
         followed by the name itself, encoded as UTF-8.

       Only the fixed part of the file header up to the length of the
       name is stored in this header. The name, and the packets that
       follow the file header, are read from the file when they are
       parsed.

       Each packet describes a region of memory of the cartridge,
       and consists of the signature ‘CHIP’, the total length of the
       packet as a 32-bit integer, and the chip type, bank number,
       starting address, and size of the region as 16-bit integers. ROM,
       LED, and NVRAM packets are followed by the contents of the region,
       zero-padded to a multiple of 16 bytes. RAM packets have no data,
       but their length is allowed to include the size of the region
       as if they did, as the bin2chf converter of the format writes
       them that way. RAM packets always end after their header.

       The signature must be present for the class to recognize the
       header. The header length, the major version, the hardware
       type, the name, and the structure of the packets are additionally
       validated.'''
    __slots__ = ()


class Videocart(
    FlatROM,
    name='Fairchild Channel F Videocart Image',
    id='fairchild-channel-f-chf',
    aliases=frozenset({
        'videocart',
        'chf-image',
    }),
    file_extensions=frozenset({
        '.chf',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=_align(_FIXED_HEADER_SIZE),
    ),
    headers=(
        VideocartHeader,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Fairchild Channel F ROMs in the Videocart image format.

       These consist of a file header starting with the signature
       ‘CHANNEL F’, which holds the name and hardware type of the
       Videocart, followed by packets that describe the memory regions
       of the cartridge and hold the contents of those that have any.'''
    __slots__ = ()


FAIRCHILD_CHANNEL_F: Final = CompoundROMFormat(
    name='Fairchild Channel F Cartridge',
    id='fairchild-channel-f',
    aliases=frozenset({
        'channel-f',
        'chf',
    }),
    platform=PLATFORM,
    formats=(
        Videocart,
        ChannelF,
    ),
)
