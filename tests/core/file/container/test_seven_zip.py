# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.container.seven_zip'''

from typing import TYPE_CHECKING
lazy import zlib

lazy from io import BytesIO

import pytest
lazy import py7zr

from tests.helpers import executable_stub, load_seven_zip_fallback, requires_native
lazy import frit.core.file.container.seven_zip as seven_zip

lazy from frit.core.file.exceptions import ContainerError
lazy from frit.core.file.node import ArchiveMemberDirectory, ArchiveMemberFile, get_node
lazy from frit.core.file.tempfile import SpooledCompressedTempFile
lazy from frit.core.rom.hash import RecordedDigest
lazy from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from types import ModuleType
    from typing import Final

    from frit.core.file.node import Archive

MEMBERS: Final = (
    ('a.txt', b'AAAA'),
    ('b.bin', b'BBBBBBBB'),
    ('sub/c.dat', b'CCC'),
)


@pytest.fixture
def fallback_seven_zip() -> ModuleType:
    return load_seven_zip_fallback()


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


def test_open_member_contents(tmp_path: Path, fallback_seven_zip: ModuleType) -> None:
    '''Each member MUST return only its own contents from position 0, in any order.'''
    archive = fallback_seven_zip.SevenZip(make_archive(tmp_path))
    for name, data in (*MEMBERS, *reversed(MEMBERS), MEMBERS[0]):
        with archive.open_member(name) as member:
            assert member.tell() == 0
            assert member.read() == data
        checksum = archive.member_hashes(name)['crc32']
        assert (checksum.type, checksum.value, checksum.valid) == ('crc32', f'{zlib.crc32(data):08x}', True)
        assert archive.member_digests(name) == {'crc32': RecordedDigest(type='crc32', value=checksum.value)}
    assert archive.member_hashes('empty/') == {}
    assert archive.member_digests('empty/') == {}


def test_solid_member_prefixes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fallback_seven_zip: ModuleType) -> None:
    '''Selected members of a solid archive MUST share one extraction and keep only the requested prefix.'''
    calls: list[tuple[str, ...]] = []
    original = py7zr.SevenZipFile.extract

    def extract(self: py7zr.SevenZipFile, *, targets: list[str], factory: py7zr.WriterFactory) -> None:
        calls.append(tuple(targets))
        original(self, targets=targets, factory=factory)

    monkeypatch.setattr(py7zr.SevenZipFile, 'extract', extract)
    archive = fallback_seven_zip.SevenZip(make_archive(tmp_path))
    assert archive.read_member_prefixes((), 3) == {}
    assert archive.read_member_prefixes(('a.txt', 'b.bin', 'sub/c.dat'), 4) == {'a.txt': b'AAAA', 'b.bin': b'BBBB', 'sub/c.dat': b'CCC'}
    assert calls == [('a.txt', 'b.bin', 'sub/c.dat')]


def test_open_member_missing(tmp_path: Path, fallback_seven_zip: ModuleType) -> None:
    '''Unknown members MUST raise KeyError.'''
    with pytest.raises(KeyError):
        fallback_seven_zip.SevenZip(make_archive(tmp_path)).open_member('missing')


def test_open_member_directory(tmp_path: Path, fallback_seven_zip: ModuleType) -> None:
    '''Directory members MUST use a trailing slash and produce an empty file.'''
    archive = fallback_seven_zip.SevenZip(make_archive(tmp_path))
    assert archive.members == ('a.txt', 'b.bin', 'sub/c.dat', 'empty/')
    with archive.open_member('empty/') as member:
        assert member.read() == b''
    with pytest.raises(KeyError):
        archive.open_member('empty')


