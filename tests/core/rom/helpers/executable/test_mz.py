# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for DOS MZ and Windows NE, LE, LX, PE, and PE32+ executable header parsing.

   The layouts follow the MZ header with its new header offset at 0x3C, the NE and LE/LX headers as parsed by
   frit.core.rom.helpers.executable.mz, and the PE COFF and optional headers of Microsoft's PE format specification.'''

from io import BytesIO
from typing import TYPE_CHECKING
lazy import struct

import pytest

from frit.core.rom.helpers.executable.mz import parse_le_lx, parse_mz, parse_ne, parse_pe
lazy from frit.core.rom.helpers.executable.mz import InvalidMZ, PESection

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Self

_NEW_HEADER = 0x40
_NE_FIELDS = 27
_LE_LX_FIELDS = 19


def _mz(
    *,
    signature: bytes = b'MZ',
    pages: int = 1,
    last_page: int = 0x40,
    header_paragraphs: int = 4,
    relocations: int = 0,
    relocation_offset: int = 0x1c,
    new_header: int | None = _NEW_HEADER,
    size: int = 0x40,
) -> bytearray:
    data = bytearray(size)
    struct.pack_into(
        '<2s13H', data, 0, signature, last_page, pages, relocations, header_paragraphs, 1, 0xffff,
        0x10, 0x100, 0, 0x20, 0x30, relocation_offset, 0,
    )
    if new_header is not None and size >= 0x40:
        struct.pack_into('<I', data, 0x3c, new_header)
    return data


def _ne(*, target_os: int = 2, truncate: bool = False) -> bytes:
    fields: list[bytes | int] = [0] * _NE_FIELDS
    fields[0] = b'NE'
    fields[1], fields[2] = 5, 10
    fields[6], fields[7] = 0x0a, 0x02
    fields[14] = 0x0001_0020
    fields[15] = 0x0002_0400
    fields[16] = 3
    fields[23] = target_os
    header = struct.pack('<2sBBHHIBBHHHHHHIIIHHHHHHBBHH', *fields)
    return bytes(_mz()) + (header[:8] if truncate else header)


def _le_lx(*, signature: bytes = b'LX', cpu: int = 2, byte_order: int = 0, word_order: int = 0, page_size: int = 0x1000,
           truncate: bool = False) -> bytes:
    fields: list[bytes | int] = [0] * _LE_LX_FIELDS
    fields[:14] = [signature, byte_order, word_order, cpu, 0, 1, 7, 0x200, 4, 1, 0x10, 2, 0x2000, page_size]
    header = struct.pack('<2sBBHIIHIIIIIIIIIIII', *fields)
    return bytes(_mz()) + (header[:8] if truncate else header)


def _pe(
    *,
    plus: bool = False,
    optional_size: int | None = None,
    optional_magic: int | None = None,
    machine: int = 0x014c,
    subsystem: int = 3,
    section_offset: int | None = None,
    truncate_coff: bool = False,
) -> bytes:
    if plus:
        optional = bytearray(struct.pack('<HBBIIIIIQ', 0x020b, 14, 0, 0x200, 0x200, 0, 0x1000, 0x1000, 0x1_4000_0000))
    else:
        optional = bytearray(struct.pack('<HBBIIIIIII', 0x010b, 14, 0, 0x200, 0x200, 0, 0x1000, 0x1000, 0x2000, 0x40_0000))
    optional += bytes(0xe0 - len(optional))
    if optional_magic is not None:
        struct.pack_into('<H', optional, 0, optional_magic)
    struct.pack_into('<H', optional, 0x44, subsystem)
    size = 0xe0 if optional_size is None else optional_size
    coff = struct.pack('<HHIIIHH', machine, 1, 0x5f00_0000, 0, 0, size, 0x0102)
    if truncate_coff:
        return bytes(_mz()) + b'PE\x00\x00' + coff[:10]
    head = bytes(_mz()) + b'PE\x00\x00' + coff + bytes(optional[:size])
    data_offset = len(head) + 40
    section = struct.pack('<8sIIIIIIHHI', b'.text', 0x10, 0x1000, 0x10, data_offset if section_offset is None else section_offset,
                          0, 0, 0, 0, 0x6000_0020)
    return head + section + bytes(0x10)


