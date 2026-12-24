# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the writing of planned files, shared by the frontends.'''

import errno
import os

from concurrent.futures import BrokenExecutor, Future, ThreadPoolExecutor
from dataclasses import replace
from typing import TYPE_CHECKING, cast
lazy import gzip
lazy import pickle
lazy import shutil

lazy from io import BytesIO
lazy from pathlib import Path, PurePosixPath
lazy from types import SimpleNamespace

import pytest

from frit.frontend._common.write import Overwrite, WriteObserver
lazy import frit.core.file.node as node_module

lazy from frit.core import util
lazy from frit.core.file.patch import DEFAULT_LIMITS
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.frontend._common import write
lazy from frit.frontend._common.output_path import PathLayout, TargetRules
lazy from frit.frontend._common.plan import Plan, make_plan
lazy from frit.frontend._common.write import BuiltOutput, ManageSummary, StopReason, WriteOptions, run_plan
lazy from tests.disc_descriptors import write_companion_cue
lazy from tests.frontend.rom_library import Library
lazy from tests.helpers import require_symlinks, wait_for_new_timestamp

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Executor
    from typing import Any, Self

    from frit.core.types.file import ROBinary
    from frit.frontend._common.plan import PlannedOutput
    from frit.frontend._common.selection import SelectionResult


class Observer(WriteObserver):
    '''Records the calls of its methods.'''
    __slots__ = ('advanced', 'errors')

    def __init__(self: Self) -> None:
        self.advanced = 0
        self.errors: list[tuple[str, str]] = []

    def advance(self: Self) -> None:
        self.advanced += 1

    def error(self: Self, path: Path, error: str, /) -> None:
        self.errors.append((path.name, error))


class Target:
    '''The library of a test with a target directory, `target`, that games are written to.'''
    __slots__ = ('library', 'observer', 'target')

    def __init__(self: Self, directory: Path) -> None:
        self.library = Library(directory)
        self.target = directory / 'target'
        self.observer = Observer()

    def options(self: Self, overwrite: Overwrite = Overwrite.NEVER, *, space_check: bool = True) -> WriteOptions:
        return WriteOptions(
            source=self.library.roms, target=self.target, overwrite=overwrite, space_check=space_check, skip_patch_formats=(),
            skip_container_formats=(), patch_limits=DEFAULT_LIMITS,
        )

    def plan(self: Self, selection: SelectionResult | None = None) -> Plan:
        '''Plan the selected games, or those that match the DATs, without a folder for the DAT.'''
        selection = self.library.select() if selection is None else selection
        return make_plan(
            selection, TargetRules(), hash_source=lambda source: pytest.fail(str(source)), warn=pytest.fail, layout=PathLayout(dat_name=False),
        )

    def run(
        self: Self, overwrite: Overwrite = Overwrite.NEVER, *, space_check: bool = True, plan: Plan | None = None,
        cancelled: Callable[[], bool] | None = None, executor: Executor | None = None,
    ) -> ManageSummary:
        '''Write the games, checking that no temporary files are left.'''
        self.observer = Observer()
        summary = run_plan(plan or self.plan(), self.options(overwrite, space_check=space_check), self.observer, cancelled, executor)
        assert not [name for name in self.files() if '.frit-' in name]
        assert len(self.observer.errors) == len(summary.errors)
        return summary

    def files(self: Self) -> dict[str, bytes]:
        '''Return the contents of the files in the target by their paths.'''
        return {
            path.relative_to(self.target).as_posix(): path.read_bytes() for path in sorted(self.target.rglob('*')) if path.is_file()
        }

    def games(self: Self, games: dict[str, dict[str, bytes]]) -> None:
        '''Write a DAT and the files of its games, which are named after their contents.'''
        self.library.dat('dat', games)
        for items in games.values():
            for data in items.values():
                self.library.write(data.decode(), data)

    def existing(self: Self, files: dict[str, bytes]) -> None:
        '''Write files to the target.'''
        for name, data in files.items():
            path = self.target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


@pytest.fixture
def target(tmp_path: Path) -> Target:
    return Target(tmp_path)


def _counts(summary: ManageSummary) -> tuple[int, int, int, int, int]:
    '''Return the numbers of games written, and of files written, replaced, present, and not attempted.'''
    return summary.games_written, summary.files_written, summary.files_replaced, summary.files_present, summary.files_not_attempted


