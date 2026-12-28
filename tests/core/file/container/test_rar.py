# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''RAR backend delegation, detection, and optional backend registration tests.

   Tool availability and rarfile are controlled to avoid requiring external
   RAR commands. These test the adapter contract, not RAR decoding.'''

from typing import TYPE_CHECKING
lazy import errno
lazy import os
lazy import sys

lazy from concurrent.futures import ThreadPoolExecutor
lazy from importlib.util import module_from_spec, spec_from_file_location
lazy from io import BytesIO
lazy from threading import Barrier
lazy from unittest.mock import Mock

import pytest
lazy import rarfile

from tests.helpers import executable_stub
lazy from frit.core.types.exceptions import NotFirstVolume
lazy from frit.core.types.format import FormatMatch
lazy from frit.core.util import track_path_dependencies

if TYPE_CHECKING:
    from collections.abc import Iterator
    from io import BufferedReader
    from pathlib import Path
    from types import ModuleType
    from typing import Final, Self

RAR4: Final = b'Rar!\x1a\x07\x00'
RAR5: Final = b'Rar!\x1a\x07\x01\x00'


def load_backend(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    '''Load an isolated copy of the RAR module without the native backend.'''
    import frit.core.file.container.rar as original

    from frit.core.registry import CONTAINER_REGISTRY

    # Keep isolated classes out of the live registry.
    monkeypatch.setattr(type(CONTAINER_REGISTRY), 'register', Mock())
    monkeypatch.setitem(sys.modules, 'rars', None)
    name = 'frit.core.file.container._rar_test'
    assert original.__file__ is not None
    spec = spec_from_file_location(name, original.__file__)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


def set_tools(monkeypatch: pytest.MonkeyPatch, *, tools: bool) -> Mock:
    '''Replace the rarfile tool lookup with one that finds tools only if `tools` is true.'''
    setup = Mock(side_effect=None if tools else rarfile.RarCannotExec('No test tools'))
    monkeypatch.setattr(rarfile, 'tool_setup', setup)
    return setup


def test_backend_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The RAR format MUST be defined without importing rarfile or looking for tools.'''
    monkeypatch.setitem(sys.modules, 'rarfile', None)
    module = load_backend(monkeypatch)
    assert module.FORMATS == (module.RAR, module.RARSFX)
    assert not hasattr(module, 'RarsRAR')


