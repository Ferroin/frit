# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.container.seven_zip'''

from typing import TYPE_CHECKING
lazy import zlib

import pytest
lazy import py7zr

from tests.helpers import requires_native
lazy import frit.core.file.container.seven_zip as seven_zip

lazy from frit.core.file.container.seven_zip import SevenZip, _factory_type
lazy from frit.core.file.node import ArchiveMemberDirectory, ArchiveMemberFile, get_node
lazy from frit.core.file.tempfile import SpooledCompressedTempFile

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

MEMBERS: Final = (
    ('a.txt', b'AAAA'),
    ('b.bin', b'BBBBBBBB'),
    ('sub/c.dat', b'CCC'),
)


def make_archive(tmp_path: Path) -> Path:
    '''Create a 7-Zip archive containing two files, a directory, and a nested file.'''
    path = tmp_path / 'archive.7z'
    directory = tmp_path / 'empty'
    directory.mkdir()
    with py7zr.SevenZipFile(path, 'w') as archive:
        for name, data in MEMBERS:
            archive.writestr(data, name)
        archive.write(directory, 'empty')
    return path


def test_open_member_contents(tmp_path: Path) -> None:
    '''Each member MUST return only its own contents from position 0, in any order.'''
    archive = SevenZip(make_archive(tmp_path))
    for name, data in (*MEMBERS, *reversed(MEMBERS), MEMBERS[0]):
        with archive.open_member(name) as member:
            assert member.tell() == 0
            assert member.read() == data
        checksum = archive.member_hashes(name)['crc32']
        assert (checksum.type, checksum.value, checksum.valid) == ('crc32', f'{zlib.crc32(data):08x}', True)
    assert archive.member_hashes('empty/') == {}


def test_solid_member_prefixes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Selected members of a solid archive MUST share one extraction and keep only the requested prefix.'''
    calls: list[tuple[str, ...]] = []
    original = py7zr.SevenZipFile.extract

    def extract(self: py7zr.SevenZipFile, *, targets: list[str], factory: py7zr.WriterFactory) -> None:
        calls.append(tuple(targets))
        original(self, targets=targets, factory=factory)

    monkeypatch.setattr(py7zr.SevenZipFile, 'extract', extract)
    archive = SevenZip(make_archive(tmp_path))
    assert archive.read_member_prefixes((), 3) == {}
    assert archive.read_member_prefixes(('a.txt', 'b.bin', 'sub/c.dat'), 4) == {'a.txt': b'AAAA', 'b.bin': b'BBBB', 'sub/c.dat': b'CCC'}
    assert calls == [('a.txt', 'b.bin', 'sub/c.dat')]


def test_open_member_missing(tmp_path: Path) -> None:
    '''Unknown members MUST raise KeyError.'''
    with pytest.raises(KeyError):
        SevenZip(make_archive(tmp_path)).open_member('missing')


def test_open_member_directory(tmp_path: Path) -> None:
    '''Directory members MUST use a trailing slash and produce an empty file.'''
    archive = SevenZip(make_archive(tmp_path))
    assert archive.members == ('a.txt', 'b.bin', 'sub/c.dat', 'empty/')
    with archive.open_member('empty/') as member:
        assert member.read() == b''
    with pytest.raises(KeyError):
        archive.open_member('empty')


def test_open_member_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failed extraction MUST close its temporary file and leave the archive usable.'''
    archive = SevenZip(make_archive(tmp_path))
    created: list[SpooledCompressedTempFile] = []

    def record() -> SpooledCompressedTempFile:
        created.append(SpooledCompressedTempFile())
        return created[-1]

    def fail(self: object, filename: str) -> None:
        raise RuntimeError('Unexpected failure')

    monkeypatch.setattr(seven_zip, 'SpooledCompressedTempFile', record)
    monkeypatch.setattr(_factory_type(), 'create', fail)
    with pytest.raises(RuntimeError, match='Unexpected failure'):
        archive.open_member('a.txt')
    assert created[0].closed
    monkeypatch.undo()
    with archive.open_member('b.bin') as member:
        assert member.read() == b'BBBBBBBB'


def test_factory_rejects_other_members() -> None:
    '''The writer factory MUST refuse members other than the requested one.'''
    with SpooledCompressedTempFile() as file:
        with pytest.raises(RuntimeError, match='Unexpected 7-Zip member'):
            _factory_type()({'a.txt': file}, None).create('b.bin')


def test_extract_all(tmp_path: Path) -> None:
    '''Extracting every member MUST write each member's own data.'''
    archive = SevenZip(make_archive(tmp_path))
    target = tmp_path / 'out'
    archive.extract_all(target)
    for name, data in MEMBERS:
        assert (target / name).read_bytes() == data
    assert (target / 'empty').is_dir()


