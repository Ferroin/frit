# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the copying of ROMs into an organized directory, shared by the frontends.'''

import os

from dataclasses import replace
from typing import TYPE_CHECKING, Final, cast
lazy import errno
lazy import gzip
lazy import hashlib
lazy import logging
lazy import re

lazy from concurrent.futures import BrokenExecutor, Future, ProcessPoolExecutor, ThreadPoolExecutor
lazy from contextlib import nullcontext
lazy from io import BytesIO
lazy from multiprocessing import get_context
lazy from pathlib import Path
lazy from shutil import copyfile
lazy from types import SimpleNamespace
lazy from zipfile import ZipFile
lazy from zlib import crc32

import pytest

from frit.frontend._common.archive_output import CopyContainers, Packer
from frit.frontend._common.dat_source import DatabaseID, DatSelection
from frit.frontend._common.manage import ManageFrontend
from frit.frontend._common.output_path import GameSubdir
from frit.frontend._common.selection import HeaderStripMode
lazy from frit.config.model import CONFIG_VERSION, CacheConfig, Config
lazy from frit.core.dat.base import SourceChanged
lazy from frit.core.dat.collection import DatabaseCollection, ScanError
lazy from frit.core.dat.formats.frit_cache import DATCache, write_cache
lazy from frit.core.dat.match import MatchKind
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom import hash as hash_module
lazy from frit.core.rom.cartridge.rom_weaver import Footer
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common import dat_load, manage, write as write_module
lazy from frit.frontend._common.dat_filter import build_filter
lazy from frit.frontend._common.manage import (
    ManageDatError,
    ManageOptions,
    ManageUsageError,
    _conversion_rules,
    _conversions,
    check_options,
    run_manage,
)
lazy from frit.frontend._common.manage_cache import CachePreload
lazy from frit.frontend._common.output_path import TargetRules
lazy from frit.frontend._common.rom_cache import close_rom_caches
lazy from frit.frontend._common.selection import DatChanged, SkipReason
lazy from frit.frontend._common.write import Overwrite, Reflink, StopReason, WriteObserver
lazy from tests.frontend.rom_library import Library, small_3ds_cartridges, write_zcci
lazy from tests.helpers import (
    require_file_name,
    require_symlinks,
    synthetic_cci,
    synthetic_gb_rom,
    synthetic_gba_rom,
    synthetic_n64_rom,
    wait_for_new_timestamp,
    write_dreamcast_sheet,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from concurrent.futures import Executor
    from contextlib import AbstractContextManager
    from typing import Any, Self

    from frit.frontend._common.dat_source import DatSource
    from frit.frontend._common.plan import Plan
    from frit.frontend._common.write import ManageSummary, WrittenOutput

CCI_RWT: Final = 'nintendo-3ds-cci-rom-weaver-trimmed'
ZCCI_RWT: Final = 'nintendo-3ds-zcci-rom-weaver-trimmed'


class Frontend(ManageFrontend):
    '''Records warnings, and uses the DATs of a library as the managed database `test`.'''
    __slots__ = ('__library', 'warnings')

    def __init__(self: Self, library: Library) -> None:
        self.__library = library
        self.warnings: list[str] = []

    def load_database(self: Self, db_id: str, /) -> DatabaseCollection:
        if db_id != 'test':
            raise FRITException('Unknown database')
        return DatabaseCollection.scan(self.__library.dats)

    def warn(self: Self, message: str, /) -> None:
        self.warnings.append(message)


class Run:
    '''Runs manage with a library as the source, and `target` as the target.

       The data is copied unless `reflink` is given, so that the tests do not depend on the filesystem.'''
    __slots__ = ('config', 'frontend', 'library', 'target')

    def __init__(self: Self, directory: Path) -> None:
        self.library = Library(directory)
        self.target = directory / 'target'
        self.config = Config(version=CONFIG_VERSION)
        self.frontend = Frontend(self.library)

    def __call__(
        self: Self, *dats: DatSource, executor: Executor | None = None, cancelled: Callable[[], bool] | None = None, shared: bool = False,
        **options: Any,
    ) -> ManageSummary:
        base = ManageOptions(source=self.library.roms, target=self.target, dats=dats, reflink=Reflink.NEVER)
        return run_manage(
            replace(base, **options), config=self.config, frontend=self.frontend, executor=executor, cancelled=cancelled, shared=shared,
        )

    def configure(self: Self, **fields: Any) -> None:
        self.config = self.config.model_copy(update=fields)

    def files(self: Self) -> list[str]:
        return sorted(path.relative_to(self.target).as_posix() for path in self.target.rglob('*') if path.is_file())


@pytest.fixture
def run(tmp_path: Path) -> Run:
    '''A library with a Game Boy ROM that the DAT `dat` lists, and a file that it does not list.'''
    run = Run(tmp_path)
    data = synthetic_gb_rom(0)
    run.library.write('source.gb', data)
    run.library.write('unknown.xyz', b'?')
    run.library.dat('dat', {'Game': {'game.gb': data}})
    return run


@pytest.mark.parametrize('configured', (True, False))
def test_default_dats(configured: bool, run: Run) -> None:
    '''Without DATs, those that are configured MUST be used if there are any, and the formats of the ROMs otherwise.'''
    run.configure(dats=run.library.dats if configured else None)
    summary = run()

    assert run.files() == ['dat/game.gb'] if configured else ['Nintendo Game Boy/source.gb']
    assert summary.data['skipped'] == ({'unmatched': 1} if configured else {'unrecognized': 1})


@pytest.mark.parametrize('dats', ((DatSelection.NONE,), (DatSelection.DEFAULT,), (DatabaseID(id='test'),)))
def test_given_dats(dats: tuple[DatSource, ...], run: Run) -> None:
    '''The DATs that are given MUST be used instead of the default.'''
    run.configure(dats=run.library.dats)
    run(*dats)
    assert run.files() == (['Nintendo Game Boy/source.gb'] if dats[0] is DatSelection.NONE else ['dat/game.gb'])


def test_dat_path(run: Run) -> None:
    '''DATs MUST be loaded from files and directories, in the order they are given.'''
    data = (run.library.roms / 'source.gb').read_bytes()
    first = run.library.dat('zz', {'First': {'game.gb': data}})
    summary = run(first, run.library.dats, dir_dat_name=False)

    # Both DATs name the same file with the same data.
    assert run.files() == ['game.gb']
    assert (summary.files_written, summary.clashes) == (1, ())


@pytest.mark.parametrize(('dats', 'message'), (
    ((DatSelection.DEFAULT,), 'configured'),
    ((DatabaseID(id='other'),), 'the other database: Unknown database'),
    (('missing',), 'missing'),
    (('empty',), 'No DATs found'),
))
def test_bad_dats(dats: tuple[Any, ...], message: str, run: Run, tmp_path: Path) -> None:
    '''DATs that cannot be loaded or do not exist MUST be an error before the target is created.'''
    (tmp_path / 'empty').mkdir()
    sources = [tmp_path / dat if isinstance(dat, str) else dat for dat in dats]

    with pytest.raises(ManageDatError, match=message):
        run(*sources)
    assert not run.target.exists()


def test_unloadable_dats(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A single DAT that cannot be loaded MUST stop the run, naming the file.'''
    failure = ScanError(path=Path('broken.dat'), error=ValueError('Damaged'))
    monkeypatch.setattr(DatabaseCollection, 'scan', lambda *_, **__: SimpleNamespace(errors=(failure,)))
    with pytest.raises(ManageDatError, match=r'broken\.dat: Damaged'):
        run(run.library.dats)
    assert not run.target.exists()


@pytest.mark.parametrize('directory', [False, True])
@pytest.mark.parametrize('disk_entries', [0, 1000])
def test_damaged_dat(directory: bool, disk_entries: int, run: Run) -> None:
    '''A DAT that is damaged after its header MUST stop the run before the scan, with and without the disk cache.'''
    run.library.write('game', b'game')
    path = run.library.dat('dat', {'Game': {'game': b'game'}})
    path.write_text(path.read_text().replace('</datafile>', '<game name="cut">'))
    cache = run.config.cache
    run.configure(cache=cache.model_copy(update={'dat': cache.dat.model_copy(update={'disk_entries': disk_entries})}))

    with pytest.raises(ManageDatError, match=rf'{re.escape(path.name)}: Invalid XML'):
        run(run.library.dats if directory else path)
    assert not run.target.exists()


def test_missing_configured_path(run: Run, tmp_path: Path) -> None:
    '''A configured path that does not exist MUST be an error, also if no DAT is given.'''
    run.configure(dats=tmp_path / 'missing')
    with pytest.raises(ManageDatError, match='missing'):
        run()


@pytest.mark.parametrize('error', ('DatChanged', 'SourceChanged'))
def test_changed_dat(error: str, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A DAT that changes during the scan MUST be an error with the DAT, and nothing MUST be written.'''
    def fail(*_: object, **__: object) -> None:
        raise DatChanged(Path('x.dat')) if error == 'DatChanged' else SourceChanged('x.dat changed')

    monkeypatch.setattr(manage, 'select_with_dats', fail)
    with pytest.raises(ManageDatError, match=r'x\.dat'):
        run(run.library.dats)
    assert run.files() == []


def test_usage_errors(run: Run, tmp_path: Path) -> None:
    '''Options that contradict each other MUST be refused before the target is created.'''
    with pytest.raises(ManageUsageError, match='combined'):
        run(DatSelection.NONE, run.library.dats)
    with pytest.raises(ManageUsageError, match='--no-device cannot be used'):
        run(DatSelection.NONE, dat_only_filters=('--no-device',))
    with pytest.raises(ManageUsageError, match='inside'):
        run(target=run.library.roms / 'target')
    assert not run.target.exists()
    assert not (run.library.roms / 'target').exists()

    file = tmp_path / 'file'
    file.touch()
    with pytest.raises(ManageUsageError, match='Cannot write'):
        run(target=file)

    # The same filter is accepted with a DAT.
    run(run.library.dats, dat_only_filters=('--no-device',))
    assert run.files() == ['dat/game.gb']


@pytest.mark.parametrize('configured', (True, False))
@pytest.mark.parametrize('option', (True, False, None))
def test_raw_fallback(option: bool | None, configured: bool, run: Run) -> None:
    '''The configuration MUST only decide whether unrecognized files are used if there are DATs and the option is not given.'''
    run.configure(raw_fallback=configured)
    run.library.dat('raw', {'Raw': {'raw': b'?'}})

    run(run.library.dats, raw_fallback=option)
    assert ('raw/raw' in run.files()) is (configured if option is None else option)

    run(DatSelection.NONE, raw_fallback=option, target=run.target / 'none')
    assert ('none/Unknown/unknown.xyz' in run.files()) is (option is True)


def test_folders(run: Run, tmp_path: Path) -> None:
    '''Each option for folders MUST have its effect, and all that can be combined MUST be.'''
    data = synthetic_gb_rom(1)
    run.library.write('in/put.gb', data)
    run.library.dat('more/dats/sub', {'Other': {'other.gb': data}}, description='A/B')

    # The other DAT has no description, and neither it nor its ROM is in a folder.
    cases: tuple[tuple[dict[str, Any], list[str]], ...] = (
        ({'dir_mirror': True}, ['dat/game.gb', 'in/sub/other.gb']),
        ({'dir_dat_mirror': True}, ['dat/game.gb', 'more/dats/sub/other.gb']),
        ({'dir_dat_name': False}, ['game.gb', 'other.gb']),
        ({'dir_dat_description': True}, ['dat/game.gb', 'sub/A-B/other.gb']),
        ({'dir_letter': True}, ['dat/G/game.gb', 'sub/O/other.gb']),
        ({'dir_letter': True, 'dir_letter_count': 2}, ['dat/GA/game.gb', 'sub/OT/other.gb']),
        ({'dir_game_subdir': GameSubdir.ALWAYS}, ['dat/Game/game.gb', 'sub/Other/other.gb']),
        (
            {'dir_dat_mirror': True, 'dir_dat_description': True, 'dir_letter': True, 'dir_game_subdir': GameSubdir.ALWAYS},
            ['dat/G/Game/game.gb', 'more/dats/sub/A-B/O/Other/other.gb'],
        ),
    )
    for number, (options, expected) in enumerate(cases):
        run.target = tmp_path / f'target{number}'
        # The second run loads the DATs from the cache.
        assert run(run.library.dats, **options).files_written == 2
        assert run.files() == expected
        assert run(run.library.dats, **options).files_present == 2


def test_template(run: Run, tmp_path: Path) -> None:
    '''The folders of the template MUST come before the others, and MUST replace the name of the DAT unless it is requested.'''
    data = (run.library.roms / 'source.gb').read_bytes()
    (run.library.roms / 'source.gb').unlink()
    (run.library.dats / 'dat.dat').unlink()
    run.library.write('in/put.gb', data)
    run.library.dat('sub/file', {'G (USA, Europe) (Beta)': {'g.gb': data}}, description='About')

    cases: tuple[tuple[dict[str, Any], list[str]], ...] = (
        ({'dir_template': '{region}'}, ['EUR/g.gb', 'USA/g.gb']),
        ({'dir_template': '{region}', 'dir_dat_name': True}, ['EUR/file/g.gb', 'USA/file/g.gb']),
        ({'dir_template': 'x', 'dir_dat_name': False, 'dir_letter': True}, ['x/G/g.gb']),
        ({'dir_template': '{datFileName}/{datDescription}/{datDate}'}, ['file/About/Unknown/g.gb']),
        ({'dir_template': '{datName}-{type}/{outputExt}/{outputName}'}, ['file-Beta/gb/g/g.gb']),
        ({'dir_template': '{language}/{outputExt}', 'container': 'zip'}, ['EN/zip/G (USA, Europe) (Beta).zip']),
        ({'dir_template': '{inputDirname}/{category}', 'dir_dat_mirror': True}, ['in/Unknown/sub/g.gb']),
    )
    for number, (options, expected) in enumerate(cases):
        run.target = tmp_path / f'target{number}'
        # The second run loads the DATs from the cache.
        assert run(run.library.dats, **options).games_written == 1
        assert run.files() == expected
        assert run(run.library.dats, **options).files_present == len(expected)
    assert run.frontend.warnings == []


def test_template_without_dats(run: Run) -> None:
    '''The tokens that need no DAT MUST have values without one.'''
    run.library.write('a/b/G (USA).gb', synthetic_gb_rom(1))
    (run.library.roms / 'source.gb').unlink()
    run(DatSelection.NONE, dir_template='{datName}/{inputDirname}/{region}/{language}')
    assert run.files() == ['Nintendo Game Boy/a/b/USA/EN/G (USA).gb']


def test_template_of_packed_dats(run: Run, tmp_path: Path) -> None:
    '''The name of the file of a DAT MUST be found if it is in an archive or compressed.'''
    path = run.library.dats / 'dat.dat'
    data = path.read_bytes()
    path.unlink()
    with ZipFile(run.library.dats / 'archive.zip', 'w') as archive:
        archive.writestr('inner/packed.v1.dat', data)
    (run.library.dats / 'compressed.dat.gz').write_bytes(gzip.compress(data))

    # The second run loads the DATs from the cache.
    for number in range(2):
        run.target = tmp_path / f'target{number}'
        run(run.library.dats, dir_template='{datFileName}')
        assert run.files() == ['compressed/game.gb', 'packed.v1/game.gb']


@pytest.mark.parametrize('recorded', (True, False))
def test_template_of_managed_database(recorded: bool, run: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The name of the file MUST be the one recorded in the parsed data of a managed database, if there is one.'''
    source = {'name': 'dat'} | ({'file_name': 'original.v1.dat'} if recorded else {})
    header = write_cache(DatabaseCollection.scan(run.library.dats)[0], tmp_path / 'parsed', source=source)
    parsed = DatabaseCollection((DATCache(header),))
    monkeypatch.setattr(Frontend, 'load_database', lambda self, db_id, /: parsed)
    run(DatabaseID(id='test'), dir_template='{datFileName}')
    assert run.files() == ['original.v1/game.gb' if recorded else 'Unknown/game.gb']


def test_template_dat_disappears(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A DAT whose name cannot be found any more MUST be an error of the DAT.'''
    def fail(*_: object, **__: object) -> None:
        raise FileNotFoundError(errno.ENOENT, 'Gone')

    monkeypatch.setattr(dat_load, 'get_node', fail)
    with pytest.raises(ManageDatError, match=r'Failed to load .*Gone'):
        run(run.library.dats, dir_template='{datFileName}')


def test_dat_folders(run: Run, tmp_path: Path) -> None:
    '''Folders of DATs MUST be relative to the directory given for them, and MUST NOT be used for files, archives, and databases.'''
    data = (run.library.roms / 'source.gb').read_bytes()
    path = run.library.dat('sub/packed', {'Game': {'game.gb': data}})
    archive = path.with_suffix('.zip')
    with ZipFile(archive, 'w') as file:
        file.write(path, 'inner/packed.dat')
    path.unlink()
    run.configure(dats=run.library.dats)

    cases: tuple[tuple[tuple[DatSource, ...], list[str]], ...] = (
        ((run.library.dats,), ['dat/game.gb', 'sub/packed/game.gb']),
        ((run.library.dats / 'sub',), ['packed/game.gb']),
        ((archive,), ['packed/game.gb']),
        ((run.library.dats / 'dat.dat', run.library.dats), ['dat/game.gb', 'sub/packed/game.gb']),
        # The managed database holds the same DATs.
        ((DatabaseID(id='test'), run.library.dats / 'sub'), ['dat/game.gb', 'packed/game.gb']),
        ((DatSelection.DEFAULT,), ['dat/game.gb', 'sub/packed/game.gb']),
    )
    for number, (dats, expected) in enumerate(cases):
        run.target = tmp_path / f'target{number}'
        run(*dats, dir_dat_mirror=True)
        assert run.files() == expected


def test_folders_without_dats(run: Run) -> None:
    '''The options that need no DAT MUST be combined in the same way without one.'''
    run.library.write('a/b/source.gb', (run.library.roms / 'source.gb').read_bytes())
    (run.library.roms / 'source.gb').unlink()
    run(DatSelection.NONE, dir_mirror=True, dir_letter=True, dir_letter_count=3, dir_game_subdir=GameSubdir.ALWAYS)
    assert run.files() == ['a/b/Nintendo Game Boy/SOU/source/source.gb']


def test_clash_without_game_folder(run: Run) -> None:
    '''Games that only clash because they get no folder MUST be handled as other clashes.'''
    run.library.write('1', b'1')
    run.library.write('2', b'2')
    run.library.dat('dat', {'A': {'x': b'1', 'y': b'2'}, 'B': {'x': b'2', 'y': b'1'}})
    summary = run(run.library.dats, dir_game_subdir=GameSubdir.NEVER)
    assert run.files() == ['dat/x', 'dat/y']
    assert len(summary.clashes) == 1


@pytest.mark.parametrize(('options', 'message'), (
    ({'dir_mirror': True, 'dir_dat_mirror': True}, 'dir_mirror and dir_dat_mirror cannot be used together'),
    ({'dir_letter_count': 1}, 'dir_letter_count cannot be used without dir_letter'),
    ({'dir_letter': True, 'dir_letter_count': 0}, 'between 1 and 255'),
    ({'dir_letter': True, 'dir_letter_count': 256}, 'between 1 and 255'),
    ({'dir_dat_mirror': True}, 'dir_dat_mirror cannot be used without a DAT'),
    ({'dir_dat_description': True, 'dat_only_filters': ('no_device',)}, 'dir_dat_description, no_device cannot be used without a DAT'),
    ({'dir_template': '{region}/{datVersion}/{category}'}, '{datVersion} in dir_template, {category} in dir_template cannot be used without'),
    ({'dir_template': 'a/../b'}, "dir_template: 'a/../b' contains the folder"),
    ({'dir_template': ''}, "dir_template: '' does not name a folder"),
    ({'dir_template': '{genre}', 'option_name': str.upper}, 'DIR_TEMPLATE: unknown token {genre}'),
    ({'dir_dat_mirror': True, 'option_name': str.upper}, 'DIR_DAT_MIRROR cannot be used without a DAT'),
))
def test_folder_usage_errors(options: dict[str, Any], message: str, run: Run) -> None:
    '''Options for folders that cannot be used together, or without a DAT, MUST be refused before anything is done.'''
    with pytest.raises(ManageUsageError, match=re.escape(message)):
        run(DatSelection.NONE, **options)
    assert not run.target.exists()


def test_filter(run: Run) -> None:
    '''Games MUST be left out by the filter, with and without DATs.'''
    entry_filter = build_filter(filter_regex_exclude=('Game|source',))

    assert run(run.library.dats, entry_filter=entry_filter).data['skipped'] == {'filtered': 1, 'unmatched': 1}
    assert run(DatSelection.NONE, entry_filter=entry_filter).data['skipped'] == {'filtered': 1, 'unrecognized': 1}
    assert run.files() == []


def test_match_hash_warning(run: Run) -> None:
    '''The user MUST be warned if a DAT does not hold the hashes to compare.'''
    summary = run(run.library.dats, match_hashes=('md5',))
    assert len(run.frontend.warnings) == 1
    assert summary.files_written == 0


def test_same_plan(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Two runs MUST make the same plan, and the second MUST write nothing.'''
    plans: list[Plan] = []
    run_plan = manage._run_plan

    def record(plan: Plan, *args: Any) -> tuple[ManageSummary, tuple[WrittenOutput, ...]]:
        plans.append(plan)
        return run_plan(plan, *args)

    monkeypatch.setattr(manage, '_run_plan', record)
    data = (run.library.roms / 'source.gb').read_bytes()
    run.library.write('copy.gb', data)
    run.library.dat('other', {'B': {'b': data}, 'A': {'a': data, 'sub/a': data}})
    first, second = run(run.library.dats), run(run.library.dats)

    assert plans[0] == plans[1]
    assert (first.files_written, second.files_written, second.files_present) == (4, 0, 4)


def test_target_in_source_through_link(run: Run) -> None:
    '''A link in the source to the target MUST NOT be followed.'''
    require_symlinks(run.library.roms)
    run(DatSelection.NONE)
    (run.library.roms / 'link').symlink_to(run.target, target_is_directory=True)
    summary = run(DatSelection.NONE)

    assert (summary.files_present, summary.clashes) == (1, ())


def test_target_rules(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The target MUST be tested for the characters outside of ASCII that are needed, but not if names are portable.'''
    data = (run.library.roms / 'source.gb').read_bytes()
    run.library.dat('dat', {'Pok\u00e9': {'Pok\u00e9: 1.gb': data}})
    probed: list[set[str]] = []

    def probe(_target: Path, characters: Any = ()) -> TargetRules:
        probed.append(set(characters))
        return TargetRules(unsafe=frozenset(characters) | {':'})

    monkeypatch.setattr(manage, 'probe_target', probe)
    run(run.library.dats)
    assert (run.files(), probed) == (['dat/Pok_ 1.gb'.replace('_ ', '__ ')], [set(), {'\u00e9'}])

    run(run.library.dats, portable_names=True)
    assert run.files()[-1] == 'dat/Pok\u00e9_ 1.gb'
    assert len(probed) == 2


def test_unwritable_target(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A target that cannot be written to MUST be reported before the scan.'''
    def fail(*_: object) -> None:
        raise OSError(errno.EROFS, 'Read-only')

    monkeypatch.setattr(manage, 'probe_target', fail)
    monkeypatch.setattr(manage, 'select_with_dats', pytest.fail)
    with pytest.raises(ManageUsageError, match='Read-only'):
        run(run.library.dats)


def test_target_fails_after_scan(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A target that cannot be written to anymore when the names are tested MUST be reported like one that never could.'''
    run.library.dat('dat', {'Pok\u00e9': {'Pok\u00e9.gb': (run.library.roms / 'source.gb').read_bytes()}})

    def probe(_target: Path, characters: Any = ()) -> TargetRules:
        if characters:
            raise OSError(errno.ENOSPC, 'Full')
        return TargetRules()

    monkeypatch.setattr(manage, 'probe_target', probe)
    with pytest.raises(ManageUsageError, match='Cannot write to the target .*: Full'):
        run(run.library.dats)
    assert run.files() == []


@pytest.mark.parametrize(('source', 'folder'), (
    ('roms', 'work/roms'),
    ('../work/roms', 'work/roms'),
    pytest.param('link/../roms', 'other/roms', marks=pytest.mark.skipif(os.name == 'nt', reason='Windows resolves `..` before it follows links')),
))
def test_relative_source(source: str, folder: str, run: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files that a skipped sheet gives by an absolute path MUST NOT be scanned on their own, whatever the form of the source.'''
    work, roms = tmp_path / 'work', tmp_path / folder
    work.mkdir()
    roms.mkdir(parents=True)
    if source.startswith('link'):
        require_symlinks(tmp_path)
        (roms.parent / 'sub').mkdir()
        (work / 'link').symlink_to(roms.parent / 'sub')
    (roms / 'track.bin').write_bytes(b'?' * 2352)
    text = f'FILE "{(roms / "track.bin").as_posix()}" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
    (roms / 'disc.cue').write_text(text, encoding='utf-8')
    monkeypatch.chdir(work)
    summary = run(DatSelection.NONE, source=Path(source))

    assert summary.data['skipped'] == {'fixed-name': 2}
    assert (summary.errors, run.files()) == ((), [])


@pytest.mark.parametrize('size', ('-', '0', None))
@pytest.mark.parametrize(('source', 'written'), (
    ('cue', ('Game.cue', *(f'disc (Track 0{number}).trk' for number in range(1, 6)))),
    ('chd', ('Game.chd',)),
    ('tracks', ()),
    ('damaged', ()),
))
def test_sheet_without_data(
    source: str, written: tuple[str, ...], size: str | None, run: Run, get_test_data: Callable[[str], Path], tmp_path: Path,
) -> None:
    '''A disc MUST be copied if the DAT lists its sheet without any data, and what was written MUST match the same DAT.'''
    chd = get_test_data('dreamcast-synthetic.chd')
    target = run.library.roms if source != 'chd' else tmp_path
    files = write_dreamcast_sheet(chd, target)
    tracks = [data for name, data in files.items() if not name.endswith('.cue')]

    if source == 'chd':
        copyfile(chd, run.library.roms / 'disc.chd')
    elif source == 'tracks':
        (target / 'disc.cue').unlink()
    elif source == 'damaged':
        (target / 'disc (Track 01).trk').write_bytes(tracks[0][:-1] + b'?')

    masked = '' if size is None else f'size="{size}" crc="xxxxxxxx" sha1="{"x" * 40}"'
    items = ''.join(
        f'<rom name="Track {number}.bin" size="{len(data)}" sha1="{hashlib.sha1(data, usedforsecurity=False).hexdigest()}"/>'
        for number, data in enumerate(tracks, 1)
    )
    dat = run.library.dats / 'disc.dat'
    dat.write_text(f'<datafile><game name="Game"><rom name="Game.cue" {masked}/>{items}</game></datafile>', encoding='utf-8')
    run(dat)

    assert sorted(path.rpartition('/')[2] for path in run.files()) == sorted(written)
    primary = next((path for path in run.files() if path.endswith(('.cue', '.chd'))), None)
    if primary is not None:
        copy = FORMAT_REGISTRY['sega-dreamcast-chd' if source == 'chd' else 'sega-dreamcast-cue'](run.target / primary)
        match, = DatabaseCollection.scan(dat).match(copy)
        assert (match.kind, match.missing, match.unverified) == (MatchKind.DERIVED, (), ('Game.cue',))


def test_skipped_log(run: Run, caplog: pytest.LogCaptureFixture) -> None:
    '''Skipped files MUST be listed in the log.'''
    with caplog.at_level(logging.INFO, logger='frit'):
        run(run.library.dats)
    assert f'Skipped {run.library.roms / "unknown.xyz"}: unmatched' in caplog.messages


def test_default_frontend(run: Run, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''Without a frontend, warnings MUST be logged, the first format MUST be used for a tie, and databases MUST be those of plugins.'''
    run.library.write('tie.bin', bytes(0x4000))
    run.library.dat('clash', {'A': {'x': b'?'}, 'B': {'X': (run.library.roms / 'source.gb').read_bytes()}})
    run_manage(ManageOptions(source=run.library.roms, target=run.target, dats=(run.library.dats,), raw_fallback=True), config=run.config)
    assert any("Skipping 'B' of 'clash'" in message for message in caplog.messages)

    run_manage(ManageOptions(source=run.library.roms, target=run.target / 'none', dats=(DatSelection.NONE,)), config=run.config)
    assert any(path.endswith('/tie.bin') for path in run.files())

    with pytest.raises(ManageDatError, match='Unknown database'):
        run_manage(ManageOptions(source=run.library.roms, target=run.target, dats=(DatabaseID(id='no-such'),)), config=run.config)

    class Loaded(ManageFrontend):
        __slots__ = ()

    def load(_plugin: object, *, outdated: Any, incomplete: Any) -> DatabaseCollection:
        outdated(ValueError('Broken'))
        incomplete(2)
        return DatabaseCollection.scan(run.library.dats)

    monkeypatch.setattr(manage, 'database_plugin', lambda db_id: db_id)
    monkeypatch.setattr(manage, 'database_collection', load)
    caplog.clear()
    assert len(cast('Any', Loaded().load_database('some'))) == 2
    assert ['some' in message for message in caplog.messages] == [True, True]


@pytest.mark.skipif(os.name == 'nt', reason='Windows does not keep the names of files as bytes')
def test_undecodable_names(run: Run) -> None:
    '''Names that are not valid Unicode MUST be copied as they are.'''
    data = (run.library.roms / 'source.gb').read_bytes()
    require_file_name(run.library.roms, 'bad\udcff.gb')
    run.library.write('bad\udcff.gb', data)
    run(DatSelection.NONE)
    assert run.files() == ['Nintendo Game Boy/bad\udcff.gb', 'Nintendo Game Boy/source.gb']


@pytest.mark.parametrize('dats', (True, False))
def test_cancel(dats: bool, run: Run) -> None:
    '''A run that is cancelled at any check MUST return a summary that says so, and repeating it MUST complete the work.'''
    sources = (run.library.dats,) if dats else (DatSelection.NONE,)
    checks = 0

    def cancelled() -> bool:
        nonlocal checks
        checks += 1
        return checks > limit

    for limit in range(100):
        checks = 0
        summary = run(*sources, cancelled=cancelled)

        if summary.stopped is None:
            break

        assert summary.data['stopped'] == 'cancelled'
        assert run.files() == []

    assert summary.files_written == 1
    # Before the DATs, before and during the scan, before the plan, before the file, and in its copy.
    assert limit > 5


def test_shared_executor(run: Run) -> None:
    '''With a shared executor, files MUST also be written by its tasks, and no more tasks than workers MUST be pending.'''
    run.configure(concurrency=run.config.concurrency.model_copy(update={'workers': 2}))
    for index in range(30):
        run.library.write(f'{index}.bin', str(index).encode())

    tasks: list[str] = []
    pending = 0
    most = 0

    class Counting(ThreadPoolExecutor):
        __slots__ = ()

        def submit(self: Self, fn: Any, /, *args: Any, **kwargs: Any) -> Future[Any]:
            nonlocal pending, most
            pending = sum(not future.done() for future in futures) + 1
            most = max(most, pending)
            tasks.append(getattr(fn, '__name__', 'scan'))
            future = super().submit(fn, *args, **kwargs)
            futures.append(future)
            return future

    futures: list[Future[Any]] = []

    with Counting(2) as executor:
        assert run(DatSelection.NONE, executor=executor, raw_fallback=True).files_written == 32
        assert 'build_output' not in tasks
        assert run(DatSelection.NONE, executor=executor, shared=True, raw_fallback=True, target=run.target / 'shared').files_written == 32
        assert tasks.count('build_output') == 32
        futures.clear()
        most = 0
        run(DatSelection.NONE, executor=executor, shared=True, raw_fallback=True)

    assert most <= 2


@pytest.mark.parametrize('fail', (False, True))
def test_shared_executor_hashes(fail: bool, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Files with the same path MUST be compared by a task, whose errors MUST be reported as without an executor.'''
    data = (run.library.roms / 'source.gb').read_bytes()
    run.library.write('sub/source.gb', data)

    def broken(*_: object, **__: object) -> None:
        raise OSError('Unreadable')

    if fail:
        monkeypatch.setattr(manage, 'hash_source', broken)

    with ThreadPoolExecutor(1) as executor:
        summary = run(DatSelection.NONE, executor=executor, shared=True)

    assert (len(summary.clashes), [failure.error for failure in summary.errors]) == ((1, ['Unreadable']) if fail else (0, []))
    assert run.files() == ['Nintendo Game Boy/source.gb']


@pytest.mark.parametrize('broken_task', ('scan', '_hash_task', 'build_output'))
def test_lost_worker(broken_task: str, run: Run) -> None:
    '''A worker process that is lost in any phase MUST stop the run with a warning and a summary.'''
    run.library.write('sub/source.gb', (run.library.roms / 'source.gb').read_bytes())

    class Breaking(ThreadPoolExecutor):
        __slots__ = ()

        def submit(self: Self, fn: Any, /, *args: Any, **kwargs: Any) -> Future[Any]:
            if getattr(fn, '__name__', 'scan') == broken_task:
                raise BrokenExecutor
            return super().submit(fn, *args, **kwargs)

    with Breaking(1) as executor:
        summary = run(DatSelection.NONE, executor=executor, shared=True)

    assert summary.data['stopped'] == 'worker-lost'
    assert 'worker process' in run.frontend.warnings[-1]
    assert run.files() == []


def test_check_options(run: Run) -> None:
    '''Options that cannot be used MUST be found without starting a run.'''
    options = ManageOptions(source=run.library.roms, target=run.target)
    assert manage.check_options(options, config=run.config) == ()
    assert manage.check_options(replace(options, dats=(run.library.dats,)), config=run.config) == (run.library.dats,)
    with pytest.raises(ManageUsageError, match='inside'):
        manage.check_options(replace(options, target=run.library.roms / 'target'), config=run.config)
    with pytest.raises(ManageUsageError, match='no_device cannot be used without a DAT'):
        manage.check_options(replace(options, dat_only_filters=('no_device',)), config=run.config)
    assert not run.target.exists()


def test_containers(run: Run) -> None:
    '''Games MUST be written to archives, except for those with a file whose name is excluded, and a second run MUST keep them.'''
    run.library.dat('dat', {'Game': {'a': b'a', 'b': b'b'}, 'Glob': {'x.ISO': b'x'}, 'Regex': {'1.y2': b'y', 'z': b'z'}})
    for data in (b'a', b'b', b'x', b'y', b'z'):
        run.library.write(f'{data.decode()}.bin', data)
    options: dict[str, Any] = {
        'container': 'zip', 'container_flags': {'type': 'zip'}, 'container_exclude': ('*.iso',), 'container_exclude_regex': (r'\.y\d',),
    }
    summary = run(run.library.dats, **options)

    assert run.files() == ['dat/Game.zip', 'dat/Regex/1.y2', 'dat/Regex/z', 'dat/x.ISO']
    assert (summary.games_written, summary.files_written) == (3, 4)
    assert run(run.library.dats, **options).files_present == 4


@pytest.mark.parametrize(('copy', 'copied'), (
    (None, True), (CopyContainers.NONE, False), (CopyContainers.VALID, True), (CopyContainers.ALWAYS, True),
))
@pytest.mark.parametrize('dat', (True, False))
def test_copied_containers(dat: bool, copy: CopyContainers | None, copied: bool, run: Run) -> None:
    '''An archive with exactly the files of a game MUST be preferred as its source, and be copied unless this is disabled.'''
    data = (run.library.roms / 'source.gb').read_bytes()
    (run.library.roms / 'source.gb').unlink()
    if dat:
        run.library.write('0.gb', data)
    source = run.library.zip('Game.zip', {'game.gb': data})
    run(run.library.dats if dat else DatSelection.NONE, container='zip', container_flags={'type': 'zip'}, copy_containers=copy)

    file, = run.files()
    # Without a DAT, the game is named after its file.
    assert file == ('dat/Game.zip' if dat else 'Nintendo Game Boy/game.zip')
    assert ((run.target / file).read_bytes() == source.read_bytes()) is copied


@pytest.mark.parametrize(('options', 'message'), (
    ({'container_flags': {'type': 'zip'}}, 'container_flags cannot be used without container'),
    ({'copy_containers': CopyContainers.NONE, 'container_exclude': ('x',)}, 'copy_containers, container_exclude cannot be used without container'),
    ({'container_exclude_regex': ('x',), 'option_name': str.upper}, 'CONTAINER_EXCLUDE_REGEX cannot be used without CONTAINER'),
    ({'container': 'no-such'}, 'Unknown container format'),
    ({'container': 'gzip'}, 'gzip is not an archive format'),
    ({'container': 'torrentzip', 'container_flags': {'type': 'zip'}}, 'cannot be combined with the flag type=zip'),
    ({'container': 'zip', 'container_flags': {'type': 'zip'}, 'container_exclude_regex': ('(',)}, 'regular expression'),
))
def test_container_usage_errors(options: dict[str, Any], message: str, run: Run) -> None:
    '''Options for archives that cannot be used MUST be refused before anything is loaded, also by the check of a frontend.'''
    with pytest.raises(ManageUsageError, match=message):
        run(run.library.dats, **options)
    with pytest.raises(ManageUsageError, match=message):
        check_options(ManageOptions(source=run.library.roms, target=run.target, **options), config=run.config)
    assert not run.target.exists()


def test_cancel_container_search(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A run that is cancelled while archives are examined MUST stop without writing anything.'''
    data = (run.library.roms / 'source.gb').read_bytes()
    run.library.zip('Game.zip', {'game.gb': data})
    cancelled = False
    find = Packer.find_copy

    def cancel(*args: Any, **options: Any) -> Any:
        nonlocal cancelled
        cancelled = True
        return find(*args, **options)

    monkeypatch.setattr(Packer, 'find_copy', cancel)
    summary = run(run.library.dats, container='zip', container_flags={'type': 'zip'}, cancelled=lambda: cancelled)
    assert cancelled
    assert summary.stopped is StopReason.CANCELLED
    assert run.files() == []


def test_unusable_name_with_containers(run: Run) -> None:
    '''A game whose files cannot be named in an archive MUST be skipped without stopping the run.'''
    data = (run.library.roms / 'source.gb').read_bytes()
    run.library.write('other', b'other')
    run.library.dat('dat', {'Bad': {'../x': b'other'}, 'Game': {'game.gb': data}})
    summary = run(run.library.dats, container='zip', container_flags={'type': 'zip'})
    assert run.files() == ['dat/Game.zip']
    assert summary.skipped[SkipReason.CLASH] == (run.library.roms / 'other',)


def test_shared_executor_containers(run: Run) -> None:
    '''Archives MUST be created by the tasks of a shared executor.'''
    with ThreadPoolExecutor(1) as executor:
        run(DatSelection.NONE, executor=executor, shared=True, container='zip', container_flags={'type': 'zip'})
    assert run.files() == ['Nintendo Game Boy/source.zip']


PLAIN: dict[str, Any] = {'container': 'zip', 'container_flags': {'type': 'zip'}}
'''Options to write ordinary ZIP archives, which do not need frit.native.zip.'''


def test_copied_container_same_data(run: Run) -> None:
    '''An archive MUST also be copied if some of its files have the same data, and none of them MUST be reported as skipped.'''
    files = {'a.bin': b'same', 'b.bin': b'same', 'sub/c.bin': b'same', 'd.bin': b'other'}
    (run.library.roms / 'source.gb').unlink()
    (run.library.roms / 'unknown.xyz').unlink()
    run.library.dat('dat', {'Game': files})
    source = run.library.zip('Game.zip', files)
    summary = run(run.library.dats, **PLAIN)

    assert (run.target / 'dat' / 'Game.zip').read_bytes() == source.read_bytes()
    assert summary.skipped == {}


def test_container_disappears(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An archive to copy that is gone after the scan MUST be an error of its game only.'''
    run.library.dat('dat', {'Gone': {'a': b'a'}, 'Kept': {'b': b'b'}})
    run.library.write('b', b'b')
    source = run.library.zip('Gone.zip', {'a': b'a'})
    plan = manage.make_plan

    def remove(*args: Any, **options: Any) -> Plan:
        source.unlink()
        return plan(*args, **options)

    monkeypatch.setattr(manage, 'make_plan', remove)
    summary = run(run.library.dats, **PLAIN)
    assert [failure.path.name for failure in summary.errors] == ['Gone.zip']
    assert run.files() == ['dat/Kept.zip']


@pytest.mark.parametrize('portable', (False, True))
def test_copied_container_names(portable: bool, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The names in an archive to copy MUST be those that the target can store, which is only tested once for the characters needed.'''
    run.library.dat('dat', {'Game': {'\u00e9.bin': b'a'}})
    run.library.write('0', b'a')
    archives = {name: run.library.zip(f'{name}.zip', {f'{name}.bin': b'a'}) for name in ('_', '\u00e9')}
    probed: list[set[str]] = []

    def probe(_target: Path, characters: Any = ()) -> TargetRules:
        probed.append(set(characters))
        return TargetRules(unsafe=frozenset(characters))

    monkeypatch.setattr(manage, 'probe_target', probe)
    run(run.library.dats, portable_names=portable, **PLAIN)
    assert (run.target / 'dat' / 'Game.zip').read_bytes() == archives['\u00e9' if portable else '_'].read_bytes()
    assert probed == ([] if portable else [set(), {'\u00e9'}])


@pytest.mark.parametrize('dat', (True, False))
@pytest.mark.parametrize('name', (str.lower, str.upper))
def test_convert(name: Callable[[str], str], dat: bool, run: Run) -> None:
    '''ROMs MUST be converted with and without DATs, for formats given by ID in any case.'''
    rom = synthetic_n64_rom(swapped=True)
    run.library.write('rom.v64', rom)
    run.library.dat('n64', {'Zelda': {'zelda.v64': rom}})
    convert = {name('nintendo-64-byte-swapped'): name('nintendo-64-native')}

    summary = run(run.library.dats if dat else DatSelection.NONE, convert=convert)
    file = run.target / ('n64/Zelda.z64' if dat else 'Nintendo 64/rom.z64')
    assert summary.files_written == 2
    assert file.read_bytes() == synthetic_n64_rom()


@pytest.mark.parametrize(('convert', 'message'), (
    ({'no-such': 'sega-dreamcast-cue'}, "Unknown ROM format: 'no-such'"),
    ({'sega-dreamcast-cue': 'no-such'}, "Unknown ROM format: 'no-such'"),
    ({'sega-dreamcast-cue': 'nintendo-64-native'}, 'Conversion from sega-dreamcast-cue to nintendo-64-native is not supported'),
    ({'sega-dreamcast-cue': 'sega-dreamcast-cue'}, 'is not supported'),
    ({'nintendo-64-native': 'unknown-chd'}, 'is not supported'),
    ({'sega-dreamcast-chd': 'sega-dreamcast-cue', 'dc-chd': 'sega-dreamcast-gdi'}, 'sega-dreamcast-chd can only be converted to one format'),
))
def test_convert_usage_errors(convert: dict[str, str], message: str, run: Run) -> None:
    '''Conversions that are not supported MUST be refused before the source is scanned.'''
    options = ManageOptions(source=run.library.roms, target=run.target, convert=convert)
    with pytest.raises(ManageUsageError, match=message):
        check_options(options, config=run.config)
    with pytest.raises(ManageUsageError, match=message):
        run(run.library.dats, convert=convert)
    assert not run.target.exists()


def test_convert_to_compound_format(run: Run) -> None:
    '''An ID that stands for several formats MUST be refused.'''
    compound = min(FORMAT_REGISTRY.compound)
    options = ManageOptions(source=run.library.roms, target=run.target, convert={'nintendo-64-native': compound})
    with pytest.raises(ManageUsageError, match='is not supported'):
        check_options(options, config=run.config)


_CUE: Final = 'sega-dreamcast-cue'
_GDI: Final = 'sega-dreamcast-gdi'
_CHD: Final = 'sega-dreamcast-chd'


def _rules(**options: Any) -> Mapping[tuple[str, str], Mapping[str, Any]]:
    return _conversion_rules(ManageOptions(source=Path('source'), target=Path('target'), **options))


def test_conversion_options_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Options for a pair of formats MUST override those for the target format, and both MUST be checked with the configured ones.'''
    convert = {_CUE: 'dc-chd', _GDI: _CHD}
    assert _rules(
        convert=convert, convert_options={'DC-CHD': {'hunk-size': 4896, 'codecs': ['cdzl']}},
        convert_rule_options={(_CUE, 'dc-chd'): {'codecs': []}},
    ) == {(_CUE, _CHD): {'hunk-size': 4896, 'codecs': ()}, (_GDI, _CHD): {'hunk-size': 4896, 'codecs': ('cdzl',)}}
    assert _rules(convert=convert) == {(_CUE, _CHD): {}, (_GDI, _CHD): {}}
    # None selects the default of the format, whatever is configured.
    assert _rules(convert={_CUE: _CHD}, convert_options={_CHD: {'codecs': None}}) == {(_CUE, _CHD): {'codecs': None}}

    def defaults(*_args: object) -> dict[str, object]:
        return {'compression': 'zstd', 'compression-level': 22}

    monkeypatch.setattr(manage, 'conversion_defaults', defaults)
    qcow = {'ibm-pc-hd-raw': 'ibm-pc-qcow2'}
    assert _rules(convert=qcow) == {('ibm-pc-hd-raw', 'ibm-pc-qcow2'): {}}
    with pytest.raises(ManageUsageError, match='Invalid options for the conversion to ibm-pc-qcow2'):
        _rules(convert=qcow, convert_options={'ibm-pc-qcow2': {'compression': 'zlib'}})


@pytest.mark.parametrize(('options', 'message'), (
    ({'convert_options': {_GDI: {'bin-layout': 'rom'}}}, f'given for {_GDI}, which no conversion uses'),
    ({'convert_options': {'no-such': {}}}, "Unknown ROM format: 'no-such'"),
    ({'convert_rule_options': {(_GDI, _CHD): {}}}, f'given for {_GDI} to {_CHD}, which no conversion uses'),
    ({'convert_rule_options': {(_CHD, _CUE): {}}}, 'which no conversion uses'),
    ({'convert_options': {_CHD: {'hunk-size': 2448}, 'dc-chd': {'hunk-size': 4896}}}, "'hunk-size' is given more than once"),
    ({'convert_options': {_CHD: {'level': 1}}}, "Unknown conversion option 'level'"),
    ({'convert_options': {_CHD: {'codecs': ['cdxx']}}}, f'Invalid options for the conversion to {_CHD}'),
    ({'convert_rule_options': {(_CUE, _CHD): {'hunk-size': '2448'}}}, f'Invalid options for the conversion to {_CHD}'),
))
def test_conversion_option_errors(options: dict[str, Any], message: str, run: Run) -> None:
    '''Options that are not valid, or that no conversion uses, MUST be refused before the source is scanned.'''
    with pytest.raises(ManageUsageError, match=re.escape(message)):
        run(convert={_CUE: _CHD}, **options)
    assert not run.target.exists()


@pytest.mark.parametrize(('untrim', 'target'), ((True, 'nintendo-3ds-zcci'), (False, ZCCI_RWT)))
def test_options_for_footer(untrim: bool, target: str) -> None:
    '''The options of a conversion MUST also apply to files with the footer of Rom Weaver that it converts.'''
    rules = _rules(
        convert={'nintendo-3ds-cci': 'nintendo-3ds-zcci'}, untrim=untrim, convert_options={'nintendo-3ds-zcci': {'compression-level': 3}},
        convert_rule_options={('nintendo-3ds-cci', 'nintendo-3ds-zcci'): {'compression-level': 5}},
    )
    assert rules == {('nintendo-3ds-cci', 'nintendo-3ds-zcci'): {'compression-level': 5}, (CCI_RWT, target): {'compression-level': 5}}


def test_options_for_footer_with_own_conversion() -> None:
    '''Files with the footer that are given a conversion of their own MUST NOT get the options of another one.'''
    rules = _rules(
        convert={'nintendo-3ds-cci': 'nintendo-3ds-zcci', CCI_RWT: 'nintendo-3ds-zcci'},
        convert_rule_options={('nintendo-3ds-cci', 'nintendo-3ds-zcci'): {'compression-level': 5}},
    )
    assert rules[CCI_RWT, 'nintendo-3ds-zcci'] == {}


@pytest.mark.parametrize('workers', (False, True))
def test_convert_with_options(workers: bool, run: Run, get_test_data: Callable[[str], Path]) -> None:
    '''The options MUST reach the converter, also in worker processes.'''
    (run.library.roms / 'Disc.chd').write_bytes(get_test_data('dreamcast-synthetic.chd').read_bytes())
    options: dict[str, Any] = {'convert': {_CHD: _CUE}, 'convert_options': {_CUE: {'line-ending': 'crlf', 'bin-layout': 'rom'}}}

    with ProcessPoolExecutor(1, mp_context=get_context('spawn')) if workers else nullcontext() as executor:
        summary = run(DatSelection.NONE, executor=executor, shared=workers, **options)

    assert summary.errors == ()
    sheet, = run.target.rglob('*.cue')
    assert sorted(path.name for path in sheet.parent.iterdir()) == ['Disc.bin', 'Disc.cue']
    data = sheet.read_bytes()
    assert data.count(b'FILE') == 1
    assert data.count(b'\n') == data.count(b'\r\n') > 1


def test_convert_trimmed_with_options(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The options MUST be used if the full dump of a trimmed ROM is converted from a temporary file.'''
    small_3ds_cartridges(monkeypatch, 0x80000)
    used = synthetic_cci(0x80000)
    (run.library.roms / 'source.gb').unlink()
    run.library.write('rom.cci', used)
    run.library.dat('dat', {'Game': {'game.cci': used.ljust(0x80000, b'\xff')}})
    calls: list[object] = []
    fmt = cast('type[Any]', FORMAT_REGISTRY['nintendo-3ds-zcci'])
    real = fmt.convert

    def convert(source: object, target: Path, options: object) -> object:
        calls.append(options)
        return real(source, target, options)

    monkeypatch.setattr(fmt, 'convert', convert)
    summary = run(
        run.library.dats, convert={'nintendo-3ds-cci': 'nintendo-3ds-zcci'}, convert_options={'nintendo-3ds-zcci': {'block-size': 4096}},
    )
    assert (summary.files_written, summary.files_untrimmed, summary.errors) == (1, 1, ())
    assert calls == [{'block-size': 4096}]


def _hashed(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, tuple[str, ...]]]:
    '''Record the sizes of the data that is hashed, and the names of the hashes.'''
    calls: list[tuple[int, tuple[str, ...]]] = []

    def record(stream: Any, names: tuple[str, ...]) -> frozendict[str, str]:
        calls.append((stream.size, tuple(names)))
        return original(stream, names)

    original = hash_module.hash_data
    monkeypatch.setattr(hash_module, 'hash_data', record)
    return calls


@pytest.fixture
def cached_run(run: Run, tmp_path: Path) -> Iterator[Run]:
    '''A run with a new ROM cache that also holds the hashes of small files.'''
    run.configure(cache=CacheConfig.model_validate({'path': tmp_path / 'cache', 'rom': {'min-hash-size': 0}}))
    yield run
    close_rom_caches()


@pytest.mark.parametrize(('mode', 'expected'), (('none', 0), ('reuse', 1), ('full', 1)))
def test_preloads_written_roms(mode: str, expected: int, cached_run: Run) -> None:
    '''Only modes that preload write cache records for the new ROM.'''
    cached_run.configure(cache=cached_run.config.cache.model_validate({
        'path': cached_run.config.cache.path, 'rom': {'min-hash-size': 0, 'preload': mode},
    }))
    summary = cached_run(DatSelection.NONE)
    assert summary.files_written == 1
    assert summary.cache_preloaded == expected
    assert summary.cache_reused <= expected


@pytest.mark.parametrize('keep_first', (False, True))
def test_preload_treats_same_directory_clones_independently(cached_run: Run, keep_first: bool) -> None:
    '''Separate filenames get independent records even when both use the same source bytes.'''
    from frit.core.rom.cache import LookupRequest
    from frit.frontend._common.rom_cache import LoadSettings, open_rom_cache

    data = (cached_run.library.roms / 'source.gb').read_bytes()
    dat = cached_run.library.dat('clones', {'A': {'a.gb': data}, 'B': {'b.gb': data}})
    first = cached_run.target / 'clones' / 'a.gb'
    second = first.with_name('b.gb')
    if keep_first:
        first.parent.mkdir(parents=True)
        first.write_bytes(data)

    result = cached_run(dat, cache_preload=CachePreload.FULL)

    expected = 1 if keep_first else 2
    assert (result.files_written, result.files_present, result.cache_preloaded) == (expected, int(keep_first), expected)
    cache = open_rom_cache(cached_run.config.cache)
    assert cache is not None

    def lookup(path: Path) -> bool:
        settings = LoadSettings(path=path, scanned=True, autopatch=True, raw_fallback=cached_run.config.raw_fallback)
        found = cache.lookup(LookupRequest(
            path=path, selection_key=settings.selection_key, content_key=settings.content_key,
        ))
        return bool(found.selection and found.hashes)

    assert lookup(first) is not keep_first
    assert lookup(second)
    first.unlink()
    assert lookup(second)


def test_preload_skips_source_hashes_when_a_secondary_file_is_kept(cached_run: Run) -> None:
    '''A kept track can differ from the track whose hashes the source scan cached.'''
    (cached_run.library.roms / 'source.gb').unlink()
    cached_run.library.write('disc.cue', b'FILE "track.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
    cached_run.library.write('track.bin', b'?' * 2352)
    first = cached_run(DatSelection.NONE)
    assert first.files_written == 2
    sheet = next(cached_run.target.rglob('*.cue'))
    track = next(cached_run.target.rglob('*.bin'))
    sheet.unlink()
    track.write_bytes(b'!' * 4704)
    second = cached_run(DatSelection.NONE, overwrite=Overwrite.NEVER)
    assert (second.files_written, second.files_present, second.cache_preloaded) == (1, 1, 0)


def _write_disc(run: Run, name: str) -> Path:
    '''Replace the ROM of a library with a disc that has one track, and return a DAT with it as a game.'''
    (run.library.roms / 'source.gb').unlink()
    sheet = b'FILE "track.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
    track = b'?' * 2352
    run.library.write('disc.cue', sheet)
    run.library.write('track.bin', track)
    return run.library.dat('disc', {name: {'disc.cue': sheet, 'track.bin': track}})


def _cached_hashes(run: Run, path: Path, view: str = 'rom') -> dict[str, str | None]:
    '''Return the cached hashes of a view of a ROM in the target.'''
    from frit.core.rom.cache import LookupRequest
    from frit.frontend._common.rom_cache import LoadSettings, open_rom_cache

    cache = open_rom_cache(run.config.cache)
    assert cache is not None
    settings = LoadSettings(path=path, scanned=True, autopatch=True, raw_fallback=run.config.raw_fallback)
    found = cache.lookup(LookupRequest(path=path, selection_key=settings.selection_key, content_key=settings.content_key))
    return {value.algorithm: value.value for value in found.hashes if value.view == view}


@pytest.mark.parametrize('kept', ('disc.cue', 'track.bin'))
@pytest.mark.parametrize(('overwrite', 'preloaded'), (('never', 0), ('mismatch', 1), ('invalid', 1)))
def test_reuse_preload_with_a_kept_file(kept: str, overwrite: str, preloaded: int, cached_run: Run) -> None:
    '''A ROM with a kept file reuses the source hashes only if that file was compared with the source.'''
    dat = _write_disc(cached_run, 'Disc')
    cached_run(dat, cache_preload=CachePreload.NONE)
    sheet, = cached_run.target.rglob('disc.cue')
    replaced = sheet.with_name('track.bin' if kept == 'disc.cue' else 'disc.cue')
    replaced.unlink()

    settings: dict[str, Any] = {'overwrite': Overwrite(overwrite), 'cache_preload': CachePreload.REUSE}
    result = cached_run(dat, **settings)

    assert (result.files_written, result.files_present) == (1, 1)
    assert (result.cache_preloaded, result.cache_reused) == (preloaded, preloaded)
    digest = hashlib.sha1(b'?' * 2352, usedforsecurity=False).hexdigest()
    assert _cached_hashes(cached_run, sheet, 'match/file01/stored/2352/track.bin').get('sha1') == (digest if preloaded else None)

    # There is nothing to save for a ROM if all of its files are kept.
    result = cached_run(dat, **settings)
    assert (result.files_written, result.files_present, result.cache_preloaded) == (0, 2, 0)


@pytest.mark.parametrize('damaged', ('USA', 'EUR'))
def test_full_preload_scans_copies_with_unverified_files(damaged: str, cached_run: Run) -> None:
    '''A kept file with other data affects neither the records of other copies, nor is it given theirs.'''
    dat = _write_disc(cached_run, 'Disc (USA, Europe)')
    settings: dict[str, Any] = {'dir_template': '{region}'}
    cached_run(dat, cache_preload=CachePreload.NONE, **settings)
    sheets = {path.relative_to(cached_run.target).parts[0]: path for path in cached_run.target.rglob('disc.cue')}
    assert sheets.keys() == {'USA', 'EUR'}
    for region, sheet in sheets.items():
        sheet.unlink()
        track = sheet.with_name('track.bin')
        track.unlink()
        if region == damaged:
            track.write_bytes(b'!' * 2352)

    result = cached_run(dat, overwrite=Overwrite.NEVER, cache_preload=CachePreload.FULL, **settings)

    assert (result.files_written, result.files_present, result.cache_preloaded) == (3, 1, 2)
    for region, sheet in sheets.items():
        data = (b'!' if region == damaged else b'?') * 2352
        hashes = _cached_hashes(cached_run, sheet)
        assert hashes['sha1'] == hashlib.sha1(data, usedforsecurity=False).hexdigest()
        # The scan of the source does not compute this one, so it has to come from a scan of the target.
        assert hashes['libretro_crc'] == f'{crc32(data):08X}|crc'


def test_full_preload_does_not_hash_known_data(cached_run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A source whose hashes are all cached MUST NOT be hashed again, although match hashes are selected.'''
    assert ManageOptions(source=cached_run.library.roms, target=cached_run.target).match_hashes
    data = (cached_run.library.roms / 'source.gb').read_bytes()
    dat = cached_run.library.dat('same', {'Game': {'source.gb': data}})
    assert cached_run(dat, cache_preload=CachePreload.FULL).cache_preloaded == 1

    hashed = _hashed(monkeypatch)
    streams: list[Any] = []
    hash_stream = hash_module._hash_stream

    def record(stream: Any, *args: Any) -> None:
        streams.append(stream)
        hash_stream(stream, *args)

    monkeypatch.setattr(hash_module, '_hash_stream', record)
    second = cached_run(
        dat, source=cached_run.target, target=cached_run.target.parent / 'second', cache_preload=CachePreload.FULL,
    )
    assert (second.files_written, second.cache_preloaded, second.cache_reused) == (1, 1, 1)
    assert (hashed, streams) == ([], [])


def test_full_preload_warms_target_scan(cached_run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Full preloading warms DAT matching for the new output tree.'''
    first = cached_run(cached_run.library.dats, cache_preload=CachePreload.FULL)
    assert first.files_written == first.cache_preloaded == 1
    hashed = _hashed(monkeypatch)
    second = cached_run(cached_run.library.dats, source=cached_run.target, target=cached_run.target.parent / 'second')
    assert second.files_written == 1
    assert hashed == []


def test_full_preload_scans_packed_members(cached_run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A new archive warms its member records for the next DAT scan.'''
    summary = cached_run(
        cached_run.library.dats, container='zip', container_flags={'type': 'zip'}, cache_preload=CachePreload.FULL,
    )
    assert summary.files_written == summary.cache_preloaded == 1
    hashed = _hashed(monkeypatch)
    second = cached_run(cached_run.library.dats, source=cached_run.target, target=cached_run.target.parent / 'second')
    assert second.files_written == 1
    assert hashed == []


def test_full_preload_warms_renamed_ines_match_views(
    cached_run: Run, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Renaming a headered ROM warms its filename-dependent DAT views as well as its whole hash.'''
    (cached_run.library.roms / 'source.gb').unlink()
    data = get_test_data('240pee.nes').read_bytes()
    cached_run.library.write('source.nes', data)
    cached_run.configure(hashes=('sha1',))
    warm = cached_run.target.parent / 'warm'
    settings: dict[str, Any] = {'cache_preload': CachePreload.FULL, 'match_hashes': ('sha1',)}
    assert cached_run(DatSelection.NONE, target=warm, **settings).cache_preloaded == 1

    named = cached_run.library.dat('rename', {'Renamed': {'named.nes': data}})
    first = cached_run(named, source=warm, **settings)
    path, = cached_run.files()
    assert path.endswith('/named.nes')
    assert (first.files_written, first.cache_preloaded, first.cache_reused) == (1, 1, 1)
    assert (cached_run.target / path).read_bytes() == data

    from frit.core.rom.cache import LookupRequest
    from frit.frontend._common.rom_cache import LoadSettings, open_rom_cache

    written = cached_run.target / path
    settings_for_rom = LoadSettings(path=written, scanned=True, autopatch=True, raw_fallback=cached_run.config.raw_fallback)
    cache = open_rom_cache(cached_run.config.cache)
    assert cache is not None
    saved = cache.lookup(LookupRequest(
        path=written, selection_key=settings_for_rom.selection_key, content_key=settings_for_rom.content_key,
    ))
    assert saved.selection is not None
    rom = FORMAT_REGISTRY[saved.selection.format_id](written)
    view, = (view for view in rom.match_views if view.part == 'data')
    digest = hashlib.sha1(view.data.read(), usedforsecurity=False).hexdigest()
    assert any(value.view.startswith('match/data/') and value.algorithm == 'sha1' and value.value == digest for value in saved.hashes)

    hashed = _hashed(monkeypatch)
    second = cached_run(named, source=cached_run.target, target=cached_run.target.parent / 'repeat', **settings)
    assert second.files_written == 1
    assert hashed == []


def test_full_preload_reuses_match_views_for_archived_multifile_rom(
    cached_run: Run, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''An archived disc can be matched and repacked without hashing its track again.'''
    (cached_run.library.roms / 'source.gb').unlink()
    sheet = b'FILE "track.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
    track = b'?' * 2352
    cached_run.library.write('disc.cue', sheet)
    cached_run.library.write('track.bin', track)
    dat = cached_run.library.dat('disc', {'Disc': {'disc.cue': sheet, 'track.bin': track}})
    settings: dict[str, Any] = {'cache_preload': CachePreload.FULL, 'container': 'zip', 'container_flags': {'type': 'zip'}}
    first = cached_run(dat, **settings)
    archive, = cached_run.files()
    with ZipFile(cached_run.target / archive) as packed:
        assert set(packed.namelist()) == {'disc.cue', 'track.bin'}
    assert (first.files_written, first.cache_preloaded) == (1, 1)

    hashed = _hashed(monkeypatch)
    second = cached_run(dat, source=cached_run.target, target=cached_run.target.parent / 'repeat', **settings)
    assert second.files_written == 1
    assert hashed == []


def test_full_preload_scans_kept_primary_after_replacing_track(
    cached_run: Run, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Replacing a track must preload the ROM at its existing sheet.'''
    from frit.frontend._common import manage_cache

    (cached_run.library.roms / 'source.gb').unlink()
    cached_run.library.write('disc.cue', b'FILE "track.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
    cached_run.library.write('track.bin', b'?' * 2352)
    assert cached_run(DatSelection.NONE).files_written == 2
    sheet = next(cached_run.target.rglob('*.cue'))
    track = next(cached_run.target.rglob('*.bin'))
    track.write_bytes(b'!' * 4704)
    scanned: list[Path] = []
    original = manage_cache._scan_output

    def scan(path: Path, *args: Any) -> tuple[Any, ...]:
        scanned.append(path)
        return original(path, *args)

    monkeypatch.setattr(manage_cache, '_scan_output', scan)
    second = cached_run(DatSelection.NONE, overwrite=Overwrite.MISMATCH, cache_preload=CachePreload.FULL)
    assert (second.files_replaced, second.files_present, second.cache_preloaded, second.cache_reused) == (1, 1, 1, 1)
    assert scanned == [sheet]


def test_cancel_full_preload_keeps_writes(cached_run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Cancellation after publishing a file preserves its write summary.'''
    cancelling = False

    def cancel_on_preload(_frontend: ManageFrontend, _total: int) -> AbstractContextManager[None]:
        nonlocal cancelling
        cancelling = True
        return nullcontext()

    monkeypatch.setattr(Frontend, 'preloading', cancel_on_preload)
    summary = cached_run(DatSelection.NONE, cache_preload=CachePreload.FULL, cancelled=lambda: cancelling)
    assert summary.stopped is StopReason.CANCELLED
    assert summary.files_written == 1
    assert len(cached_run.files()) == 1


def test_repeated_run_uses_cache(cached_run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A repeated run with DATs MUST NOT hash the source again, and MUST select the same games.'''
    hashed = _hashed(monkeypatch)
    first = cached_run(cached_run.library.dats)
    assert hashed
    hashed.clear()
    second = cached_run(cached_run.library.dats, target=cached_run.target / 'second')
    assert hashed == []
    assert (second.files_written, second.data['skipped']) == (first.files_written, first.data['skipped'])


@pytest.mark.parametrize('shared', (False, True))
def test_clash_uses_cache(shared: bool, cached_run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The hashes that files with the same path are compared by MUST be taken from the cache.'''
    data = (cached_run.library.roms / 'source.gb').read_bytes()
    cached_run.library.write('sub/source.gb', data)
    cached_run.library.zip('pack.zip', {'source.gb': data})
    hashed = _hashed(monkeypatch)

    with ThreadPoolExecutor(1) as executor:
        for expected in (3, 0):
            summary = cached_run(DatSelection.NONE, executor=executor if shared else None, shared=shared)
            assert (summary.clashes, summary.errors) == ((), ())
            assert len(hashed) <= expected
            assert bool(hashed) is bool(expected)
            hashed.clear()


def test_clash_of_rom_that_does_not_load(cached_run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''If the ROM of a file cannot be loaded to use its hashes from the cache, the data of the file itself MUST be compared.'''
    cached_run.library.write('sub/source.gb', (cached_run.library.roms / 'source.gb').read_bytes())
    failed: list[object] = []
    load = write_module.load_source

    def fail(source: Any, **options: Any) -> Any:
        if not failed:
            failed.append(source)
            raise ValueError('Damaged')
        return load(source, **options)

    monkeypatch.setattr(write_module, 'load_source', fail)
    summary = cached_run(DatSelection.NONE)
    assert failed
    assert (summary.clashes, summary.errors) == ((), ())
    assert cached_run.files() == ['Nintendo Game Boy/source.gb']


def test_overwrite_mismatch_uses_cache(cached_run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Without DATs, comparing the source with the files in the target MUST only hash the target once the source is known.'''
    cached_run(DatSelection.NONE)
    assert cached_run(DatSelection.NONE, overwrite=Overwrite.MISMATCH).files_written == 0
    hashed = _hashed(monkeypatch)
    assert cached_run(DatSelection.NONE, overwrite=Overwrite.MISMATCH).files_written == 0
    assert hashed == []

    path = cached_run.library.roms / 'source.gb'
    wait_for_new_timestamp(path)
    path.write_bytes(path.read_bytes()[:-1] + b'\x01')
    assert cached_run(DatSelection.NONE, overwrite=Overwrite.MISMATCH).files_replaced == 1


@pytest.fixture
def package(run: Run) -> bytes:
    '''Add a DOSBox Pure package with an overlay, `pack.dosz` and `pack.dosc`, returning its data.'''
    run.library.zip('pack.dosc', {'SAVE.DAT': b'save'})
    data = run.library.zip('pack.dosz', {'GAME.EXE': b'game'}).read_bytes()
    run.library.dat('dos', {'Pack (USA)': {'Pack (USA).dosz': data}})
    return data


def _dos_files(run: Run) -> list[str]:
    return [name.removeprefix('dos/') for name in run.files() if name.startswith('dos/')]


@pytest.mark.parametrize(('options', 'expected'), (
    ({}, ['Pack (USA).dosc', 'Pack (USA).dosz']),
    ({'auxiliary_files': ('none',)}, ['Pack (USA).dosz']),
    ({'dir_game_subdir': GameSubdir.MULTI_AUX}, ['Pack (USA)/Pack (USA).dosc', 'Pack (USA)/Pack (USA).dosz']),
    ({'container': 'zip'}, ['Pack (USA).dosc', 'Pack (USA).zip']),
    ({'container': 'zip', 'dir_game_subdir': GameSubdir.MULTI_AUX}, ['Pack (USA)/Pack (USA).dosc', 'Pack (USA)/Pack (USA).zip']),
))
def test_auxiliary_files(options: dict[str, Any], expected: list[str], package: bytes, run: Run) -> None:
    '''The overlay of a package MUST be copied with the new name of the package, unless this is turned off.'''
    summary = run(run.library.dats, **options)
    count = int('auxiliary_files' not in options)

    assert _dos_files(run) == expected
    assert (summary.files_written, summary.auxiliary_written, summary.auxiliary_skipped) == (2, count, 0)
    assert summary.data['skipped'] == {'unmatched': 2 - count}
    assert run.frontend.warnings == []


def test_auxiliary_files_without_dats(package: bytes, run: Run) -> None:
    '''Without DATs, an overlay MUST be copied as a ROM of its own.'''
    summary = run(DatSelection.NONE)
    assert {'pack.dosc', 'pack.dosz'} <= {name.rpartition('/')[2] for name in run.files()}
    assert (summary.files_written, summary.auxiliary_written) == (3, 0)


@pytest.mark.parametrize(('autopatch', 'tokens', 'expected'), (
    (True, ('all',), []),
    (False, None, []),
    (False, ('autopatch',), ['game.ips', 'game.ips1']),
    (False, ('patch',), ['game.ips']),
    (False, ('all', '-ips1'), ['game.ips']),
))
def test_auxiliary_patches(autopatch: bool, tokens: tuple[str, ...] | None, expected: list[str], run: Run) -> None:
    '''Patches MUST only be copied if they are selected and were not applied, with their numbers and the new name of the ROM.'''
    data = (run.library.roms / 'source.gb').read_bytes()
    first, second = data[:-1] + b'?', data[:-1] + b'!'
    run.library.write('source.ips', IPSPatch.generate(BytesIO(data), BytesIO(first)))
    run.library.write('source.ips1', IPSPatch.generate(BytesIO(first), BytesIO(second)))
    run.library.dat('dat', {'Game': {'game.gb': second if autopatch else data}})
    summary = run(run.library.dats, autopatch=autopatch, auxiliary_files=tokens)

    assert run.files() == ['dat/game.gb', *(f'dat/{name}' for name in expected)]
    assert summary.auxiliary_written == len(expected)


@pytest.mark.parametrize('shared', (True, False))
def test_auxiliary_warnings(shared: bool, package: bytes, run: Run) -> None:
    '''Each warning about auxiliary files MUST be given once, and MUST be part of the summary.'''
    first = run.library.zip('other/pack.dosc', {'OTHER.DAT': b'other data'})
    other = run.library.zip('other/pack.dosz', {'OTHER.EXE': b'other'}).read_bytes()
    run.library.dat('dos', {'Pack': {'Pack.dosz': package}, 'Other': {'Pack.dosz2': other}})
    assert first.exists()
    with ThreadPoolExecutor(1) as executor:
        summary = run(run.library.dats, executor=executor if shared else None, shared=shared)

    assert _dos_files(run) == ['Pack.dosc', 'Pack.dosz', 'Pack.dosz2']
    warning, = run.frontend.warnings
    assert 'already needs the path' in warning
    assert summary.auxiliary_warnings == (warning,)
    assert (summary.auxiliary_written, summary.auxiliary_skipped, summary.clashes) == (1, 1, ())


def test_auxiliary_warning_while_writing(run: Run) -> None:
    '''Warnings that are only known while files are written MUST reach the frontend and its observer.'''
    given: list[str] = []

    class Observer(WriteObserver):
        def warn(self: Self, message: str, /) -> None:
            given.append(message)

        def error(self: Self, path: Path, error: str, /) -> None:
            given.append(error)

    observer = manage._Observer(run.frontend, Observer())
    observer.warn('warning')
    observer.error(run.target, 'error')
    manage._Observer(run.frontend, None).warn('other')

    assert (given, run.frontend.warnings) == (['warning', 'error'], ['warning', 'other'])


@pytest.mark.parametrize('tokens', ((), ('',), ('none', 'dosc'), ('-all',), ('+dosc', 'ips'), ('a/b',)))
def test_auxiliary_usage_errors(tokens: tuple[str, ...], run: Run) -> None:
    '''A selection of auxiliary files that is not valid MUST be an error before anything is read.'''
    options = ManageOptions(source=run.library.roms, target=run.target, auxiliary_files=tokens)
    with pytest.raises(ManageUsageError, match='auxiliary.files: '):
        check_options(options, config=run.config)
    with pytest.raises(ManageUsageError):
        run(auxiliary_files=tokens)
    assert not run.target.exists()


def test_hashes_of_full_dump_use_cache(cached_run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The hashes of the full dump of a trimmed ROM MUST be taken from the cache, if they are needed to compare it.'''
    used = synthetic_gba_rom(0x4000) + b'\x5a' * 0x4000
    full = used.ljust(0x20000, b'\xff')
    cached_run.library.write('trimmed.gba', used)
    cached_run.library.dat('dat', {'Advance': {'advance.gba': full}})
    source = cached_run.library.select().games[0].files[0].sources[0]
    assert source.part is not None
    options = write_module.WriteOptions(
        source=cached_run.library.roms, target=cached_run.target, overwrite=Overwrite.NEVER, reflink=Reflink.NEVER, space_check=True,
        skip_patch_formats=(), skip_container_formats=(), patch_limits=cached_run.config.limits.patch.to_patch_limits(),
        cache=cached_run.config.cache,
    )
    hashed = _hashed(monkeypatch)

    assert write_module.hash_source(source, options) == {'sha256': hashlib.sha256(full).hexdigest()}
    assert hashed
    hashed.clear()
    assert write_module.hash_source(source, options) == {'sha256': hashlib.sha256(full).hexdigest()}
    assert hashed == []


@pytest.mark.parametrize('untrim', (True, False))
@pytest.mark.parametrize('shared', (False, True))
def test_untrim(shared: bool, untrim: bool, cached_run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Trimmed ROMs MUST be written as selected, also with a cache, and a second run MUST find them. Only full dumps match the DAT.'''
    run = cached_run
    used = synthetic_gba_rom(0x4000) + b'\x5a' * 0x4000
    full = used.ljust(0x20000, b'\xff')
    run.library.write('trimmed.gba', used)
    run.library.dat('dat', {'Advance': {'advance.gba': full}})

    with ThreadPoolExecutor(1) as executor:
        for present in (0, 1):
            summary = run(run.library.dats, untrim=untrim, overwrite=Overwrite.MISMATCH, executor=executor, shared=shared)
            assert (summary.files_written, summary.files_present, summary.errors) == (1 - present, present, ())
            assert (summary.files_untrimmed, summary.files_kept_trimmed) == (int(untrim), int(not untrim))
    assert {name: (run.target / name).read_bytes() for name in run.files()} == {'dat/advance.gba': full if untrim else used}

    # Without the padding search, as in other tools, only the full dump is recognized.
    monkeypatch.setattr(cast('Any', FORMAT_REGISTRY['nintendo-gameboy-advance']), 'padding_candidates', lambda _: ())
    again = run_manage(
        ManageOptions(source=run.target, target=run.target.parent / 'again', dats=(run.library.dats,)), config=run.config,
    )
    assert again.files_written == int(untrim)


@pytest.mark.parametrize('compressed', (False, True))
@pytest.mark.parametrize('untrim', (True, False))
def test_footer_without_dats(untrim: bool, compressed: bool, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The full dump of a file with the footer of Rom Weaver MUST be written without a DAT, and reported as not verified.'''
    small_3ds_cartridges(monkeypatch, 0x80000)
    used = synthetic_cci(0x80000)
    full = used.ljust(0x80000, b'\xff')
    stored = used + Footer(padding_byte=0xff, removed=len(full) - len(used)).to_bytes()
    (run.library.roms / 'source.gb').unlink()
    path = run.library.write('rom.cci', stored)
    if compressed:
        path.unlink()
        path = write_zcci(path.with_suffix('.zcci'), stored)

    for present in (0, 1):
        summary = run(DatSelection.NONE, untrim=untrim, overwrite=Overwrite.MISMATCH)
        assert (summary.files_written, summary.files_present, summary.errors) == (1 - present, present, ())
        assert (summary.files_untrimmed, summary.files_unverified, summary.files_kept_trimmed) == (int(untrim), int(untrim), int(not untrim))

    name, = run.files()
    written = run.target / name
    assert written.suffix == path.suffix
    if untrim:
        cls = cast('type[Any]', FORMAT_REGISTRY['nintendo-3ds-zcci' if compressed else 'nintendo-3ds-cci'])
        assert [fmt for fmt, _ in FORMAT_REGISTRY.detect_format(written)] == [cls]
        assert cls(written)['data'].read() == full
    else:
        assert written.read_bytes() == path.read_bytes()


@pytest.mark.parametrize(('convert', 'untrim', 'expected'), (
    ({'gba': 'gba-rwt'}, True, {'nintendo-gameboy-advance': 'nintendo-gameboy-advance-rom-weaver-trimmed'}),
    ({'gba-rwt': 'nds'}, True, None),
    ({'nintendo-3ds-cci': 'nintendo-3ds-zcci-rwt'}, True, {'nintendo-3ds-cci': ZCCI_RWT, CCI_RWT: ZCCI_RWT}),
    ({'nintendo-3ds-cci': 'nintendo-3ds-zcci-rwt'}, False, {'nintendo-3ds-cci': ZCCI_RWT, CCI_RWT: ZCCI_RWT}),
    ({'nintendo-3ds-cci': 'nintendo-3ds-zcci'}, True, {'nintendo-3ds-cci': 'nintendo-3ds-zcci', CCI_RWT: 'nintendo-3ds-zcci'}),
    ({'nintendo-3ds-cci': 'nintendo-3ds-zcci'}, False, {'nintendo-3ds-cci': 'nintendo-3ds-zcci', CCI_RWT: ZCCI_RWT}),
    ({'nintendo-3ds-cci-rwt': 'nintendo-3ds-cci'}, False, {CCI_RWT: 'nintendo-3ds-cci'}),
    (
        {'nintendo-3ds-cci': 'nintendo-3ds-zcci', 'nintendo-3ds-cci-rwt': 'nintendo-3ds-cci'}, True,
        {'nintendo-3ds-cci': 'nintendo-3ds-zcci', CCI_RWT: 'nintendo-3ds-cci'},
    ),
))
def test_footer_conversions(convert: dict[str, str], untrim: bool, expected: dict[str, str] | None, tmp_path: Path) -> None:
    '''A conversion MUST also apply to files with the footer of Rom Weaver, unless they have one of their own or would lose the footer.'''
    options = ManageOptions(source=tmp_path, target=tmp_path / 'target', convert=convert, untrim=untrim)
    if expected is None:
        with pytest.raises(ManageUsageError, match='is not supported'):
            _conversions(options)
    else:
        assert _conversions(options) == expected


def test_untrim_without_dats(run: Run) -> None:
    '''Without a DAT, nothing shows that a ROM is trimmed, so it MUST be copied as it is.'''
    data = synthetic_gba_rom(0x4000)
    run.library.write('trimmed.gba', data)
    summary = run(DatSelection.NONE)

    assert (summary.files_untrimmed, summary.files_kept_trimmed) == (0, 0)
    assert data in {(run.target / name).read_bytes() for name in run.files()}


@pytest.mark.parametrize('stored', ('full', 'trimmed', 'footer', 'unpadded'))
@pytest.mark.parametrize('untrim', (True, False))
def test_trimming(untrim: bool, stored: str, run: Run) -> None:
    '''Converting to a format of Rom Weaver MUST trim each ROM that can be, and a second run MUST find every file in place.'''
    used = synthetic_gba_rom(0x4000)
    full = used.ljust(0x10000, b'\xff')
    trimmed = used + Footer(padding_byte=0xff, removed=len(full) - len(used)).to_bytes()
    unpadded = full[:-1] + b'\x01'
    data = {'full': full, 'trimmed': used, 'footer': trimmed, 'unpadded': unpadded}[stored]
    (run.library.roms / 'source.gb').unlink()
    run.library.write('rom.gba', data)
    run.library.dat('dat', {'Game': {'advance.gba': unpadded if stored == 'unpadded' else full}})

    for present in (0, 1):
        summary = run(run.library.dats, untrim=untrim, convert={'gba': 'gba-rwt'})
        assert (summary.files_written, summary.files_present, summary.errors) == (1 - present, present, ())
        assert summary.files_untrimmed == 0
        assert summary.files_kept_trimmed == int(stored in {'trimmed', 'footer'})

    name, = run.files()
    assert (run.target / name).read_bytes() == (unpadded if stored == 'unpadded' else trimmed)


@pytest.mark.parametrize('stored', ('full', 'trimmed', 'footer'))
def test_trimming_compressed(stored: str, run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A ZCCI MUST be trimmed inside of its compression, using the full dump if it has no footer.'''
    small_3ds_cartridges(monkeypatch, 0x80000)
    used = synthetic_cci(0x80000)
    full = used.ljust(0x80000, b'\xff')
    trimmed = used + Footer(padding_byte=0xff, removed=len(full) - len(used)).to_bytes()
    (run.library.roms / 'source.gb').unlink()
    write_zcci(run.library.roms / 'rom.zcci', {'full': full, 'trimmed': used, 'footer': trimmed}[stored])
    run.library.dat('dat', {'Game': {'game.cci': full}})

    summary = run(run.library.dats, convert={'nintendo-3ds-zcci': 'nintendo-3ds-zcci-rwt'})
    assert (summary.files_written, summary.errors) == (1, ())
    name, = run.files()
    rom = cast('type[Any]', FORMAT_REGISTRY[ZCCI_RWT])(run.target / name)
    assert rom['uncompressed'].read() == trimmed


@pytest.mark.parametrize(('name', 'required'), (('240pee.nes', True), ('synthetic-ds-supercard.nds', False)))
@pytest.mark.parametrize('mode', tuple(HeaderStripMode))
@pytest.mark.parametrize('archived', (False, True))
def test_header_policy(
    name: str, required: bool, mode: HeaderStripMode, archived: bool, tmp_path: Path, get_test_data: Callable[[str], Path],
) -> None:
    '''Headers MUST be written according to the mode, including when a whole source archive could be reused.'''
    run = Run(tmp_path)
    stored = get_test_data(name).read_bytes()
    path = run.library.write(name, stored)
    (fmt, _), *_ = FORMAT_REGISTRY.detect_format(path)
    rom = fmt(path)
    bare = rom['data'].read()
    assert bare != stored
    assert fmt.META.header_required is required
    del rom
    dat = run.library.dat('headerless', {'Game': {name: bare}})
    archive = None
    options: dict[str, Any] = {'strip_headers': mode, 'overwrite': Overwrite.MISMATCH}
    if archived:
        path.unlink()
        archive = run.library.zip('Game.zip', {name: stored})
        options.update(container='zip', container_flags={'type': 'zip'}, copy_containers=CopyContainers.ALWAYS)
    stripped = mode is HeaderStripMode.ALWAYS or (mode is HeaderStripMode.SAFE and not required)
    summary = run(dat, **options)
    assert (summary.files_header_stripped, summary.files_header_kept) == (int(stripped), int(not stripped))
    target = run.target / 'headerless' / ('Game.zip' if archived else name)
    if archive is None:
        assert target.read_bytes() == (bare if stripped else stored)
    else:
        with ZipFile(target) as output:
            assert output.read(name) == (bare if stripped else stored)
        assert (target.read_bytes() != archive.read_bytes()) is stripped
    again = run(dat, **options)
    assert (again.files_present, again.files_written) == (1, 0)


def test_header_source_preference(tmp_path: Path, get_test_data: Callable[[str], Path]) -> None:
    '''An exact copy MUST beat an archive copy that only matches after stripping, even in never mode.'''
    run = Run(tmp_path)
    name = 'game.nes'
    stored = get_test_data('240pee.nes').read_bytes()
    bare = stored[16:]
    run.library.zip('Game.zip', {name: stored})
    run.library.write('standalone.bin', bare)
    dat = run.library.dat('headerless', {'Game': {name: bare}})
    summary = run(dat, strip_headers=HeaderStripMode.NEVER, container='zip', copy_containers=CopyContainers.ALWAYS)
    assert (summary.files_header_stripped, summary.files_header_kept) == (0, 0)
    with ZipFile(run.target / 'headerless' / 'Game.zip') as output:
        assert output.read(name) == bare


@pytest.mark.parametrize('mode', (HeaderStripMode.ALWAYS, HeaderStripMode.NEVER))
def test_patched_header(mode: HeaderStripMode, tmp_path: Path, get_test_data: Callable[[str], Path]) -> None:
    '''A header-derived source MUST keep the patch for both stripped and kept output.'''
    run = Run(tmp_path)
    stored = get_test_data('240pee.nes').read_bytes()
    patched = stored[:-1] + bytes([stored[-1] ^ 1])
    run.library.write('source.nes', stored)
    run.library.write('source.ips', IPSPatch.generate(BytesIO(stored), BytesIO(patched)))
    dat = run.library.dat('headerless', {'Game': {'game.nes': patched[16:]}})
    summary = run(dat, strip_headers=mode)
    assert not summary.errors
    assert (run.target / 'headerless' / 'game.nes').read_bytes() == (patched[16:] if mode is HeaderStripMode.ALWAYS else patched)


def test_headerless_conversion(tmp_path: Path, get_test_data: Callable[[str], Path]) -> None:
    '''Converting a SuperCard ROM to its headerless format MUST consume the stripped bytes.'''
    run = Run(tmp_path)
    source = run.library.write('source.nds', get_test_data('synthetic-ds-supercard.nds').read_bytes())
    (fmt, _), *_ = FORMAT_REGISTRY.detect_format(source)
    bare = fmt(source)['data'].read()
    dat = run.library.dat('headerless', {'Game': {'game.nds': bare}})
    summary = run(dat, convert={'nintendo-ds-decrypted-supercard': 'nintendo-ds-decrypted'})
    assert not summary.errors
    assert summary.files_header_stripped == 1
    file, = run.files()
    assert (run.target / file).read_bytes() == bare


@pytest.mark.parametrize('patched', (False, True))
@pytest.mark.parametrize('mode', tuple(HeaderStripMode))
def test_headerless_conversion_undetectable(mode: HeaderStripMode, patched: bool, tmp_path: Path) -> None:
    '''Headerless data that is not recognizable by itself MUST still be converted, with any patches applied.'''
    run = Run(tmp_path)
    bare = bytes(range(256)) * 64
    stored = bytes(512) + bare
    source = run.library.write('source.pce', stored)
    assert [fmt.META.id for fmt, _ in FORMAT_REGISTRY.detect_format(source)] == ['nec-pc-engine-copier']
    assert not FORMAT_REGISTRY.detect_format(
        run.library.write('bare.bin', bare), formats=('nec-pc-engine-raw',), ignore_extensions=True,
    )
    (run.library.roms / 'bare.bin').unlink()

    if patched:
        bare = bare[:-1] + b'\0'
        run.library.write('source.ips', IPSPatch.generate(BytesIO(stored), BytesIO(stored[:-1] + b'\0')))

    dat = run.library.dat('headerless', {'Game': {'game.pce': bare}})
    summary = run(dat, strip_headers=mode, convert={'nec-pc-engine-copier': 'nec-pc-engine-raw'})
    assert not summary.errors
    file, = run.files()
    assert (run.target / file).read_bytes() == bare


def test_kept_header_reflink_and_preload(
    cached_run: Run, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''A kept header MUST be eligible for a reflink and preload the digest of the stored bytes.'''
    from frit.core.rom.cache import LookupRequest
    from frit.frontend._common.rom_cache import LoadSettings, open_rom_cache

    stored = get_test_data('240pee.nes').read_bytes()
    source = cached_run.library.write('source.nes', stored)
    dat = cached_run.library.dat('headerless', {'Game': {'game.nes': stored[16:]}})
    reflinked: list[Path] = []

    def clone(original: Path, target: Path, /) -> None:
        reflinked.append(original)
        copyfile(original, target)

    monkeypatch.setattr(write_module, 'reflink_file', clone)
    summary = cached_run(dat, reflink=Reflink.ALWAYS, cache_preload=CachePreload.FULL)
    assert (summary.files_header_kept, summary.cache_preloaded) == (1, 1)
    assert reflinked == [source]

    target = cached_run.target / 'headerless' / 'game.nes'
    cache = open_rom_cache(cached_run.config.cache)
    assert cache is not None
    settings = LoadSettings(path=target, scanned=True, autopatch=True, raw_fallback=cached_run.config.raw_fallback)
    found = cache.lookup(LookupRequest(path=target, selection_key=settings.selection_key, content_key=settings.content_key))
    assert {value.value for value in found.hashes if value.view == 'rom' and value.algorithm == 'sha1'} == {
        hashlib.sha1(stored, usedforsecurity=False).hexdigest(),
    }