def test_non_rar_detection_without_rarfile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Checking a file without a RAR file extension or signature MUST NOT import rarfile.'''
    monkeypatch.setitem(sys.modules, 'rarfile', None)
    module = load_backend(monkeypatch)
    path = tmp_path / 'file.bin'
    path.write_bytes(b'not a RAR archive')
    assert module.RAR.file_match(path) is FormatMatch.NO_MATCH
    assert module.RAR.file_match(path, ignore_extensions=True) is FormatMatch.NO_MATCH
    assert not module.RAR.check_structure(path)
    assert not module.RAR._structure_match(tmp_path / 'missing.rar')


@pytest.mark.parametrize('signature', (RAR4, RAR5))
@pytest.mark.parametrize('tools', (False, True))
def test_detection(signature: bytes, tools: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''RAR signatures MUST be recognized regardless of tool availability.'''
    module = load_backend(monkeypatch)
    setup = set_tools(monkeypatch, tools=tools)
    named = tmp_path / 'archive.rar'
    named.write_bytes(signature + b'data')
    unnamed = tmp_path / 'archive.bin'
    unnamed.write_bytes(signature + b'data')
    misnamed = tmp_path / 'other.rar'
    misnamed.write_bytes(b'not a RAR archive')
    assert module.RAR.file_match(named) is FormatMatch.FULL_MATCH
    assert module.RAR.file_match(unnamed) is FormatMatch.NO_MATCH
    assert module.RAR.file_match(unnamed, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    assert module.RAR.file_match(misnamed) is (FormatMatch.EXTENSION_MATCH if tools else FormatMatch.NO_MATCH)
    assert module.RAR.check_structure(unnamed)
    setup.assert_called_once_with()


def test_tool_lookup_concurrent(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Concurrent first checks MUST look for tools only once, and all get its result.'''
    module = load_backend(monkeypatch)
    setup = set_tools(monkeypatch, tools=True)
    count = 8
    barrier = Barrier(count)

    def check() -> bool:
        barrier.wait()
        return bool(module._have_tools())

    with ThreadPoolExecutor(count) as executor:
        results = tuple(future.result() for future in [executor.submit(check) for _ in range(count)])

    assert results == (True,) * count
    setup.assert_called_once_with()


def test_tool_lookup_finished_while_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A check waiting for the lock MUST use the result of a lookup that finished meanwhile.'''
    module = load_backend(monkeypatch)
    setup = set_tools(monkeypatch, tools=True)

    class Lock:
        '''Lock stand-in that finishes another lookup while it is being acquired.'''
        __slots__ = ()

        def __enter__(self: Self) -> None:
            monkeypatch.setattr(module, '_tools_available', False)

        def __exit__(self: Self, *args: object) -> None:
            pass

    monkeypatch.setattr(module, '_TOOLS_LOCK', Lock())
    assert not module._have_tools()
    setup.assert_not_called()


def test_rar_delegation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = load_backend(monkeypatch)
    set_tools(monkeypatch, tools=True)
    path = tmp_path / 'archive.rar'
    path.write_bytes(RAR5)
    backend = Mock()
    backend.namelist.return_value = ['member']
    backend.is_solid.return_value = False
    stream = BytesIO(b'contents')
    stream.name = 'member'
    backend.open.return_value = stream
    backend.getinfo.return_value = Mock(file_size=8, filename='member', file_redir=None)
    backend.volumelist.return_value = ['archive.rar']
    constructor = Mock(return_value=backend)
    monkeypatch.setattr(rarfile, 'RarFile', constructor)
    archive = module.RAR(path)
    constructor.assert_called_once_with(path, mode='r', errors='strict')
    assert archive.members == ('member',)
    with archive.open_member('member') as member:
        assert member.read() == b'contents'
    backend.open.assert_called_once_with('member', mode='r')
    backend.getinfo.assert_called_once_with('member')
    assert stream.closed
    assert archive.check_structure(path)
    assert archive.member_recorded_size('member') == 8


def test_rars_precedence_and_member_streams(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rars = pytest.importorskip('rars')

    from frit.core.file import open_file
    from frit.core.file.container.rar import RAR, RarsRAR
    from frit.core.file.node import get_node
    from frit.core.registry import CONTAINER_REGISTRY

    builder = rars.RarBuilder()
    builder.add_directory('empty')
    builder.add_bytes(b'contents', 'nested/member.txt')
    path = tmp_path / 'archive.rar'
    builder.write(path)

    monkeypatch.setattr('frit.core.file.container.rar._tools_available', True)
    assert RAR.check_structure(path)
    assert CONTAINER_REGISTRY.detect_format(path) == [(RarsRAR, FormatMatch.FULL_MATCH)]
    archive = get_node(path, RarsRAR)
    assert set(archive.members) == {'empty/', 'nested/member.txt'}
    with archive.open_member('empty/') as directory:
        assert directory.read() == b''
    with open_file(path / 'nested' / 'member.txt') as member:
        assert member.file.read() == b'contents'


def test_split_rar(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from random import Random

    rars = pytest.importorskip('rars')

    from frit.core.file.container.rar import RarsRAR
    from frit.core.file.node import get_node

    payload = Random(0).randbytes(4_096)
    builder = rars.RarBuilder(level=0, volume_size=1_024)
    builder.add_bytes(payload, 'spanning.bin')
    builder.add_bytes(b'later', 'later.bin')
    paths = builder.write(tmp_path / 'set.rar')

    archive = get_node(paths[0])
    assert isinstance(archive, RarsRAR)
    assert archive.members == ('spanning.bin', 'later.bin')
    with archive.open_member('spanning.bin') as source:
        assert source.read() == payload
    # Stored members can be read by rarfile directly without an external tool.
    fallback = load_backend(monkeypatch)
    archive = fallback.RAR(paths[0])
    assert archive.members == ('spanning.bin', 'later.bin')
    with archive.open_member('spanning.bin') as source:
        assert source.read() == payload

    # A change to any of the volumes changes what was read.
    for reader in (RarsRAR, fallback.RAR):
        with track_path_dependencies() as dependencies:
            reader(paths[0])
        assert {state[0] for _, state in dependencies if state is not None} == set(paths)

    paths[1].unlink()
    with pytest.raises(rars.MissingVolume):
        RarsRAR(paths[0])
    with pytest.raises(rarfile.BadRarFile, match='Cannot open next volume'):
        fallback.RAR(paths[0])


@pytest.mark.parametrize('names, opened, expected', (
    (('set.part01.rar', 'set.part02.rar'), 'set.part02.rar', 'set.part01.rar'),
    (('set.part1.exe', 'set.part2.rar'), 'set.part2.rar', 'set.part1.exe'),
    (('SET.PART1.EXE', 'SET.PART2.RAR'), 'SET.PART2.RAR', 'SET.PART1.EXE'),
    # The numbers of later volumes can have more digits, and the archive does not have to start with 1.
    (('disc 2.part9.rar', 'disc 2.part10.rar'), 'disc 2.part10.rar', 'disc 2.part9.rar'),
    (('set.part0.rar', 'set.part1.rar'), 'set.part1.rar', 'set.part0.rar'),
    ((None, 'set.part2.rar'), 'set.part2.rar', None),
    # The names of these files do not give the name of the first volume.
    (('first.rar', 'second.rar'), 'second.rar', None),
    (('set.part1.rar', 'set.part0.rar'), 'set.part0.rar', None),
))
def test_later_volume(
    names: tuple[str | None, str], opened: str, expected: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Opening a later volume MUST be an error that gives the first volume if there is one.'''
    rars = pytest.importorskip('rars')

    from frit.core.file.container.rar import RarsRAR

    builder = rars.RarBuilder(level=0, volume_size=1_024)
    builder.add_bytes(bytes(1_500), 'spanning.bin')
    directory = tmp_path / 'renamed'
    directory.mkdir()

    for source, name in zip(builder.write(tmp_path / 'set.rar'), names, strict=True):
        if name is not None:
            (directory / name).write_bytes(source.read_bytes())

    for reader in (RarsRAR, load_backend(monkeypatch).RAR):
        with pytest.raises(NotFirstVolume, match='was not found' if expected is None else 'open the first volume') as info:
            reader(directory / opened)
        # File systems that ignore case may find the file by another spelling of its name.
        assert (None if info.value.first is None else info.value.first.name.lower()) == (None if expected is None else expected.lower())


@pytest.mark.parametrize('version', ('rar20', 'rar40'))
@pytest.mark.parametrize('first_name', ('set.rar', 'set.exe', None))
def test_later_legacy_volume(version: str, first_name: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The first volume MUST be found for the volumes of an archive named `.rar`, `.r00`, and so on, whether their position is known or not.'''
    rars = pytest.importorskip('rars')

    from frit.core.file.container.rar import RarsRAR

    builder = rars.RarBuilder(version, level=0, volume_size=1_024)
    builder.add_bytes(bytes(2_500), 'spanning.bin')
    first, *others = builder.write(tmp_path / 'set.rar')
    assert [path.name for path in others[:2]] == ['set.r00', 'set.r01']
    expected = None if first_name is None else tmp_path / first_name

    if expected is None:
        first.unlink()
    elif expected != first:
        first.rename(expected)

    # Later volumes have the extensions `.s00` and so on after `.r99`.
    others.append(others[-1].rename(tmp_path / 'set.s00'))

    for reader in (RarsRAR, load_backend(monkeypatch).RAR):
        for path in others[:1] + others[-1:]:
            with pytest.raises(NotFirstVolume) as info:
                reader(path)
            assert info.value.first == expected


@pytest.mark.parametrize('present', (False, True))
def test_later_volume_unknown_position(present: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The first volume MUST be taken to have the number 1 if rarfile cannot tell which volume was opened.'''
    module = load_backend(monkeypatch)
    monkeypatch.setattr(rarfile, 'RarFile', Mock(side_effect=rarfile.NeedFirstVolume('test', None)))
    first, later = tmp_path / 'set.part01.rar', tmp_path / 'set.part03.rar'
    later.write_bytes(RAR4)

    if present:
        first.write_bytes(RAR4)

    with pytest.raises(NotFirstVolume) as info:
        module.RAR(later)

    assert info.value.first == (first if present else None)


def _rar(tmp_path: Path) -> bytes:
    '''Build a RAR archive with stored members, which rarfile can read without an external tool.'''
    rars = pytest.importorskip('rars')

    builder = rars.RarBuilder(level=0)
    builder.add_directory('empty')
    builder.add_bytes(b'contents', 'nested/member.txt')
    path = tmp_path / 'payload.rar'
    builder.write(path)
    return path.read_bytes()


@pytest.mark.parametrize('kind', ('dos', 'pe', 'elf64'))
def test_rars_sfx(kind: str, tmp_path: Path) -> None:
    '''Self-extracting RAR archives MUST be detected and read by rars after any valid executable stub.'''
    pytest.importorskip('rars')
    from frit.core.file.container.rar import RarsRAR, RarsRARSFX
    from frit.core.file.node import get_node
    from frit.core.registry import CONTAINER_REGISTRY

    path = tmp_path / 'setup.exe'
    path.write_bytes(executable_stub(kind) + _rar(tmp_path))
    assert CONTAINER_REGISTRY.detect_format(path, skip_formats=('rar-sfx',)) == [(RarsRARSFX, FormatMatch.FULL_MATCH)]
    assert RarsRAR.file_match(path, ignore_extensions=True) is FormatMatch.NO_MATCH
    assert CONTAINER_REGISTRY.detect_format(path, formats=('rar-rars', 'rar-rars-sfx'), ignore_extensions=True) == [
        (RarsRARSFX, FormatMatch.STRUCTURE_MATCH),
    ]
    assert RarsRAR.file_match(tmp_path / 'payload.rar', ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    assert not RarsRARSFX.META.writable
    archive = get_node(path, RarsRARSFX)
    assert set(archive.members) == {'empty/', 'nested/member.txt'}
    with archive.open_member('nested/member.txt') as member:
        assert member.read() == b'contents'
    assert RarsRARSFX.file_match(tmp_path / 'payload.rar', ignore_extensions=True) is FormatMatch.NO_MATCH


def test_rars_sfx_signature_only(tmp_path: Path) -> None:
    '''Executables that only contain a RAR signature, such as RAR tools, MUST NOT match.'''
    pytest.importorskip('rars')
    from frit.core.file.container.rar import RarsRARSFX

    path = tmp_path / 'unrar.exe'
    for data in (b'', RAR5 + b'not a RAR archive', RAR4 + bytes(0x40)):
        path.write_bytes(executable_stub() + data)
        assert RarsRARSFX.file_match(path) is FormatMatch.NO_MATCH
    assert not RarsRARSFX.check_structure(tmp_path / 'missing.exe')


@pytest.mark.parametrize('tools', (False, True))
def test_rarfile_sfx(tools: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Self-extracting RAR archives MUST only be detected through rarfile when tools to read them are available.'''
    path = tmp_path / 'setup.exe'
    path.write_bytes(executable_stub() + _rar(tmp_path))
    module = load_backend(monkeypatch)
    set_tools(monkeypatch, tools=tools)
    assert module.RARSFX.file_match(path) is (FormatMatch.FULL_MATCH if tools else FormatMatch.NO_MATCH)
    other = tmp_path / 'other.exe'
    other.write_bytes(executable_stub())
    assert module.RARSFX.file_match(other) is FormatMatch.NO_MATCH
    assert not module.RARSFX.META.writable

    if tools:
        archive = module.RARSFX(path)
        assert set(archive.members) == {'empty/', 'nested/member.txt'}
        with archive.open_member('nested/member.txt') as member:
            assert member.read() == b'contents'


def test_rarfile_sfx_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Read errors while looking for the signature MUST mean that the file does not match.'''
    module = load_backend(monkeypatch)
    set_tools(monkeypatch, tools=True)
    monkeypatch.setattr(rarfile, 'is_rarfile_sfx', Mock(side_effect=OSError('failed')))
    path = tmp_path / 'setup.exe'
    path.write_bytes(executable_stub())
    assert not module.RARSFX.check_structure(path)


@pytest.fixture
def solid_rar(tmp_path: Path) -> Iterator[Path]:
    '''A solid archive whose first member is larger than the expansion limit set for the test.'''
    rars = pytest.importorskip('rars')

    from frit.core.file.expansion import get_max_expanded_size, set_max_expanded_size

    builder = rars.RarBuilder(level=0, solid=True)
    builder.add_bytes(bytes(0x100), 'first.bin')
    builder.add_bytes(b'second', 'second.bin')
    path = tmp_path / 'solid.rar'
    builder.write(path)
    previous = get_max_expanded_size()
    set_max_expanded_size(0x80)
    try:
        yield path
    finally:
        set_max_expanded_size(previous)


def test_rars_solid_expansion_limit(solid_rar: Path) -> None:
    '''Members of solid archives MUST count the members decompressed before them against the expansion limit.'''
    from frit.core.file.container.rar import RarsRAR
    from frit.core.file.expansion import ExpansionLimitError

    archive = RarsRAR(solid_rar)
    with pytest.raises(ExpansionLimitError):
        archive.open_member('first.bin')
    with pytest.raises(ExpansionLimitError):
        archive.open_member('second.bin')


def test_rarfile_solid_expansion_limit(solid_rar: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from frit.core.file.expansion import ExpansionLimitError, set_max_expanded_size

    archive = load_backend(monkeypatch).RAR(solid_rar)
    with pytest.raises(ExpansionLimitError):
        archive.open_member('second.bin')
    set_max_expanded_size(0x100)
    with archive.open_member('first.bin') as member:
        assert member.read() == bytes(0x100)
    with archive.open_member('second.bin') as member:
        assert member.read() == b'second'


def test_rarfile_list_file_member(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Members with names that unrar reads as those of list files MUST NOT be opened through rarfile, unlike others.'''
    rars = pytest.importorskip('rars')

    from frit.core.file.container.rar import RarsRAR
    from frit.core.types.exceptions import InvalidPath

    builder = rars.RarBuilder(level=0, solid=True)
    names = ('@list.txt', '@/list.txt', 'nested/@member.txt')
    for name in names:
        builder.add_bytes(name.encode(), name)
    path = tmp_path / 'list.rar'
    builder.write(path)

    archive = load_backend(monkeypatch).RAR(path)
    assert set(archive.members) == set(names)
    with archive.open_member('nested/@member.txt') as member:
        assert member.read() == b'nested/@member.txt'

    monkeypatch.setattr(rarfile.RarFile, 'open', Mock(side_effect=AssertionError('The member was opened')))
    for name in names[:2]:
        with pytest.raises(InvalidPath, match='start with @'):
            archive.open_member(name)

    # Members that are copies of another one or hard links to it are read by the name of that.
    getinfo = rarfile.RarFile.getinfo
    for kind in (rarfile.RAR5_XREDIR_FILE_COPY, rarfile.RAR5_XREDIR_HARD_LINK):
        entry = Mock(file_redir=(kind, 0, '@list.txt'), filename='nested/@member.txt', file_size=1)
        monkeypatch.setattr(rarfile.RarFile, 'getinfo', lambda self, name, entry=entry: entry if name.startswith('nested') else getinfo(self, name))
        with pytest.raises(InvalidPath, match='start with @'):
            archive.open_member('nested/@member.txt')

        # Damaged archives may not have that member.
        entry.file_redir = (kind, 0, 'missing.txt')
        with pytest.raises(InvalidPath, match='not in the archive'):
            archive.open_member('nested/@member.txt')

    with RarsRAR(path).open_member('@list.txt') as member:
        assert member.read() == b'@list.txt'


def test_rars_solid_within_limit(solid_rar: Path) -> None:
    from frit.core.file.container.rar import RarsRAR
    from frit.core.file.expansion import set_max_expanded_size

    set_max_expanded_size(0x200)
    archive = RarsRAR(solid_rar)
    with archive.open_member('second.bin') as member:
        assert member.read() == b'second'


def test_rars_structure_match_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rars = pytest.importorskip('rars')

    from frit.core.file.container.rar import RarsRAR

    def unreadable(_path: Path) -> bool:
        raise OSError('unreadable')

    monkeypatch.setattr(rars, 'is_rarfile', unreadable)
    assert not RarsRAR._structure_match(tmp_path / 'archive.rar')


def test_rarfile_member_read_errors(solid_rar: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors when reading a member through rarfile MUST be noted, as it does not use open_shared().'''
    from frit.core.util import track_read_errors

    module = load_backend(monkeypatch)
    source = BytesIO(b'data')
    setattr(source, 'name', 'member')
    stream = module._MemberStream(source)
    with track_read_errors() as errors:
        assert stream.seek(1) == stream.tell() == 1
        assert stream.read() == b'ata'
    assert not errors.found
    assert stream.name == 'member'
    assert not stream.closed
    stream.close()
    assert stream.closed

    stream = module._MemberStream(Mock(read=Mock(side_effect=OSError(errno.EIO, 'failed'))))
    with track_read_errors() as errors, pytest.raises(OSError, match='failed'):
        stream.read()
    assert errors.found


@pytest.mark.parametrize('kind, method', (('RarsRAR', '_structure_match'), ('RarsRARSFX', '_archive_match')))
def test_rars_match_read_errors(kind: str, method: str, tmp_path: Path) -> None:
    '''Errors that rars leaves out when looking for a signature MUST still be noted.'''
    pytest.importorskip('rars')
    import frit.core.file.container.rar as rar_module

    from frit.core.util import open_shared, track_read_errors

    path = tmp_path / 'file.exe'
    path.write_bytes(executable_stub())

    def broken(path: Path) -> BufferedReader:
        file = open_shared(path)
        with open(os.devnull, 'wb') as output:
            os.dup2(output.fileno(), file.fileno())
        return file

    with pytest.MonkeyPatch.context() as patch, track_read_errors() as errors:
        patch.setattr(rar_module, 'open_shared', broken)
        assert not getattr(getattr(rar_module, kind), method)(path)
    assert errors.found
