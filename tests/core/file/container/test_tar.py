# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.file.container.tar'''

import tarfile

from typing import TYPE_CHECKING, Literal
lazy import errno
lazy import gzip
lazy import os

lazy from concurrent.futures import ThreadPoolExecutor
lazy from io import BytesIO

import pytest

lazy import frit.core.file.container.tar as tar_module

lazy from frit.core.file.container.gzip import GZip
lazy from frit.core.file.container.tar import TAR
lazy from frit.core.file.node import ArchiveMemberDirectory, ArchiveMemberFile, File, get_node
lazy from frit.core.file.tempfile import SpooledCompressedTempFile
lazy from frit.core.registry import CONTAINER_REGISTRY
lazy from frit.core.util import _open_noting, open_shared, track_read_errors

if TYPE_CHECKING:
    from io import BufferedReader
    from pathlib import Path
    from typing import Final

    type _WriteMode = Literal['w', 'w:gz', 'w:bz2', 'w:xz', 'w:zst']

MEMBERS: Final = (
    ('a.txt', b'AAAA'),
    ('b.bin', b'BBBBBBBB' * 0x2000),
    ('sub/c.dat', b'CCC'),
)

#: The file extension and tarfile write mode of each kind of TAR archive.
COMPRESSIONS: Final[tuple[tuple[str, _WriteMode], ...]] = (
    ('.tar', 'w'),
    ('.tar.gz', 'w:gz'),
    ('.tgz', 'w:gz'),
    ('.tar.bz2', 'w:bz2'),
    ('.tar.xz', 'w:xz'),
    ('.tar.zst', 'w:zst'),
)


def _add(archive: tarfile.TarFile, name: str, data: bytes | None = None, kind: bytes = tarfile.REGTYPE) -> None:
    '''Add an entry to a TAR archive, which is a directory when `data` is None.'''
    info = tarfile.TarInfo(name)

    if data is None:
        info.type = tarfile.DIRTYPE
    else:
        info.type = kind
        info.size = len(data) if kind == tarfile.REGTYPE else 0

    if kind == tarfile.SYMTYPE:
        info.linkname = 'a.txt'

    archive.addfile(info, BytesIO(data) if data is not None and kind == tarfile.REGTYPE else None)


def make_archive(tmp_path: Path, extension: str = '.tar', mode: _WriteMode = 'w') -> Path:
    '''Create a TAR archive containing two files, a directory, and a nested file.'''
    path = tmp_path / f'archive{extension}'

    with tarfile.open(path, mode) as archive:
        for member, data in MEMBERS:
            _add(archive, member, data)
        _add(archive, 'empty')

    return path


@pytest.mark.parametrize('extension, mode', COMPRESSIONS)
def test_open_member_contents(extension: str, mode: _WriteMode, tmp_path: Path) -> None:
    '''Each member MUST return only its own contents from position 0, in any order, whatever the compression.'''
    path = make_archive(tmp_path, extension, mode)
    archive = get_node(path)
    assert isinstance(archive, TAR)
    assert archive.members == ('a.txt', 'b.bin', 'sub/c.dat', 'empty/')

    for name, data in (*MEMBERS, *reversed(MEMBERS), MEMBERS[0]):
        with archive.open_member(name) as member:
            assert member.tell() == 0
            assert member.read() == data


def test_compressed_detection(tmp_path: Path) -> None:
    '''Compressed TAR archives MUST be detected as TAR archives, while other compressed files MUST NOT.'''
    tar_path = make_archive(tmp_path, '.tar.gz', 'w:gz')
    other = tmp_path / 'other.gz'
    other.write_bytes(gzip.compress(b'Not a TAR archive.\n' * 0x40))

    assert CONTAINER_REGISTRY.detect_format(tar_path)[0][0] is TAR
    assert CONTAINER_REGISTRY.detect_format(make_archive(tmp_path, '.bin', 'w:gz'), ignore_extensions=True)[0][0] is TAR
    assert TAR.check_structure(tar_path)
    assert not TAR.check_structure(other)
    assert isinstance(get_node(other), GZip)


def test_skipped_format(tmp_path: Path) -> None:
    '''Excluding the TAR format MUST leave compressed TAR archives to the compressed file formats.'''
    assert isinstance(get_node(make_archive(tmp_path, '.tar.gz', 'w:gz'), skip_container_formats=('tar',)), GZip)
    assert type(get_node(make_archive(tmp_path), skip_container_formats=('tar',))) is File


def test_member_names(tmp_path: Path) -> None:
    '''Only files and directories MUST be listed, without leading `./`, and the last of several entries MUST be used.'''
    path = tmp_path / 'names.tar'

    with tarfile.open(path, 'w') as writer:
        _add(writer, '.')
        _add(writer, './')
        _add(writer, './a.txt', b'old')
        _add(writer, '././sub')
        _add(writer, './sub/c.dat', b'CCC')
        _add(writer, 'link', b'', tarfile.SYMTYPE)
        _add(writer, 'fifo', b'', tarfile.FIFOTYPE)
        _add(writer, 'a.txt', b'new')

    archive = TAR(path)
    assert archive.members == ('a.txt', 'sub/', 'sub/c.dat')

    with archive.open_member('a.txt') as member:
        assert member.read() == b'new'


def test_open_member_missing(tmp_path: Path) -> None:
    '''Unknown members MUST raise KeyError.'''
    archive = TAR(make_archive(tmp_path))

    with pytest.raises(KeyError):
        archive.open_member('missing')

    with pytest.raises(KeyError):
        archive.open_member('empty')


def test_open_member_directory(tmp_path: Path) -> None:
    '''Directory members MUST produce an empty file.'''
    with TAR(make_archive(tmp_path)).open_member('empty/') as member:
        assert member.read() == b''