def _fail_at(monkeypatch: pytest.MonkeyPatch, name: str, error: Exception, *, times: int = 1) -> None:
    '''Make copying the data of the source file `name` fail, after some of it was written.'''
    copy = util.copy_file_data
    left = [times]

    def fail(source: ROBinary, output: Any) -> None:
        if Path(str(getattr(source, 'name', ''))).name == name and left[0]:
            left[0] -= 1
            output.write(b'partial')
            raise error
        copy(source, output)

    monkeypatch.setattr(write, 'copy_file_data', fail)


GAMES: dict[str, dict[str, bytes]] = {'One': {'a': b'1a'}, 'Two': {'b': b'2b', 'sub/c': b'2c'}}
WRITTEN: dict[str, bytes] = {'a': b'1a', 'Two/b': b'2b', 'Two/sub/c': b'2c'}


def test_write(target: Target) -> None:
    '''The files MUST be written to a target that does not exist, and MUST be kept by a second run.'''
    target.games(GAMES)
    summary = target.run()

    assert target.files() == WRITTEN
    assert _counts(summary) == (2, 3, 0, 0, 0)
    assert (summary.errors, summary.stopped, target.observer.advanced) == ((), None, 3)
    assert _counts(target.run()) == (0, 0, 0, 3, 0)


def test_no_observer(target: Target) -> None:
    '''A run without an observer MUST work, as the methods of the observer do nothing by default.'''
    target.games(GAMES)
    (target.target / 'a').mkdir(parents=True)

    assert len(run_plan(target.plan(), target.options()).errors) == 1


