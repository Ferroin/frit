# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the scanning of directories shared by the frontends.'''

import os

from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from functools import partial
from threading import Event
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

import frit.frontend._common.scan as scan_module

from frit.core.types.exceptions import FRITException
from frit.core.types.format import PRIORITY_LAST_RESORT, FormatMatch
lazy from frit.config.model import CacheConfig
lazy from frit.core.file.patch import DEFAULT_LIMITS
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.frontend._common import rom_environment
lazy from frit.frontend._common.rom_cache import close_rom_caches
lazy from tests.helpers import executable_stub, require_named_pipes, require_symlinks

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator
    from concurrent.futures import Executor
    from pathlib import Path
    from typing import Any, Final, Self

    from frit.core.rom.base import ROM


def _options(root: Path) -> scan_module.ScanOptions:
    '''Return scan options for the given root, with autopatching disabled.'''
    return scan_module.ScanOptions(
        root=root,
        autopatch=False,
        skip_formats=(),
        skip_patch_formats=(),
        skip_container_formats=(),
        patch_limits=DEFAULT_LIMITS,
    )


def _never(path: Path, formats: tuple[str, ...], /) -> str:
    '''Fail a test in which no format has to be chosen.'''
    pytest.fail(f'Asked to choose between {formats} for {path}')


def _fake_format(fmt_id: str, priority: int, fallback: bool = False) -> type[ROM]:
    '''Return a stand-in for a ROM format with the given ID and fallback flag, registered with the given priority.'''
    return cast('type[ROM]', SimpleNamespace(META=SimpleNamespace(id=fmt_id, fallback=fallback), priority=priority))


