# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Mac OS Preferred Executable Format container header parsing.

   The layout of the 40-byte container header and the 28-byte section headers follows Apple's Mac OS Runtime
   Architectures documentation of PEF.'''

from io import BytesIO
from typing import TYPE_CHECKING
lazy import struct

import pytest

from frit.core.rom.helpers.executable.pef import PEF_MAGIC
lazy from frit.core.rom.helpers.executable.pef import InvalidPEF, PEFSection, parse_pef

if TYPE_CHECKING:
    from typing import Self

_HEADER_SIZE = 40
_SECTION_SIZE = 28


def _build_pef(
    *,
    magic: bytes = PEF_MAGIC,
    arch: bytes = b'pwpc',
    version: int = 1,
    reserved: int = 0,
    sections: tuple[tuple[int, int, int], ...] = ((0, 8, 0),),
    instantiated: int | None = None,
    payload: bytes = bytes(16),
) -> bytes:
    '''Build a container whose sections are given as (kind, container length, alignment exponent).

       The data of the sections with a container length follows the section table, in order.'''
    table_end = _HEADER_SIZE + len(sections) * _SECTION_SIZE
    count = len(sections)
    header = struct.pack(
        '>8s4sIIIIIHHI', magic, arch, version, 0x1234_5678, 1, 2, 3, count,
        count if instantiated is None else instantiated, reserved,
    )
    table = bytearray()
    offset = table_end
    for kind, length, align in sections:
        table += struct.pack('>iIIIIIBBBB', -1, 0x1000, length * 2, length, length, offset if length else 0, kind, align, 0, 0)
        offset += length
    return header + bytes(table) + payload


def _with_section_count(data: bytes, count: int) -> bytes:
    '''Return a container whose header claims `count` sections, all instantiated.'''
    return data[:32] + struct.pack('>HH', count, count) + data[36:]


class _FailingRead(BytesIO):
    '''A stream that fails to read, as a device error would.'''
    def read(self: Self, size: int | None = -1, /) -> bytes:
        raise OSError('read failed')


def test_parse_pef_sections() -> None:
    '''Sections MUST report their kind, using a hexadecimal kind for unknown kinds, and their alignment in bytes.'''
    stream = BytesIO(_build_pef(arch=b'm68k', sections=((0, 8, 4), (0x20, 0, 0), (4, 8, 2))))
    stream.seek(7)

    header = parse_pef(stream)

    assert header.architecture == 'M68K'
    assert (header.format_version, header.timestamp) == (1, 0x1234_5678)
    assert (header.old_def_version, header.old_imp_version, header.current_version) == (1, 2, 3)
    assert header.instantiated_sections == 3
    table_end = _HEADER_SIZE + 3 * _SECTION_SIZE
    assert header.sections == (
        PEFSection(kind='Code', default_address=0x1000, total_length=16, unpacked_length=8, container_length=8,
                   container_offset=table_end, alignment=16),
        PEFSection(kind='0x20', default_address=0x1000, total_length=0, unpacked_length=0, container_length=0,
                   container_offset=0, alignment=1),
        PEFSection(kind='Loader', default_address=0x1000, total_length=16, unpacked_length=8, container_length=8,
                   container_offset=table_end + 8, alignment=4),
    )
    assert stream.tell() == 7


@pytest.mark.parametrize('data,message', (
    (PEF_MAGIC + bytes(31), 'too small'),
    (_build_pef(magic=b'Joy!pefx'), 'signature'),
    (_build_pef(version=2), 'signature'),
    (_build_pef(reserved=1), 'signature'),
    (_build_pef(arch=b'i386'), 'architecture'),
    (_build_pef(instantiated=2), 'Instantiated section count'),
    (_with_section_count(_build_pef(sections=((0, 0, 0),), payload=b''), 3), 'section table extends past end of file'),
    (_build_pef(sections=((0, 32, 0),)), 'section data extends past end of file'),
))
def test_parse_pef_invalid(data: bytes, message: str) -> None:
    '''Headers that are truncated, have a wrong signature, or are inconsistent MUST be rejected with InvalidPEF.'''
    with pytest.raises(InvalidPEF, match=message):
        parse_pef(BytesIO(data))


def test_parse_pef_section_data_overlapping_table() -> None:
    '''Section data that starts inside the header or section table MUST be rejected.'''
    data = bytearray(_build_pef())
    struct.pack_into('>I', data, _HEADER_SIZE + 20, _HEADER_SIZE)
    with pytest.raises(InvalidPEF, match='section data'):
        parse_pef(BytesIO(bytes(data)))


def test_parse_pef_read_error() -> None:
    '''Read errors MUST be reported as InvalidPEF, and the stream position MUST be restored.'''
    stream = _FailingRead(_build_pef())
    stream.seek(2)
    with pytest.raises(InvalidPEF, match='Could not read') as error:
        parse_pef(stream)
    assert isinstance(error.value.__cause__, OSError)
    assert stream.tell() == 2