def test_open_member_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fallback_seven_zip: ModuleType) -> None:
    '''A failed extraction MUST close its temporary file and leave the archive usable.'''
    archive = fallback_seven_zip.SevenZip(make_archive(tmp_path))
    created: list[SpooledCompressedTempFile] = []

    def record() -> SpooledCompressedTempFile:
        created.append(SpooledCompressedTempFile())
        return created[-1]

    def fail(self: object, filename: str) -> None:
        raise RuntimeError('Unexpected failure')

    monkeypatch.setattr(fallback_seven_zip, 'SpooledCompressedTempFile', record)
    monkeypatch.setattr(fallback_seven_zip._factory_type(), 'create', fail)
    with pytest.raises(RuntimeError, match='Unexpected failure'):
        archive.open_member('a.txt')
    assert created[0].closed
    monkeypatch.undo()
    with archive.open_member('b.bin') as member:
        assert member.read() == b'BBBBBBBB'


def test_factory_rejects_other_members(fallback_seven_zip: ModuleType) -> None:
    '''The writer factory MUST refuse members other than the requested one.'''
    with SpooledCompressedTempFile() as file:
        with pytest.raises(RuntimeError, match='Unexpected 7-Zip member'):
            fallback_seven_zip._factory_type()({'a.txt': file}, None).create('b.bin')


def test_extract_all(tmp_path: Path, fallback_seven_zip: ModuleType) -> None:
    '''Extracting every member MUST write each member's own data.'''
    archive = fallback_seven_zip.SevenZip(make_archive(tmp_path))
    target = tmp_path / 'out'
    archive.extract_all(target)
    for name, data in MEMBERS:
        assert (target / name).read_bytes() == data
    assert (target / 'empty').is_dir()


@pytest.mark.parametrize('directory_first', (False, True))
def test_extract_all_directory_entries(directory_first: bool, tmp_path: Path, fallback_seven_zip: ModuleType) -> None:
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
    fallback_seven_zip.SevenZip(path).extract_all(target)
    assert (target / 'sub' / 'c.dat').read_bytes() == b'CCC'


def test_member_nodes(tmp_path: Path, fallback_seven_zip: ModuleType) -> None:
    '''Directory and file entries MUST map to the matching archive member nodes.'''
    path = make_archive(tmp_path)
    get_node(path, fallback_seven_zip.SevenZip)
    assert isinstance(get_node(path / 'empty'), ArchiveMemberDirectory)
    assert isinstance(get_node(path / 'sub'), ArchiveMemberDirectory)
    member = get_node(path / 'a.txt')
    assert isinstance(member, ArchiveMemberFile)
    with member.open('r') as data:
        assert data.read() == b'AAAA'


def test_io_adapter(fallback_seven_zip: ModuleType) -> None:
    with SpooledCompressedTempFile() as file:
        adapter = fallback_seven_zip._factory_type()({'member': file}, None).create('member')
        assert adapter.write(bytearray(b'abcdef')) == 6
        adapter.flush()
        assert adapter.seek(2) == 2
        assert adapter.size() == 6
        assert file.tell() == 2
        assert adapter.read(2) == b'cd'
        assert adapter.read() == b'ef'
        assert adapter.seek(0) == 0
        assert adapter.read(None) == b'abcdef'


def test_optional_native_backend_unavailable(fallback_seven_zip: ModuleType) -> None:
    assert tuple(fmt.META.id for fmt in fallback_seven_zip.FORMATS) == ('7z', '7z-sfx')
    assert not hasattr(fallback_seven_zip, 'NativeSevenZip')
    assert fallback_seven_zip.FORMATS == (fallback_seven_zip.SevenZip, fallback_seven_zip._PySevenZipSFX)


def test_structure_match(tmp_path: Path, fallback_seven_zip: ModuleType) -> None:
    '''Only files starting with the 7-Zip signature MUST match the fallback format's structure.'''
    other = tmp_path / 'other.7z'
    other.write_bytes(b'not a 7-Zip archive')
    assert fallback_seven_zip.SevenZip.check_structure(make_archive(tmp_path))
    assert not fallback_seven_zip.SevenZip.check_structure(other)
    assert not fallback_seven_zip.SevenZip._structure_match(tmp_path / 'missing.7z')


