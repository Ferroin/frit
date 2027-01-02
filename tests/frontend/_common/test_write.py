# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the writing of planned files, shared by the frontends.'''

import errno
import os
import sys

from concurrent.futures import BrokenExecutor, Future, ThreadPoolExecutor
from dataclasses import replace
from typing import TYPE_CHECKING, Final, cast
lazy import gzip
lazy import pickle
lazy import shutil

lazy from io import BytesIO
lazy from pathlib import Path, PurePosixPath
lazy from types import SimpleNamespace
lazy from zipfile import ZipFile

import pytest

from frit.core.rom.optical.chd import CHDError
from frit.frontend._common.archive_output import CopyContainers
from frit.frontend._common.write import Overwrite, Reflink, WriteObserver
from tests.helpers import requires_native
lazy import frit.core.file.node as node_module

lazy from frit.core import util
lazy from frit.core.file.container.zip import Zip
lazy from frit.core.file.patch import DEFAULT_LIMITS
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.frontend._common import write
lazy from frit.frontend._common.archive_output import Packer, archive_format
lazy from frit.frontend._common.output_path import PathLayout, TargetRules, member_paths
lazy from frit.frontend._common.path_template import PathTemplate, PathToken
lazy from frit.frontend._common.plan import Plan, PlannedArchive, PlannedConversion, make_plan
lazy from frit.frontend._common.selection import SelectedAuxiliary, SkipReason, SourceRef
lazy from frit.frontend._common.write import BuiltOutput, ManageSummary, StopReason, WriteOptions, run_plan
lazy from tests.disc_descriptors import write_companion_cue
lazy from tests.frontend.rom_library import Library, small_3ds_cartridges
lazy from tests.helpers import (
    require_named_pipes,
    require_reflinks,
    require_symlinks,
    synthetic_cci,
    synthetic_gba_rom,
    synthetic_n64_rom,
    wait_for_new_timestamp,
    write_dreamcast_sheet,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Executor
    from typing import Any, Self

    from frit.core.rom.base import ROM
    from frit.core.types.file import ROBinary
    from frit.core.util import PathDependency
    from frit.frontend._common.archive_output import ArchiveFormat
    from frit.frontend._common.plan import PlannedOutput
    from frit.frontend._common.selection import SelectedGame, SelectionResult


class Observer(WriteObserver):
    '''Records the calls of its methods.'''
    __slots__ = ('advanced', 'errors', 'warnings')

    def __init__(self: Self) -> None:
        self.advanced = 0
        self.errors: list[tuple[str, str]] = []
        self.warnings: list[str] = []

    def advance(self: Self) -> None:
        self.advanced += 1

    def error(self: Self, path: Path, error: str, /) -> None:
        self.errors.append((path.name, error))

    def warn(self: Self, message: str, /) -> None:
        self.warnings.append(message)


class Target:
    '''The library of a test with a target directory, `target`, that games are written to.

       They are written as loose files unless `archive` is set, and `copy` then selects the archives to copy.
       `convert` has the formats to convert, `untrim` selects whether trimmed ROMs are written as full dumps, and
       `template` is the template for the folders. The data is always copied
       unless `reflink` is changed, so that the tests do not depend on the filesystem.'''
    __slots__ = ('archive', 'convert', 'copy', 'library', 'observer', 'reflink', 'target', 'template', 'untrim')

    def __init__(self: Self, directory: Path) -> None:
        self.library = Library(directory)
        self.target = directory / 'target'
        self.observer = Observer()
        self.archive: ArchiveFormat | None = None
        self.convert: dict[str, str] = {}
        self.copy = CopyContainers.VALID
        self.reflink = Reflink.NEVER
        self.template: str | None = None
        self.untrim = True

    def options(self: Self, overwrite: Overwrite = Overwrite.NEVER, *, space_check: bool = True) -> WriteOptions:
        return WriteOptions(
            source=self.library.roms, target=self.target, overwrite=overwrite, reflink=self.reflink, space_check=space_check,
            skip_patch_formats=(), skip_container_formats=(), patch_limits=DEFAULT_LIMITS, archive_format=self.archive,
        )

    def plan(self: Self, selection: SelectionResult | None = None) -> Plan:
        '''Plan the selected games, or those that match the DATs, without a folder for the DAT.'''
        packer = None if self.archive is None else Packer(self.archive, copy=self.copy)
        template = None if self.template is None else PathTemplate.parse(self.template)

        def find_archive(game: SelectedGame) -> tuple[Path | None, ...] | None:
            assert packer is not None
            names = member_paths(game, TargetRules())
            source = packer.find_copy(game.files, names)
            return None if source is None else tuple(None if name is None else source.path / name for name in names)

        if selection is None:
            selection = self.library.select(
                find_archive=None if packer is None else find_archive, convert=self.convert,
                tokens=() if template is None else template.tokens, untrim=self.untrim,
            )

        return make_plan(
            selection, TargetRules(), hash_source=lambda source: pytest.fail(str(source)), warn=pytest.fail, packer=packer,
            layout=PathLayout(dat_name=False, template=template),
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
        plan = replace(plan, outputs=tuple(replace(cast('PlannedOutput', output), digests=frozendict()) for output in plan.outputs))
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
    require_symlinks(tmp_path)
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


def test_existing_pipe(target: Target) -> None:
    '''A special file at the path of a file MUST be an error, without being opened.'''
    target.games(GAMES)
    target.target.mkdir()
    require_named_pipes(target.library.roms)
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
    plan = replace(plan, outputs=(plan.outputs[0], replace(cast('PlannedOutput', plan.outputs[1]), size=5), plan.outputs[2]))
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


class Reflinks:
    '''A stand-in for reflink_file(), which copies the data, or raises `error` after that if it is set.'''
    __slots__ = ('after', 'error', 'names')

    def __init__(self: Self) -> None:
        self.names: list[str] = []
        self.error: BaseException | None = None
        self.after: Callable[[Path], object] = lambda source: None

    def __call__(self: Self, source: Path, target: Path) -> None:
        self.names.append(source.name)
        if self.error is not None:
            raise self.error
        assert target.name.startswith('.frit-')
        target.write_bytes(source.read_bytes())
        self.after(source)


UNSUPPORTED = (errno.EOPNOTSUPP, 'Not supported')


@pytest.fixture
def reflinks(target: Target, monkeypatch: pytest.MonkeyPatch) -> Reflinks:
    '''Make `target` try reflinks, which are not real.'''
    fake = Reflinks()
    target.reflink = Reflink.AUTO
    monkeypatch.setattr(write, 'reflink_file', fake)
    return fake


@pytest.mark.parametrize('overwrite', (Overwrite.NEVER, Overwrite.ALWAYS))
@pytest.mark.parametrize('mode', (Reflink.AUTO, Reflink.ALWAYS))
@pytest.mark.parametrize('workers', (True, False))
def test_reflink(
    workers: bool, mode: Reflink, overwrite: Overwrite, target: Target, reflinks: Reflinks, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Unchanged files MUST be reflinks if this is possible, without checking the free space or reading them.'''
    target.games(GAMES)
    if overwrite is Overwrite.ALWAYS:
        target.existing(dict.fromkeys(WRITTEN, b'old'))
    target.reflink = mode
    monkeypatch.setattr(shutil, 'disk_usage', lambda path: pytest.fail('The free space was checked'))
    monkeypatch.setattr(write, 'copy_file_data', lambda *_: pytest.fail('The data was copied'))

    with ThreadPoolExecutor(1) as executor:
        summary = target.run(overwrite, executor=executor if workers else None)

    assert _counts(summary) == ((2, 3, 0, 0, 0) if overwrite is Overwrite.NEVER else (2, 0, 3, 0, 0))
    assert target.files() == WRITTEN
    assert reflinks.names == ['1a', '2b', '2c']


def test_reflink_never(target: Target, reflinks: Reflinks) -> None:
    '''No reflink MUST be tried if the option says so.'''
    target.games(GAMES)
    target.reflink = Reflink.NEVER
    target.run()
    assert (target.files(), reflinks.names) == (WRITTEN, [])


def test_reflink_unsupported(target: Target, reflinks: Reflinks) -> None:
    '''The data MUST be copied if reflinks are not possible, which MUST NOT be tried again for the same filesystems.'''
    target.games(GAMES)
    reflinks.error = util.ReflinkUnsupported(*UNSUPPORTED)
    assert _counts(target.run()) == (2, 3, 0, 0, 0)
    assert (target.files(), reflinks.names) == (WRITTEN, ['1a'])


def test_reflink_filesystems(target: Target, reflinks: Reflinks, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Reflinks MUST still be tried for other filesystems than those between which they are not possible.'''
    target.games(GAMES)
    reflinks.error = util.ReflinkUnsupported(*UNSUPPORTED)
    monkeypatch.setattr(write, '_reflink_devices', lambda output, options: (1, 2 if output.path.name == 'a' else 3))
    target.run()
    assert (target.files(), reflinks.names) == (WRITTEN, ['1a', '2b'])


def test_reflink_unsupported_always(target: Target, reflinks: Reflinks) -> None:
    '''A reflink that is not possible MUST be an error if the option requires reflinks, and the run MUST continue.'''
    target.games(GAMES)
    target.reflink = Reflink.ALWAYS
    reflinks.error = util.ReflinkUnsupported(*UNSUPPORTED)
    summary = target.run()

    assert [failure.error for failure in summary.errors] == ['A reflink is not possible: Not supported'] * 2
    assert (target.files(), reflinks.names, summary.stopped) == ({}, ['1a', '2b'], None)


def test_reflink_space(target: Target, reflinks: Reflinks, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The free space MUST be checked before the data is copied after a reflink failed.'''
    target.games(GAMES)
    reflinks.error = util.ReflinkUnsupported(*UNSUPPORTED)
    monkeypatch.setattr(shutil, 'disk_usage', lambda path: SimpleNamespace(total=100, free=1))
    summary = target.run()

    assert (summary.stopped, target.files()) == (StopReason.DISK_FULL, {})
    assert 'Not enough free space' in summary.errors[0].error


@pytest.mark.parametrize('mode', (Reflink.AUTO, Reflink.ALWAYS))
@pytest.mark.parametrize(('code', 'stopped'), ((errno.ENOSPC, 'disk-full'), (errno.EIO, None)))
def test_reflink_failure(code: int, stopped: str | None, mode: Reflink, target: Target, reflinks: Reflinks) -> None:
    '''Any other error MUST be reported instead of copying the data, and a full disk MUST stop the run.'''
    target.games(GAMES)
    target.reflink = mode
    reflinks.error = OSError(code, 'Failed')
    summary = target.run()

    assert {failure.error for failure in summary.errors} == {'Failed'}
    assert (summary.stopped, target.files()) == (stopped, {})


def test_reflink_interrupted(target: Target, reflinks: Reflinks, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An error that ends the program MUST be raised, and MUST NOT leave a file.'''
    def interrupt(*_: object) -> None:
        raise KeyboardInterrupt

    target.games(GAMES)
    # The size is checked when the file is finished.
    monkeypatch.setattr(write, '_check_size', interrupt)
    with pytest.raises(KeyboardInterrupt):
        target.run()
    assert (target.files(), reflinks.names) == ({}, ['1a'])


@pytest.mark.parametrize('stage', ('before', 'during', 'size'))
def test_reflink_changed_source(stage: str, target: Target, reflinks: Reflinks) -> None:
    '''A source that changes before or while the reflink is created MUST be an error, as MUST another size than the one of the scan.'''
    target.games({'One': {'a': b'1a'}})
    plan = target.plan()
    path = target.library.roms / '1a'

    if stage == 'before':
        path.write_bytes(b'longer')
    elif stage == 'during':
        reflinks.after = lambda source: source.write_bytes(b'longer')
    else:
        plan = replace(plan, outputs=(replace(cast('PlannedOutput', plan.outputs[0]), size=5),))

    error = target.run(plan=plan).errors[0].error
    assert ('instead of the 5 found by the scan' if stage == 'size' else 'changed since it was scanned') in error
    assert target.files() == {}
    assert reflinks.names == ([] if stage == 'before' else ['1a'])


def test_reflink_missing_source(target: Target, reflinks: Reflinks) -> None:
    '''A source that was deleted after the scan MUST be an error.'''
    target.games({'One': {'a': b'1a'}})
    plan = target.plan()
    (target.library.roms / '1a').unlink()
    assert 'changed since it was scanned' in target.run(plan=plan).errors[0].error
    assert reflinks.names == []


@pytest.mark.parametrize('mode', (Reflink.AUTO, Reflink.ALWAYS))
def test_reflink_changed_data(mode: Reflink, target: Target, reflinks: Reflinks) -> None:
    '''Data that is read from an archive or a compressed file MUST be written as a new file, whatever the option says.'''
    target.library.dat('dat', {'Zip': {'zip': b'zipped'}, 'Gzip': {'gzip': b'compressed'}})
    target.library.zip('a.zip', {'member': b'zipped'})
    (target.library.roms / 'b.gz').write_bytes(gzip.compress(b'compressed'))
    target.reflink = mode
    target.run()

    assert (target.files(), reflinks.names) == ({'zip': b'zipped', 'gzip': b'compressed'}, [])


@requires_native('zip')
def test_reflink_archive(target: Target, reflinks: Reflinks) -> None:
    '''Archives that are copied MUST be reflinks, and those that are created MUST NOT be.'''
    target.library.dat('dat', {'One': {'a': b'1a'}, 'Two': GAMES['Two']})
    target.library.write('1a', b'1a')
    plain = target.library.zip('plain.zip', GAMES['Two'])
    Zip.create(Zip(plain), target.library.roms / 'source.zip', {'type': 'torrentzip'})
    plain.unlink()
    target.archive = archive_format('torrentzip', {})
    target.reflink = Reflink.ALWAYS

    assert _counts(target.run()) == (2, 2, 0, 0, 0)
    assert _archives(target) == {'One.zip': {'a': b'1a'}, 'Two.zip': GAMES['Two']}
    assert reflinks.names == ['source.zip']


def test_reflink_real(target: Target, tmp_path: Path) -> None:
    '''Real reflinks MUST hold the data of the source, and MUST stay the same if the source is changed.'''
    require_reflinks(tmp_path)
    target.games(GAMES)
    target.reflink = Reflink.ALWAYS
    assert _counts(target.run()) == (2, 3, 0, 0, 0)
    (target.library.roms / '1a').write_bytes(b'xx')
    assert target.files() == WRITTEN


class CopyReflinks:
    '''A stand-in for reflink_file() that refuses empty files, and raises `error` for files in the target if it is set.'''
    __slots__ = ('after', 'error', 'names', 'target')

    def __init__(self: Self, target: Path) -> None:
        self.target = target
        self.names: list[str] = []
        self.error: Exception | None = None
        self.after: Callable[[Path], object] = lambda source: None

    def __call__(self: Self, source: Path, target: Path) -> None:
        copied = source.is_relative_to(self.target)
        self.names.append(source.relative_to(self.target).as_posix() if copied else source.name)
        if not source.stat().st_size:
            raise util.ReflinkUnsupported(*UNSUPPORTED)
        if copied and self.error is not None:
            raise self.error
        shutil.copyfile(source, target)
        if copied:
            self.after(source)


COPIED = 'A (USA, Europe)'


@pytest.fixture
def copies(target: Target, monkeypatch: pytest.MonkeyPatch) -> CopyReflinks:
    '''Make `target` write a copy of each game for each region, with reflinks that are not real.'''
    fake = CopyReflinks(target.target)
    target.template = '{region}'
    target.reflink = Reflink.ALWAYS
    monkeypatch.setattr(write, 'reflink_file', fake)
    return fake


@pytest.mark.parametrize('overwrite', (Overwrite.NEVER, Overwrite.ALWAYS))
@pytest.mark.parametrize('workers', (True, False))
def test_copies(workers: bool, overwrite: Overwrite, target: Target, copies: CopyReflinks) -> None:
    '''The later copies of a game MUST be reflinks of the first one, and the game MUST be counted once.'''
    target.games({'A (USA, Europe, Japan)': {'a': b'1a'}})
    expected = dict.fromkeys(('EUR/a', 'JPN/a', 'USA/a'), b'1a')
    if overwrite is Overwrite.ALWAYS:
        target.existing(dict.fromkeys(expected, b'old'))

    with ThreadPoolExecutor(1) as executor:
        summary = target.run(overwrite, executor=executor if workers else None)

    assert _counts(summary) == ((1, 3, 0, 0, 0) if overwrite is Overwrite.NEVER else (1, 0, 3, 0, 0))
    assert target.files() == expected
    assert copies.names == ['1a', 'USA/a', 'USA/a']
    assert _counts(target.run()) == (0, 0, 0, 3, 0)


@pytest.mark.parametrize('zipped', (False, True))
@pytest.mark.parametrize('overwrite', (Overwrite.MISMATCH, Overwrite.INVALID))
def test_replace_damaged_copies(overwrite: Overwrite, zipped: bool, target: Target, copies: CopyReflinks) -> None:
    '''Only the copies that are damaged MUST be replaced, the later ones with reflinks of the first one that was.'''
    target.games({'A (USA, Europe, Japan)': {'a': b'1a'}})
    if zipped:
        target.archive = archive_format('zip', {'type': 'zip'})
    assert _counts(target.run()) == (1, 3, 0, 0, 0)

    expected = target.files()
    usa, europe, japan = sorted(expected, key=lambda name: 'UEJ'.index(name[0]))
    for name in (usa, japan):
        (target.target / name).write_bytes(b'xx')
    copies.names.clear()

    assert _counts(target.run(overwrite)) == (1, 0, 2, 1, 0)
    assert target.files() == expected
    # The copy that was kept is never a source for others.
    assert usa in copies.names
    assert europe not in copies.names


def test_copies_without_reflinks(target: Target, copies: CopyReflinks) -> None:
    '''No reflink MUST be tried between copies if the option says so.'''
    target.games({COPIED: {'a': b'1a'}})
    target.reflink = Reflink.NEVER
    target.run()
    assert (target.files(), copies.names) == ({'EUR/a': b'1a', 'USA/a': b'1a'}, [])


def test_copies_of_changed_data(target: Target, copies: CopyReflinks) -> None:
    '''Data that is not in a file of its own in the source MUST only be extracted for the first copy.'''
    target.library.dat('dat', {COPIED: {'a': b'zipped'}})
    target.library.zip('a.zip', {'member': b'zipped'})
    assert _counts(target.run()) == (1, 2, 0, 0, 0)
    assert (target.files(), copies.names) == ({'EUR/a': b'zipped', 'USA/a': b'zipped'}, ['USA/a'])


@pytest.mark.parametrize('mode', (Reflink.AUTO, Reflink.ALWAYS))
@pytest.mark.parametrize(('supported', 'names'), (
    (False, ['1a', 'USA/a', '1a', '2b', '2b']),
    (True, ['1a', 'USA/a', '1a', '2b', 'USA/b', '2b']),
))
def test_copies_fail(supported: bool, names: list[str], mode: Reflink, target: Target, copies: CopyReflinks) -> None:
    '''A reflink between copies that fails MUST NOT be an error or affect those from the source, and MUST only be remembered if unsupported.'''
    target.games({COPIED: {'a': b'1a'}, 'B (USA, Europe)': {'b': b'2b'}})
    target.reflink = mode
    copies.error = OSError(errno.EIO, 'Failed') if supported else util.ReflinkUnsupported(*UNSUPPORTED)
    summary = target.run()

    assert (_counts(summary), summary.errors) == ((2, 4, 0, 0, 0), ())
    assert target.files() == {'EUR/a': b'1a', 'EUR/b': b'2b', 'USA/a': b'1a', 'USA/b': b'2b'}
    assert copies.names == names


def test_copies_refused_by_system(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A reflink between copies that the system refuses with EAGAIN, as ZFS may for new files, MUST be tried again for the next copy.'''
    names: list[str] = []
    reflink_file = write.reflink_file

    def reflink(source: Path, path: Path) -> None:
        names.append(source.relative_to(target.target).as_posix() if source.is_relative_to(target.target) else source.name)
        reflink_file(source, path)

    def ioctl(clone: int, operation: int, source: int) -> None:
        if '/' in names[-1]:
            raise BlockingIOError(errno.EAGAIN, 'Try again')
        os.write(clone, os.read(source, 100))

    import_module = util.import_module
    fcntl = SimpleNamespace(FICLONE=0, ioctl=ioctl)
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr(util, 'import_module', lambda name: fcntl if name == 'fcntl' else import_module(name))
    monkeypatch.setattr(write, 'reflink_file', reflink)
    target.games({COPIED: {'a': b'1a'}, 'B (USA, Europe)': {'b': b'2b'}})
    target.template = '{region}'
    target.reflink = Reflink.ALWAYS
    summary = target.run()

    assert (_counts(summary), summary.errors) == ((2, 4, 0, 0, 0), ())
    assert target.files() == {'EUR/a': b'1a', 'EUR/b': b'2b', 'USA/a': b'1a', 'USA/b': b'2b'}
    assert names == ['1a', 'USA/a', '1a', '2b', 'USA/b', '2b']


def test_copies_after_unsupported_source(target: Target, reflinks: Reflinks) -> None:
    '''Reflinks between copies MUST still be tried if those from the source are not possible.'''
    target.games({COPIED: {'a': b'1a'}, 'B (USA, Europe)': {'b': b'2b'}})
    target.template = '{region}'
    reflinks.error = util.ReflinkUnsupported(*UNSUPPORTED)
    assert _counts(target.run()) == (2, 4, 0, 0, 0)
    assert reflinks.names == ['1a', 'a']


def test_present_copy(target: Target, copies: CopyReflinks) -> None:
    '''A copy that was already there MUST NOT be used for others, but the next one that is written MUST be.'''
    target.games({'A (USA, Europe, Japan)': {'a': b'1a'}})
    target.existing({'USA/a': b'other'})
    assert _counts(target.run()) == (1, 2, 0, 1, 0)
    assert target.files() == {'EUR/a': b'1a', 'JPN/a': b'1a', 'USA/a': b'other'}
    assert copies.names == ['1a', 'EUR/a']


@pytest.mark.parametrize('change', ('before', 'during', 'deleted'))
def test_changed_copy(change: str, target: Target, copies: CopyReflinks) -> None:
    '''A copy that changes after it was written MUST NOT be used for others.'''
    target.games({COPIED: {'a': b'1a'}})
    first = target.target / 'USA' / 'a'

    def before_file() -> bool:
        if first.exists():
            if change == 'before':
                first.write_bytes(b'longer')
            elif change == 'deleted':
                first.unlink()
        return False

    if change == 'during':
        copies.after = lambda source: source.write_bytes(b'longer')

    assert target.run(cancelled=before_file).errors == ()
    assert target.files()['EUR/a'] == b'1a'
    assert copies.names == (['1a', 'USA/a', '1a'] if change == 'during' else ['1a', '1a'])


@pytest.mark.parametrize('deleted', (False, True))
def test_next_copy_after_changed_one(deleted: bool, target: Target, copies: CopyReflinks) -> None:
    '''If the first copy changes, later ones MUST be made from the next one that was written.'''
    target.games({'A (USA, Europe, Japan)': {'a': b'1a'}})
    first = target.target / 'USA' / 'a'

    def before_file() -> bool:
        if first.exists():
            if deleted:
                first.unlink()
            else:
                first.write_bytes(b'longer')
        return False

    assert target.run(cancelled=before_file).errors == ()
    assert (target.files()['EUR/a'], target.files()['JPN/a']) == (b'1a', b'1a')
    assert copies.names == ['1a', '1a', 'EUR/a']


def test_copy_changes_before_task(target: Target, copies: CopyReflinks, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A copy that changes after it was chosen, but before it is used, MUST NOT be used.'''
    target.games({COPIED: {'a': b'1a'}})
    real = write._reflink_copy

    def reflink_copy(output: PlannedOutput, first: tuple[PathDependency, ...], options: WriteOptions, /) -> BuiltOutput | None:
        first[0][0].write_bytes(b'longer')
        return real(output, first, options)

    monkeypatch.setattr(write, '_reflink_copy', reflink_copy)
    assert _counts(target.run()) == (1, 2, 0, 0, 0)
    assert (target.files()['EUR/a'], copies.names) == (b'1a', ['1a', '1a'])


def test_copy_gone_after_publishing(target: Target, copies: CopyReflinks, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A copy that is gone before its state is recorded MUST NOT be used for others.'''
    target.games({COPIED: {'a': b'1a'}})
    real = write.publish_output

    def publish(built: BuiltOutput, /, **options: Any) -> object:
        result = real(built, **options)
        if built.path.parent.name == 'USA':
            built.path.unlink()
        return result

    monkeypatch.setattr(write, 'publish_output', publish)
    target.run()
    assert (target.files(), copies.names) == ({'EUR/a': b'1a'}, ['1a', '1a'])


def test_failed_copy_left_in_place(target: Target, copies: CopyReflinks, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A file that stays in place because the old one could not be put back MUST NOT be used for other copies.'''
    target.games({COPIED: {'b': b'2b', 'c': b'2c'}})
    target.existing({f'USA/{COPIED}/b': b'old b'})
    failures = [OSError(errno.EIO, 'Failed')]
    replace_file = util.replace_file

    def reflink(source: Path, path: Path) -> None:
        if source.name == '2c' and failures:
            raise failures.pop()
        copies(source, path)

    def replace(source: Path, destination: Path) -> None:
        if '.frit-backup-' in str(source):
            raise OSError(errno.EACCES, 'Denied', str(source))
        replace_file(source, destination)

    monkeypatch.setattr(write, 'reflink_file', reflink)
    monkeypatch.setattr(util, 'replace_file', replace)
    summary = run_plan(target.plan(), target.options(Overwrite.ALWAYS))

    assert len(summary.errors) == 2
    assert (target.target / 'USA' / COPIED / 'b').read_bytes() == b'2b'
    assert (target.target / 'EUR' / COPIED / 'b').read_bytes() == b'2b'
    assert copies.names == ['2b', '2b', '2c']


@pytest.mark.parametrize(('name', 'names'), (('A', []), ('a', ['EUR/G.zip'])))
def test_copy_of_differently_named_members(name: str, names: list[str], target: Target, copies: CopyReflinks) -> None:
    '''An archive that another game shares MUST only be used for later copies if the names in it are exactly the same.'''
    target.library.dat('one', {'G': {name: b'1a'}})
    target.library.dat('two', {'G': {'a': b'1a'}})
    (target.library.roms / '1a').write_bytes(b'1a')
    target.archive = archive_format('zip', {'type': 'zip'})
    selection = target.library.select()
    regions = ('EUR',), ('EUR', 'JPN')
    games = tuple(
        replace(game, token_values=frozendict({PathToken.REGION: values})) for game, values in zip(selection.games, regions, strict=True)
    )
    plan = target.plan(replace(selection, games=games))
    assert plan.copies == {1: (0,)}

    assert _counts(target.run(plan=plan)) == (2, 2, 0, 0, 0)
    members = {}
    for region in ('EUR', 'JPN'):
        with ZipFile(target.target / region / 'G.zip') as archive:
            members[region] = {member: archive.read(member) for member in archive.namelist()}
    assert members == {'EUR': {name: b'1a'}, 'JPN': {'a': b'1a'}}
    assert copies.names == names


def test_restored_copy(target: Target, copies: CopyReflinks, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A copy whose old files were put back MUST NOT be used for others, which MUST still be written, and the game MUST NOT be counted.'''
    target.games({COPIED: {'b': b'2b', 'c': b'2c'}})
    old = {f'USA/{COPIED}/b': b'old b', f'USA/{COPIED}/c': b'old c'}
    target.existing(old)
    failures = [OSError(errno.EIO, 'Failed')]

    def reflink(source: Path, path: Path) -> None:
        if source.name == '2c' and failures:
            raise failures.pop()
        copies(source, path)

    monkeypatch.setattr(write, 'reflink_file', reflink)
    summary = target.run(Overwrite.ALWAYS)

    assert target.files() == {**old, f'EUR/{COPIED}/b': b'2b', f'EUR/{COPIED}/c': b'2c'}
    assert (_counts(summary)[:2], len(summary.errors)) == ((0, 2), 1)
    assert copies.names == ['2b', '2b', '2c']


def test_empty_copies(target: Target, copies: CopyReflinks) -> None:
    '''Empty files MUST be created without trying a reflink, which MUST NOT keep others from being reflinks.'''
    target.library.dat('dat', {'E (USA, Europe)': {'e': b''}, 'F (USA, Europe)': {'f': b'2f'}})
    target.library.write('empty', b'')
    target.library.write('2f', b'2f')
    assert _counts(target.run()) == (2, 4, 0, 0, 0)
    assert target.files() == {'EUR/e': b'', 'EUR/f': b'2f', 'USA/e': b'', 'USA/f': b'2f'}
    assert copies.names == ['2f', 'USA/f']


def test_cancel_between_copies(target: Target, copies: CopyReflinks) -> None:
    '''A game MUST NOT be counted if the run stops before all of its copies are written.'''
    target.games({COPIED: {'a': b'1a'}})
    summary = target.run(cancelled=lambda: (target.target / 'USA' / 'a').exists())
    assert (_counts(summary), summary.stopped) == ((0, 1, 0, 0, 1), StopReason.CANCELLED)
    assert copies.names == ['1a']


def test_copies_of_games_with_same_name(target: Target, copies: CopyReflinks) -> None:
    '''Games with the same name and group MUST be counted separately, and MUST NOT be made from each other.'''
    target.library.dat('dat', {COPIED: {'a': b'1a'}})
    target.library.dat('sub/dat', {COPIED: {'b': b'2b'}})
    target.library.write('1a', b'1a')
    target.library.write('2b', b'2b')
    assert _counts(target.run()) == (2, 4, 0, 0, 0)
    assert copies.names == ['1a', 'USA/a', '2b', 'USA/b']


@requires_native('zip')
def test_copies_of_archive(target: Target, copies: CopyReflinks) -> None:
    '''An archive MUST only be created for the first copy.'''
    target.games({COPIED: {'a': b'1a', 'b': b'2b'}})
    target.archive = archive_format('torrentzip', {})
    assert _counts(target.run()) == (1, 2, 0, 0, 0)
    assert _archives(target) == {f'{region}/{COPIED}.zip': {'a': b'1a', 'b': b'2b'} for region in ('EUR', 'USA')}
    assert copies.names == [f'USA/{COPIED}.zip']


def _count_conversions(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    '''Return a list to which the folder of each ROM that is converted is added.'''
    converted: list[str] = []
    real = write._convert

    def convert(
        output: PlannedConversion, directory: Path, options: WriteOptions, /, cancelled: Callable[[], bool] | None = None,
    ) -> tuple[str, ...]:
        converted.append(output.path.parent.as_posix())
        return real(output, directory, options, cancelled)

    monkeypatch.setattr(write, '_convert', convert)
    return converted


def _with_copy(plan: Plan, path: str) -> Plan:
    '''Return a plan for a game with one converted ROM and a copy of it at another path.'''
    first = cast('PlannedConversion', plan.outputs[0])
    game = plan.games[0]
    return replace(
        plan, outputs=(first, replace(first, path=PurePosixPath(path))), games=(game, replace(game, outputs=(1,))),
        copies=frozendict({1: (0,)}),
    )


@pytest.mark.parametrize('partial', (False, True))
def test_copies_of_converted_rom(partial: bool, disc: Target, copies: CopyReflinks, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A ROM MUST only be converted once for its copies, unless some files of the first one were there before.'''
    files = _converted(disc.library.roms / 'image.chd', tmp_path / 'converted')
    converted = _count_conversions(monkeypatch)
    disc.template = 'First'
    if partial:
        disc.existing({f'First/{TRACKS[0]}': files[TRACKS[0]]})

    assert _counts(disc.run(plan=_with_copy(disc.plan(), 'Second/Game.cue'))) == (1, 2, 0, 0, 0)
    assert disc.files() == {f'{folder}/{name}': data for folder in ('First', 'Second') for name, data in files.items()}
    assert converted == (['First', 'Second'] if partial else ['First'])
    assert sorted(copies.names) == ([] if partial else sorted(f'First/{name}' for name in files))


def test_unsupported_copy_of_converted_rom(disc: Target, copies: CopyReflinks, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A ROM MUST be converted again if reflinks are not possible.'''
    converted = _count_conversions(monkeypatch)
    disc.template = 'First'
    copies.error = util.ReflinkUnsupported(*UNSUPPORTED)
    assert _counts(disc.run(plan=_with_copy(disc.plan(), 'Second/Game.cue'))) == (1, 2, 0, 0, 0)
    assert (converted, len(copies.names), len(disc.files())) == (['First', 'Second'], 1, 12)


def test_copy_of_differently_named_conversion(cartridge: Target, copies: CopyReflinks, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A ROM MUST be converted again if its name differs, as the names of all of its files depend on it.'''
    converted = _count_conversions(monkeypatch)
    cartridge.template = 'First'
    cartridge.run(plan=_with_copy(cartridge.plan(), 'Second/game.z64'))
    assert (converted, copies.names) == (['First', 'Second'], [])


def test_reflink_empty_converted_file(cartridge: Target, copies: CopyReflinks, tmp_path: Path) -> None:
    '''An empty file of a converted ROM MUST be created with the others, also by a worker process.'''
    first = tuple(tmp_path / name for name in ('empty', 'Game.z64'))
    first[0].touch()
    first[1].write_bytes(b'data')
    states = tuple((path, util.path_fingerprint(path)) for path in first)
    built = write._reflink_copy(*pickle.loads(pickle.dumps((cartridge.plan().outputs[0], states, cartridge.options()))))

    assert built is not None
    assert built.temporary is not None
    assert {name: (built.temporary / name).read_bytes() for name in built.names} == {'empty': b'', 'Game.z64': b'data'}
    assert copies.names == ['Game.z64']


def test_copies_real(target: Target, tmp_path: Path) -> None:
    '''Copies that are real reflinks MUST hold the data of the source, and MUST stay the same if another one is changed.'''
    require_reflinks(tmp_path)
    target.games({COPIED: {'a': b'1a'}})
    target.template = '{region}'
    target.reflink = Reflink.ALWAYS
    assert _counts(target.run()) == (1, 2, 0, 0, 0)
    (target.target / 'USA' / 'a').write_bytes(b'xx')
    assert target.files() == {'EUR/a': b'1a', 'USA/a': b'xx'}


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

    require_symlinks(tmp_path)
    (tmp_path / 'link').symlink_to(source / 'sub', target_is_directory=True)
    with pytest.raises(ValueError, match='inside'):
        write.check_directories(source, tmp_path / 'link' / 'missing')


@pytest.mark.parametrize('overwrite', Overwrite)
def test_link_into_source(overwrite: Overwrite, target: Target) -> None:
    '''Nothing MUST be written through a link into the source, whatever the mode is.'''
    require_symlinks(target.library.roms)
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
    require_symlinks(tmp_path)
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


def test_written_output_with_secondary_from_another_directory(target: Target) -> None:
    '''Files from different source directories can form one group in the published directory.'''
    target.games({'Game': {'disc.cue': b'sheet', 'track.bin': b'track'}})
    plan = target.plan()
    primary, secondary = plan.outputs
    assert not isinstance(primary, (PlannedConversion, PlannedArchive))
    assert not isinstance(secondary, (PlannedConversion, PlannedArchive))
    # The secondary path is outside the source primary's directory.
    alternate = target.library.write('elsewhere/track.bin', b'track')
    sheet = target.library.write('primary/disc.cue', b'sheet')
    source = SourceRef(path=sheet, format=primary.source.format, rom_path=sheet, rom_paths=(sheet, alternate))
    primary = replace(primary, source=source)
    secondary = replace(secondary, source=replace(source, path=alternate))
    summary, groups = write._run_plan(replace(plan, outputs=(primary, secondary)), target.options())

    assert summary.files_written == 2
    group, = groups
    assert group.output_indices == (0, 1)
    assert group.paths == (target.target / 'Game' / 'disc.cue', target.target / 'Game' / 'track.bin')


def test_data(target: Target) -> None:
    '''The summary MUST be convertible to plain data with the documented fields.'''
    target.library.dat('dat', {'Game': {'a': b'a'}, 'Partial': {'b': b'b', 'gone': b'gone'}})
    for name in ('a', 'b', 'c', 'd'):
        target.library.write(name, name.encode())
    (target.target / 'a').mkdir(parents=True)

    assert target.run().data == {
        'cache_preloaded': 0, 'cache_reused': 0,
        'games_written': 0, 'files_written': 0, 'files_replaced': 0, 'files_present': 0, 'files_not_attempted': 0,
        'files_untrimmed': 0, 'files_kept_trimmed': 0, 'files_header_stripped': 0, 'files_header_kept': 0, 'files_unverified': 0,
        'auxiliary_written': 0, 'auxiliary_replaced': 0, 'auxiliary_present': 0, 'auxiliary_not_attempted': 0, 'auxiliary_skipped': 0,
        'auxiliary_warnings': [],
        'skipped': {'incomplete': 1, 'unmatched': 2}, 'incomplete': [{'group': 'dat', 'name': 'Partial', 'missing': ['gone']}],
        'clashes': [], 'header_only_disks': 0, 'not_converted': 0,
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


PACKED: dict[str, dict[str, bytes]] = {'One.zip': {'a': b'1a'}, 'Two.zip': {'b': b'2b', 'sub/c': b'2c'}}
'''The archives that GAMES are written to, with their members.'''


@pytest.fixture
def packed(target: Target) -> Target:
    '''A target that games are written to in ordinary ZIP archives, which do not need frit.native.zip.'''
    target.games(GAMES)
    target.archive = archive_format('zip', {'type': 'zip'})
    return target


def _archives(target: Target) -> dict[str, dict[str, bytes]]:
    '''Return the members of the archives in the target by their paths.'''
    result = {}

    for name, data in target.files().items():
        with ZipFile(BytesIO(data)) as archive:
            result[name] = {member: archive.read(member) for member in archive.namelist()}

    return result


def _existing_zip(target: Target, name: str, members: dict[str, bytes]) -> bytes:
    '''Write a ZIP archive to the target, returning its data.'''
    stream = BytesIO()

    with ZipFile(stream, 'w') as archive:
        for member, data in members.items():
            archive.writestr(member, data)

    target.existing({name: stream.getvalue()})
    return stream.getvalue()


@pytest.mark.parametrize('name', (
    'zip', pytest.param('torrentzip', marks=requires_native('zip')), pytest.param('rvzstd', marks=requires_native('zip')),
    pytest.param('7z', marks=requires_native('seven_zip')),
))
def test_write_archives(name: str, target: Target) -> None:
    '''Each game MUST be written to one archive, which counts as one file, and MUST be kept by a second run.'''
    target.games(GAMES)
    target.archive = archive_format(name, {})
    summary = target.run()
    extension = target.archive.extension

    assert list(target.files()) == [f'One{extension}', f'Two{extension}']
    assert _counts(summary) == (2, 2, 0, 0, 0)
    assert (summary.errors, target.observer.advanced) == ((), 2)

    for game, members in GAMES.items():
        archive = target.archive.cls(target.target / f'{game}{extension}')
        assert target.archive.cls.is_valid_output(archive.path, target.archive.flags)
        assert set(archive.members) == set(members)
        for member, data in members.items():
            with archive.open_member(member) as stream:
                assert stream.read() == data

    assert _counts(target.run()) == (0, 0, 0, 2, 0)


def test_archive_of_mixed_sources(target: Target, get_test_data: Callable[[str], Path]) -> None:
    '''The files of an archive MUST come from loose files, other archives, compressed files, and patched ROMs alike.'''
    original = bytes(range(256)) * 8
    patched = b'!' + original[1:]
    target.library.dat('dat', {'Game': {'loose': b'loose', 'zipped': b'zipped', 'packed': b'packed', 'rom.bin': patched}})
    target.library.write('1', b'loose')
    target.library.zip('2.zip', {'member': b'zipped', 'other': b'?'})
    target.library.write('3.gz', gzip.compress(b'packed'))
    target.library.write('4.bin', original)
    target.library.write('4.ips', IPSPatch.generate(BytesIO(original), BytesIO(patched)))
    target.archive = archive_format('zip', {'type': 'zip'})
    target.run()

    # The members are in the order of the DAT.
    assert _archives(target) == {'Game.zip': {'loose': b'loose', 'zipped': b'zipped', 'packed': b'packed', 'rom.bin': patched}}
    assert list(_archives(target)['Game.zip']) == ['loose', 'zipped', 'packed', 'rom.bin']


@requires_native('zip')
@pytest.mark.parametrize(('stored', 'mode', 'copied'), (
    ('torrentzip', CopyContainers.VALID, True),
    ('torrentzip', CopyContainers.NONE, False),
    ('zip', CopyContainers.VALID, False),
    ('zip', CopyContainers.ALWAYS, True),
))
def test_copy_archive(stored: str, mode: CopyContainers, copied: bool, target: Target, tmp_path: Path) -> None:
    '''An archive that the mode allows to be copied MUST be copied without any change, and others MUST be created again.'''
    files = GAMES['Two']
    target.library.dat('dat', {'Two': files})
    plain = target.library.zip('plain.zip', files)
    source = target.library.roms / 'source.zip'
    Zip.create(Zip(plain), source, {'type': stored})
    plain.unlink()
    # Files that are not in an archive are otherwise preferred.
    for data in files.values():
        target.library.write(data.decode(), data)
    target.archive = archive_format('torrentzip', {})
    target.copy = mode
    plan = target.plan()
    output, = plan.outputs

    assert isinstance(output, PlannedArchive)
    assert (output.copy is not None) is copied
    assert _counts(target.run(plan=plan)) == (1, 1, 0, 0, 0)
    assert _archives(target) == {'Two.zip': files}
    assert Zip.is_valid_output(target.target / 'Two.zip', {'type': 'torrentzip'}) is (stored == 'torrentzip' or not copied)
    if copied:
        assert target.files()['Two.zip'] == source.read_bytes()
        assert _counts(target.run(Overwrite.MISMATCH)) == (0, 0, 0, 1, 0)
        assert _counts(target.run(Overwrite.INVALID)) == (0, 0, 0, 1, 0)


@requires_native('zip')
def test_mismatched_archive(target: Target) -> None:
    '''With `mismatch`, an archive MUST be replaced exactly if the new one differs, even if it holds the same files.'''
    target.games(GAMES)
    target.archive = archive_format('torrentzip', {})
    target.run()
    same = target.files()['Two.zip']
    inode = (target.target / 'Two.zip').stat().st_ino
    _existing_zip(target, 'One.zip', {'a': b'1a'})

    assert _counts(target.run(Overwrite.MISMATCH)) == (1, 0, 1, 1, 0)
    assert target.files()['Two.zip'] == same
    assert (target.target / 'Two.zip').stat().st_ino == inode
    assert _counts(target.run(Overwrite.MISMATCH)) == (0, 0, 0, 2, 0)
    assert _counts(target.run(Overwrite.ALWAYS)) == (2, 0, 2, 0, 0)


@requires_native('zip')
def test_mismatched_archive_of_same_size(target: Target) -> None:
    '''With `mismatch`, an archive that only differs in its data MUST be replaced.'''
    target.games({'One': {'a': b'1a'}})
    target.archive = archive_format('torrentzip', {})
    target.run()
    data = target.files()['One.zip']
    target.existing({'One.zip': data[:-1] + b'?'})

    assert _counts(target.run(Overwrite.MISMATCH)) == (1, 0, 1, 0, 0)
    assert target.files() == {'One.zip': data}


@pytest.mark.parametrize('members', (
    {'b': b'2b', 'sub/c': b'2c'},
    {'sub/c': b'2c', 'sub/': b'', 'b': b'2b'},
))
@pytest.mark.parametrize('dat', (True, False))
def test_valid_archive(dat: bool, members: dict[str, bytes], packed: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''With `invalid`, an archive with the files of the game MUST be kept without creating another, whatever its order or compression is.'''
    old = _existing_zip(packed, 'Two.zip', members)
    plan = packed.plan()
    if not dat:
        plan = replace(plan, outputs=tuple(
            replace(output, members=tuple(replace(cast('PlannedOutput', member), digests=frozendict()) for member in output.members))
            for output in cast('tuple[PlannedArchive, ...]', plan.outputs)
        ))
    built: list[str] = []
    build = write.build_output

    def record(output: PlannedOutput | PlannedArchive, *args: Any) -> BuiltOutput:
        built.append(str(output.path))
        return build(output, *args)

    monkeypatch.setattr(write, 'build_output', record)
    assert _counts(packed.run(Overwrite.INVALID, plan=plan)) == (1, 1, 0, 1, 0)
    assert packed.files()['Two.zip'] == old
    assert built == ['One.zip']


@pytest.mark.parametrize('members', (
    None,
    {},
    {'b': b'2b'},
    {'b': b'2b', 'sub/c': b'2c', 'more': b''},
    {'b': b'2b', 'c': b'2c'},
    {'b': b'2b', 'sub/c': b'longer'},
    {'b': b'2b', 'sub/c': b'2?'},
))
def test_invalid_archive(members: dict[str, bytes] | None, packed: Target) -> None:
    '''With `invalid`, a file that is not an archive, or an archive with other files, MUST be replaced.'''
    if members is None:
        packed.existing({'Two.zip': b'not an archive'})
    else:
        _existing_zip(packed, 'Two.zip', members)

    assert _counts(packed.run(Overwrite.INVALID)) == (2, 1, 1, 0, 0)
    assert _archives(packed) == PACKED
    assert _counts(packed.run(Overwrite.INVALID)) == (0, 0, 0, 2, 0)


def test_damaged_archive(packed: Target) -> None:
    '''With `invalid`, an archive with a member that cannot be read MUST be replaced, although its directory is intact.'''
    data = bytearray(_existing_zip(packed, 'Two.zip', GAMES['Two']))
    data[data.index(b'2b')] ^= 1
    packed.existing({'Two.zip': bytes(data)})

    assert _counts(packed.run(Overwrite.NEVER)) == (1, 1, 0, 1, 0)
    assert _counts(packed.run(Overwrite.INVALID)) == (1, 0, 1, 1, 0)
    assert _archives(packed) == PACKED


def test_invalid_loose_file(target: Target) -> None:
    '''With `invalid`, loose files MUST be replaced as with `mismatch`.'''
    target.games(GAMES)
    target.existing({'a': b'xx', 'Two/b': b'2b'})
    assert _counts(target.run(Overwrite.INVALID)) == (2, 1, 1, 1, 0)
    assert target.files() == WRITTEN


def test_verify_errors(packed: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A full disk, and a source that cannot be read, MUST be errors that keep the existing archive.'''
    old = {name: _existing_zip(packed, name, members) for name, members in PACKED.items()}
    plan = packed.plan()

    def full(*_: object) -> None:
        raise OSError(errno.ENOSPC, 'No space')

    with monkeypatch.context() as patch:
        patch.setattr(write, 'hash_data', full)
        summary = packed.run(Overwrite.INVALID, plan=plan)
        assert ([failure.error for failure in summary.errors], summary.stopped) == (['No space'], StopReason.DISK_FULL)

    first, *others = cast('tuple[PlannedArchive, ...]', plan.outputs)
    first = replace(first, members=tuple(replace(cast('PlannedOutput', member), digests=frozendict()) for member in first.members))
    (packed.library.roms / '1a').unlink()
    summary = packed.run(Overwrite.INVALID, plan=replace(plan, outputs=(first, *others)))
    assert 'changed since it was scanned' in summary.errors[0].error
    assert _counts(summary) == (0, 0, 0, 1, 0)
    assert packed.files() == old


@pytest.mark.parametrize('overwrite', (Overwrite.NEVER, Overwrite.ALWAYS))
def test_archive_failure(overwrite: Overwrite, packed: Target) -> None:
    '''A file that cannot be added MUST be named by the error, and the old archive MUST be kept.'''
    plan = packed.plan()
    first, second = cast('tuple[PlannedArchive, ...]', plan.outputs)
    wrong = replace(second, members=(second.members[0], replace(cast('PlannedOutput', second.members[1]), size=5)))
    old = {} if overwrite is Overwrite.NEVER else {'Two.zip': _existing_zip(packed, 'Two.zip', {'x': b'old'})}
    summary = packed.run(overwrite, plan=replace(plan, outputs=(first, wrong)))

    error = "The data has 2 bytes instead of the 5 found by the scan; while adding 'sub/c'"
    assert [(failure.path.name, failure.error) for failure in summary.errors] == [('Two.zip', error)]
    assert set(packed.files()) == {'One.zip', 'Two.zip'} if old else {'One.zip'}
    assert {name: packed.files()[name] for name in old} == old


def test_archive_disk_full(packed: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The run MUST stop if the disk becomes full while an archive is created, although the free space is not checked before.'''
    def full(*_: object) -> None:
        raise OSError(errno.ENOSPC, 'No space')

    monkeypatch.setattr(shutil, 'disk_usage', lambda _: SimpleNamespace(total=10, free=0))
    assert _counts(packed.run()) == (2, 2, 0, 0, 0)
    monkeypatch.setattr(write, 'rename_path', full)
    summary = packed.run(Overwrite.ALWAYS)
    assert (summary.stopped, _counts(summary)) == (StopReason.DISK_FULL, (0, 0, 0, 0, 1))
    assert _archives(packed) == PACKED


@pytest.mark.parametrize('fail', (True, False))
def test_replace_archive_with_disk(fail: bool, target: Target, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''An archive and the MAME disk beside it MUST be replaced together, or not at all.'''
    disk = target.library.roms / 'disk.chd'
    shutil.copyfile(get_test_data('chd-raw.chd'), disk)
    target.library.dat('dat', {'game': {'rom': b'rom', 'disk': bytes.fromhex('6c96e06d b071f85d a8bb601b e46c1e67 974a65c5').hex()}})
    target.library.write('rom', b'rom')
    target.archive = archive_format('zip', {'type': 'zip'})
    old = _existing_zip(target, 'game.zip', {'rom': b'old'})
    target.existing({'game/disk.chd': b'old'})
    if fail:
        _fail_at(monkeypatch, 'disk.chd', ValueError('Broken'))
    summary = target.run(Overwrite.ALWAYS)

    assert _counts(summary) == ((0, 0, 0, 0, 0) if fail else (1, 0, 2, 0, 0))
    assert summary.header_only_disks == 1
    if fail:
        assert target.files() == {'game.zip': old, 'game/disk.chd': b'old'}
    else:
        assert target.files()['game/disk.chd'] == disk.read_bytes()
        assert target.files()['game.zip'] != old


def test_archive_worker_data(packed: Target) -> None:
    '''An archive to create MUST be possible to send to a worker process.'''
    data = pickle.loads(pickle.dumps((packed.plan().outputs[1], packed.options())))
    output, options = cast('tuple[PlannedArchive, WriteOptions]', data)
    built = write.build_output(output, options)

    assert built.temporary is not None
    # The temporary directory is gone, so that only the file has to be published.
    assert [path.name for path in packed.target.iterdir()] == [built.temporary.name]
    assert write.publish_output(built) is write.Published.WRITTEN
    assert _archives(packed) == {'Two.zip': PACKED['Two.zip']}


def test_cancel_archive(packed: Target) -> None:
    '''An archive that is being created when the run is cancelled MUST be finished.'''
    summary = packed.run(cancelled=_CancelAfter(1))
    assert (summary.stopped, _counts(summary)) == (StopReason.CANCELLED, (1, 1, 0, 0, 1))
    assert _archives(packed) == {'One.zip': PACKED['One.zip']}


SWAPPED = 'nintendo-64-byte-swapped'
NATIVE = 'nintendo-64-native'
CHD = 'sega-dreamcast-chd'
CUE = 'sega-dreamcast-cue'
GDI = 'sega-dreamcast-gdi'
TRACKS = tuple(f'Game (Track {number:02}).bin' for number in range(1, 6))


@pytest.fixture
def cartridge(target: Target) -> Target:
    '''A target for a game with a byte-swapped N64 ROM that is converted to one file, `Game.z64`.'''
    data = synthetic_n64_rom(swapped=True)
    target.library.write('rom.v64', data)
    target.library.dat('dat', {'Game': {'item.v64': data}})
    target.convert = {SWAPPED: NATIVE}
    return target


@pytest.fixture
def disc(target: Target, get_test_data: Callable[[str], Path]) -> Target:
    '''A target for a game with a CHD that is converted to `Game.cue` and five tracks.'''
    chd = target.library.roms / 'image.chd'
    shutil.copyfile(get_test_data('dreamcast-synthetic.chd'), chd)
    views = [view for view in cast('Callable[[Path], ROM]', FORMAT_REGISTRY[CHD])(chd).match_views if view.derivations]
    target.library.dat('dat', {'Game': {f'track{index}.bin': view.data.read() for index, view in enumerate(views)}})
    target.convert = {CHD: CUE}
    return target


def _converted(chd: Path, directory: Path) -> dict[str, bytes]:
    '''Return the files that a CHD gives when it is converted to `Game.cue`.'''
    directory.mkdir()
    cast('type[ROM]', FORMAT_REGISTRY[CUE]).convert(cast('Callable[[Path], ROM]', FORMAT_REGISTRY[CHD])(chd), directory / 'Game.cue')
    files = {path.name: path.read_bytes() for path in directory.iterdir()}
    assert len(files) == 6
    return files


def test_convert(cartridge: Target) -> None:
    '''A ROM MUST be converted for each game that uses it, and a second run MUST write nothing.'''
    swapped, native = synthetic_n64_rom(swapped=True), synthetic_n64_rom()
    cartridge.library.write('more', b'more')
    cartridge.library.dat('dat', {'Game': {'item.v64': swapped}, 'Two': {'other.v64': swapped, 'more': b'more'}})
    expected = {'Game.z64': native, 'Two/other.z64': native, 'Two/more': b'more'}

    assert _counts(cartridge.run()) == (2, 3, 0, 0, 0)
    assert cartridge.files() == expected
    assert _counts(cartridge.run()) == (0, 0, 0, 3, 0)
    assert cartridge.files() == expected


def test_convert_patched(cartridge: Target) -> None:
    '''A ROM MUST be converted with the patches found beside it.'''
    data = synthetic_n64_rom(swapped=True)
    patched = data[:0x2000] + b'\x12\x34' + data[0x2002:]
    cartridge.library.write('rom.ips', IPSPatch.generate(BytesIO(data), BytesIO(patched)))
    cartridge.library.dat('dat', {'Game': {'item.v64': patched}})

    assert _counts(cartridge.run()) == (1, 1, 0, 0, 0)
    native = synthetic_n64_rom()
    assert cartridge.files() == {'Game.z64': native[:0x2000] + b'\x34\x12' + native[0x2002:]}


def test_convert_part(target: Target, get_test_data: Callable[[str], Path]) -> None:
    '''A ROM MUST be copied for a game that uses only some of its files, and counted, but converted for one that uses all.'''
    files = write_dreamcast_sheet(get_test_data('dreamcast-synthetic.chd'), target.library.roms)
    tracks = [data for name, data in files.items() if name.endswith('.trk')]
    target.convert = {CUE: CHD}
    target.library.write('more', b'more')
    part = {'a.bin': tracks[0], 'b.bin': tracks[1], 'more': b'more'}
    target.library.dat('dat', {'Part': part})

    summary = target.run()
    assert (summary.not_converted, summary.data['not_converted'], _counts(summary)) == (1, 1, (1, 3, 0, 0, 0))
    assert target.files() == {f'Part/{name}': data for name, data in part.items()}

    target.library.dat('dat', {'Whole': files})
    summary = target.run()
    assert (summary.not_converted, _counts(summary)) == (0, (1, 1, 0, 0, 0))
    assert summary.skipped == {SkipReason.UNMATCHED: (target.library.roms / 'more',)}
    assert set(target.files()) == {'Part/a.bin', 'Part/b.bin', 'Part/more', 'Whole.chd'}


@pytest.mark.parametrize('state', ('readable', 'damaged', 'missing'))
@pytest.mark.parametrize('overwrite', Overwrite)
def test_convert_overwrite(overwrite: Overwrite, state: str, cartridge: Target) -> None:
    '''An existing converted file MUST be kept or replaced as documented for each mode.'''
    native, other = synthetic_n64_rom(), synthetic_n64_rom(b'XY')
    if state != 'missing':
        cartridge.existing({'Game.z64': other if state == 'readable' else b'damaged'})
    old = cartridge.files().get('Game.z64')

    kept = state != 'missing' and (overwrite is Overwrite.NEVER or (overwrite is Overwrite.INVALID and state == 'readable'))
    counts = (0, 0, 0, 1, 0) if kept else (1, 1, 0, 0, 0) if state == 'missing' else (1, 0, 1, 0, 0)
    assert _counts(cartridge.run(overwrite)) == counts
    assert cartridge.files() == {'Game.z64': old if kept else native}

    # Files with the right data are only written again with `always`.
    if not kept:
        assert _counts(cartridge.run(overwrite)) == ((1, 0, 1, 0, 0) if overwrite is Overwrite.ALWAYS else (0, 0, 0, 1, 0))


@pytest.mark.parametrize('overwrite', Overwrite)
@pytest.mark.parametrize('state', ('same', 'damaged', 'no-track', 'primary-only', 'other-sheet'))
def test_convert_set_overwrite(state: str, overwrite: Overwrite, disc: Target, tmp_path: Path) -> None:
    '''All files of a converted ROM MUST be replaced if one has to be, and `never` MUST only look at the primary file.'''
    files = _converted(disc.library.roms / 'image.chd', tmp_path / 'converted')
    old = dict(files)
    match state:
        case 'damaged':
            old[TRACKS[0]] = b'damaged'
        case 'no-track':
            del old[TRACKS[3]]
        case 'primary-only':
            old = {'Game.cue': files['Game.cue']}
        case 'other-sheet':
            old['Game.cue'] += b'REM other\n'
    disc.existing(old)

    unchanged = state == 'same' and overwrite is Overwrite.MISMATCH
    readable = overwrite is Overwrite.INVALID and state in {'same', 'other-sheet'}
    kept = overwrite is Overwrite.NEVER or unchanged or readable
    assert _counts(disc.run(overwrite)) == ((0, 0, 0, 1, 0) if kept else (1, 0, 1, 0, 0))
    assert disc.files() == (old if kept else files)


@pytest.mark.parametrize('overwrite', Overwrite)
@pytest.mark.parametrize('same', (True, False))
def test_convert_incomplete_set(same: bool, overwrite: Overwrite, disc: Target, tmp_path: Path) -> None:
    '''Without the primary file, the set MUST be completed, but `never` MUST NOT replace files with other data.'''
    files = _converted(disc.library.roms / 'image.chd', tmp_path / 'converted')
    old = {TRACKS[0]: files[TRACKS[0]], TRACKS[2]: files[TRACKS[2]] if same else b'other'}
    disc.existing(old)
    kept_time = (disc.target / TRACKS[0]).stat().st_mtime_ns
    summary = disc.run(overwrite)

    if overwrite is Overwrite.NEVER and not same:
        assert [(failure.path.name, failure.error) for failure in summary.errors] == [
            ('Game.cue', f"There is an incomplete set of converted files without 'Game.cue', with other data in {TRACKS[2]!r}"),
        ]
        assert disc.files() == old
        return

    assert summary.errors == ()
    assert disc.files() == files
    assert _counts(summary) == ((1, 1, 0, 0, 0) if overwrite is Overwrite.NEVER else (1, 0, 1, 0, 0))
    if overwrite is Overwrite.NEVER:
        assert (disc.target / TRACKS[0]).stat().st_mtime_ns == kept_time


def test_convert_failure(cartridge: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failed conversion MUST be an error that keeps the old file, whether the converter raises one or writes nothing.'''
    cartridge.existing({'Game.z64': b'old'})
    fmt = cast('type[ROM]', FORMAT_REGISTRY[NATIVE])

    def fail(source: ROM, output: Path, options: object) -> None:
        output.write_bytes(b'partial')
        raise OSError(errno.EIO, 'Damaged', str(output))

    for convert, error in (
        (fail, 'Damaged'), (lambda source, output, options: None, f'The ROM could not be converted to {NATIVE}'),
        (lambda source, output, options: NotImplemented, f'The ROM could not be converted to {NATIVE}'),
    ):
        monkeypatch.setattr(fmt, 'convert', convert)
        summary = cartridge.run(Overwrite.ALWAYS)
        assert [(failure.path.name, failure.error) for failure in summary.errors] == [('Game.z64', error)]
        assert cartridge.files() == {'Game.z64': b'old'}


def test_convert_changed_source(cartridge: Target) -> None:
    '''A ROM that changed since the scan MUST NOT be converted.'''
    plan = cartridge.plan()
    wait_for_new_timestamp(cartridge.library.roms / 'rom.v64')
    cartridge.library.write('rom.v64', synthetic_n64_rom(b'XY', swapped=True))

    assert 'changed since it was scanned' in cartridge.run(plan=plan).errors[0].error
    assert cartridge.files() == {}


def test_convert_disk_full(disc: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A full disk MUST stop the run during a conversion, and while an existing file is checked.'''
    def full(*args: object) -> None:
        raise OSError(errno.ENOSPC, 'No space')

    disc.existing({'Game.cue': b'old'})
    with monkeypatch.context() as patch:
        patch.setattr(FORMAT_REGISTRY[CUE], 'convert', full)
        assert disc.run(Overwrite.ALWAYS).stopped is StopReason.DISK_FULL
    monkeypatch.setattr(write, '_converted_files', full)
    assert disc.run(Overwrite.INVALID).stopped is StopReason.DISK_FULL
    assert disc.files() == {'Game.cue': b'old'}


def _fail_publishing(monkeypatch: pytest.MonkeyPatch, folder: Path, name: str, error: BaseException) -> None:
    '''Make it fail to give a file in `folder` its final name.'''
    publish = util.publish_new_output

    def fail(temporary: Path, target: Path, **options: Any) -> None:
        if target == folder / name:
            raise error
        publish(temporary, target, **options)

    monkeypatch.setattr(util, 'publish_new_output', fail)


@pytest.mark.parametrize('replacing', (False, True))
@pytest.mark.parametrize('name', (TRACKS[2], 'Game.cue'))
def test_convert_publish_failure(name: str, replacing: bool, disc: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If a converted file cannot be published, the others MUST be deleted, and the old files MUST be restored.'''
    old = {'Game.cue': b'old', TRACKS[4]: b'old track'} if replacing else {}
    disc.existing(old)
    _fail_publishing(monkeypatch, disc.target, name, OSError(errno.EIO, 'Broken'))

    summary = disc.run(Overwrite.ALWAYS)
    assert [(failure.path.name, failure.error) for failure in summary.errors] == [('Game.cue', 'Broken')]
    assert disc.files() == old


@pytest.fixture
def mixed(target: Target, get_test_data: Callable[[str], Path]) -> Target:
    '''A target for a game with a CUE sheet that is converted to a GDI sheet with five tracks, and the file `last`.'''
    files = write_dreamcast_sheet(get_test_data('dreamcast-synthetic.chd'), target.library.roms, 'Game') | {'last': b'last'}
    target.library.write('last', b'last')
    target.library.dat('dat', {'Game': files})
    target.convert = {CUE: GDI}
    return target


@pytest.mark.parametrize('replacing', (False, True))
@pytest.mark.parametrize('stop', ('error', 'cancel', 'interrupt'))
def test_convert_in_failed_game(stop: str, replacing: bool, mixed: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If a later file fails, a new set MUST be kept, but one that replaced files MUST be deleted, and the old files restored.'''
    old = {'Game/Game.gdi': b'old', 'Game/last': b'old last'} if replacing else {}
    mixed.existing(old)
    sheet = mixed.target / 'Game' / 'Game.gdi'

    match stop:
        case 'error':
            _fail_at(monkeypatch, 'last', OSError(errno.EIO, 'Broken'))
            summary = mixed.run(Overwrite.ALWAYS)
            assert ([failure.error for failure in summary.errors], _counts(summary)) == (['Broken'], (0, 0 if replacing else 1, 0, 0, 0))
        case 'cancel':
            summary = mixed.run(Overwrite.ALWAYS, cancelled=lambda: sheet.is_file() and sheet.read_bytes() != b'old')
            assert (summary.stopped, _counts(summary)) == (StopReason.CANCELLED, (0, 0, 0, 0, 1) if replacing else (0, 1, 0, 0, 1))
        case 'interrupt':
            _fail_at(monkeypatch, 'last', cast('Exception', KeyboardInterrupt()))
            with pytest.raises(KeyboardInterrupt):
                mixed.run(Overwrite.ALWAYS)

    files = mixed.files()
    if replacing:
        assert files == old
    else:
        assert len(files) == 6 and 'Game/last' not in files

    monkeypatch.undo()
    assert mixed.run(Overwrite.ALWAYS).errors == ()
    assert len(mixed.files()) == 7


def test_convert_undo_failure(mixed: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A converted file that cannot be deleted again MUST be reported.'''
    mixed.existing({'Game/last': b'old last', 'Game/Game.gdi': b'old'})
    _fail_at(monkeypatch, 'last', OSError(errno.EIO, 'Broken'))
    unlink = Path.unlink
    stuck = next(name for name in _tracks_of(mixed) if name.endswith('.bin'))

    def fail(path: Path, missing_ok: bool = False) -> None:
        if path.name == stuck and path.parent == mixed.target / 'Game':
            raise OSError(errno.EACCES, 'Locked')
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, 'unlink', fail)
    summary = mixed.run(Overwrite.ALWAYS)
    assert [(failure.path.name, failure.error) for failure in summary.errors] == [('last', 'Broken'), (stuck, 'Locked')]
    assert set(mixed.files()) == {'Game/Game.gdi', 'Game/last', f'Game/{stuck}'}
    assert mixed.files()['Game/Game.gdi'] == b'old'


def _tracks_of(target: Target) -> list[str]:
    '''Return the names of the tracks that the converted sheet of mixed() has.'''
    selection = target.library.select(convert=target.convert)
    built = write.build_output(target.plan(selection).outputs[0], target.options())
    assert built.temporary is not None
    shutil.rmtree(built.temporary)
    return list(built.names[:-1])


@pytest.mark.parametrize('again', (Overwrite.NEVER, Overwrite.INVALID))
@pytest.mark.parametrize('replacing', (False, True))
def test_convert_killed(replacing: bool, again: Overwrite, disc: Target, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A run that is killed after any file is published MUST be completed by the next one, whether or not it replaced a set.'''
    files = _converted(disc.library.roms / 'image.chd', tmp_path / 'converted')
    disc.existing({**dict.fromkeys(TRACKS, b'old track'), 'Game.cue': b'old'} if replacing else {})
    snapshots: list[Path] = []
    publish = util.publish_new_output

    def record(temporary: Path, target: Path, **options: Any) -> None:
        publish(temporary, target, **options)
        if target.parent == disc.target:
            snapshots.append(tmp_path / f'killed{len(snapshots)}')
            shutil.copytree(disc.target, snapshots[-1])

    with monkeypatch.context() as patch:
        patch.setattr(util, 'publish_new_output', record)
        disc.run(Overwrite.INVALID if replacing else Overwrite.NEVER)
    assert len(snapshots) == 6

    for index, snapshot in enumerate(snapshots):
        left = {path.name for path in snapshot.iterdir() if '.frit-' not in path.name}
        assert ('Game.cue' in left, len(left)) == (index == 5, index + 1)
        disc.target = snapshot
        options = disc.options(again)
        summary = run_plan(disc.plan(), options)
        assert (summary.errors, summary.files_present) == ((), int(index == 5))
        assert {name: data for name, data in disc.files().items() if '.frit-' not in name} == files
        backups = [path for path in snapshot.iterdir() if path.name.startswith('.frit-backup-')]
        assert len(backups) == (6 if replacing else 0)


def test_convert_clash(disc: Target) -> None:
    '''If an additional file has the path of another output, none of the files MUST be published.'''
    disc.library.write('other', b'other')
    disc.library.dat('b', {TRACKS[1].upper(): {TRACKS[1].upper(): b'other'}})
    summary = disc.run()

    assert [(failure.path.name, failure.error) for failure in summary.errors] == [
        ('Game.cue', f'The additional file {TRACKS[1]!r} has the path of another file'),
    ]
    assert disc.files() == {TRACKS[1].upper(): b'other'}


@pytest.mark.parametrize('overwrite', (Overwrite.ALWAYS, Overwrite.INVALID))
def test_convert_clash_between_roms(overwrite: Overwrite, disc: Target) -> None:
    '''If two ROMs give the same additional file, only the first of them MUST be written, also if it was kept.'''
    plan = disc.plan()
    first, = plan.outputs
    assert isinstance(first, PlannedConversion)
    second = replace(first, path=PurePosixPath('Game.xyz'))
    plan = replace(plan, outputs=(first, second), games=(plan.games[0], replace(plan.games[0], outputs=(1,))))

    for _ in range(2):
        summary = disc.run(overwrite, plan=plan)
        assert [failure.path.name for failure in summary.errors] == ['Game.xyz']
        assert summary.errors[0].error.endswith('has the path of another file')
        assert 'Game.cue' in disc.files() and len(disc.files()) == 6


def test_convert_clash_after_failure(disc: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A ROM that could not be written MUST NOT keep others from using the paths of its files.'''
    plan = disc.plan()
    first = plan.outputs[0]
    second = replace(first, path=PurePosixPath('Game.xyz'))
    plan = replace(plan, outputs=(first, second), games=(plan.games[0], replace(plan.games[0], outputs=(1,))))
    _fail_publishing(monkeypatch, disc.target, 'Game.cue', OSError(errno.EIO, 'Broken'))

    assert [failure.path.name for failure in disc.run(plan=plan).errors] == ['Game.cue']
    assert set(disc.files()) == {'Game.xyz', *TRACKS}


def test_convert_existing_directory(disc: Target) -> None:
    '''A directory with the name of a converted file MUST be an error.'''
    (disc.target / TRACKS[1]).mkdir(parents=True)
    for overwrite in Overwrite:
        assert [failure.error for failure in disc.run(overwrite).errors] == ['There is a directory with the name of the file']
        assert disc.files() == {}


def test_convert_existing_folders(disc: Target, tmp_path: Path) -> None:
    '''With `invalid`, the files that a readable sheet names MUST be protected where they are, and not beside the sheet.'''
    plan = disc.plan()
    assert disc.run(plan=plan).errors == ()
    places = dict(zip(TRACKS, (f'sub/{TRACKS[0]}', f'../{TRACKS[1]}', str(tmp_path / TRACKS[2]), f'sub/../{TRACKS[3]}', TRACKS[4]), strict=True))
    sheet = disc.target / 'Game.cue'
    text = sheet.read_text(encoding='utf-8')
    (disc.target / 'sub').mkdir()
    for name, place in places.items():
        text = text.replace(name, place)
        (disc.target / name).rename(disc.target / place)
    sheet.write_text(text, encoding='utf-8')
    before = disc.files()

    first, = plan.outputs
    assert isinstance(first, PlannedConversion)
    assert write.verify_conversion(first, disc.options()) == tuple(map(PurePosixPath, (f'sub/{TRACKS[0]}', *TRACKS[3:], 'Game.cue')))

    def rerun(path: str) -> list[str]:
        outputs = (first, replace(first, path=PurePosixPath(path)))
        both = replace(plan, outputs=outputs, games=(plan.games[0], replace(plan.games[0], outputs=(1,))))
        return [failure.error for failure in disc.run(Overwrite.INVALID, plan=both).errors]

    assert rerun('sub/Game.xyz') == [f'The additional file {TRACKS[0]!r} has the path of another file']
    assert rerun('Game.xyz') == [f'The additional file {TRACKS[3]!r} has the path of another file']
    assert disc.files() == before


def test_convert_missing_companion(target: Target, tmp_path: Path) -> None:
    '''With `invalid`, a converted ROM without one of its files MUST be replaced, also if FRIT can load it without that file.'''
    cue = write_companion_cue(tmp_path)
    output = PlannedConversion(
        path=PurePosixPath('disc.cue'), source=SourceRef(path=cue, format='raw'), format='unknown-cue', originals=(),
    )
    options = replace(target.options(), target=tmp_path)
    assert write.verify_conversion(output, options) == tuple(map(PurePosixPath, ('disc.bin', 'disc.cdt', 'disc.sbi', 'disc.cue')))
    (tmp_path / 'disc.bin').unlink()
    assert write.verify_conversion(output, options) == ()


def _zipped(target: Target) -> dict[str, bytes]:
    with ZipFile(target.target / 'Game.zip') as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def test_convert_to_archive(disc: Target, tmp_path: Path) -> None:
    '''All files of a converted ROM MUST be written to the archive of the game.'''
    disc.archive = archive_format('zip', {})
    disc.convert = {CHD: CUE}
    files = _converted(disc.library.roms / 'image.chd', tmp_path / 'converted')

    assert _counts(disc.run()) == (1, 1, 0, 0, 0)
    assert set(disc.files()) == {'Game.zip'}
    assert _zipped(disc) == files
    for overwrite in (Overwrite.NEVER, Overwrite.INVALID):
        assert _counts(disc.run(overwrite)) == (0, 0, 0, 1, 0)


@pytest.mark.parametrize('damage', ('no-sheet', 'no-track', 'extra', 'unreadable', 'other-extra', None))
def test_convert_invalid_archive(damage: str | None, mixed: Target) -> None:
    '''With `invalid`, an archive MUST be replaced unless its converted ROM can be read and it has no files that do not belong to it.'''
    mixed.archive = archive_format('zip', {'type': 'zip'})
    mixed.run()
    good = _zipped(mixed)
    assert len(good) == 7
    track = next(name for name in good if name.endswith('.bin'))
    members = dict(good)
    match damage:
        case 'no-sheet':
            del members['Game.gdi']
        case 'no-track':
            del members[track]
        case 'extra':
            members['extra'] = b'extra'
        case 'unreadable':
            members['Game.gdi'] = b'?'
        case 'other-extra':
            members['last'] = b'lost'
    with ZipFile(mixed.target / 'Game.zip', 'w') as archive:
        for name, data in members.items():
            archive.writestr(name, data)

    assert _counts(mixed.run(Overwrite.INVALID)) == ((0, 0, 0, 1, 0) if damage is None else (1, 0, 1, 0, 0))
    assert _zipped(mixed) == good


def test_convert_damaged_member(disc: Target, tmp_path: Path) -> None:
    '''With `invalid`, an archive MUST be replaced if a file of its converted ROM is damaged, also if the ROM can still be loaded.'''
    files = _converted(disc.library.roms / 'image.chd', tmp_path / 'converted')
    disc.archive = archive_format('zip', {'type': 'zip'})
    path = disc.target / 'Game.zip'
    disc.target.mkdir()
    with ZipFile(path, 'w') as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        damaged = archive.getinfo(TRACKS[3])
    assert _counts(disc.run(Overwrite.INVALID)) == (0, 0, 0, 1, 0)

    wait_for_new_timestamp(path)
    contents = bytearray(path.read_bytes())
    contents[damaged.header_offset + 30 + len(TRACKS[3]) + damaged.file_size - 1] ^= 0xff
    path.write_bytes(contents)
    assert _counts(disc.run(Overwrite.INVALID)) == (1, 0, 1, 0, 0)
    assert _zipped(disc) == files


def test_convert_archive_failure(disc: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The ROM that cannot be converted for an archive MUST be named by the error, as must an additional file that clashes.'''
    disc.archive = archive_format('zip', {})
    plan = disc.plan()
    archive = cast('PlannedArchive', plan.outputs[0])
    conversion = cast('PlannedConversion', archive.members[0])
    clashing = replace(archive, members=(conversion, replace(conversion, path=PurePosixPath(TRACKS[0].upper()))))
    summary = disc.run(plan=replace(plan, outputs=(clashing,)))
    assert [failure.error for failure in summary.errors] == [
        f"The additional file {TRACKS[0]!r} has the path of another file; while adding 'Game.cue'",
    ]
    assert disc.files() == {}

    monkeypatch.setattr(FORMAT_REGISTRY[CUE], 'convert', lambda source, output, options: NotImplemented)
    assert [failure.error for failure in disc.run().errors] == [f"The ROM could not be converted to {CUE}; while adding 'Game.cue'"]


def test_convert_worker_data(disc: Target) -> None:
    '''What is sent to and from worker processes for a conversion MUST be picklable.'''
    output, options = pickle.loads(pickle.dumps((disc.plan().outputs[0], disc.options())))
    built = pickle.loads(pickle.dumps(write.build_output(output, options)))
    assert built.names == (*TRACKS, 'Game.cue')
    assert write.publish_output(built) is write.Published.WRITTEN
    assert set(disc.files()) == {*TRACKS, 'Game.cue'}
    assert pickle.loads(pickle.dumps(write.verify_conversion(output, options))) == tuple(map(PurePosixPath, (*TRACKS, 'Game.cue')))


def test_convert_with_executor(disc: Target, tmp_path: Path) -> None:
    '''Conversions and comparisons MUST also work as tasks of an executor.'''
    files = _converted(disc.library.roms / 'image.chd', tmp_path / 'converted')
    with ThreadPoolExecutor(1) as executor:
        assert _counts(disc.run(executor=executor)) == (1, 1, 0, 0, 0)
        for overwrite in (Overwrite.MISMATCH, Overwrite.INVALID):
            assert _counts(disc.run(overwrite, executor=executor)) == (0, 0, 0, 1, 0)
    assert disc.files() == files


def test_convert_worker_lost(disc: Target) -> None:
    '''A worker process that is lost during a conversion MUST stop the run, and the old files MUST be kept.'''
    future: Future[object] = Future()
    future.set_exception(BrokenExecutor())
    disc.existing({'Game.cue': b'old'})
    summary = disc.run(Overwrite.ALWAYS, executor=cast('Executor', SimpleNamespace(submit=lambda *args, **options: future)))

    assert (summary.stopped, summary.errors, _counts(summary)) == (StopReason.WORKER_LOST, (), (0, 0, 0, 0, 1))
    assert disc.files() == {'Game.cue': b'old'}


@pytest.mark.parametrize(('error', 'expected'), (
    (OSError(errno.EIO, 'Input/output error', '/tmp/secret'), 'Input/output error'),
    (OSError('/tmp/secret'), 'OSError'),
    (CHDError('CHD hunk 3 failed checksum verification'), 'CHD hunk 3 failed checksum verification'),
    (ValueError('broken'), 'broken'),
))
def test_describe_error(error: Exception, expected: str) -> None:
    '''Errors MUST be described without the paths of an OSError, but with the messages of FRIT errors that derive from it.'''
    assert write._describe(error) == expected


def _with_auxiliaries(target: Target, games: dict[str, dict[str, bytes]], auxiliaries: dict[str, dict[str, bytes]]) -> Plan:
    '''Write games, and plan them with auxiliary files, given by game with their names and data, which are written to `aux`.'''
    target.games(games)
    selection = target.library.select()

    def attach(game: SelectedGame) -> SelectedGame:
        files = []
        for name, data in auxiliaries.get(game.name, {}).items():
            path = target.library.write(f'aux/{game.name}/{name}', data)
            state = util.path_fingerprint(path)
            files.append(SelectedAuxiliary(
                source=SourceRef(path=path, format='raw', fingerprints=((path, state),)), size=len(data), rel_dir=PurePosixPath(),
                source_name=name, matches_rom_stem=False, extension=path.suffix, owner_file_index=0,
            ))
        return replace(game, auxiliary_files=tuple(files))

    return target.plan(replace(selection, games=tuple(map(attach, selection.games))))


def _auxiliary_counts(summary: ManageSummary) -> tuple[int, int, int, int, int]:
    '''Return the numbers of auxiliary files written, replaced, present, not attempted, and skipped.'''
    return (
        summary.auxiliary_written, summary.auxiliary_replaced, summary.auxiliary_present, summary.auxiliary_not_attempted,
        summary.auxiliary_skipped,
    )


AUXILIARIES: dict[str, dict[str, bytes]] = {'One': {'a.txt': b'aux a'}, 'Two': {'b.txt': b'aux b', 'c.txt': b'aux c'}}
ALL_WRITTEN: dict[str, bytes] = WRITTEN | {'a.txt': b'aux a', 'Two/b.txt': b'aux b', 'Two/c.txt': b'aux c'}


def test_auxiliaries(target: Target) -> None:
    '''Auxiliary files MUST be written once all games are, and MUST only be counted as such.'''
    plan = _with_auxiliaries(target, GAMES, AUXILIARIES)
    summary = target.run(plan=plan)

    assert target.files() == ALL_WRITTEN
    assert (_counts(summary), _auxiliary_counts(summary)) == ((2, 3, 0, 0, 0), (3, 0, 0, 0, 0))
    assert (target.observer.advanced, target.observer.warnings) == (6, [])
    summary = target.run(plan=plan)
    assert (_counts(summary), _auxiliary_counts(summary)) == ((0, 0, 0, 3, 0), (0, 0, 3, 0, 0))


@pytest.mark.parametrize(('overwrite', 'counts'), (
    (Overwrite.NEVER, (1, 0, 2, 0, 0)), (Overwrite.INVALID, (1, 1, 1, 0, 0)), (Overwrite.MISMATCH, (1, 1, 1, 0, 0)),
    (Overwrite.ALWAYS, (1, 2, 0, 0, 0)),
))
def test_overwrite_auxiliaries(overwrite: Overwrite, counts: tuple[int, ...], target: Target) -> None:
    '''Existing auxiliary files MUST be replaced like other files.'''
    plan = _with_auxiliaries(target, GAMES, AUXILIARIES)
    target.existing({'a.txt': b'old', 'Two/b.txt': b'aux b'})
    summary = target.run(overwrite, plan=plan)

    assert _auxiliary_counts(summary) == counts
    assert target.files() == ALL_WRITTEN | ({'a.txt': b'old'} if overwrite is Overwrite.NEVER else {})


@pytest.mark.parametrize('overwrite', (Overwrite.NEVER, Overwrite.ALWAYS))
def test_failed_auxiliary(overwrite: Overwrite, target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An auxiliary file that cannot be written MUST be an error, but MUST NOT affect its game or other auxiliary files.'''
    plan = _with_auxiliaries(target, GAMES, AUXILIARIES)
    old = {'Two/b': b'old', 'Two/b.txt': b'old'} if overwrite is Overwrite.ALWAYS else {}
    target.existing(old)
    _fail_at(monkeypatch, 'b.txt', OSError(errno.EIO, 'Broken'))
    summary = target.run(overwrite, plan=plan)

    expected = {name: data for name, data in ALL_WRITTEN.items() if name != 'Two/b.txt'}
    assert target.files() == expected | ({'Two/b.txt': b'old'} if old else {})
    assert (summary.games_written, _auxiliary_counts(summary), summary.stopped) == (2, (2, 0, 0, 0, 0), None)
    assert [failure.path.name for failure in summary.errors] == ['b.txt']
    assert target.observer.advanced == 6


def test_changed_auxiliary(target: Target) -> None:
    '''An auxiliary file that was changed after the scan MUST NOT be written, unlike the ROM it belongs to.'''
    plan = _with_auxiliaries(target, GAMES, AUXILIARIES)
    path = target.library.roms / 'aux' / 'One' / 'a.txt'
    wait_for_new_timestamp(path)
    path.write_bytes(b'other')
    summary = target.run(plan=plan)

    assert (summary.games_written, [failure.path.name for failure in summary.errors]) == (2, ['a.txt'])
    assert 'a.txt' not in target.files()


def test_auxiliaries_of_failed_game(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The auxiliary files of a game that failed MUST NOT be written, unless another game shares them.'''
    games = {'One': {'a': b'1a'}, 'Two': {'b': b'2b'}}
    shared = {'shared.txt': b'shared'}
    target.games(games)
    plan = _with_auxiliaries(target, games, {'One': {'a.txt': b'aux a'}, 'Two': shared})
    first, second = plan.games
    plan = replace(plan, games=(replace(first, auxiliary_outputs=(*first.auxiliary_outputs, *second.auxiliary_outputs)), second))
    _fail_at(monkeypatch, '1a', OSError(errno.EIO, 'Broken'))
    summary = target.run(plan=plan)

    assert target.files() == {'b': b'2b'} | shared
    assert (summary.games_written, _auxiliary_counts(summary)) == (1, (1, 0, 0, 1, 0))
    assert target.observer.advanced == 4


def test_disk_full_for_auxiliary(target: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A disk that becomes full while an auxiliary file is written MUST stop the run, and MUST keep the games.'''
    plan = _with_auxiliaries(target, GAMES, AUXILIARIES)
    _fail_at(monkeypatch, 'b.txt', OSError(errno.ENOSPC, 'Full'))
    summary = target.run(plan=plan)

    assert target.files() == WRITTEN | {'a.txt': b'aux a'}
    assert (summary.stopped, summary.games_written, _auxiliary_counts(summary)) == (StopReason.DISK_FULL, 2, (1, 0, 0, 1, 0))


@pytest.mark.parametrize('stopped', ('games', 'auxiliaries'))
def test_cancel_auxiliaries(stopped: str, target: Target) -> None:
    '''No auxiliary file MUST be written once a run is cancelled.'''
    plan = _with_auxiliaries(target, GAMES, AUXILIARIES)
    summary = target.run(plan=plan, cancelled=lambda: target.observer.advanced >= (4 if stopped == 'auxiliaries' else 1))

    assert summary.stopped is StopReason.CANCELLED
    assert _auxiliary_counts(summary) == ((1, 0, 0, 2, 0) if stopped == 'auxiliaries' else (0, 0, 0, 3, 0))
    assert summary.games_written == (2 if stopped == 'auxiliaries' else 1)


def test_lost_worker_for_auxiliary(target: Target) -> None:
    '''An executor that breaks while an auxiliary file is written MUST stop the run.'''
    plan = _with_auxiliaries(target, GAMES, AUXILIARIES)

    class Breaking(ThreadPoolExecutor):
        def submit(self: Self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
            if any(getattr(getattr(arg, 'path', None), 'name', None) == 'b.txt' for arg in args):
                raise BrokenExecutor
            return super().submit(fn, *args, **kwargs)

    with Breaking(1) as executor:
        summary = target.run(plan=plan, executor=executor)

    assert (summary.stopped, _auxiliary_counts(summary)) == (StopReason.WORKER_LOST, (1, 0, 0, 2, 0))


@pytest.mark.parametrize('overwrite', (Overwrite.NEVER, Overwrite.ALWAYS))
def test_auxiliary_yields_to_converted_file(overwrite: Overwrite, disc: Target) -> None:
    '''An auxiliary file MUST be left out if a ROM of any game that is converted has a file with its path, whatever is replaced.'''
    disc.library.write('first', b'first')
    disc.library.dat('a', {'First': {'first': b'first'}})
    selection = disc.library.select(convert=disc.convert)
    path = disc.library.write('aux.bin', b'auxiliary')
    source = SourceRef(path=path, format='raw', fingerprints=((path, util.path_fingerprint(path)),))
    auxiliaries = tuple(
        SelectedAuxiliary(
            source=source, size=9, rel_dir=PurePosixPath(folder), source_name=name, matches_rom_stem=False, extension='.bin', owner_file_index=0,
        ) for folder, name in (('', TRACKS[0]), (TRACKS[1], 'x.bin'), ('', 'kept.bin'))
    )
    first, *others = selection.games
    assert first.name == 'First'
    plan = disc.plan(replace(selection, games=(replace(first, auxiliary_files=auxiliaries), *others)))
    track = plan.outputs[-1].path.parent / TRACKS[0]
    summary = disc.run(overwrite, plan=plan)

    files = disc.files()
    assert files[str(track)] != b'auxiliary'
    assert files['kept.bin'] == b'auxiliary'
    assert (_auxiliary_counts(summary), summary.errors) == ((1, 0, 0, 0, 2), ())
    assert list(summary.auxiliary_warnings) == disc.observer.warnings
    assert all('converted ROM needs the path' in warning for warning in summary.auxiliary_warnings)
    assert len(summary.auxiliary_warnings) == 2
    assert disc.observer.advanced == len(plan.outputs) + 3


def test_reflink_auxiliaries(target: Target, copies: CopyReflinks) -> None:
    '''An auxiliary file on disk MUST be a reflink of its source.'''
    target.template = None
    plan = _with_auxiliaries(target, GAMES, AUXILIARIES)
    summary = target.run(plan=plan)

    assert (summary.errors, target.files()) == ((), ALL_WRITTEN)
    assert {'a.txt', 'b.txt', 'c.txt'} <= set(copies.names)


def test_contained_auxiliary(target: Target) -> None:
    '''An auxiliary file in an archive MUST be extracted.'''
    path = target.library.zip('set.zip', {'a': b'1a', 'a.txt': b'aux a'})
    target.library.dat('dat', {'One': {'a': b'1a'}})
    selection = target.library.select()
    source = SourceRef(path=path / 'a.txt', format='raw', contained=True, fingerprints=((path, util.path_fingerprint(path)),))
    auxiliary = SelectedAuxiliary(
        source=source, size=5, rel_dir=PurePosixPath('docs'), source_name='a.txt', matches_rom_stem=True, extension='.txt', owner_file_index=0,
    )
    plan = target.plan(replace(selection, games=(replace(selection.games[0], auxiliary_files=(auxiliary,)),)))

    assert _auxiliary_counts(target.run(plan=plan)) == (1, 0, 0, 0, 0)
    assert target.files() == {'a': b'1a', 'docs/a.txt': b'aux a'}


def test_unwritten_auxiliaries() -> None:
    '''The summary of a run that wrote nothing MUST have the same fields as any other.'''
    summary = ManageSummary.unwritten(StopReason.CANCELLED)
    assert (_auxiliary_counts(summary), summary.auxiliary_warnings) == ((0, 0, 0, 0, 0), ())
    assert summary.data['auxiliary_warnings'] == []


def test_shared_auxiliary(target: Target) -> None:
    '''An auxiliary file that two games share MUST be written and counted once.'''
    plan = _with_auxiliaries(target, GAMES, {'One': {'a.txt': b'aux a'}})
    first, second = plan.games
    plan = replace(plan, games=(first, replace(second, auxiliary_outputs=first.auxiliary_outputs)))

    assert _auxiliary_counts(target.run(plan=plan)) == (1, 0, 0, 0, 0)
    assert target.observer.advanced == 4


CCI: Final = 'nintendo-3ds-cci'
ZCCI: Final = 'nintendo-3ds-zcci'
CCI_SIZE: Final = 0x80000
GBA_SIZE: Final = 0x20000


def _gba(untrim: bool) -> bytes:
    '''Return the full dump of a GBA ROM, or the same ROM without its padding.'''
    return (synthetic_gba_rom(0x4000) + b'\x5a' * 0x4000).ljust(GBA_SIZE if untrim else 0, b'\xff')


@pytest.fixture
def trimmed(target: Target) -> Target:
    '''A target for a game with a trimmed GBA ROM.'''
    target.library.write('rom.gba', _gba(untrim=False))
    target.library.dat('dat', {'Game': {'game.gba': _gba(untrim=True)}})
    return target


def _z3ds(directory: Path, data: bytes) -> bytes:
    '''Return a CCI as a ZCCI.'''
    source, path = directory / 'source.cci', directory / 'packed.zcci'
    source.write_bytes(data)
    path.unlink(missing_ok=True)
    cast('type[ROM]', FORMAT_REGISTRY[ZCCI]).convert(cast('Callable[[Path], ROM]', FORMAT_REGISTRY[CCI])(source), path)
    return path.read_bytes()


@pytest.fixture
def image(target: Target, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Target:
    '''A target for a game with a trimmed ZCCI.'''
    small_3ds_cartridges(monkeypatch, CCI_SIZE)
    data = synthetic_cci(CCI_SIZE)
    target.library.write('rom.zcci', _z3ds(tmp_path, data))
    target.library.dat('dat', {'Game': {'item.cci': data.ljust(CCI_SIZE, b'\xff')}})
    return target


def _trim_counts(summary: ManageSummary) -> tuple[int, int]:
    return summary.files_untrimmed, summary.files_kept_trimmed


@pytest.mark.parametrize('untrim', (True, False))
@pytest.mark.parametrize('archive', (False, True))
def test_trimmed(archive: bool, untrim: bool, trimmed: Target) -> None:
    '''A trimmed ROM MUST be written as selected, and a second run MUST find it, for every value of the option to overwrite files.'''
    trimmed.untrim = untrim
    trimmed.archive = archive_format('zip', {}) if archive else None
    data = _gba(untrim)

    def written() -> object:
        return _archives(trimmed) if archive else trimmed.files()

    expected = {'Game.zip': {'game.gba': data}} if archive else {'game.gba': data}
    summary = trimmed.run()
    assert (_counts(summary), _trim_counts(summary)) == ((1, 1, 0, 0, 0), (int(untrim), int(not untrim)))
    assert written() == expected

    for overwrite in (Overwrite.NEVER, Overwrite.MISMATCH, Overwrite.INVALID):
        summary = trimmed.run(overwrite)
        assert (_counts(summary), _trim_counts(summary)) == ((0, 0, 0, 1, 0), (int(untrim), int(not untrim)))

    assert _counts(trimmed.run(Overwrite.ALWAYS)) == (1, 0, 1, 0, 0)
    assert written() == expected


@pytest.mark.parametrize('untrim', (True, False))
@pytest.mark.parametrize('overwrite', Overwrite)
def test_trimmed_option_changed(overwrite: Overwrite, untrim: bool, trimmed: Target) -> None:
    '''A file written with the other value of the option MUST only be replaced if files that differ are.'''
    old, new = _gba(not untrim), _gba(untrim)
    trimmed.untrim = untrim
    trimmed.existing({'game.gba': old})
    kept = overwrite is Overwrite.NEVER

    assert _counts(trimmed.run(overwrite)) == ((0, 0, 0, 1, 0) if kept else (1, 0, 1, 0, 0))
    assert trimmed.files() == {'game.gba': old if kept else new}


@pytest.mark.parametrize('untrim', (True, False))
@pytest.mark.parametrize('change', (0, -1))
def test_trimmed_same_size(change: int, untrim: bool, trimmed: Target) -> None:
    '''An existing file with the right size but other data MUST be replaced, wherever it differs.'''
    data = _gba(untrim)
    damaged = bytearray(data)
    damaged[change] ^= 1
    trimmed.untrim = untrim
    trimmed.existing({'game.gba': bytes(damaged)})

    assert _counts(trimmed.run(Overwrite.MISMATCH)) == (1, 0, 1, 0, 0)
    assert trimmed.files() == {'game.gba': data}


@pytest.mark.parametrize('archive', (False, True))
@pytest.mark.parametrize(('convert', 'untrim'), ((False, True), (False, False), (True, True), (True, False)))
def test_trimmed_image(convert: bool, untrim: bool, archive: bool, image: Target, tmp_path: Path) -> None:
    '''A trimmed ZCCI MUST be written as a valid ZCCI, or as a CCI if it is converted, with the data that the option selects.'''
    data = synthetic_cci(CCI_SIZE)
    data = data.ljust(CCI_SIZE, b'\xff') if untrim else data
    image.untrim = untrim
    image.convert = {ZCCI: CCI} if convert else {}
    image.archive = archive_format('zip', {}) if archive else None
    name = 'Game.cci' if convert else 'Game.zcci'
    expected = {name: data if convert else _z3ds(tmp_path, data)}
    summary = image.run()

    assert (_counts(summary), _trim_counts(summary)) == ((1, 1, 0, 0, 0), (int(untrim), int(not untrim)))
    assert (_archives(image) if archive else image.files()) == ({'Game.zip': expected} if archive else expected)
    assert _counts(image.run()) == (0, 0, 0, 1, 0)


@pytest.mark.parametrize('untrim', (True, False))
def test_trimmed_to_compressed(untrim: bool, image: Target, tmp_path: Path) -> None:
    '''A trimmed CCI that is converted MUST be compressed with or without its padding.'''
    data = synthetic_cci(CCI_SIZE)
    (image.library.roms / 'rom.zcci').unlink()
    image.library.write('rom.cci', data)
    image.untrim = untrim
    image.convert = {CCI: ZCCI}

    assert _trim_counts(image.run()) == (int(untrim), int(not untrim))
    assert image.files() == {'Game.zcci': _z3ds(tmp_path, data.ljust(CCI_SIZE, b'\xff') if untrim else data)}


@pytest.mark.parametrize('archive', (False, True))
@pytest.mark.parametrize(('stage', 'error', 'stopped'), (
    ('copy', OSError(errno.ENOSPC, 'Disk full'), 'disk-full'),
    ('copy', OSError(errno.EIO, 'Damaged'), None),
    ('convert', OSError(errno.ENOSPC, 'Disk full'), 'disk-full'),
    ('convert', ValueError('Damaged'), None),
))
def test_untrim_errors(
    stage: str, error: Exception, stopped: str | None, archive: bool, image: Target, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''If the full dump cannot be written or converted, there MUST be an error, and no file may be left.'''
    def fail(*_: object, **__: object) -> None:
        raise error

    if stage == 'copy':
        monkeypatch.setattr(write, 'copy_file_data', fail)
    else:
        monkeypatch.setattr(FORMAT_REGISTRY[ZCCI], 'convert', fail)

    image.archive = archive_format('zip', {}) if archive else None
    summary = image.run()
    assert (_counts(summary)[:4], summary.stopped, len(summary.errors)) == ((0, 0, 0, 0), stopped, 1)
    assert _trim_counts(summary) == (0, 0)
    assert image.files() == {}
    assert not list(image.target.iterdir())


@pytest.mark.parametrize('archive', (False, True))
def test_untrim_wrong_size(archive: bool, image: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A full dump with the wrong size MUST NOT be converted.'''
    image.archive = archive_format('zip', {}) if archive else None
    monkeypatch.setattr(write, 'copy_file_data', lambda _, target, **__: target.write(b'short'))
    monkeypatch.setattr(FORMAT_REGISTRY[ZCCI], 'convert', lambda *_: pytest.fail('Converted'))

    summary = image.run()
    assert 'The full dump of the trimmed ROM has the wrong size: 5 bytes' in summary.errors[0].error
    assert not list(image.target.iterdir())


@pytest.mark.parametrize('archive', (False, True))
def test_cancel_untrim(archive: bool, image: Target, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Writing the full dump for a conversion MUST stop if the run is cancelled, without an error or leaving any files.'''
    monkeypatch.setattr(write, '_BLOCK_SIZE', 0x10000)
    monkeypatch.setattr(FORMAT_REGISTRY[ZCCI], 'convert', lambda *_: pytest.fail('Converted'))
    image.archive = archive_format('zip', {}) if archive else None

    summary = image.run(cancelled=_CancelAfter(3))
    assert (_counts(summary), summary.stopped, summary.errors) == ((0, 0, 0, 0, 1), StopReason.CANCELLED, ())
    assert not list(image.target.iterdir())