class _FailingRead(BytesIO):
    '''A stream that fails to read, as a device error would.'''
    def read(self: Self, size: int | None = -1, /) -> bytes:
        raise OSError('read failed')


def test_parse_mz_without_new_header() -> None:
    '''An MZ header in a file too small for a new header offset MUST be read without an extended signature.'''
    stream = BytesIO(bytes(_mz(signature=b'ZM', header_paragraphs=2, size=0x20, relocations=1)))
    stream.seek(9)

    header = parse_mz(stream)

    assert header.signature == 'ZM'
    assert (header.pages, header.last_page_bytes, header.relocations, header.header_paragraphs) == (1, 0x40, 1, 2)
    assert (header.initial_ss, header.initial_sp, header.initial_ip, header.initial_cs) == (0x10, 0x100, 0x20, 0x30)
    assert header.new_header_offset is None
    assert header.extended_signature is None
    assert stream.tell() == 9


@pytest.mark.parametrize('new_header,extension,offset,signature', (
    (0, b'', None, None),
    (0x3f, b'', None, None),
    (0x1000, b'', None, None),
    (_NEW_HEADER, b'XX\x00\x00', _NEW_HEADER, None),
    (_NEW_HEADER, b'LE\x00\x00', _NEW_HEADER, 'LE'),
    (_NEW_HEADER, b'PE\x00\x00', _NEW_HEADER, 'PE'),
))
def test_parse_mz_new_header(new_header: int, extension: bytes, offset: int | None, signature: str | None) -> None:
    '''The new header offset MUST only be reported when it points past the MZ header and within the file.'''
    data = bytes(_mz(new_header=new_header)) + extension
    header = parse_mz(BytesIO(data))
    assert header.new_header_offset == offset
    assert header.extended_signature == signature


@pytest.mark.parametrize('data,message', (
    (b'MZ' + bytes(25), 'too small'),
    (bytes(_mz(signature=b'XY')), 'signature'),
    (bytes(_mz(header_paragraphs=1)), 'header size'),
    (bytes(_mz(header_paragraphs=8)), 'header size'),
    (bytes(_mz(pages=0)), 'page count'),
    (bytes(_mz(last_page=513)), 'page count'),
    (bytes(_mz(relocations=1, relocation_offset=0x10)), 'relocation table'),
    (bytes(_mz(relocations=16, relocation_offset=0x1c)), 'relocation table'),
))
def test_parse_mz_invalid(data: bytes, message: str) -> None:
    '''MZ headers that are truncated, have a wrong signature, or are inconsistent MUST be rejected with InvalidMZ.'''
    with pytest.raises(InvalidMZ, match=message):
        parse_mz(BytesIO(data))


def test_parse_ne() -> None:
    '''NE headers MUST report the linker version, flags, segment count, entry registers, and target OS.'''
    header = parse_ne(BytesIO(_ne()))
    assert header.linker_version == (5, 10)
    assert (header.program_flags, header.application_flags, header.segment_count) == (0x0a, 0x02, 3)
    assert (header.initial_cs, header.initial_ip, header.initial_ss, header.initial_sp) == (1, 0x20, 2, 0x400)
    assert header.target_os == 'Windows'


@pytest.mark.parametrize('data,message', (
    (_le_lx(), 'Not an NE executable'),
    (_ne(truncate=True), 'past end of file'),
    (_ne(target_os=6), 'target OS'),
))
def test_parse_ne_invalid(data: bytes, message: str) -> None:
    '''Files that are not NE executables or have invalid NE headers MUST be rejected with InvalidMZ.'''
    with pytest.raises(InvalidMZ, match=message):
        parse_ne(BytesIO(data))


