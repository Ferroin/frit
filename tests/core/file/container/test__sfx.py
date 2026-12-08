# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.container._sfx

   The executable headers are built by tests.helpers.executable_stub(),
   following the specifications it names. Invalid headers are made by
   changing single fields of them.'''

import os

from struct import pack, pack_into
from typing import TYPE_CHECKING
lazy from concurrent.futures import ThreadPoolExecutor
lazy from unittest.mock import Mock

import pytest

from frit.core.types.format import FormatMatch
from tests.helpers import executable_stub
lazy import frit.core.file.container._sfx as sfx_module

lazy from frit.core.file.container._sfx import SCAN_LIMIT, OffsetFile, SFXArchive, archive_offset, find_archive, is_executable

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import BinaryIO, Final

    from frit.core.types.file import ROBinaryFile

KINDS: Final = ('dos', 'pe', 'pe64', 'ne', 'elf32', 'elf64', 'macho', 'fat')


def _changed(kind: str, offset: int, value: bytes) -> bytes:
    data = bytearray(executable_stub(kind))
    data[offset:offset + len(value)] = value
    return bytes(data)


def _relocations(count: int, offset: int) -> bytes:
    data = bytearray(executable_stub('dos'))
    pack_into('<H', data, 0x06, count)
    pack_into('<H', data, 0x18, offset)
    return bytes(data)


def _truncated(kind: str, size: int) -> bytes:
    return executable_stub(kind)[:size]


@pytest.mark.parametrize('kind', KINDS)
def test_valid_executables(kind: str, tmp_path: Path) -> None:
    '''Each supported kind of executable header MUST be accepted, including with data after it.'''
    path = tmp_path / 'stub.exe'
    path.write_bytes(executable_stub(kind) + b'archive data')
    assert is_executable(path)


def test_byte_swapped_dos_magic(tmp_path: Path) -> None:
    '''DOS executables MAY use the ZM magic number.'''
    path = tmp_path / 'stub.exe'
    path.write_bytes(_changed('dos', 0, b'ZM'))
    assert is_executable(path)


def test_short_dos_executable(tmp_path: Path) -> None:
    '''A DOS executable too short to have a new executable header offset MUST be checked as a DOS executable.'''
    path = tmp_path / 'stub.exe'
    # e_magic, e_cblp, e_cp, e_crlc, e_cparhdr, then filler up to the 48-byte image size.
    path.write_bytes(pack('<2s4H', b'MZ', 0x30, 1, 0, 2) + bytes(0x26))
    assert is_executable(path)


def test_new_header_ignored_without_relocation_offset(tmp_path: Path) -> None:
    '''An NE signature MUST be ignored when the relocation table offset is not past it, leaving the DOS header to be checked.'''
    path = tmp_path / 'stub.exe'
    data = bytearray(executable_stub('ne'))
    pack_into('<H', data, 0x18, 0x1C)
    path.write_bytes(bytes(data))
    assert is_executable(path)
    # The DOS image would then extend past the end of the file.
    pack_into('<H', data, 0x04, 2)
    path.write_bytes(bytes(data))
    assert not is_executable(path)


@pytest.mark.parametrize('data', (
    pytest.param(b'', id='empty'),
    pytest.param(b'not an executable' * 0x10, id='other'),
    pytest.param(_truncated('dos', 0x1B), id='dos-truncated'),
    pytest.param(_changed('dos', 0x02, pack('<H', 0x200)), id='dos-last-page'),
    pytest.param(_changed('dos', 0x04, pack('<H', 0)), id='dos-no-pages'),
    pytest.param(_changed('dos', 0x04, pack('<H', 2)), id='dos-image-past-end'),
    pytest.param(_changed('dos', 0x08, pack('<H', 1)), id='dos-header-too-small'),
    pytest.param(_changed('dos', 0x08, pack('<H', 0x21)), id='dos-header-past-image'),
    pytest.param(_relocations(1, 0x10), id='dos-relocations-in-header'),
    pytest.param(_relocations(0x10, 0x30), id='dos-relocations-past-header'),
    pytest.param(_truncated('pe', 0x50), id='pe-truncated'),
    pytest.param(_changed('pe', 0x46, pack('<H', 0)), id='pe-no-sections'),
    pytest.param(_changed('pe', 0x46, pack('<H', 97)), id='pe-too-many-sections'),
    pytest.param(_changed('pe', 0x54, pack('<H', 0x5F)), id='pe-optional-header-too-small'),
    pytest.param(_changed('pe64', 0x54, pack('<H', 0x6F)), id='pe64-optional-header-too-small'),
    pytest.param(_changed('pe', 0x58, pack('<H', 0x107)), id='pe-optional-header-magic'),
    pytest.param(_changed('pe', 0x46, pack('<H', 96)), id='pe-sections-past-end'),
    pytest.param(_truncated('elf64', 0x3F), id='elf-truncated'),
    pytest.param(_changed('elf64', 0x04, b'\x03'), id='elf-class'),
    pytest.param(_changed('elf64', 0x05, b'\x03'), id='elf-data'),
    pytest.param(_changed('elf64', 0x06, b'\x02'), id='elf-ident-version'),
    pytest.param(_changed('elf64', 0x10, pack('<H', 1)), id='elf-relocatable'),
    pytest.param(_changed('elf64', 0x14, pack('<I', 2)), id='elf-version'),
    pytest.param(_changed('elf32', 0x28, pack('>H', 0x40)), id='elf-header-size'),
    pytest.param(_changed('elf64', 0x36, pack('<H', 0x20)), id='elf-program-header-size'),
    pytest.param(_changed('elf64', 0x38, pack('<H', 0)), id='elf-no-program-headers'),
    pytest.param(_changed('elf64', 0x38, pack('<H', 2)), id='elf-program-headers-past-end'),
    pytest.param(_truncated('macho', 0x1F), id='macho-truncated'),
    pytest.param(_changed('macho', 0x0C, pack('<I', 1)), id='macho-object'),
    pytest.param(_changed('macho', 0x10, pack('<I', 0)), id='macho-no-commands'),
    pytest.param(_changed('macho', 0x14, pack('<I', 4)), id='macho-commands-too-small'),
    pytest.param(_changed('macho', 0x14, pack('<I', 0x18)), id='macho-commands-past-end'),
    pytest.param(pack('>IHH', 0xCAFEBABE, 0, 52) + bytes(0x40), id='java-class'),
    pytest.param(_changed('fat', 0x04, pack('>I', 0)), id='fat-no-architectures'),
    pytest.param(_changed('fat', 0x04, pack('>I', 2)), id='fat-truncated'),
    pytest.param(_changed('fat', 0x10, pack('>I', 0x10)), id='fat-overlapping-headers'),
    pytest.param(_changed('fat', 0x14, pack('>I', 0x100)), id='fat-past-end'),
))
def test_invalid_executables(data: bytes, tmp_path: Path) -> None:
    '''Data without a valid executable header MUST NOT be accepted.'''
    path = tmp_path / 'stub.exe'
    path.write_bytes(data)
    assert not is_executable(path)


def test_big_endian_macho_and_fat64(tmp_path: Path) -> None:
    '''Big-endian Mach-O executables and 64-bit universal binaries MUST be accepted.'''
    thin = pack('>IiiIIII', 0xFEEDFACE, 0x12, 0, 2, 1, 0x10, 0) + pack('>II', 0x01, 0x10) + bytes(8)
    path = tmp_path / 'thin'
    path.write_bytes(thin)
    assert is_executable(path)
    fat = pack('>II', 0xCAFEBABF, 1) + pack('>iiQQII', 0x12, 0, 0x28, len(thin), 0, 0) + thin
    path.write_bytes(fat)
    assert is_executable(path)


def test_unreadable_executable(tmp_path: Path) -> None:
    '''Files that cannot be read MUST NOT be accepted.'''
    assert not is_executable(tmp_path / 'missing.exe')
    assert not is_executable(tmp_path)


def test_find_archive(tmp_path: Path) -> None:
    '''Each offset up to the limit at which the signature starts and the check passes MUST be yielded, in order.'''
    path = tmp_path / 'stub.exe'
    data = bytearray(SCAN_LIMIT + 0x20)
    for offset, value in ((0x10, b'SIGa'), (0x20, b'SIGb'), (0x30, b'SIGa'), (SCAN_LIMIT, b'SIGa'), (SCAN_LIMIT + 8, b'SIGa')):
        data[offset:offset + 4] = value
    path.write_bytes(bytes(data))
    seen = []

    def check(view: memoryview) -> bool:
        seen.append(len(view))
        return view[3] == ord('a')

    assert tuple(find_archive(path, b'SIG', check)) == (0x10, 0x30, SCAN_LIMIT)
    assert seen == [len(data) - 0x10, len(data) - 0x20, len(data) - 0x30, 0x20]


def test_offset_file(tmp_path: Path) -> None:
    '''OffsetFile MUST present the data from its offset as a seekable file of its own.'''
    path = tmp_path / 'stub.exe'
    path.write_bytes(b'stub' + b'0123456789')

    with OffsetFile(path, 4) as file:
        assert file.name == str(path)
        assert file.readable() and file.seekable()
        assert file.tell() == 0
        assert file.read(3) == b'012'
        assert file.seek(2, os.SEEK_CUR) == 5
        assert file.read() == b'56789'
        assert file.seek(-2, os.SEEK_END) == 8
        assert file.read() == b'89'
        assert file.seek(1) == 1
        buffer = bytearray(2)
        assert file.readinto(buffer) == 2 and buffer == b'12'

        with pytest.raises(ValueError, match='Negative'):
            file.seek(-1)

        with pytest.raises(ValueError, match='Negative'):
            file.seek(-11, os.SEEK_END)

        with pytest.raises(ValueError, match='whence'):
            file.seek(0, 3)

    assert file.closed


def test_offset_file_failed_seek(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The file MUST be closed when seeking to the offset fails.'''
    path = tmp_path / 'stub.exe'
    path.write_bytes(b'data')
    opened = []
    original = sfx_module.open_shared

    def open_file(file_path: Path | str) -> BinaryIO:
        file = original(file_path)
        opened.append(file)
        return file

    monkeypatch.setattr(sfx_module, 'open_shared', open_file)

    with pytest.raises(OSError):
        OffsetFile(path, -1)

    assert opened[0].closed


