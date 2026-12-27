# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.container.lha

   The archives are synthetic, built from the level 2 header layout
   described in the LHA header specification ("LHa for UNIX" header.doc):
   a 24-byte fixed part followed by a chain of extended headers, with
   members stored uncompressed (`-lh0-`) and directories as `-lhd-`
   entries. Checksums are CRC-16/ARC.'''

import struct

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from tests.helpers import executable_stub, requires_native
lazy import frit.core.file.container.lha as lha_module

lazy from frit.core.file.container.lha import LHA, LHASFX
lazy from frit.core.file.exceptions import ContainerError
lazy from frit.core.file.node import ArchiveMemberDirectory, ArchiveMemberFile, get_node
lazy from frit.core.registry import CONTAINER_REGISTRY
lazy from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

MEMBERS: Final = (
    ('a.txt', b'AAAA'),
    ('b.bin', b'BBBBBBBB' * 0x200),
    ('sub/c.dat', b'CCC'),
)


def _crc16(data: bytes) -> int:
    '''Compute the CRC-16/ARC checksum used by LHA.'''
    crc = 0

    for byte in data:
        crc ^= byte

        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1

    return crc


def _entry(name: str, data: bytes = b'') -> bytes:
    '''Build a level 2 LHA entry, which is a directory if the name ends with a slash.'''
    directory = name.endswith('/')
    *dirs, base = name.rstrip('/').split('/')

    if directory:
        dirs, base = [*dirs, base], ''

    # The header CRC extended header comes first, so its value is at a fixed offset.
    extended = [(0x00, b'\0\0')]

    if base:
        extended.append((0x01, base.encode()))

    if dirs:
        extended.append((0x02, b''.join(x.encode() + b'\xff' for x in dirs)))

    body = b''.join(struct.pack('<HB', 3 + len(x), kind) + x for kind, x in extended) + b'\0\0'
    method = b'-lhd-' if directory else b'-lh0-'
    header = bytearray(struct.pack('<H5sIIIBBHB', 24 + len(body), method, len(data), len(data), 0, 0x20, 2, _crc16(data), ord('U')))
    header += body
    struct.pack_into('<H', header, 0x1B, _crc16(bytes(header)))
    return bytes(header) + data


def make_archive(tmp_path: Path, name: str = 'archive.lzh') -> Path:
    '''Create an LHA archive containing two files, a directory, and a nested file.'''
    path = tmp_path / name
    path.write_bytes(b''.join(_entry(member, data) for member, data in MEMBERS) + _entry('empty/') + b'\0')
    return path


@requires_native('lhasa')
@pytest.mark.parametrize('name', ('archive.lzh', 'archive.LHA', 'archive.lzs', 'archive.pma'))
def test_detection(name: str, tmp_path: Path) -> None:
    '''LHA archives MUST be detected by their structure and either extension.'''
    path = make_archive(tmp_path, name)
    assert CONTAINER_REGISTRY.detect_format(path)[0][0] is LHA
    assert isinstance(get_node(path), LHA)
    assert LHA.check_structure(path)


@requires_native('lhasa')
def test_structure_mismatch(tmp_path: Path) -> None:
    '''Files that are not LHA archives MUST NOT match.'''
    path = tmp_path / 'other.lzh'
    path.write_bytes(b'This is not an LHA archive.\n' * 0x40)
    assert not LHA.check_structure(path)


@requires_native('lhasa')
def test_open_member_contents(tmp_path: Path) -> None:
    '''Each member MUST return only its own contents, in any order.'''
    archive = LHA(make_archive(tmp_path))
    assert archive.members == ('a.txt', 'b.bin', 'sub/c.dat', 'empty/')
    assert archive.read_member_prefixes(('b.bin', 'a.txt'), 2) == {'b.bin': b'BB', 'a.txt': b'AA'}

    for name, data in (*MEMBERS, *reversed(MEMBERS)):
        with archive.open_member(name) as member:
            assert member.read() == data

    with archive.open_member('empty/') as member:
        assert member.read() == b''


@requires_native('lhasa')
def test_extract_all_and_nodes(tmp_path: Path) -> None:
    '''Extraction MUST write each member's data, and entries MUST map to the matching member nodes.'''
    path = make_archive(tmp_path)
    target = tmp_path / 'out'
    LHA(path).extract_all(target)

    for name, data in MEMBERS:
        assert (target / name).read_bytes() == data

    assert (target / 'empty').is_dir()
    assert isinstance(get_node(path / 'sub'), ArchiveMemberDirectory)
    member = get_node(path / 'sub' / 'c.dat')
    assert isinstance(member, ArchiveMemberFile)

    with member.open('r') as file:
        assert file.read() == b'CCC'