@pytest.mark.parametrize('results, expected_level, expected_ids', (
    ((), None, ()),
    ((('a', 1, False, FormatMatch.UNDETECTABLE),), None, ()),
    (
        (('a', 2, False, FormatMatch.FULL_MATCH), ('b', 1, False, FormatMatch.FULL_MATCH), ('c', 0, False, FormatMatch.STRUCTURE_MATCH)),
        FormatMatch.FULL_MATCH, ('b', 'a'),
    ),
    (
        (('a', 1, False, FormatMatch.POSSIBLE_MATCH), ('f', 0, True, FormatMatch.FULL_MATCH)),
        FormatMatch.POSSIBLE_MATCH, ('a',),
    ),
    (
        (('a', 1, False, FormatMatch.NO_MATCH), ('f', 0, True, FormatMatch.EXTENSION_MATCH)),
        FormatMatch.EXTENSION_MATCH, ('f',),
    ),
    (
        (('a', 1, False, FormatMatch.NO_MATCH), ('f', 0, True, FormatMatch.NO_MATCH)),
        FormatMatch.NO_MATCH, ('f', 'a'),
    ),
    ((('f', 0, True, FormatMatch.INVALID),), FormatMatch.INVALID, ('f',)),
    (
        (('f', 1000, True, FormatMatch.POSSIBLE_MATCH), ('z', PRIORITY_LAST_RESORT, False, FormatMatch.FULL_MATCH)),
        FormatMatch.POSSIBLE_MATCH, ('f',),
    ),
    (
        (('a', 9998, False, FormatMatch.NO_MATCH), ('z', PRIORITY_LAST_RESORT, True, FormatMatch.POSSIBLE_MATCH)),
        FormatMatch.POSSIBLE_MATCH, ('z',),
    ),
    (
        (('c', 1, False, FormatMatch.FULL_MATCH), ('b', 0, False, FormatMatch.FULL_MATCH), ('a', 1, False, FormatMatch.FULL_MATCH)),
        FormatMatch.FULL_MATCH, ('b', 'a', 'c'),
    ),
))
def test_best_formats(
    results: tuple[tuple[str, int, bool, FormatMatch], ...],
    expected_level: FormatMatch | None,
    expected_ids: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The best formats MUST be those tied for the best match, ordered by priority and ID, with fallbacks used as in autodetection.'''
    formats = {fmt_id: _fake_format(fmt_id, priority, fallback) for fmt_id, priority, fallback, _ in results}
    monkeypatch.setattr(scan_module, 'FORMAT_REGISTRY', SimpleNamespace(priority=lambda x: x.priority))
    level, best = scan_module.best_formats(tuple((formats[fmt_id], match) for fmt_id, _, _, match in results))

    assert level == expected_level
    assert tuple(f.META.id for f in best) == expected_ids


def _loader(fmt_id: str, priority: int, tried: list[str], error: Exception | None = None) -> type[ROM]:
    '''Return a stand-in for an unregistered ROM format that records being tried, and raises `error` if it is given.'''
    class Loader:
        __slots__ = ()
        META = SimpleNamespace(id=fmt_id, priority=priority)

        def __init__(self: Loader, *args: Any, **kwargs: Any) -> None:
            tried.append(fmt_id)

            if error is not None:
                raise error

    return cast('type[ROM]', Loader)


def test_load_rom_tries_formats(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Each format MUST be tried in order, and the first error MUST be raised if none can load the ROM.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(get_test_data('240pee.nes').read_bytes())
    options = _options(tmp_path)
    first = FRITException('first')
    second = FRITException('second')
    tried: list[str] = []
    ines = cast('type[ROM]', FORMAT_REGISTRY['nintendo-entertainment-system-ines'])
    priority = FORMAT_REGISTRY.priority(ines)

    assert type(scan_module.load_rom(path, (_loader('first', priority - 1, tried, first), ines), options)) is ines

    with pytest.raises(FRITException) as info:
        scan_module.load_rom(path, (_loader('first', 1, tried, first), _loader('second', 2, tried, second)), options)

    assert info.value is first

    with pytest.raises(FRITException):
        scan_module.load_rom(path, (), options)


def test_load_rom_tied_formats(tmp_path: Path) -> None:
    '''A format MUST be chosen out of formats tied at the lowest priority, and the formats it tied with MUST NOT be tried.'''
    options = _options(tmp_path)
    tried: list[str] = []
    error = FRITException('broken')
    formats = (_loader('b', 1, tried), _loader('a', 1, tried, error), _loader('c', 2, tried))

    for chosen in (None, 'c', 'missing'):
        with pytest.raises(scan_module.FormatChoiceRequired) as info:
            scan_module.load_rom(tmp_path, formats, options, chosen=chosen)

        assert info.value.formats == ('a', 'b')

    assert tried == []

    assert type(scan_module.load_rom(tmp_path, formats, options, chosen='b')) is formats[0]
    assert tried == ['b']

    tried.clear()
    assert type(scan_module.load_rom(tmp_path, formats, options, chosen='a')) is formats[2]
    assert tried == ['a', 'c']


def test_scan_path_ignores_undescribed(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A ROM for which nothing is reported MUST be ignored.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(get_test_data('240pee.nes').read_bytes())
    options = _options(tmp_path)

    def nothing(*args: Any, **kwargs: Any) -> tuple[str, ...]:
        return ()

    def described(*args: Any, **kwargs: Any) -> tuple[str, ...]:
        return ('described',)

    assert scan_module.scan_path(path, options, FormatMatch.POSSIBLE_MATCH, nothing) == scan_module.ScanResult(ignored=True)
    assert scan_module.scan_path(path, options, FormatMatch.POSSIBLE_MATCH, described) == scan_module.ScanResult(items=('described',))


def test_scan_path_tied(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''The chosen format MUST be passed on to describe, and the formats to choose from MUST be returned when it is required.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(get_test_data('240pee.nes').read_bytes())
    options = _options(tmp_path)
    chosen_formats: list[str | None] = []

    def describe(*args: Any, chosen: str | None) -> tuple[str, ...]:
        chosen_formats.append(chosen)

        if chosen is None:
            raise scan_module.FormatChoiceRequired(('a', 'b'))

        return (chosen,)

    assert scan_module.scan_path(path, options, FormatMatch.POSSIBLE_MATCH, describe) == scan_module.ScanResult(tied=('a', 'b'))
    assert scan_module.scan_path(path, options, FormatMatch.POSSIBLE_MATCH, describe, chosen='b') == scan_module.ScanResult(items=('b',))
    assert chosen_formats == [None, 'b']


@pytest.mark.parametrize('threads', (0, 2))
@pytest.mark.parametrize('batch_size', (1, 2))
def test_run_scan_tied(threads: int, batch_size: int, tmp_path: Path) -> None:
    '''Paths with tied formats MUST be scanned again with the format chosen for them, or be errors if none can be chosen.'''
    tied = {'a': ('x', 'y'), 'b': ('x', 'z')}

    def scan(path: Path, *, chosen: str | None = None) -> scan_module.ScanResult[tuple[str, str]]:
        if path == tmp_path:
            return scan_module.ScanResult(children=tuple(tmp_path / name for name in tied))

        if chosen is None:
            return scan_module.ScanResult(tied=tied[path.name])

        return scan_module.ScanResult(items=((path.name, chosen),))

    def choose(path: Path, formats: tuple[str, ...], /) -> str:
        assert formats == tied[path.name]

        if path.name == 'b':
            raise FRITException('no choice')

        return formats[0]

    with ThreadPoolExecutor(threads) if threads else nullcontext() as executor:
        report = scan_module.run_scan(tmp_path, scan, executor, choose_format=choose, batch_size=batch_size)

    assert report.items == [('a', 'x')]
    assert report.errors == (scan_module.ScanFailure(path=tmp_path / 'b', error='no choice'),)


@pytest.mark.parametrize('chosen', ('x', 'y', 'z'))
def test_run_scan_alternatives(chosen: str, tmp_path: Path) -> None:
    '''The result for the chosen format MUST be used without another scan if there is one, and only its claims MUST count.'''
    scanned: list[tuple[str, str | None]] = []
    claimed = tmp_path / 'claimed'

    def scan(path: Path, *, chosen: str | None = None) -> scan_module.ScanResult[str]:
        scanned.append((path.name, chosen))

        if path == tmp_path:
            return scan_module.ScanResult(children=(tmp_path / 'a', claimed))
        if path == claimed:
            return scan_module.ScanResult(items=('claimed',))
        if chosen is not None:
            return scan_module.ScanResult(items=(chosen,))

        return scan_module.ScanResult(tied=('x', 'y', 'z'), alternatives=(
            ('x', scan_module.ScanResult(items=('first',), claims=(claimed,))), ('y', scan_module.ScanResult(items=('second',))),
        ))

    report = scan_module.run_scan(tmp_path, scan, None, choose_format=lambda path, formats: chosen)

    assert sorted(report.items) == {'x': ['first'], 'y': ['claimed', 'second'], 'z': ['claimed', 'z']}[chosen]
    assert (('a', 'z') in scanned) is (chosen == 'z')
    assert ('a', 'x') not in scanned and ('a', 'y') not in scanned


class _Recorder(scan_module.ScanObserver):
    '''Observer recording the calls of its methods.'''
    __slots__ = ('calls',)

    def __init__(self: Self) -> None:
        self.calls: list[tuple[object, ...]] = []

    def start(self: Self) -> None:
        self.calls.append(('start',))

    def advance(self: Self, found: int, /) -> None:
        self.calls.append(('advance', found))

    def error(self: Self, path: Path, error: str, /) -> None:
        self.calls.append(('error', path.name, error))

    def finish(self: Self) -> None:
        self.calls.append(('finish',))


def test_run_scan_observer(tmp_path: Path) -> None:
    '''The observer MUST be told about the start, each path, each error, even of a path claimed later, and the end.'''
    def scan(path: Path, *, chosen: str | None = None) -> scan_module.ScanResult[str]:
        match path.name:
            case 'bad' | 'part':
                return scan_module.ScanResult(error='broken')
            case 'rom':
                return scan_module.ScanResult(items=('rom',), claims=(tmp_path / 'part', tmp_path / 'rom.1'))
            case _:
                return scan_module.ScanResult(children=tuple(tmp_path / name for name in ('bad', 'part', 'rom', 'rom.1')))

    observer = _Recorder()
    report = scan_module.run_scan(tmp_path, scan, None, choose_format=_never, observer=observer)

    assert observer.calls == [
        ('start',),
        ('advance', 4),
        ('error', 'bad', 'broken'), ('advance', 0),
        ('error', 'part', 'broken'), ('advance', 0),
        ('advance', 0),
        ('advance', 0),
        ('finish',),
    ]
    assert report.errors == (scan_module.ScanFailure(path=tmp_path / 'bad', error='broken'),)


def test_run_scan_observer_finishes(tmp_path: Path) -> None:
    '''The observer MUST be told about the end of a scan stopped by an exception.'''
    def scan(path: Path, *, chosen: str | None = None) -> scan_module.ScanResult[str]:
        raise RuntimeError('boom')

    observer = _Recorder()

    with pytest.raises(RuntimeError, match='boom'):
        scan_module.run_scan(tmp_path, scan, None, choose_format=_never, observer=observer)

    assert observer.calls == [('start',), ('finish',)]


def test_scan_path_unexpected_error(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''An error of any kind MUST only affect its file, and MUST be logged with its traceback.'''
    path = tmp_path / 'file'
    path.touch()

    def fail(*_: object, chosen: str | None) -> tuple[None, ...]:
        raise EOFError

    with caplog.at_level('DEBUG', logger='frit'):
        assert scan_module.scan_path(path, replace(_options(path), last_resort=True), FormatMatch.NO_MATCH, fail).error == 'EOFError'
    assert [record.exc_info is not None for record in caplog.records if 'Unexpected error' in record.message] == [True]


def _split_rar(directory: Path, size: int = 2_500) -> tuple[Path, ...]:
    '''Write a RAR archive that is split into volumes of 1 KiB, and return their paths.'''
    rars = pytest.importorskip('rars')
    builder = rars.RarBuilder(level=0, volume_size=1_024)
    builder.add_bytes(bytes(size), 'game.bin')
    return tuple(builder.write(directory / 'set.rar'))


def _scan_all(root: Path) -> scan_module.ScanReport[Path]:
    '''Scan a path, ignoring all ROMs.'''
    def describe(path: Path, _level: FormatMatch, _formats: tuple[type[ROM], ...], /, *, chosen: str | None) -> tuple[Path, ...]:
        return ()

    return scan_module.run_scan(
        root, partial(scan_module.scan_path, options=_options(root), minimum=FormatMatch.POSSIBLE_MATCH, describe=describe), None,
        choose_format=_never,
    )


def _failed(root: Path) -> set[Path]:
    '''Scan a path, and return the paths with errors.'''
    return {failure.path for failure in _scan_all(root).errors}


@pytest.mark.parametrize('sfx', (False, True))
def test_later_volumes(sfx: bool, tmp_path: Path) -> None:
    '''The later volumes of an archive MUST be ignored if it is read from its first volume, but not if one is scanned on its own.'''
    first, *others = _split_rar(tmp_path)
    assert len(others) == 2

    if sfx:
        first.with_suffix('.exe').write_bytes(executable_stub('pe') + first.read_bytes())
        first.unlink()

    report = _scan_all(tmp_path)
    assert report.errors == ()
    # The member of the archive is ignored as well.
    assert report.ignored == len(others) + 1

    (failure,) = _scan_all(others[0]).errors
    assert failure.path == others[0]
    assert 'open the first volume' in failure.error


def test_later_volumes_without_first(tmp_path: Path) -> None:
    '''The later volumes of an archive MUST be errors if the first volume is missing, or is not a RAR archive.'''
    first, *others = _split_rar(tmp_path)
    first.unlink()
    assert _failed(tmp_path) == set(others)
    first.write_bytes(b'not an archive')
    assert _failed(tmp_path) >= set(others)


def test_later_volumes_of_incomplete_archive(tmp_path: Path) -> None:
    '''An archive with a missing volume MUST be one error, for its first volume.'''
    first, second, _ = _split_rar(tmp_path)
    second.unlink()
    assert _failed(tmp_path) == {first}


def test_later_volume_of_other_archive(tmp_path: Path) -> None:
    '''A volume that is left over from another archive MUST be an error, as it is not read.'''
    source, directory = tmp_path / 'source', tmp_path / 'roms'
    source.mkdir()
    directory.mkdir()
    *_, last = _split_rar(source)
    volumes = _split_rar(directory, 1_500)
    left_over = directory / last.name
    assert left_over not in volumes
    left_over.write_bytes(last.read_bytes())
    assert _failed(directory) == {left_over}


def test_later_volume_without_inode_numbers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Volumes MUST be told apart on file systems without inode numbers, even if they have the same size and modification time.'''
    from frit.core import util
    from frit.core.file import node

    original = util.path_fingerprint

    def fingerprint(path: Path) -> util.PathFingerprint:
        state = original(path)
        return None if state is None else (*state[:2], 0, *state[3:])

    for module in (util, node, scan_module):
        monkeypatch.setattr(module, 'path_fingerprint', fingerprint)

    source, directory = tmp_path / 'source', tmp_path / 'roms'
    source.mkdir()
    directory.mkdir()
    other = _split_rar(source, 4_500)[3]
    volumes = _split_rar(directory)
    left_over = directory / other.name
    assert left_over not in volumes
    left_over.write_bytes(other.read_bytes())
    assert left_over.stat().st_size == volumes[1].stat().st_size

    for path in directory.iterdir():
        os.utime(path, (1_000_000_000, 1_000_000_000))

    assert _failed(directory) == {left_over}


@pytest.mark.parametrize('version', ('rar20', 'rar40'))
def test_later_legacy_volumes(version: str, tmp_path: Path) -> None:
    '''The later volumes of an archive with the extensions `.r00` and so on MUST be ignored, as they are not detected as archives.'''
    rars = pytest.importorskip('rars')
    builder = rars.RarBuilder(version, level=0, volume_size=1_024)
    builder.add_bytes(bytes(2_500), 'game.bin')
    _, *others = builder.write(tmp_path / 'set.rar')
    assert others[0].name == 'set.r00'
    report = _scan_all(tmp_path)
    assert (report.errors, report.ignored) == ((), len(others) + 1)


def test_later_volume_as_first(tmp_path: Path) -> None:
    '''The later volumes of an archive MUST be errors if the file named as the first volume is a later volume too.'''
    first, *others = _split_rar(tmp_path)
    first.write_bytes(others[0].read_bytes())
    assert _failed(tmp_path) == {first, *others}


def test_scan_path_error(tmp_path: Path) -> None:
    '''The error of a path that cannot be scanned MUST NOT name the path.'''
    path = tmp_path / 'game.bin'
    path.write_bytes(bytes(0x4000))

    def describe(*args: Any, **kwargs: Any) -> tuple[str, ...]:
        raise FRITException('broken')

    assert scan_module.scan_path(path, _options(tmp_path), FormatMatch.NO_MATCH, describe) == scan_module.ScanResult(error='broken')


@pytest.mark.parametrize(('threads', 'batch_size'), ((0, 1), (0, 3), (2, 1), (2, 3)))
def test_run_scan_claims(threads: int, batch_size: int, tmp_path: Path) -> None:
    '''Paths claimed by the ROMs found MUST NOT be reported or counted, whether they are scanned before or after the ROM.'''
    # The last path is claimed, so that no request is left to scan once it is skipped.
    names = ('a.bad', 'a.wbf1', 'a.wbfs', 'other', 'single', 'a.wbf2')
    claims = tuple(tmp_path / name for name in ('a.bad', 'a.wbf1', 'a.wbf2'))
    scanned: list[str] = []

    def scan(path: Path, *, chosen: str | None = None) -> scan_module.ScanResult[str]:
        if path == tmp_path:
            return scan_module.ScanResult(children=tuple(tmp_path / name for name in names))

        scanned.append(path.name)

        match path.name:
            case 'a.bad':
                return scan_module.ScanResult(error='broken')
            case 'a.wbfs':
                return scan_module.ScanResult(items=(path.name,), claims=claims)
            case 'other':
                return scan_module.ScanResult(ignored=True)
            case _:
                return scan_module.ScanResult(items=(path.name,))

    def scan_batch(requests: tuple[scan_module.ScanRequest, ...]) -> tuple[scan_module.ScanResult[str], ...]:
        assert 0 < len(requests) <= batch_size
        return tuple(scan(path, chosen=chosen) for path, chosen in requests)

    # With one task pending at a time, each result is recorded before the next paths are taken, as without an executor.
    with ThreadPoolExecutor(threads) if threads else nullcontext() as executor:
        report = scan_module.run_scan(tmp_path, None, executor, scan_batch=scan_batch, batch_size=batch_size, max_pending=1, choose_format=_never)

    assert sorted(report.items) == ['a.wbfs', 'single']
    assert report.ignored == 1
    assert report.errors == ()
    assert report.claimed(tmp_path / 'a.wbf2')
    assert not report.claimed(tmp_path / 'a.wbfs')

    # The paths after the ROM claiming them are not scanned at all.
    assert scanned == ['a.bad', 'a.wbf1', 'a.wbfs', 'other', 'single']


@pytest.mark.parametrize('threads', (0, 4))
def test_run_scan_claimed_in_flight(threads: int, tmp_path: Path) -> None:
    '''The result of a path claimed while it is being scanned MUST be dropped, without a choice of format, an error, or a scan of its children.'''
    results = {
        tmp_path: scan_module.ScanResult(children=tuple(tmp_path / name for name in ('rom', 'tied', 'bad', 'directory'))),
        tmp_path / 'rom': scan_module.ScanResult(
            items=('rom',), claims=tuple(tmp_path / name for name in ('tied', 'bad', 'directory')),
        ),
        tmp_path / 'tied': scan_module.ScanResult(tied=('a', 'b')),
        tmp_path / 'bad': scan_module.ScanResult(error='broken'),
        tmp_path / 'directory': scan_module.ScanResult(children=(tmp_path / 'directory' / 'child',)),
    }
    scanned: list[Path] = []
    recorded = Event()
    found: list[int] = []

    class Observer(scan_module.ScanObserver):
        __slots__ = ()

        def advance(self: Self, found_paths: int, /) -> None:
            found.append(found_paths)

            # The root is recorded first, and then the ROM, as the other paths wait for it.
            if len(found) == 2:
                recorded.set()

        def error(self: Self, path: Path, error: str, /) -> None:
            pytest.fail(f'Told about the error of {path}: {error}')

    def scan(path: Path, *, chosen: str | None = None) -> scan_module.ScanResult[str]:
        scanned.append(path)

        if threads and path.name in ('tied', 'bad', 'directory'):
            assert recorded.wait(30)

        return results[path]

    # Without an executor, the paths are in flight together as they are in the same batch.
    with ThreadPoolExecutor(threads) if threads else nullcontext() as executor:
        report = scan_module.run_scan(
            tmp_path, scan, executor, choose_format=_never, observer=Observer(), batch_size=1 if threads else 4,
        )

    assert sorted(scanned) == sorted(results)
    assert found == [4, 0, 0, 0, 0]
    assert report.items == ['rom']
    assert report.errors == ()


def test_run_scan_bounds_pending(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A wide directory MUST keep the future window bounded and still scan every child.'''
    paths = tuple(tmp_path / str(number) for number in range(50))

    def scan(path: Path, *, chosen: str | None = None) -> scan_module.ScanResult[str]:
        if path == tmp_path:
            return scan_module.ScanResult(children=paths)
        return scan_module.ScanResult(items=(path.name,))

    real_wait = scan_module.wait
    observed: list[int] = []

    def wait[T](futures: Collection[Future[T]], **kwargs: Any) -> Any:
        observed.append(len(futures))
        return real_wait(futures, **kwargs)

    monkeypatch.setattr(scan_module, 'wait', wait)
    with ThreadPoolExecutor(max_workers=2) as executor:
        report = scan_module.run_scan(tmp_path, scan, executor, max_pending=3, choose_format=_never)

    assert set(report.items) == {path.name for path in paths}
    assert max(observed) == 3


def test_scan_path_weak_tie(tmp_path: Path) -> None:
    '''Formats tied at NO_MATCH or worse MUST be resolved with the lexically first ID instead of asking for a choice.'''
    path = tmp_path / 'notes.txt'
    path.write_text('notes', encoding='utf-8')
    chosen_formats: list[str | None] = []

    def describe(path: Path, level: FormatMatch, *args: Any, chosen: str | None) -> tuple[tuple[FormatMatch, str], ...]:
        chosen_formats.append(chosen)

        if chosen is None:
            raise scan_module.FormatChoiceRequired(('a', 'b'))

        return ((level, chosen),)

    result = scan_module.scan_path(path, _options(tmp_path), FormatMatch.NO_MATCH, describe)

    assert result == scan_module.ScanResult(items=((FormatMatch.NO_MATCH, 'a'),))
    assert chosen_formats == [None, 'a']


def test_scan_path_excluded(tmp_path: Path) -> None:
    '''Links to the excluded directory and to folders in it MUST NOT be followed, and other directories MUST be scanned.'''
    require_symlinks(tmp_path)
    root, target, other = tmp_path / 'root', tmp_path / 'target', tmp_path / 'other'
    for directory in (root / 'sub', target / 'folder', other):
        directory.mkdir(parents=True)
    for name in ('root/sub/a', 'target/b', 'target/folder/c', 'other/d'):
        (tmp_path / name).touch()
    for name, path in (('target', target), ('folder', target / 'folder'), ('other', other)):
        (root / name).symlink_to(path, target_is_directory=True)
    seen: set[str] = set()

    def scan(path: Path, /, *, chosen: str | None = None) -> scan_module.ScanResult[None]:
        seen.add(path.relative_to(root).as_posix())
        return scan_module.scan_path(path, replace(_options(root), excluded=target), FormatMatch.FULL_MATCH, lambda *_, chosen: ())

    report = scan_module.run_scan(root, scan, None, choose_format=_never)

    assert seen == {'.', 'folder', 'other', 'other/d', 'sub', 'sub/a', 'target'}
    assert report.ignored == 2
    assert not report.errors


def _scan_directory(path: Path) -> tuple[Path, ...]:
    '''Return the children that scan_path() lists for a directory that is not a ROM.'''
    result: scan_module.ScanResult[None] = scan_module.scan_path(path, _options(path), FormatMatch.FULL_MATCH, lambda *_, chosen: ())
    assert result.error is None
    return result.children


def test_scan_path_broken_links(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Links that lead nowhere MUST be logged as warnings, without changing which paths are scanned.'''
    require_symlinks(tmp_path)
    (tmp_path / 'file').touch()
    (tmp_path / 'link').symlink_to(tmp_path / 'file')
    (tmp_path / 'broken').symlink_to(tmp_path / 'missing')
    (tmp_path / 'loop').symlink_to(tmp_path / 'loop')

    with caplog.at_level('INFO', logger=scan_module.__name__):
        assert _scan_directory(tmp_path) == (tmp_path / 'file', tmp_path / 'link')

    assert [record.levelname for record in caplog.records] == ['WARNING', 'WARNING']
    assert caplog.messages[0] == f'Skipping {tmp_path / "broken"}: it is a broken symbolic link'
    assert caplog.messages[1].startswith(f'Skipping {tmp_path / "loop"}: ')


def test_scan_path_unknown_entry(tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Entries that the system fails to describe MUST be logged as warnings with its reason.'''
    entry = tmp_path / 'entry'
    entry.touch()
    path_type = type(entry)
    stat = path_type.stat

    def failing(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if self == entry:
            raise PermissionError(13, 'Permission denied')
        return stat(self, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(path_type, 'stat', failing)
    monkeypatch.setattr(path_type, 'is_file', lambda self: self != entry)
    monkeypatch.setattr(path_type, 'is_dir', lambda self: self == tmp_path)

    assert _scan_directory(tmp_path) == ()
    assert caplog.messages == [f'Skipping {entry}: Permission denied']


def test_scan_path_special_files(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Special files MUST be left out, and only be logged as information.'''
    require_named_pipes(tmp_path)
    os.mkfifo(tmp_path / 'pipe')

    with caplog.at_level('INFO', logger=scan_module.__name__):
        assert _scan_directory(tmp_path) == ()

    assert [(record.levelname, record.getMessage()) for record in caplog.records] == [
        ('INFO', f'Skipping {tmp_path / "pipe"}: it is neither a file nor a directory'),
    ]


def test_directory_contains(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A directory MUST contain itself and what is in it, also by another spelling of its path, whether or not the paths exist.'''
    inside = tmp_path / 'a' / 'b'
    inside.mkdir(parents=True)

    assert scan_module.directory_contains(tmp_path / 'a', tmp_path / 'a')
    assert scan_module.directory_contains(tmp_path / 'a', inside / 'missing' / 'file')
    assert scan_module.directory_contains(tmp_path / 'missing', tmp_path / 'missing' / 'file')
    assert not scan_module.directory_contains(inside, tmp_path / 'a')
    assert not scan_module.directory_contains(tmp_path / 'missing', inside)
    assert not scan_module.directory_contains(tmp_path / 'a', tmp_path / 'ab')

    # Without the comparison of paths, only the inode numbers can tell that the directory is the same.
    monkeypatch.setattr(type(tmp_path), 'is_relative_to', lambda self, other: False)
    assert scan_module.directory_contains(tmp_path / 'a', inside / 'missing')


def test_run_scan_rejects_non_positive_limits(tmp_path: Path) -> None:
    '''run_scan MUST reject non-positive batch_size or max_pending with an executor.'''
    def scan(_path: Path, *, chosen: str | None = None) -> scan_module.ScanResult[str]:
        return scan_module.ScanResult()

    with pytest.raises(ValueError, match='positive'):
        scan_module.run_scan(tmp_path, scan, None, batch_size=0, choose_format=_never)

    with pytest.raises(ValueError, match='positive'):
        scan_module.run_scan(tmp_path, scan, cast('Executor', object()), max_pending=0, choose_format=_never)


def test_run_scan_cancels_pending_futures_on_error(tmp_path: Path) -> None:
    '''When a worker future raises, run_scan MUST cancel all remaining pending futures.'''
    first = tmp_path / 'a.rom'
    second = tmp_path / 'b.rom'
    cancelled: list[bool] = []

    class TrackingFuture(Future[tuple[scan_module.ScanResult[str], ...]]):
        __slots__ = ()

        def cancel(self: Self) -> bool:
            cancelled.append(True)
            return super().cancel()

    pending_future = TrackingFuture()
    failing_future: Future[tuple[scan_module.ScanResult[str], ...]] = Future()
    failing_future.set_exception(RuntimeError('boom'))
    root_future: Future[tuple[scan_module.ScanResult[str], ...]] = Future()
    root_future.set_result((scan_module.ScanResult(children=(first, second), directory=(0, 0)),))
    submitted = iter((root_future, failing_future, pending_future))

    class FakeExecutor:
        __slots__ = ()

        def submit(self: Self, _fn: Any, _requests: Any) -> Future[tuple[scan_module.ScanResult[str], ...]]:
            return next(submitted)

    def scan(_path: Path, *, chosen: str | None = None) -> scan_module.ScanResult[str]:
        return scan_module.ScanResult()

    with pytest.raises(RuntimeError, match='boom'):
        scan_module.run_scan(tmp_path, scan, cast('Executor', FakeExecutor()), max_pending=2, choose_format=_never)

    assert cancelled == [True]


@pytest.mark.parametrize('error', (FRITException('broken format'), ValueError('broken format')), ids=('frit', 'value'))
def test_load_rom_raw_fallback(error: Exception, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''The scan MUST retry a failed load as raw when enabled and preserve format exclusions.'''
    from dataclasses import replace
    from logging import INFO

    path = tmp_path / 'source'
    path.write_bytes(b'raw data')
    formats = (_loader('broken', 1, [], error),)
    options = replace(_options(tmp_path), last_resort=True)
    with caplog.at_level(INFO):
        assert scan_module.load_rom(path, formats, options).META.id == 'unknown-raw'
    assert 'after loading failed: broken format' in caplog.text

    with pytest.raises(type(error), match='broken format'):
        scan_module.load_rom(path, formats, replace(options, skip_formats=('unknown-raw',)))


@pytest.mark.parametrize('last_resort', (False, None))
def test_scan_raw_fallback_with_configured_priority(
    last_resort: bool | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''An explicit opt-out MUST win over the priority override, while omission follows the priority.'''
    from dataclasses import replace

    from frit.core.formats.fallback.raw import UnknownRaw
    from frit.core.registry import ROMAutodetectionRegistry

    registry = ROMAutodetectionRegistry()
    registry.register(UnknownRaw, priority=9998)
    monkeypatch.setattr(scan_module, 'FORMAT_REGISTRY', registry)
    path = tmp_path / 'raw'
    path.write_bytes(b'raw data')
    options = replace(_options(tmp_path), last_resort=last_resort)

    def describe(_path: Path, level: FormatMatch, formats: tuple[type[ROM], ...], /, *, chosen: str | None) -> tuple[str, ...]:
        assert level is FormatMatch.POSSIBLE_MATCH
        assert chosen is None
        return tuple(fmt.META.id for fmt in formats)

    result = scan_module.scan_path(path, options, FormatMatch.POSSIBLE_MATCH, describe)
    expected = scan_module.ScanResult(ignored=True) if last_resort is False else scan_module.ScanResult(items=('unknown-raw',))
    assert result == expected


@pytest.mark.parametrize('threads', (0, 2))
def test_run_scan_cancelled(threads: int, tmp_path: Path) -> None:
    '''A cancelled scan MUST NOT start more tasks, and MUST raise the errors found until then.'''
    paths = tuple(tmp_path / f'{index}.rom' for index in range(20))
    scanned: list[Path] = []
    observer = _Recorder()

    def scan(path: Path, *, chosen: str | None = None) -> scan_module.ScanResult[str]:
        if path == tmp_path:
            return scan_module.ScanResult(children=paths, directory=(0, 0))

        scanned.append(path)
        return scan_module.ScanResult(error='broken')

    def run(executor: Executor | None) -> None:
        scan_module.run_scan(
            tmp_path, scan, executor, choose_format=_never, observer=observer, max_pending=2, cancelled=lambda: bool(scanned),
        )

    with pytest.raises(scan_module.RunCancelled) as caught:
        if threads:
            with ThreadPoolExecutor(threads) as pool:
                run(pool)
        else:
            run(None)

    assert len(scanned) <= max(threads, 1)
    assert {failure.path for failure in caught.value.errors} <= set(scanned)
    assert threads or caught.value.errors == (scan_module.ScanFailure(path=paths[0], error='broken'),)
    assert observer.calls[-1] == ('finish',)


def test_run_scan_cancelled_tasks(tmp_path: Path) -> None:
    '''Tasks that an executor cancels once the scan is cancelled MUST NOT hide that it was cancelled.'''
    state = [False]

    class CancellingExecutor:
        __slots__ = ()

        def submit(self: Self, _fn: Any, _requests: Any) -> Future[tuple[scan_module.ScanResult[str], ...]]:
            future: Future[tuple[scan_module.ScanResult[str], ...]] = Future()
            state[0] = future.cancel()
            future.set_running_or_notify_cancel()
            return future

    with pytest.raises(scan_module.RunCancelled):
        scan_module.run_scan(
            tmp_path, lambda _path, /, *, chosen=None: scan_module.ScanResult(), cast('Executor', CancellingExecutor()), choose_format=_never,
            cancelled=lambda: state[0],
        )


@pytest.mark.parametrize('error', (None, ValueError('Broken')))
def test_run_scan_waits(error: Exception | None, tmp_path: Path) -> None:
    '''A scan that is cancelled or fails MUST only return once its running tasks have ended, and MUST cancel the waiting ones.'''
    paths = tuple(tmp_path / f'{index}.rom' for index in range(5))
    started, release, returned = Event(), Event(), Event()
    scanned: list[Path] = []
    finished: list[Path] = []
    raised: list[BaseException] = []

    def scan(path: Path, *, chosen: str | None = None) -> scan_module.ScanResult[str]:
        if path == tmp_path:
            return scan_module.ScanResult(children=paths, directory=(0, 0))

        scanned.append(path)

        if path == paths[1]:
            started.set()
            assert release.wait(10)
        else:
            assert started.wait(10)
            if error is not None:
                raise error

        finished.append(path)
        return scan_module.ScanResult()

    def run(executor: Executor) -> None:
        try:
            scan_module.run_scan(
                tmp_path, scan, executor, choose_format=_never, max_pending=4, cancelled=lambda: error is None and bool(finished),
            )
        except BaseException as exc:
            raised.append(exc)
        returned.set()

    with ThreadPoolExecutor(2) as pool, ThreadPoolExecutor(1) as caller:
        try:
            caller.submit(run, pool)
            assert started.wait(10)
            assert not returned.wait(0.2)
        finally:
            release.set()
        assert returned.wait(10)
        assert paths[1] in finished
        count = len(scanned)

    assert len(scanned) == count
    assert isinstance(raised[0], scan_module.RunCancelled if error is None else ValueError)


#: An iNES image that is larger than the cutoff for storing hashes, and the ID of its format.
_NES: Final = b'NES\x1a\x08\x01' + bytes(10 + 0x22000)
_INES: Final = 'nintendo-entertainment-system-ines'
#: Another format that any file can be loaded in.
_OTHER: Final = 'atari-2600'
_BOTH: Final = (_OTHER, _INES)


@pytest.fixture
def cached_options(tmp_path: Path) -> Iterator[scan_module.ScanOptions]:
    '''Options with a new ROM cache.'''
    rom_environment._clear()
    yield replace(_options(tmp_path), cache=CacheConfig(path=tmp_path / 'cache'))
    close_rom_caches()
    rom_environment._clear()


@pytest.fixture
def detected(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    '''The paths whose format is detected.'''
    paths: list[Path] = []
    detect = FORMAT_REGISTRY.detect_format

    def record(path: Path, **kwargs: Any) -> object:
        paths.append(path)
        return detect(path, **kwargs)

    monkeypatch.setattr(type(FORMAT_REGISTRY), 'detect_format', lambda _self, path, **kwargs: record(path, **kwargs))
    return paths


def _scan_cached(
    options: scan_module.ScanOptions, path: Path, *, minimum: FormatMatch = FormatMatch.POSSIBLE_MATCH, chosen: str | None = None,
) -> scan_module.ScanResult[tuple[str, FormatMatch, tuple[str, ...]]]:
    '''Scan a path with the ROM cache, returning the format it was loaded in, the match level, and the formats with that level.'''
    def describe(
        path: Path, level: FormatMatch, formats: tuple[type[ROM], ...], /, *, chosen: str | None,
    ) -> tuple[tuple[str, FormatMatch, tuple[str, ...]]]:
        rom = scan_module.load_rom(path, formats, options, chosen=chosen)
        return ((rom.META.id, level, tuple(fmt.META.id for fmt in formats)),)

    result, = scan_module.scan_batch(((path, chosen),), options, minimum, describe)
    return result


def test_cached_format(cached_options: scan_module.ScanOptions, detected: list[Path], tmp_path: Path) -> None:
    '''The format and match level MUST be taken from the cache, and compared with the level that each scan requires.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(_NES)
    first = _scan_cached(cached_options, path)
    assert first.items[0][0] == _INES
    assert _scan_cached(cached_options, path) == first
    assert detected == [path]

    # Another option can lead to another format.
    _scan_cached(replace(cached_options, skip_formats=('sony-playstation-1-cue',)), path)
    assert detected == [path] * 2


def test_cached_level_too_low(cached_options: scan_module.ScanOptions, detected: list[Path], tmp_path: Path) -> None:
    '''A path whose known level is below the one that a scan requires MUST be ignored, as if it was detected.'''
    path = tmp_path / 'readme.txt'
    path.write_bytes(b'not a ROM')
    options = replace(cached_options, last_resort=False)
    level = _scan_cached(options, path, minimum=min(FormatMatch)).items[0][1]
    assert level < FormatMatch.POSSIBLE_MATCH
    assert _scan_cached(options, path).ignored


def _tie(monkeypatch: pytest.MonkeyPatch, *priorities: tuple[str, int]) -> None:
    '''Make detection return formats that match equally well, with the given priorities.'''
    formats = tuple((FORMAT_REGISTRY[fmt], FormatMatch.FULL_MATCH) for fmt, _ in priorities)
    by_id = dict(priorities)
    monkeypatch.setattr(type(FORMAT_REGISTRY), 'detect_format', lambda *_args, **_kwargs: formats)
    monkeypatch.setattr(type(FORMAT_REGISTRY), 'priority', lambda _self, fmt: by_id.get(fmt.META.id, 500))


@pytest.mark.parametrize('all_formats', (False, True))
def test_formats_with_other_priorities(
    all_formats: bool, cached_options: scan_module.ScanOptions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A scan that uses every format that matches best MUST NOT take a single one from the cache, but others MUST.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(_NES)
    options = replace(cached_options, all_formats=all_formats)
    _tie(monkeypatch, (_INES, 400), (_OTHER, 450))
    assert _scan_cached(options, path).items == ((_INES, FormatMatch.FULL_MATCH, (_INES, _OTHER)),)
    assert _scan_cached(options, path).items == ((_INES, FormatMatch.FULL_MATCH, (_INES, _OTHER) if all_formats else (_INES,)),)


def test_chosen_format_is_not_cached(cached_options: scan_module.ScanOptions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If a format has to be chosen, every scan MUST ask for it.'''
    path = tmp_path / 'game.nes'
    path.write_bytes(_NES)
    _tie(monkeypatch, (_INES, 400), (_OTHER, 400))
    for chosen in _BOTH:
        assert _scan_cached(cached_options, path).tied == _BOTH
        assert _scan_cached(cached_options, path, chosen=chosen).items[0][0] == chosen


def test_fallback_after_error_is_not_cached(
    cached_options: scan_module.ScanOptions, detected: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A format that is only used because a better one could not load the file MUST NOT be taken from the cache.'''
    path = tmp_path / 'broken.nbz'
    path.write_bytes(b'not a disk image')
    options = replace(cached_options, last_resort=True)
    first = _scan_cached(options, path)
    assert first.items[0][0] == 'unknown-raw'
    count = len(detected)
    assert _scan_cached(options, path) == first
    assert len(detected) == 2 * count


def test_run_scan_keeps_order_of_tied_paths(tmp_path: Path) -> None:
    '''A path that is scanned again with a chosen format MUST keep its place in the results.'''
    names = ('a', 'b', 'c')

    def scan(path: Path, /, *, chosen: str | None = None) -> scan_module.ScanResult[str]:
        if path == tmp_path:
            return scan_module.ScanResult(children=tuple(tmp_path / name for name in names))
        return scan_module.ScanResult(tied=('x', 'y')) if path.name == 'a' and chosen is None else scan_module.ScanResult(items=(path.name,))

    report = scan_module.run_scan(tmp_path, scan, None, choose_format=lambda _path, _formats: 'x', batch_size=8)
    assert report.items == list(names)