def test_archive_offset_cache(tmp_path: Path) -> None:
    '''Offsets MUST be reused while the file is unchanged, and looked for again once it changes.'''
    path = tmp_path / 'stub.exe'
    path.write_bytes(b'one')
    locate = Mock(return_value=3)
    assert archive_offset(path, locate) == 3
    assert archive_offset(path, locate) == 3
    locate.assert_called_once_with(path)
    path.write_bytes(b'longer')
    assert archive_offset(path, locate) == 3
    assert locate.call_count == 2


def test_archive_offset_concurrent(tmp_path: Path) -> None:
    '''Concurrent lookups MUST all return the offset.'''
    path = tmp_path / 'stub.exe'
    path.write_bytes(b'data')

    def locate(_path: Path) -> int:
        return 7

    with ThreadPoolExecutor(8) as executor:
        assert set(executor.map(lambda _: archive_offset(path, locate), range(0x40))) == {7}


@pytest.fixture
def sfx_format() -> Callable[[bool], type[SFXArchive]]:
    '''Return a factory for an unregistered SFXArchive subclass whose archive check returns the given result.'''
    def make(found: bool) -> type[SFXArchive]:
        class Example(SFXArchive, name='Example', id='example-sfx', file_extensions=frozenset({'.exe'}), priority=300):
            __slots__ = ()

            @property
            def members(self: Example) -> tuple[str, ...]:
                return ()

            def open_member(self: Example, member: str) -> ROBinaryFile:
                raise KeyError(member)

            @classmethod
            def _archive_match(cls: type[Example], path: Path) -> bool:
                return found

        return Example

    return make


@pytest.mark.parametrize(('stub', 'found', 'expected', 'unnamed'), (
    (True, True, FormatMatch.FULL_MATCH, FormatMatch.STRUCTURE_MATCH),
    (True, False, FormatMatch.NO_MATCH, FormatMatch.NO_MATCH),
    (False, True, FormatMatch.NO_MATCH, FormatMatch.NO_MATCH),
))
def test_sfx_match(
    stub: bool, found: bool, expected: FormatMatch, unnamed: FormatMatch, tmp_path: Path,
    sfx_format: Callable[[bool], type[SFXArchive]],
) -> None:
    '''Self-extracting formats MUST only match executables that hold an archive, and never by extension alone.'''
    fmt = sfx_format(found)
    data = executable_stub() if stub else b'not an executable'
    named = tmp_path / 'file.exe'
    named.write_bytes(data)
    other = tmp_path / 'file.bin'
    other.write_bytes(data)
    assert fmt.file_match(named) is expected
    assert fmt.file_match(other) is FormatMatch.NO_MATCH
    assert fmt.file_match(other, ignore_extensions=True) is unnamed