@pytest.mark.parametrize('native', (False, pytest.param(True, marks=requires_native('seven_zip'))))
def test_solid_expansion_limit(tmp_path: Path, fallback_seven_zip: ModuleType, native: bool) -> None:
    '''Reading a small solid member still checks any larger member the decoder must traverse.'''
    from frit.core.file.expansion import ExpansionLimitError, get_max_expanded_size, set_max_expanded_size

    path = make_archive(tmp_path)
    archive = (seven_zip if native else fallback_seven_zip).SevenZip(path)
    previous = get_max_expanded_size()
    try:
        set_max_expanded_size(4)
        with archive.open_member('a.txt') as member:
            assert member.read() == b'AAAA'
        with pytest.raises(ExpansionLimitError):
            archive.open_member('sub/c.dat')
    finally:
        set_max_expanded_size(previous)


def test_detection_without_py7zr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Checking a 7-Zip signature MUST defer loading py7zr even when the native backend is absent.'''
    import sys

    monkeypatch.setitem(sys.modules, 'py7zr', None)
    module = load_seven_zip_fallback()
    path = tmp_path / 'archive.7z'
    path.write_bytes(b'7z\xbc\xaf\x27\x1c')
    assert module.SevenZip.check_structure(path)


@requires_native('seven_zip')
def test_native_backend_excludes_py7zr(tmp_path: Path) -> None:
    from frit.core.registry import CONTAINER_REGISTRY

    path = make_archive(tmp_path)
    assert isinstance(get_node(path), seven_zip.NativeSevenZip)
    assert seven_zip.SevenZip is seven_zip.NativeSevenZip
    assert seven_zip.FORMATS == (seven_zip.NativeSevenZip, seven_zip.NativeSevenZipSFX)
    assert CONTAINER_REGISTRY.formats['7z'] is seven_zip.NativeSevenZip
    assert CONTAINER_REGISTRY.formats['7z-sfx'] is seven_zip.NativeSevenZipSFX
    for selector in ('7z', '7-zip', '7zip'):
        assert not isinstance(get_node(path, skip_container_formats=(selector,)), seven_zip.NativeSevenZip)
    archive = seven_zip.NativeSevenZip(path)
    assert archive.read_member_prefixes(('b.bin', 'sub/c.dat'), 2) == {'b.bin': b'BB', 'sub/c.dat': b'CC'}
    assert archive.member_hashes('b.bin')['crc32'].valid
    assert archive.member_digests('b.bin') == {'crc32': RecordedDigest(type='crc32', value=f'{zlib.crc32(b"BB" * 4):08x}')}
    assert archive.member_digests('empty/') == {}
    with archive.open_member('empty/') as directory:
        assert directory.read() == b''


@requires_native('seven_zip')
def test_native_open_without_py7zr(get_test_data: Callable[[str], Path]) -> None:
    '''Detect and extract a 7-Zip member with py7zr blocked in a fresh process.'''
    import subprocess
    import sys

    script = '''
import sys
from pathlib import Path

gil_enabled = sys._is_gil_enabled()
sys.modules['py7zr'] = None
from frit.core.file.container.seven_zip import NativeSevenZip
from frit.core.file.node import get_node

archive = get_node(Path(sys.argv[1]))
assert isinstance(archive, NativeSevenZip)
with archive.open_member('test.dat') as member:
    assert member.read()