@pytest.mark.parametrize('signature,cpu,byte_order,cpu_name,order_name', (
    (b'LX', 2, 0, '386', 'little'),
    (b'LE', 0x99, 1, '0x0099', 'big'),
))
def test_parse_le_lx(signature: bytes, cpu: int, byte_order: int, cpu_name: str, order_name: str) -> None:
    '''LE and LX headers MUST report their byte order, CPU, using a hexadecimal value for unknown CPUs, and entry points.'''
    header = parse_le_lx(BytesIO(_le_lx(signature=signature, cpu=cpu, byte_order=byte_order, word_order=byte_order)))
    assert header.signature == signature.decode()
    assert (header.byte_order, header.word_order, header.cpu) == (order_name, order_name, cpu_name)
    assert (header.target_os, header.module_version, header.module_flags, header.page_count) == ('OS/2', 7, 0x200, 4)
    assert (header.eip_object, header.eip, header.esp_object, header.esp, header.page_size) == (1, 0x10, 2, 0x2000, 0x1000)


@pytest.mark.parametrize('data,message', (
    (_ne(), 'Not an LE or LX executable'),
    (_le_lx(truncate=True), 'past end of file'),
    (_le_lx(byte_order=2), 'byte or word order'),
    (_le_lx(word_order=2), 'byte or word order'),
    (_le_lx(page_size=0), 'page size'),
))
def test_parse_le_lx_invalid(data: bytes, message: str) -> None:
    '''Files that are not LE or LX executables or have invalid headers MUST be rejected with InvalidMZ.'''
    with pytest.raises(InvalidMZ, match=message):
        parse_le_lx(BytesIO(data))


@pytest.mark.parametrize('plus,machine,subsystem,image_base,machine_name,subsystem_name', (
    (False, 0x014c, 3, 0x40_0000, 'I386', 'Windows CUI'),
    (True, 0x9999, 99, 0x1_4000_0000, '0x9999', '0x0063'),
))
def test_parse_pe(plus: bool, machine: int, subsystem: int, image_base: int, machine_name: str, subsystem_name: str) -> None:
    '''PE32 and PE32+ headers MUST report the machine, subsystem, entry point, image base, and sections.'''
    data = _pe(plus=plus, machine=machine, subsystem=subsystem)
    header = parse_pe(BytesIO(data))
    assert header.is_pe32_plus is plus
    assert (header.machine, header.subsystem) == (machine_name, subsystem_name)
    assert (header.timestamp, header.characteristics) == (0x5f00_0000, 0x0102)
    assert (header.entry_point, header.image_base) == (0x1000, image_base)
    assert header.sections == (
        PESection(name='.text', virtual_size=0x10, virtual_address=0x1000, raw_size=0x10, raw_offset=len(data) - 0x10,
                  characteristics=0x6000_0020),
    )


def test_parse_pe_section_without_raw_data() -> None:
    '''Sections without raw data in the file MUST NOT be checked against the size of the file.'''
    header = parse_pe(BytesIO(_pe(section_offset=0)))
    assert header.sections[0].raw_offset == 0


@pytest.mark.parametrize('data,message', (
    (_ne(), 'Not a PE executable'),
    (_pe(truncate_coff=True), 'COFF header extends past end of file'),
    (_pe(optional_size=0x40), 'optional header or section table'),
    (_pe(optional_magic=0x0107), 'optional header magic'),
    (_pe(section_offset=0x10_0000), 'section data extends past end of file'),
))
def test_parse_pe_invalid(data: bytes, message: str) -> None:
    '''Files that are not PE executables or have invalid PE headers MUST be rejected with InvalidMZ.'''
    with pytest.raises(InvalidMZ, match=message):
        parse_pe(BytesIO(data))


@pytest.mark.parametrize('parser,message', (
    (parse_mz, 'Could not read MZ header'),
    (parse_ne, 'Could not read NE header'),
    (parse_le_lx, 'Could not read LE/LX header'),
    (parse_pe, 'Could not read PE header'),
))
def test_read_error(parser: Callable[[BytesIO], object], message: str) -> None:
    '''Read errors MUST be reported as InvalidMZ, and the stream position MUST be restored.'''
    stream = _FailingRead(_pe())
    stream.seek(4)
    with pytest.raises(InvalidMZ, match=message) as error:
        parser(stream)
    assert isinstance(error.value.__cause__, OSError)
    assert stream.tell() == 4