@pytest.mark.parametrize(('overwrite', 'kept', 'expected'), (
    (Overwrite.NEVER, ('a', 'Two/b', 'Two/sub/c'), (0, 0, 0, 3, 0)),
    (Overwrite.ALWAYS, (), (2, 0, 3, 0, 0)),
    (Overwrite.MISMATCH, ('Two/b',), (2, 0, 2, 1, 0)),
))
@pytest.mark.parametrize('dat', (True, False))
def test_overwrite(
    overwrite: Overwrite, kept: tuple[str, ...], expected: tuple[int, ...], dat: bool, target: Target, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Existing files MUST be replaced as given by the mode, and MUST NOT be read if that is not needed.'''
    target.games(GAMES)
    plan = target.plan()
    if not dat:
        plan = replace(plan, outputs=tuple(replace(output, digests=frozendict()) for output in plan.outputs))
    # The first has the same size, but other data.
    old = {'a': b'xx', 'Two/b': b'2b', 'Two/sub/c': b'longer'}
    target.existing(old)
    inodes = {name: (target.target / name).stat().st_ino for name in old}
    if overwrite is not Overwrite.MISMATCH:
        monkeypatch.setattr(write, 'hash_data', lambda *_: pytest.fail('Data was hashed'))

    assert _counts(target.run(overwrite, plan=plan)) == expected
    assert target.files() == WRITTEN | {name: old[name] for name in kept}
    assert {name for name in old if (target.target / name).stat().st_ino == inodes[name]} >= set(kept)


@pytest.mark.parametrize('overwrite', Overwrite)
def test_existing_directory(overwrite: Overwrite, target: Target) -> None:
    '''A directory at the path of a file MUST be an error in every mode.'''
    target.games(GAMES)
    (target.target / 'a').mkdir(parents=True)
    summary = target.run(overwrite)

    assert _counts(summary) == (1, 2, 0, 0, 0)
    assert [(failure.path, failure.error) for failure in summary.errors] == [
        (target.target / 'a', 'There is a directory with the name of the file'),
    ]
    assert (target.target / 'a').is_dir()


@pytest.mark.parametrize('overwrite', Overwrite)
@pytest.mark.parametrize('dangling', (True, False))
def test_existing_link(dangling: bool, overwrite: Overwrite, target: Target, tmp_path: Path) -> None:
    '''A symbolic link at the path of a file MUST be an error in every mode, and what it leads to MUST be left alone.'''
    require_symlinks()
    target.games(GAMES)
    other = tmp_path / 'other'
    if not dangling:
        other.write_bytes(b'1a')
    target.target.mkdir()
    (target.target / 'a').symlink_to(other)
    summary = target.run(overwrite)

    assert [failure.error for failure in summary.errors] == ['There is a symbolic link with the name of the file']
    assert (target.target / 'a').is_symlink()
    assert other.exists() is not dangling


@pytest.mark.skipif(not hasattr(os, 'mkfifo'), reason='The system has no named pipes')
def test_existing_pipe(target: Target) -> None:
    '''A special file at the path of a file MUST be an error, without being opened.'''
    target.games(GAMES)
    target.target.mkdir()
    getattr(os, 'mkfifo')(target.target / 'a')

    assert [failure.error for failure in target.run(Overwrite.MISMATCH).errors] == ['There is a special file with the name of the file']


@pytest.mark.parametrize('stage', ('before', 'during'))
def test_changed_source(stage: str, target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A source that changes after the scan MUST NOT be written, even if it changes while it is copied.'''
    target.games(GAMES)
    source = target.library.roms / '1a'
    plan = target.plan()

    def change() -> None:
        wait_for_new_timestamp(source)
        source.write_bytes(b'!!')

    if stage == 'before':
        change()
    else:
        copy = util.copy_file_data

        def copy_and_change(stream: ROBinary, output: Any) -> None:
            copy(stream, output)
            if source.read_bytes() == b'1a':
                change()

        monkeypatch.setattr(write, 'copy_file_data', copy_and_change)

    summary = target.run(plan=plan)
    assert 'changed since it was scanned' in summary.errors[0].error
    assert target.files() == {name: data for name, data in WRITTEN.items() if name != 'a'}


@pytest.mark.parametrize('name', ('disc.bin', 'disc.cue'))
def test_changed_track(name: str, target: Target) -> None:
    '''A file of a disc that changes after the scan MUST stop the disc from being completed.'''
    write_companion_cue(target.library.roms)
    plan = target.plan(target.library.detect())
    path = target.library.roms / name
    wait_for_new_timestamp(path)
    path.write_bytes(path.read_bytes())
    summary = target.run(plan=plan)

    assert 'changed since it was scanned' in summary.errors[0].error
    assert f'disc/{name}' not in target.files()
    assert summary.games_written == 0


@pytest.mark.parametrize('dat', (True, False))
def test_patched(dat: bool, target: Target, get_test_data: Callable[[str], Path]) -> None:
    '''The patched data MUST be written, with the patches found by the scan, which MUST NOT change until then.'''
    original = get_test_data('240pee.nes').read_bytes()
    patched = original[:-1] + b'?'
    target.library.write('hack.nes', original)
    patch = target.library.write('hack.ips', IPSPatch.generate(BytesIO(original), BytesIO(patched)))
    target.library.dat('dat', {'Game': {'game.nes': patched}})
    name = 'game.nes' if dat else 'hack.nes'
    plan = target.plan(None if dat else target.library.detect())

    target.run(plan=plan)
    assert target.files() == {name: patched}

    # Another patch that is added later is not used.
    target.library.write('hack.bps', b'not a patch')
    target.run(Overwrite.ALWAYS, plan=plan)
    assert target.files() == {name: patched}

    wait_for_new_timestamp(patch)
    patch.write_bytes(IPSPatch.generate(BytesIO(original), BytesIO(b'?' + original[1:])))
    assert 'changed since it was scanned' in target.run(Overwrite.ALWAYS, plan=plan).errors[0].error
    assert target.files() == {name: patched}


def test_contained(target: Target) -> None:
    '''Members of archives and compressed files MUST be written without their containers.'''
    target.library.dat('dat', {'Zip': {'zip': b'zipped'}, 'Gzip': {'gzip': b'compressed'}})
    target.library.zip('a.zip', {'member': b'zipped'})
    target.library.write('b.gz', gzip.compress(b'compressed'))
    plan = target.plan()
    # The files are scanned by other processes if there are workers, so the one that writes them has not seen them before.
    node_module._NODE_CACHE.clear()
    target.run(plan=plan)

    assert target.files() == {'zip': b'zipped', 'gzip': b'compressed'}


def test_member_not_a_file(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A member that turns out to be a directory MUST be an error.'''
    target.library.dat('dat', {'Zip': {'zip': b'zipped'}})
    target.library.zip('a.zip', {'member': b'zipped'})
    plan = target.plan()
    monkeypatch.setattr(write, 'get_node', lambda path, **_: node_module.Directory(target.library.roms))

    assert [failure.error for failure in target.run(plan=plan).errors] == [f'{target.library.roms / "a.zip" / "member"} is no longer a file']


def test_damaged_source(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Any error of a format MUST only affect its game, as MUST data with another size than the one found by the scan.'''
    target.games({'One': {'a': b'1a'}, 'Two': {'b': b'2b'}, 'Three': {'c': b'3c'}})
    _fail_at(monkeypatch, '1a', cast('Exception', EOFError()))
    plan = target.plan()
    plan = replace(plan, outputs=(plan.outputs[0], replace(plan.outputs[1], size=5), plan.outputs[2]))
    summary = target.run(plan=plan)

    assert [failure.error for failure in summary.errors] == ['EOFError', 'The data has 2 bytes instead of the 5 found by the scan']
    assert target.files() == {'c': b'3c'}


def test_space(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The run MUST stop before a file that does not fit, unless the check is off or the free space is not known.'''
    target.games(GAMES)
    free = [100, 1]
    monkeypatch.setattr(shutil, 'disk_usage', lambda path: SimpleNamespace(total=100, free=free.pop(0)))
    summary = target.run()

    assert _counts(summary) == (1, 1, 0, 0, 1)
    assert (summary.stopped, target.files()) == (StopReason.DISK_FULL, {'a': b'1a'})
    assert summary.errors[0].path == target.target / 'Two' / 'b'
    assert 'Not enough free space' in summary.errors[0].error

    free[:] = [0] * 3
    assert _counts(target.run(space_check=False)) == (1, 2, 0, 1, 0)
    assert len(free) == 3


@pytest.mark.parametrize('fails', (True, False))
def test_unknown_space(fails: bool, target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A filesystem that does not report its free space, or reports a size of 0, MUST be written to.'''
    def disk_usage(_path: Path) -> SimpleNamespace:
        if fails:
            raise OSError(errno.ENOSYS, 'Unknown')
        return SimpleNamespace(total=0, free=0)

    target.games(GAMES)
    monkeypatch.setattr(shutil, 'disk_usage', disk_usage)
    target.run()
    assert target.files() == WRITTEN


@pytest.mark.parametrize('nested', (True, False))
@pytest.mark.parametrize('code', (errno.ENOSPC, getattr(errno, 'EDQUOT', errno.ENOSPC)))
def test_disk_full(code: int, nested: bool, target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A disk that becomes full while a file is written MUST stop the run and restore the game that is replaced.'''
    target.games(GAMES | {'Three': {'d': b'3d'}})
    old = {'Two/b': b'old b', 'Two/sub/c': b'old c'}
    target.existing(old)
    error: Exception = OSError(code, 'Full')
    if nested:
        # Formats may raise their own error for one of the system.
        outer = ValueError('Failed to read')
        outer.__cause__ = error
        error = outer
    _fail_at(monkeypatch, '2c', error)
    summary = target.run(Overwrite.ALWAYS)

    assert target.files() == {'a': b'1a'} | old
    assert _counts(summary) == (1, 1, 0, 0, 1)
    assert summary.stopped is StopReason.DISK_FULL
    assert summary.data['stopped'] == 'disk-full'
    # The first file of the second game was written before the disk was full.
    assert target.observer.advanced == 2


@pytest.mark.parametrize('name', ('2b', '2c', '2d'))
def test_replace_game(name: str, target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The old files of a game MUST be restored whichever of its files fails, and new ones MUST be kept.'''
    target.games({'Two': {'a': b'2a', 'b': b'2b', 'c': b'2c', 'd': b'2d'}, 'Next': {'e': b'3e'}})
    old = {'Two/b': b'old b', 'Two/c': b'old c', 'Two/d': b'old d'}
    target.existing(old)
    _fail_at(monkeypatch, name, OSError(errno.EIO, 'Broken'))
    summary = target.run(Overwrite.ALWAYS)

    assert target.files() == {'Two/a': b'2a', 'e': b'3e'} | old
    assert _counts(summary) == (1, 2, 0, 0, {'2b': 2, '2c': 1, '2d': 0}[name])
    assert [(failure.path.name, failure.error) for failure in summary.errors] == [(name[1], 'Broken')]

    assert _counts(target.run(Overwrite.ALWAYS)) == (2, 0, 5, 0, 0)
    assert target.files() == {f'Two/{item}': f'2{item}'.encode() for item in 'abcd'} | {'e': b'3e'}


def test_publish_failure(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A file that cannot get its final name, or whose old file cannot be moved, MUST NOT leave a temporary file.'''
    def fail(*_: object, **__: object) -> None:
        raise OSError(errno.EACCES, 'Denied')

    target.games(GAMES)
    with monkeypatch.context() as patch:
        patch.setattr(write, 'publish_new_output', fail)
        assert [failure.error for failure in target.run().errors] == ['Denied', 'Denied']

    target.existing(dict.fromkeys(WRITTEN, b'old'))
    monkeypatch.setattr(util, '_rename_new_output', fail)
    assert [failure.path.name for failure in target.run(Overwrite.ALWAYS).errors] == ['b']
    assert target.files() == {'a': b'1a', 'Two/b': b'old', 'Two/sub/c': b'old'}


@pytest.mark.parametrize('interrupted', (False, True))
def test_restore_failure(interrupted: bool, target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An old file that cannot be restored MUST be reported with the path of its backup, which MUST be kept.'''
    target.games({'Two': {'b': b'2b', 'c': b'2c'}, 'Same': {'Two/b': b'2b'}})
    target.existing({'Two/b': b'old'})
    _fail_at(monkeypatch, '2c', cast('Exception', KeyboardInterrupt()) if interrupted else OSError(errno.EIO, 'Broken'))
    replace_file = util.replace_file

    def fail(source: Path, destination: Path) -> None:
        if '.frit-backup-' in str(source):
            raise OSError(errno.EACCES, 'Denied', str(source))
        replace_file(source, destination)

    monkeypatch.setattr(util, 'replace_file', fail)
    plan = target.plan()

    if interrupted:
        with pytest.raises(KeyboardInterrupt):
            run_plan(plan, target.options(Overwrite.ALWAYS))
        return

    summary = run_plan(plan, target.options(Overwrite.ALWAYS))
    backup, = (path for path in (target.target / 'Two').iterdir() if '.frit-backup-' in path.name)
    assert backup.read_bytes() == b'old'
    assert [failure.path for failure in summary.errors] == [target.target / 'Two' / 'c', backup]
    assert 'Could not restore' in summary.errors[1].error
    assert _counts(summary) == (0, 0, 0, 0, 0)


def test_backup_left(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An old file that cannot be deleted MUST be an error, but the game was replaced.'''
    target.games(GAMES)
    target.existing({'Two/b': b'old'})
    unlink = Path.unlink

    def fail(self: Path, missing_ok: bool = False) -> None:
        if '.frit-backup-' in self.name:
            raise OSError(errno.EACCES, 'Denied', str(self))
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, 'unlink', fail)
    summary = run_plan(target.plan(), target.options(Overwrite.ALWAYS))

    assert _counts(summary) == (2, 2, 1, 0, 0)
    assert [failure.error for failure in summary.errors] == ['Denied']
    assert '.frit-backup-' in summary.errors[0].path.name


def test_interrupted(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A run that is interrupted MUST NOT leave a temporary file, and MUST restore the game that it replaced.'''
    target.games(GAMES)
    old = {'Two/b': b'old b', 'Two/sub/c': b'old c'}
    target.existing(old)
    _fail_at(monkeypatch, '2c', cast('Exception', KeyboardInterrupt()))

    with pytest.raises(KeyboardInterrupt):
        target.run(Overwrite.ALWAYS)
    assert target.files() == {'a': b'1a'} | old

    # Running it again completes it.
    target.run(Overwrite.ALWAYS)
    assert target.files() == WRITTEN


@pytest.mark.parametrize('overwrite', (Overwrite.NEVER, Overwrite.ALWAYS))
def test_shared_file(overwrite: Overwrite, target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A file that is not kept because the first game that needs it fails MUST be written with the next one.'''
    target.games({'A': {'0': b'shared', '1': b'bad', '2': b'more'}, 'B': {'A/2': b'more'}, 'C': {'A/0': b'shared'}})
    old = {} if overwrite is Overwrite.NEVER else {'A/0': b'old', 'A/2': b'old'}
    target.existing(old)
    _fail_at(monkeypatch, 'bad', ValueError('Broken'))
    summary = target.run(overwrite)

    assert target.files() == {'A/0': b'shared', 'A/2': b'more'}
    assert [failure.path.name for failure in summary.errors] == ['1']
    # The file that was restored after the first game is replaced again.
    assert _counts(summary) == ((2, 2, 0, 0, 0) if overwrite is Overwrite.NEVER else (2, 0, 2, 0, 0))
    assert target.observer.advanced == 3


def test_failed_shared_file(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''No game MUST be completed or tried again if a file fails that all of them need.'''
    target.games({'A': {'0': b'bad', '1': b'more'}, 'B': {'A/0': b'bad'}})
    _fail_at(monkeypatch, 'bad', ValueError('Broken'))
    summary = target.run()

    assert target.files() == {}
    assert _counts(summary) == (0, 0, 0, 0, 1)
    assert len(summary.errors) == 1


def test_progress_within_game(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Each file of a game MUST be counted once it is written, and those that are not attempted once the game has failed.'''
    target.games({'Game': {'a': b'1a', 'b': b'1b', 'c': b'1c', 'd': b'1d'}})
    build = write.build_output
    advanced: list[int] = []

    def build_output(output: PlannedOutput, options: WriteOptions, /, *_: object) -> BuiltOutput:
        advanced.append(target.observer.advanced)
        return build(output, options)

    _fail_at(monkeypatch, '1c', ValueError('Broken'))
    monkeypatch.setattr(write, 'build_output', build_output)
    target.run()

    assert advanced == [0, 1, 2]
    assert target.observer.advanced == 4


def test_progress_of_shared_file(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A file that a failed game did not get to MUST be counted once a later game writes it, or once no other game needs it.'''
    target.games({
        'A': {'0': b'bad', '1': b'shared', '2': b'own', 'B/1': b'lost'},
        'A/B': {'0': b'worse', '1': b'lost'},
        'C': {'A/1': b'shared'},
    })
    build = write.build_output
    advanced: list[tuple[str, int]] = []

    def build_output(output: PlannedOutput, options: WriteOptions, /, *_: object) -> BuiltOutput:
        advanced.append((output.path.as_posix(), target.observer.advanced))
        return BuiltOutput(path=options.target / output.path, error='Broken') if output.path.name == '0' else build(output, options)

    monkeypatch.setattr(write, 'build_output', build_output)
    target.run()

    # `A/0` and `A/2` are counted after the first game. The second one does not get to `A/B/1` either, and is the last to need it.
    assert advanced == [('A/0', 0), ('A/B/0', 2), ('A/1', 4)]
    assert target.observer.advanced == 5


def test_overlap(tmp_path: Path) -> None:
    '''A source and target that overlap MUST be refused, also if a link hides this.'''
    source, other = tmp_path / 'source', tmp_path / 'other'
    (source / 'sub').mkdir(parents=True)
    other.mkdir()

    for first, second in ((source, source), (source, source / 'missing' / 'dir'), (source / 'sub', source), (source, other / '..' / 'source')):
        with pytest.raises(ValueError, match='inside|is the source'):
            write.check_directories(first, second)
    write.check_directories(source, other)
    write.check_directories(source, tmp_path / 'missing')

    require_symlinks()
    (tmp_path / 'link').symlink_to(source / 'sub', target_is_directory=True)
    with pytest.raises(ValueError, match='inside'):
        write.check_directories(source, tmp_path / 'link' / 'missing')


@pytest.mark.parametrize('overwrite', Overwrite)
def test_link_into_source(overwrite: Overwrite, target: Target) -> None:
    '''Nothing MUST be written through a link into the source, whatever the mode is.'''
    require_symlinks()
    target.games(GAMES)
    (target.library.roms / 'folder').mkdir()
    target.target.mkdir()
    (target.target / 'Two').symlink_to(target.library.roms / 'folder', target_is_directory=True)
    summary = target.run(overwrite)

    assert [failure.error for failure in summary.errors] == ['A link in the target leads into the source']
    assert list((target.library.roms / 'folder').iterdir()) == []
    assert _counts(summary) == (1, 1, 0, 0, 1)


def test_link_elsewhere(target: Target, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Links to other places MUST be followed, and a name that cannot be stored there MUST be an error.'''
    require_symlinks()
    target.games(GAMES)
    other = tmp_path / 'other'
    other.mkdir()
    target.target.mkdir()
    (target.target / 'Two').symlink_to(other, target_is_directory=True)
    publish = util.publish_new_output

    def refuse(temporary: Path, path: Path, **options: Any) -> None:
        if path.name == 'c':
            raise OSError(errno.EINVAL, 'Invalid name')
        publish(temporary, path, **options)

    monkeypatch.setattr(write, 'publish_new_output', refuse)
    summary = target.run()

    assert [(failure.path.name, failure.error) for failure in summary.errors] == [('c', 'Invalid name')]
    assert (other / 'b').read_bytes() == b'2b'
    assert [path.name for path in (other / 'sub').iterdir()] == []


def test_no_hard_links(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files MUST be written to a filesystem without hard links.'''
    def fail(*_: object, **__: object) -> None:
        raise OSError(errno.EPERM, 'Not supported')

    target.games(GAMES)
    monkeypatch.setattr(os, 'link', fail)
    target.run()
    assert target.files() == WRITTEN


def test_worker_data(target: Target) -> None:
    '''What a worker process needs to build a file, and what it returns, MUST be possible to send between processes.'''
    target.games(GAMES)
    output, options = cast('tuple[PlannedOutput, WriteOptions]', pickle.loads(pickle.dumps((target.plan().outputs[0], target.options()))))
    built = cast('write.BuiltOutput', pickle.loads(pickle.dumps(write.build_output(output, options))))

    assert built.temporary is not None
    assert built.temporary.parent == target.target
    assert write.publish_output(built) is write.Published.WRITTEN
    assert target.files() == {'a': b'1a'}


def test_data(target: Target) -> None:
    '''The summary MUST be convertible to plain data with the documented fields.'''
    target.library.dat('dat', {'Game': {'a': b'a'}, 'Partial': {'b': b'b', 'gone': b'gone'}})
    for name in ('a', 'b', 'c', 'd'):
        target.library.write(name, name.encode())
    (target.target / 'a').mkdir(parents=True)

    assert target.run().data == {
        'games_written': 0, 'files_written': 0, 'files_replaced': 0, 'files_present': 0, 'files_not_attempted': 0,
        'skipped': {'incomplete': 1, 'unmatched': 2}, 'incomplete': [{'group': 'dat', 'name': 'Partial', 'missing': ['gone']}],
        'clashes': [], 'header_only_disks': 0,
        'errors': [{'path': str(target.target / 'a'), 'error': 'There is a directory with the name of the file'}], 'stopped': None,
    }
    assert PurePosixPath('a') in {output.path for output in target.plan().outputs}


class _CancelAfter:
    '''Says that a run was cancelled once it was asked more than `count` times.'''
    __slots__ = ('count',)

    def __init__(self: Self, count: int) -> None:
        self.count = count

    def __call__(self: Self) -> bool:
        self.count -= 1
        return self.count < 0


def test_cancel_between_files(target: Target) -> None:
    '''A cancelled run MUST stop before the next file, and keep the files it has written.'''
    target.games({'A': {'a': b'1'}, 'B': {'b': b'2'}, 'C': {'c': b'3'}})

    # Each file is preceded by one check, and has one block.
    summary = target.run(cancelled=_CancelAfter(2))
    assert (_counts(summary), summary.stopped) == ((1, 1, 0, 0, 2), StopReason.CANCELLED)
    assert target.files() == {'a': b'1'}
    assert summary.data['stopped'] == 'cancelled'

    summary = target.run(cancelled=lambda: False)
    assert (_counts(summary), summary.stopped) == ((2, 2, 0, 1, 0), None)


def test_cancel_during_copy(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A copy MUST stop between two blocks, and its temporary file MUST be deleted without counting as an error.'''
    monkeypatch.setattr(write, '_BLOCK_SIZE', 2)
    target.games({'A': {'a': b'123456'}})
    written: list[bytes] = []
    pass_block = write._pass_block

    def record(cancelled: Callable[[], bool], block: bytes, /) -> bytes:
        written.append(pass_block(cancelled, block))
        return block

    monkeypatch.setattr(write, '_pass_block', record)
    summary = target.run(cancelled=_CancelAfter(3))
    assert written == [b'12', b'34']
    assert (_counts(summary), summary.stopped, summary.errors) == ((0, 0, 0, 0, 1), StopReason.CANCELLED, ())
    assert target.files() == {}


@pytest.mark.parametrize('checks', range(6))
def test_cancel_while_replacing(checks: int, target: Target) -> None:
    '''The old files of a game that is being replaced MUST be put back when the run is cancelled, whenever that is.'''
    target.games({'A': {'a': b'1', 'b': b'2', 'c': b'3'}})
    old = {'A/a': b'x', 'A/b': b'y', 'A/c': b'z'}
    target.existing(old)
    summary = target.run(Overwrite.ALWAYS, cancelled=_CancelAfter(checks))

    assert target.files() == old
    assert (summary.games_written, summary.files_replaced, summary.stopped) == (0, 0, StopReason.CANCELLED)
    assert target.run(Overwrite.ALWAYS, cancelled=_CancelAfter(6)).stopped is None
    assert target.files() == {'A/a': b'1', 'A/b': b'2', 'A/c': b'3'}


def test_executor(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''With an executor, files MUST be written and compared by its tasks, with the same result.'''
    from threading import current_thread

    names: set[tuple[str, str]] = set()

    def record[**P, T](function: Callable[P, T]) -> Callable[P, T]:
        def recorded(*args: P.args, **kwargs: P.kwargs) -> T:
            names.add((function.__name__, current_thread().name.rstrip('_0')))
            return function(*args, **kwargs)
        return recorded

    monkeypatch.setattr(write, 'build_output', record(write.build_output))
    monkeypatch.setattr(write, 'compare_output', record(write.compare_output))
    target.games({'A': {'a': b'1'}, 'B': {'b': b'2'}, 'C': {'c': b'3'}, 'D': {'d': b'4'}})
    target.existing({'a': b'1', 'b': b'x', 'c': b'longer'})

    with ThreadPoolExecutor(1, thread_name_prefix='task') as executor:
        summary = target.run(Overwrite.MISMATCH, executor=executor)

    assert _counts(summary) == (3, 1, 2, 1, 0)
    assert target.files() == {'a': b'1', 'b': b'2', 'c': b'3', 'd': b'4'}
    assert names == {('build_output', 'task'), ('compare_output', 'task')}


def test_executor_compare_error(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An error from comparing files in a task MUST be an error of the file, as without an executor.'''
    target.games({'A': {'a': b'1'}, 'B': {'b': b'2'}})
    target.existing({'a': b'x'})

    def fail(*_: object) -> None:
        raise ValueError('Damaged')

    monkeypatch.setattr(write, 'hash_data', fail)

    with ThreadPoolExecutor(1) as executor:
        summary = target.run(Overwrite.MISMATCH, executor=executor)

    assert (_counts(summary), target.observer.errors) == ((1, 1, 0, 0, 0), [('a', 'Damaged')])
    assert target.files() == {'a': b'x', 'b': b'2'}


@pytest.mark.parametrize(('error', 'stopped'), ((BrokenExecutor(), 'worker-lost'), (None, 'cancelled')))
def test_executor_stops(error: Exception | None, stopped: str, target: Target) -> None:
    '''A lost worker or a cancelled task MUST stop the run, put the old files of the game back, and keep the summary so far.'''
    class Failing(ThreadPoolExecutor):
        '''Runs three tasks, and then breaks or cancels.'''
        __slots__ = ('left',)

        def submit(self: Self, fn: Any, /, *args: Any, **kwargs: Any) -> Future[Any]:
            self.left = getattr(self, 'left', 3) - 1

            if self.left >= 0:
                return super().submit(fn, *args, **kwargs)

            future: Future[Any] = Future()

            if error is None:
                future.cancel()
            else:
                future.set_exception(error)

            return future

    target.games({'A': {'a': b'1'}, 'B': {'x': b'2', 'y': b'3', 'z': b'4'}, 'C': {'c': b'5'}})
    target.existing({'B/x': b'old'})

    with Failing(1) as executor:
        summary = target.run(Overwrite.ALWAYS, executor=executor)

    assert summary.data['stopped'] == stopped
    assert (_counts(summary), summary.errors) == ((1, 2, 0, 0, 2), ())
    assert target.files() == {'a': b'1', 'B/x': b'old', 'B/y': b'3'}