assert 'bcj._bcj' not in sys.modules
assert sys._is_gil_enabled() == gil_enabled
'''
    result = subprocess.run(
        (sys.executable, '-I', '-c', script, str(get_test_data('case1.7z'))),
        capture_output=True, text=True, check=False, timeout=15,
    )
    assert result.returncode == 0, result.stderr


@requires_native('seven_zip')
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


def test_split_fallback(
    tmp_path: Path, fallback_seven_zip: ModuleType, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = make_archive(tmp_path)
    data = path.read_bytes()
    first = path.with_suffix('.7z.001')
    second = path.with_suffix('.7z.002')
    first.write_bytes(data[:35])
    second.write_bytes(data[35:])
    with monkeypatch.context() as patch:
        patch.setattr(fallback_seven_zip.py7zr, 'SevenZipFile', None)
        assert fallback_seven_zip.SevenZip.check_structure(first)
        second.write_bytes(data[35:-1] + bytes((data[-1] ^ 1,)))
        assert not fallback_seven_zip.SevenZip.check_structure(first)
    second.write_bytes(data[35:])
    archive = fallback_seven_zip.SevenZip(first)
    for name, contents in MEMBERS:
        with archive.open_member(name) as member:
            assert member.read() == contents
    assert archive.read_member_prefixes(('b.bin', 'a.txt'), 2) == {'b.bin': b'BB', 'a.txt': b'AA'}
    second.unlink()
    assert not fallback_seven_zip.SevenZip.check_structure(first)


def make_sfx(tmp_path: Path, kind: str = 'pe') -> Path:
    '''Create a self-extracting 7-Zip archive whose stub holds a signature header with a CRC that does not match.'''
    archive = make_archive(tmp_path).read_bytes()
    # The start header CRC covers the 20 bytes after it, as described in 7-Zip's DOC/7zFormat.txt.
    decoy = archive[:0x08] + bytes(4) + archive[0x0C:0x20]
    path = tmp_path / 'setup.exe'
    path.write_bytes(executable_stub(kind) + decoy + archive)
    return path


def _check_sfx(fmt: type[Archive], path: Path) -> None:
    archive = get_node(path)
    assert isinstance(archive, fmt)
    assert set(archive.members) == {'a.txt', 'b.bin', 'sub/c.dat', 'empty/'}
    with archive.open_member('sub/c.dat') as member:
        assert member.read() == b'CCC'
    assert archive.member_hashes('b.bin')['crc32'].valid


@pytest.mark.parametrize('kind', ('dos', 'pe64', 'macho'))
def test_sfx_fallback(kind: str, tmp_path: Path, fallback_seven_zip: ModuleType) -> None:
    '''Self-extracting 7-Zip archives MUST be found after the first signature header with a valid CRC.'''
    fmt = fallback_seven_zip._PySevenZipSFX
    path = make_sfx(tmp_path, kind)
    assert fmt.file_match(path) is FormatMatch.FULL_MATCH
    assert not fmt.META.writable
    archive = fmt(path)
    assert set(archive.members) == {'a.txt', 'b.bin', 'sub/c.dat', 'empty/'}
    with archive.open_member('sub/c.dat') as member:
        assert member.read() == b'CCC'
    assert archive.read_member_prefixes(('a.txt',), 2) == {'a.txt': b'AA'}
    assert archive.member_hashes('b.bin')['crc32'].valid


def test_sfx_fallback_encrypted_header(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fallback_seven_zip: ModuleType) -> None:
    '''Self-extracting archives that py7zr cannot open without a password MUST NOT match, instead of causing an error.'''
    def fail(*_args: object, **_kwargs: object) -> None:
        raise py7zr.exceptions.PasswordRequired([], 'encrypted')

    path = make_sfx(tmp_path)
    monkeypatch.setattr(py7zr, 'SevenZipFile', fail)
    assert fallback_seven_zip._PySevenZipSFX.file_match(path) is FormatMatch.NO_MATCH


def test_sfx_fallback_no_archive(tmp_path: Path, fallback_seven_zip: ModuleType) -> None:
    '''Executables without a valid signature header MUST NOT match, nor archives without a stub.'''
    fmt = fallback_seven_zip._PySevenZipSFX
    path = tmp_path / 'setup.exe'
    path.write_bytes(executable_stub() + b'7z\xbc\xaf\x27\x1c' + bytes(0x40))
    assert fmt.file_match(path) is FormatMatch.NO_MATCH
    with pytest.raises(OSError, match='No 7-Zip archive'):
        fmt(path)
    assert fmt.file_match(make_archive(tmp_path), ignore_extensions=True) is FormatMatch.NO_MATCH


@requires_native('seven_zip')
@pytest.mark.parametrize('kind', ('pe', 'elf32', 'fat'))
def test_sfx_native(kind: str, tmp_path: Path) -> None:
    '''The native engine MUST read self-extracting 7-Zip archives after the first signature header with a valid CRC.'''
    from frit.core.registry import CONTAINER_REGISTRY

    path = make_sfx(tmp_path, kind)
    assert CONTAINER_REGISTRY.detect_format(path) == [(seven_zip.NativeSevenZipSFX, FormatMatch.FULL_MATCH)]
    assert not seven_zip.NativeSevenZipSFX.META.writable
    _check_sfx(seven_zip.NativeSevenZipSFX, path)


@requires_native('seven_zip')
def test_sfx_native_no_archive(tmp_path: Path) -> None:
    '''Executables MUST NOT match without a signature header with a valid CRC, or an archive the engine can open.'''
    fmt = seven_zip.NativeSevenZipSFX
    path = tmp_path / 'setup.exe'
    path.write_bytes(executable_stub())
    assert fmt.file_match(path) is FormatMatch.NO_MATCH
    archive = make_archive(tmp_path).read_bytes()
    # A valid start header pointing past the end of the file.
    path.write_bytes(executable_stub() + archive[:0x20])
    assert fmt.file_match(path) is FormatMatch.NO_MATCH
    assert not fmt.check_structure(tmp_path / 'missing.exe')


@requires_native('seven_zip')
def test_anti_items_are_not_visible_and_keep_extraction_indices(tmp_path: Path) -> None:
    from io import BytesIO

    import frit.native.seven_zip as native
    path = tmp_path / 'anti.7z'
    with path.open('w+b') as destination:
        native.write(destination, [
            native.WriteMember(member=native.Member(name='a-removed', anti=True), source=None),
            native.WriteMember(member=native.Member(name='z-live', size=4), source=BytesIO(b'live')),
        ])
    archive = get_node(path, seven_zip.NativeSevenZip)
    assert archive.members == ('z-live',)
    with archive.open_member('z-live') as stream:
        assert stream.read() == b'live'


def test_prefix_writer_limit(fallback_seven_zip: ModuleType) -> None:
    '''Prefix writers MUST keep only the requested prefix while accepting all written data.'''
    with SpooledCompressedTempFile() as file:
        writer = fallback_seven_zip._factory_type()({'a.txt': file}, 3).create('a.txt')
        assert writer.write(b'ab') == 2
        assert writer.write(b'cd') == 2
        assert writer.write(b'ef') == 2
        file.seek(0)
        assert file.read() == b'abc'


def test_open_handle_failure_closes_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fallback_seven_zip: ModuleType) -> None:
    path = make_archive(tmp_path)
    opened: list[BytesIO] = []

    def source(path: Path) -> BytesIO:
        opened.append(BytesIO(path.read_bytes()))
        return opened[-1]

    def fail(*_args: object, **_kwargs: object) -> None:
        raise py7zr.exceptions.Bad7zFile('damaged')

    monkeypatch.setattr(fallback_seven_zip.SevenZip, '_source', staticmethod(source))
    monkeypatch.setattr(py7zr, 'SevenZipFile', fail)
    with pytest.raises(ContainerError, match='damaged') as raised:
        fallback_seven_zip.SevenZip(path)
    assert type(raised.value.__cause__) is py7zr.exceptions.Bad7zFile
    assert opened
    assert all(stream.closed for stream in opened)


@pytest.mark.parametrize('error', ('CrcError', 'AbsolutePathError', 'PasswordRequired'))
def test_member_prefixes_archive_error(
    error: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fallback_seven_zip: ModuleType,
) -> None:
    '''Prefix reads MUST return None when extraction fails, so members can be read individually.'''
    def fail(*_args: object, **_kwargs: object) -> None:
        raise getattr(py7zr.exceptions, error)(0, 1, 'a.txt')

    archive = fallback_seven_zip.SevenZip(make_archive(tmp_path))
    monkeypatch.setattr(py7zr.SevenZipFile, 'extract', fail)
    assert archive.read_member_prefixes(('a.txt',), 4) is None


def test_member_hashes_crc_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fallback_seven_zip: ModuleType) -> None:
    error: Exception = py7zr.exceptions.CrcError(0, 1, 'a.txt')

    def fail(*_args: object, **_kwargs: object) -> None:
        raise error

    archive = fallback_seven_zip.SevenZip(make_archive(tmp_path))
    monkeypatch.setattr(py7zr.SevenZipFile, 'extract', fail)
    assert archive.member_hashes('a.txt')['crc32'].valid is False

    # Only a checksum mismatch makes the recorded checksum invalid.
    error = py7zr.exceptions.UnsupportedCompressionMethodError(b'', 'unsupported')
    with pytest.raises(ContainerError) as raised:
        archive.member_hashes('a.txt')
    assert raised.value.__cause__ is error


@requires_native('seven_zip')
def test_native_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors of the native engine MUST be raised as ContainerError.'''
    engine = seven_zip._NATIVE
    path = make_archive(tmp_path)
    archive = seven_zip.NativeSevenZip(path)

    def fail(*_args: object, **_kwargs: object) -> None:
        raise engine.ArchiveError('damaged')

    monkeypatch.setattr(engine, 'extract', fail)
    # Only a checksum mismatch makes the recorded checksum invalid.
    for read in (archive.open_member, archive.member_hashes):
        with pytest.raises(ContainerError, match='damaged') as raised:
            read('a.txt')
        assert type(raised.value.__cause__) is engine.ArchiveError

    damaged = tmp_path / 'damaged.7z'
    damaged.write_bytes(path.read_bytes()[:40])
    with pytest.raises(ContainerError):
        seven_zip.NativeSevenZip(damaged)

    monkeypatch.setattr(engine, 'write', fail)
    writer = seven_zip.NativeSevenZip._new_archive(tmp_path / 'created.7z', seven_zip.NativeSevenZip.check_flags({}))
    with pytest.raises(ContainerError, match='damaged'):
        writer.close()


