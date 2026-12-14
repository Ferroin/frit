# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Palm OS portable database layout from the Palm File Format Specification.

   https://jichu4n.github.io/palm-pdb/assets/Palm%20File%20Format%20Specification.pdf
'''

from typing import TYPE_CHECKING
lazy from io import BytesIO
lazy from struct import pack

import pytest

from frit.core.formats.palm.palmos import PDB, PQA, PRC, PDBHeader, PQAHeader, PRCHeader
from frit.core.types.format import FormatMatch
from tests.upstream_ids import check_ids
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.header.exceptions import BadHeader

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Self


def _palm_header(
    resource: bool,
    *,
    app_info: int = 0,
    sort_info: int = 0,
    next_list: int = 0,
    count: int = 1,
    db_type: bytes | None = None,
    creator: bytes = b'Test',
) -> bytes:
    resolved_type = db_type if db_type is not None else (b'appl' if resource else b'DATA')
    return pack(
        '>32sHH6I4s4sIIH',
        b'My Palm Archive', int(resource), 2, 0, 0, 0, 0, app_info, sort_info, resolved_type, creator, 0, next_list, count,
    )


@pytest.mark.parametrize('resource', (False, True))
def test_palm_database(resource: bool, tmp_path: Path) -> None:
    fmt, header_type, suffix = (PRC, PRCHeader, '.prc') if resource else (PDB, PDBHeader, '.pdb')
    entry = pack('>4sHI', b'code', 100, 0x5a) if resource else pack('>I4s', 0x58, b'\x40\x00\x12\x34')
    data = _palm_header(resource) + entry + b'\0\0DATA'
    path = tmp_path / f'example{suffix}'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(fmt, FormatMatch.FULL_MATCH)]
    rom = fmt(path)
    check_ids(rom, data)
    header = rom.headers[header_type.META.name]
    assert header['Name'].value == 'My Palm Archive'
    assert header['Creator'].value == b'Test'
    assert header['Version'].value == 2
    assert header['Entry Count'].value == 1
    assert header['Entries'].value == (['code:100'] if resource else ['001234'])
    assert rom['data'].read() == data


def test_palm_database_with_other_extension(tmp_path: Path) -> None:
    path = tmp_path / 'record.prc'
    path.write_bytes(_palm_header(False, count=0))
    assert PRC.file_match(path) == FormatMatch.BAD_STRUCTURE
    assert PDB.file_match(path) == FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize(('offset', 'value'), (
    (0x34, b'\x00\x00\x00\x01'),  # App info offset before the data
    (0x38, b'\x00\x00\x00\xff'),  # Sort info offset beyond EOF
    (0x48, b'\x00\x00\x00\x01'),  # A chained record list
    (0x4c, b'\x00\x02'),          # Directory longer than the file
    (0x4e, b'\x00\x00\x00\xff'),  # Record beyond EOF
    (0x4e, b'\x00\x00\x00\x4d'),  # Record before the directory ends
))
def test_invalid_pdb(offset: int, value: bytes, tmp_path: Path) -> None:
    path = tmp_path / 'invalid.pdb'
    data = bytearray(_palm_header(False) + pack('>I4s', 0x56, bytes(4)) + b'abc')
    data[offset:offset + len(value)] = value
    path.write_bytes(data)
    assert PDB.file_match(path) == FormatMatch.BAD_STRUCTURE


def test_palm_requires_identifiers(tmp_path: Path) -> None:
    path = tmp_path / 'untyped.bin'
    header = _palm_header(False, count=0)
    path.write_bytes(header[:0x3c] + bytes(8) + header[0x44:] + bytes(32))
    assert PDB.file_match(path) == FormatMatch.BAD_STRUCTURE



def test_palm_short_directory_read() -> None:
    class ShortDirectory(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1) -> bytes:
            return super().read(7 if self.tell() == 0x4e else size)

    data = _palm_header(False) + pack('>I4s', 0x56, bytes(4)) + b'abc'
    with pytest.raises(BadHeader):
        PDBHeader(ShortDirectory(data))


def test_palm_pqa(tmp_path: Path) -> None:
    data = _palm_header(False, db_type=b'pqa ', creator=b'clpr') + pack('>I4s', 0x58, b'\x40\x00\x12\x34') + b'\0\0PAGE'
    path = tmp_path / 'clipper.pqa'
    path.write_bytes(data)
    assert FORMAT_REGISTRY.detect_format(path) == [(PQA, FormatMatch.FULL_MATCH)]
    rom = PQA(path)
    check_ids(rom, data)
    header = rom.headers[PQAHeader.META.name]
    assert header['Name'].value == 'My Palm Archive'
    assert header['Type'].value == b'pqa '
    assert header['Creator'].value == b'clpr'
    assert header['Entries'].value == ['001234']
    assert rom['data'].read() == data


def test_palm_pqa_precedence_and_rejection(tmp_path: Path) -> None:
    pqa_data = _palm_header(False, count=0, db_type=b'pqa ', creator=b'clpr')
    bin_path = tmp_path / 'clipper.bin'
    bin_path.write_bytes(pqa_data)
    assert FORMAT_REGISTRY.detect_format(bin_path) == [(PQA, FormatMatch.STRUCTURE_MATCH)]

    pdb_path = tmp_path / 'plain.pqa'
    pdb_path.write_bytes(_palm_header(False, count=0))
    assert PQA.file_match(pdb_path) == FormatMatch.BAD_STRUCTURE