@pytest.mark.parametrize(('level', 'method'), ((0, b'-lh0-'), (1, b'-lz5-'), (2, b'-pm2-'), (3, b'-lh5-')))
def test_optional_native_backend_unavailable(
    level: int, method: bytes, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    '''Plain LHA, LArc, and PMarc MUST match without frit.native.lhasa.'''
    import sys

    from importlib.util import module_from_spec, spec_from_file_location

    monkeypatch.setitem(sys.modules, 'frit.native.lhasa', None)
    name = 'frit.core.file.container._lha_test'
    assert lha_module.__file__ is not None
    spec = spec_from_file_location(name, lha_module.__file__)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    assert module.FORMATS == (module.LHA,)
    assert not hasattr(module, 'LHASFX')

    if level < 2:
        size = 23 if level == 0 else 26
        header = bytearray(size + 2)
        header[0] = size
        header[21:23] = b'\x01a'
    else:
        size = 32 if level == 3 else 26
        header = bytearray(size)
        struct.pack_into('<H', header, 0, 4 if level == 3 else size)
        if level == 3:
            struct.pack_into('<I', header, 24, size)
    header[2:7] = method
    header[20] = level
    if level < 2:
        header[1] = sum(header[2:]) & 0xff

    path = tmp_path / 'archive.lzh'
    path.write_bytes(header)
    assert module.LHA.file_match(path) is FormatMatch.FULL_MATCH
    assert module.LHA.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    with pytest.raises(RuntimeError, match=r'Install frit-core\[lha\]'):
        module.LHA(path)
    path.write_bytes(header[:-1])
    assert not module.LHA.check_structure(path)


@requires_native('lhasa')
@pytest.mark.parametrize('kind', ('dos', 'pe', 'elf64'))
def test_sfx(kind: str, tmp_path: Path) -> None:
    '''Self-extracting LHA archives MUST be detected and read after any valid executable stub.'''
    archive = make_archive(tmp_path).read_bytes()
    path = tmp_path / 'setup.exe'
    path.write_bytes(executable_stub(kind) + archive)
    assert CONTAINER_REGISTRY.detect_format(path) == [(LHASFX, FormatMatch.FULL_MATCH)]
    assert not LHASFX.META.writable
    node = get_node(path)
    assert isinstance(node, LHASFX)
    assert node.members == ('a.txt', 'b.bin', 'sub/c.dat', 'empty/')
    with node.open_member('sub/c.dat') as member:
        assert member.read() == b'CCC'
    assert LHASFX.file_match(tmp_path / 'archive.lzh', ignore_extensions=True) is FormatMatch.NO_MATCH


@requires_native('lhasa')
def test_sfx_skips_stub_header(tmp_path: Path) -> None:
    '''As in lhasa, the first header after an LHA-SFX marker in the stub MUST be skipped.'''
    archive = make_archive(tmp_path).read_bytes()
    path = tmp_path / 'setup.exe'
    path.write_bytes(executable_stub() + b'LHA-SFX' + _entry('stub.bin', b'stub') + archive)
    assert LHASFX(path).members == ('a.txt', 'b.bin', 'sub/c.dat', 'empty/')


@requires_native('lhasa')
def test_sfx_limit(tmp_path: Path) -> None:
    '''As in lhasa, archives MUST only be found within about the first 256 KiB of the file.'''
    archive = make_archive(tmp_path).read_bytes()
    stub = executable_stub('dos')
    path = tmp_path / 'setup.exe'
    path.write_bytes(stub + bytes(0x4_0000 - 0x20 - len(stub)) + archive)
    assert LHASFX.file_match(path) is FormatMatch.FULL_MATCH
    # lhasa checks each 24-byte buffer it reads before the limit, so this starts past that.
    path.write_bytes(stub + bytes(0x4_0000 + 0x18 - len(stub)) + archive)
    assert LHASFX.file_match(path) is FormatMatch.NO_MATCH
    path.write_bytes(executable_stub())
    assert LHASFX.file_match(path) is FormatMatch.NO_MATCH


@pytest.mark.parametrize('header', (
    b'short',
    bytes(32),
    b'\x01\0-lh0-' + bytes(25),
    b'\x20\0-lh0-' + bytes(13) + b'\x04' + bytes(11),
))
def test_invalid_header(tmp_path: Path, header: bytes) -> None:
    path = tmp_path / 'invalid.lzh'
    path.write_bytes(header)
    assert not lha_module._header_match(path)


def test_missing_header(tmp_path: Path) -> None:
    assert not lha_module._header_match(tmp_path / 'missing.lzh')


@requires_native('lhasa')
def test_open_missing_member_closes_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = LHA(make_archive(tmp_path))
    output = BytesIO()
    monkeypatch.setattr(lha_module, 'SpooledCompressedTempFile', lambda: output)
    with pytest.raises(KeyError, match='missing'):
        archive.open_member('missing')
    assert output.closed


@requires_native('lhasa')
def test_damaged_archive(tmp_path: Path) -> None:
    '''Errors of lhasa MUST be raised as ContainerError.'''
    from frit.native.lhasa import ArchiveError

    path = make_archive(tmp_path)
    path.write_bytes(path.read_bytes().replace(b'AAAA', b'AAAB'))
    archive = LHA(path)

    with pytest.raises(ContainerError, match='integrity') as raised:
        archive.open_member('a.txt')
    assert type(raised.value.__cause__) is ArchiveError
    with pytest.raises(ContainerError):
        archive.read_member_prefixes(('a.txt',), 4)

    path.write_bytes(bytes(64))
    with pytest.raises(ContainerError, match='header'):
        LHA(path)