@requires_native('seven_zip')
def test_native_writer_directories_and_close(tmp_path: Path) -> None:
    '''Directory members MUST be written without data, and closing a writer again MUST do nothing.'''
    path = tmp_path / 'created.7z'
    writer = seven_zip.NativeSevenZip._new_archive(path, seven_zip.NativeSevenZip.check_flags({}))
    seven_zip.NativeSevenZip._new_member(writer, 'empty/', BytesIO())
    seven_zip.NativeSevenZip._new_member(writer, 'a.txt', BytesIO(b'contents'))
    writer.close()
    writer.close()
    archive = seven_zip.NativeSevenZip(path)
    assert set(archive.members) == {'empty/', 'a.txt'}
    with archive.open_member('a.txt') as member:
        assert member.read() == b'contents'


@requires_native('seven_zip')
def test_native_invalid_level() -> None:
    with pytest.raises(ValueError, match='between 0 and 9'):
        seven_zip.NativeSevenZip.check_flags({'level': 10})


@requires_native('seven_zip')
def test_native_writer_failure_removes_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: object) -> None:
        raise MemoryError

    monkeypatch.setattr(seven_zip, '_Writer', fail)
    path = tmp_path / 'created.7z'
    with pytest.raises(MemoryError):
        seven_zip.NativeSevenZip._new_archive(path, seven_zip.NativeSevenZip.check_flags({}))
    assert not path.exists()


@requires_native('seven_zip')
def test_native_split_structure_match(tmp_path: Path) -> None:
    '''The first volume of a numbered split MUST match by opening the whole set.'''
    data = make_archive(tmp_path).read_bytes()
    first = tmp_path / 'split.7z.001'
    first.write_bytes(data[:17])
    (tmp_path / 'split.7z.002').write_bytes(data[17:])
    assert seven_zip.NativeSevenZip._structure_match(first)
    (tmp_path / 'split.7z.002').write_bytes(b'damaged')
    assert not seven_zip.NativeSevenZip._structure_match(first)