def test_open_member_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failed extraction MUST close its temporary file and leave the archive usable.'''
    archive = TAR(make_archive(tmp_path, '.tar.gz', 'w:gz'))
    created: list[SpooledCompressedTempFile] = []
    real = tar_module.SpooledCompressedTempFile

    def record() -> SpooledCompressedTempFile:
        created.append(real())
        return created[-1]

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError('simulated copy failure')

    monkeypatch.setattr(tar_module, 'SpooledCompressedTempFile', record)
    monkeypatch.setattr(tar_module, 'copy_file_data', fail)

    with pytest.raises(OSError, match='simulated copy failure'):
        archive.open_member('a.txt')

    assert len(created) == 1
    assert created[0].closed
    monkeypatch.undo()

    with archive.open_member('sub/c.dat') as member:
        assert member.read() == b'CCC'


def test_extract_all(tmp_path: Path) -> None:
    '''Extracting every member MUST write each member's own data.'''
    archive = TAR(make_archive(tmp_path, '.tar.xz', 'w:xz'))
    target = tmp_path / 'out'
    archive.extract_all(target)

    for name, data in MEMBERS:
        assert (target / name).read_bytes() == data

    assert (target / 'empty').is_dir()


def test_member_nodes(tmp_path: Path) -> None:
    '''Directory and file entries MUST map to the matching archive member nodes.'''
    path = make_archive(tmp_path, '.tar.bz2', 'w:bz2')
    assert isinstance(get_node(path), TAR)
    assert isinstance(get_node(path / 'empty'), ArchiveMemberDirectory)
    assert isinstance(get_node(path / 'sub'), ArchiveMemberDirectory)
    member = get_node(path / 'sub' / 'c.dat')
    assert isinstance(member, ArchiveMemberFile)

    with member.open('r') as data:
        assert data.read() == b'CCC'


@pytest.mark.parametrize('extension, mode', (('.tar', 'w'), ('.tar.gz', 'w:gz')))
def test_concurrent_reads(extension: str, mode: _WriteMode, tmp_path: Path) -> None:
    '''Members MUST read correctly when several threads read from the same archive at once.'''
    archive = TAR(make_archive(tmp_path, extension, mode))

    def read(name: str) -> bytes:
        with archive.open_member(name) as member:
            return member.read()

    names = tuple(name for name, _ in MEMBERS) * 0x10

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = tuple(executor.map(read, names))

    assert results == tuple(dict(MEMBERS)[name] for name in names)


@pytest.mark.parametrize('extension, mode', COMPRESSIONS)
def test_member_recorded_size(extension: str, mode: _WriteMode, tmp_path: Path) -> None:
    '''Regular members MUST report the size in their header, and directories a size of 0, without reading any data.'''
    archive = TAR(make_archive(tmp_path, extension, mode))

    for name, data in MEMBERS:
        assert archive.member_recorded_size(name) == len(data)

    assert archive.member_recorded_size('empty/') == 0
    member = get_node(archive.path / 'sub' / 'c.dat')
    assert isinstance(member, ArchiveMemberFile)
    assert member.recorded_size() == 3


@pytest.mark.parametrize('extension, mode', COMPRESSIONS)
def test_archive_file_closed(extension: str, mode: _WriteMode, tmp_path: Path) -> None:
    '''The file of an archive MUST be closed with it, also if the archive cannot be opened or a block using it fails.'''
    opened = []

    def record(path: Path) -> BufferedReader:
        opened.append(open_shared(path))
        return opened[-1]

    path = make_archive(tmp_path, extension, mode)
    invalid = tmp_path / 'invalid.tar'
    invalid.write_bytes(b'invalid')
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tar_module, 'open_shared', record)
        with tar_module._LimitedTarFile.open_path(path) as archive:
            assert archive.getnames()
            assert not opened[0].closed
        with pytest.raises(RuntimeError):
            with tar_module._LimitedTarFile.open_path(path):
                raise RuntimeError
        with pytest.raises(tarfile.ReadError):
            tar_module._LimitedTarFile.open_path(invalid)
    assert [file.closed for file in opened] == [True] * 3


@pytest.mark.parametrize('extension, mode', COMPRESSIONS)
def test_open_errors_are_noted(extension: str, mode: _WriteMode, tmp_path: Path) -> None:
    '''An error of the system when an archive is opened MUST be noted, but not damaged data.'''
    path = make_archive(tmp_path, extension, mode)

    def fail(path: str, flags: int) -> int:
        raise OSError(errno.EIO, 'failed')

    with pytest.MonkeyPatch.context() as patch, track_read_errors() as errors:
        patch.setattr(tar_module, 'open_shared', lambda path: _open_noting(path, fail))
        with pytest.raises(OSError, match='failed'):
            TAR(path)
    assert errors.found

    path.write_bytes(b'invalid')
    with track_read_errors() as errors, pytest.raises(tarfile.ReadError):
        TAR(path)
    assert not errors.found


@pytest.mark.parametrize('extension, mode', COMPRESSIONS)
def test_read_errors_are_noted(extension: str, mode: _WriteMode, tmp_path: Path) -> None:
    '''An error of the system when an archive that is already open is read MUST be noted.'''
    path = make_archive(tmp_path, extension, mode)

    def broken(path: Path) -> BufferedReader:
        file = open_shared(path)
        with open(os.devnull, 'wb') as output:
            os.dup2(output.fileno(), file.fileno())
        return file

    with pytest.MonkeyPatch.context() as patch, track_read_errors() as errors:
        patch.setattr(tar_module, 'open_shared', broken)
        with pytest.raises((OSError, tarfile.ReadError)):
            TAR(path)
    assert errors.found