@pytest.mark.parametrize('directory_first', (False, True))
def test_extract_all_directory_entries(directory_first: bool, tmp_path: Path) -> None:
    '''A directory entry and files beneath it MUST extract in either entry order.'''
    path = tmp_path / 'nested.7z'
    directory = tmp_path / 'sub'
    directory.mkdir()
    with py7zr.SevenZipFile(path, 'w') as archive:
        if directory_first:
            archive.write(directory, 'sub')
        archive.writestr(b'CCC', 'sub/c.dat')
        if not directory_first:
            archive.write(directory, 'sub')
    target = tmp_path / 'out'
    SevenZip(path).extract_all(target)
    assert (target / 'sub' / 'c.dat').read_bytes() == b'CCC'


def test_member_nodes(tmp_path: Path) -> None:
    '''Directory and file entries MUST map to the matching archive member nodes.'''
    path = make_archive(tmp_path)
    get_node(path, SevenZip)
    assert isinstance(get_node(path / 'empty'), ArchiveMemberDirectory)
    assert isinstance(get_node(path / 'sub'), ArchiveMemberDirectory)
    member = get_node(path / 'a.txt')
    assert isinstance(member, ArchiveMemberFile)
    with member.open('r') as data:
        assert data.read() == b'AAAA'


def test_io_adapter() -> None:
    with SpooledCompressedTempFile() as file:
        adapter = _factory_type()({'member': file}, None).create('member')
        assert adapter.write(bytearray(b'abcdef')) == 6
        adapter.flush()
        assert adapter.seek(2) == 2
        assert adapter.size() == 6
        assert file.tell() == 2
        assert adapter.read(2) == b'cd'
        assert adapter.read() == b'ef'
        assert adapter.seek(0) == 0
        assert adapter.read(None) == b'abcdef'


def test_optional_native_backend_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from importlib.util import module_from_spec, spec_from_file_location

    monkeypatch.setitem(sys.modules, 'frit.native.7z._seven_zip', None)
    name = 'frit.core.file.container._seven_zip_test'
    assert seven_zip.__file__ is not None
    spec = spec_from_file_location(name, seven_zip.__file__)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    assert module.SevenZip.META.id == '7z-py7zr'
    assert not hasattr(module, 'NativeSevenZip')
    assert module.FORMATS == (module.SevenZip,)


def test_structure_match(tmp_path: Path) -> None:
    '''Only files starting with the 7-Zip signature MUST match the format's structure.'''
    other = tmp_path / 'other.7z'
    other.write_bytes(b'not a 7-Zip archive')
    assert SevenZip.check_structure(make_archive(tmp_path))
    assert not SevenZip.check_structure(other)
    assert not SevenZip._structure_match(tmp_path / 'missing.7z')


def test_detection_without_py7zr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Defining the formats and checking files MUST NOT import py7zr.'''
    import sys

    from importlib.util import module_from_spec, spec_from_file_location

    monkeypatch.setitem(sys.modules, 'py7zr', None)
    name = 'frit.core.file.container._seven_zip_test'
    assert seven_zip.__file__ is not None
    spec = spec_from_file_location(name, seven_zip.__file__)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    path = tmp_path / 'archive.7z'
    path.write_bytes(b'7z\xbc\xaf\x27\x1c')
    assert module.SevenZip.check_structure(path)


@requires_native('7z')
def test_native_backend_precedes_py7zr(tmp_path: Path) -> None:
    from frit.core.registry import CONTAINER_REGISTRY

    path = make_archive(tmp_path)
    assert isinstance(get_node(path), seven_zip.NativeSevenZip)
    assert CONTAINER_REGISTRY.detect_format(path, skip_formats=('7z-native',))[0][0] is SevenZip
    archive = seven_zip.NativeSevenZip(path)
    assert archive.read_member_prefixes(('b.bin', 'sub/c.dat'), 2) == {'b.bin': b'BB', 'sub/c.dat': b'CC'}
    assert archive.member_hashes('b.bin')['crc32'].valid
    with archive.open_member('empty/') as directory:
        assert directory.read() == b''


@requires_native('7z')
def test_native_archive_creation_and_split_detection(tmp_path: Path) -> None:
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'b.txt').write_bytes(b'contents')
    (source / 'a.txt').write_bytes(b'other contents')
    path = tmp_path / 'created.7z'
    created = seven_zip.NativeSevenZip.create(source, path, {'method': 'LZMA2', 'level': 5, 'solid': True})
    expected = {'a.txt': b'other contents', 'b.txt': b'contents'}
    with py7zr.SevenZipFile(path, 'r') as independent:
        assert set(independent.namelist()) == set(expected)
        assert independent.testzip() is None

    data = path.read_bytes()
    first = path.with_suffix('.7z.001')
    second = path.with_suffix('.7z.002')
    first.write_bytes(data[:17])
    second.write_bytes(data[17:])
    split = get_node(first, seven_zip.NativeSevenZip)
    assert set(split.members) == set(created.members)
    for name, contents in expected.items():
        with split.open_member(name) as stream:
            assert stream.read() == contents

    with pytest.raises(FileExistsError):
        seven_zip.NativeSevenZip.create(source, path)
    assert path.read_bytes() == data
