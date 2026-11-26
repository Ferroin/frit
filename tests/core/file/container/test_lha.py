# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.container.lha

   The archives are synthetic, built from the level 2 header layout
   described in the LHA header specification ("LHa for UNIX" header.doc):
   a 24-byte fixed part followed by a chain of extended headers, with
   members stored uncompressed (`-lh0-`) and directories as `-lhd-`
   entries. Checksums are CRC-16/ARC.'''

import struct

from typing import TYPE_CHECKING

import pytest

from tests.helpers import requires_native
lazy import frit.core.file.container.lha as lha_module

lazy from frit.core.file.container.lha import LHA
lazy from frit.core.file.node import ArchiveMemberDirectory, ArchiveMemberFile, get_node
lazy from frit.core.registry import CONTAINER_REGISTRY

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


def test_optional_native_backend_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Without frit.native.lhasa, the module MUST provide no formats.'''
    import sys

    from importlib.util import module_from_spec, spec_from_file_location

    monkeypatch.setitem(sys.modules, 'frit.native.lhasa._lhasa', None)
    name = 'frit.core.file.container._lha_test'
    assert lha_module.__file__ is not None
    spec = spec_from_file_location(name, lha_module.__file__)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    assert not hasattr(module, 'LHA')
    assert module.FORMATS == ()
