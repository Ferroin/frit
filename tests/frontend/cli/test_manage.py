# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the manage command.'''

import json

from typing import TYPE_CHECKING, cast
lazy import errno
lazy import shutil

lazy from io import BytesIO
lazy from pathlib import Path
lazy from zipfile import ZipFile

import pytest
import rich_click as click
import yaml

lazy from click.testing import CliRunner

from tests.helpers import requires_native
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.file.container.zip import Zip
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROM
lazy from frit.core.util import ReflinkUnsupported
lazy from frit.frontend._common import write
lazy from frit.frontend.cli import manage as manage_module
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus
lazy from tests.frontend.cli.helpers import log_messages
lazy from tests.frontend.rom_library import Library
lazy from tests.helpers import synthetic_gb_rom, synthetic_gba_rom, write_dreamcast_sheet

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any


@pytest.fixture
def library(tmp_path: Path, config_home: Path) -> Library:
    '''A library whose DATs are at the configured path.'''
    library = Library(tmp_path)
    text = f'version: 1\ndats: {json.dumps(str(library.dats))}\nconcurrency:\n  workers: 0\n'
    (config_home / 'config.yaml').write_text(text, encoding='utf-8')
    return library


@pytest.fixture
def target(tmp_path: Path) -> Path:
    return tmp_path / 'target'


def _invoke(library: Library, target: Path, *args: str, status: ExitStatus | None = None, output_format: str = 'json') -> Any:
    '''Run the command, checking its exit status, and return the result.'''
    result = CliRunner().invoke(CLI, ('--output-format', output_format, 'manage', *args, str(library.roms), str(target)))
    assert result.exit_code == (ExitStatus.SUCCESS if status is None else status), result.output
    return result


def _manage(library: Library, target: Path, *args: str, status: ExitStatus | None = None) -> dict[str, Any]:
    '''Run the command and return the fields of the summary that are neither 0, None, nor empty.'''
    data = json.loads(_invoke(library, target, *args, status=status).stdout)
    return {name: value for name, value in data.items() if value}


def _files(target: Path) -> dict[str, bytes]:
    return {path.relative_to(target).as_posix(): path.read_bytes() for path in target.rglob('*') if path.is_file()}


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)))
def test_with_dats(workers: int, library: Library, target: Path, config_home: Path) -> None:
    '''CUJ 1: games MUST be written under every DAT that lists them, and a second run MUST write nothing.'''
    config = config_home / 'config.yaml'
    config.write_text(config.read_text(encoding='utf-8').replace('workers: 0', f'workers: {workers}'), encoding='utf-8')
    library.dat('One', {'A': {'a.gb': b'a'}, 'Partial': {'b.gb': b'b', 'gone': b'gone'}})
    library.dat('Two', {'A (World)': {'a (World).gb': b'a'}, 'C': {'c1': b'c1', 'c2': b'c2'}})
    library.write('x.gb', b'a')
    library.write('b', b'b')
    library.zip('c.zip', {'1': b'c1', '2': b'c2', 'readme': b'?'})
    skipped = {'incomplete': 1, 'unmatched': 1}
    incomplete = [{'group': 'One', 'name': 'Partial', 'missing': ['gone']}]

    assert _manage(library, target) == {'games_written': 3, 'files_written': 4, 'skipped': skipped, 'incomplete': incomplete}
    expected = {'One/a.gb': b'a', 'Two/a (World).gb': b'a', 'Two/C/c1': b'c1', 'Two/C/c2': b'c2'}
    assert _files(target) == expected
    assert _manage(library, target) == {'files_present': 4, 'skipped': skipped, 'incomplete': incomplete}
    assert _files(target) == expected


def test_without_dats(library: Library, target: Path) -> None:
    '''CUJ 2: ROMs MUST be written under their platform with their source names, and other files MUST be counted.'''
    data = synthetic_gb_rom(0)
    library.write('sub/My ROM.gb', data)
    library.write('notes', b'?')

    assert _manage(library, target, '--dat', 'none') == {
        'games_written': 1, 'files_written': 1, 'cache_preloaded': 1, 'cache_reused': 1, 'skipped': {'unrecognized': 1},
    }
    assert _files(target) == {'Nintendo Game Boy/My ROM.gb': data}


def test_cache_preload_override(library: Library, target: Path) -> None:
    '''The CLI override accepts case-insensitive mode names.'''
    library.write('game.gb', synthetic_gb_rom(0))
    summary = _manage(library, target, '--dat', 'none', '--cache-preload', 'NONE')
    assert summary == {'games_written': 1, 'files_written': 1}


def test_several_sources(library: Library, target: Path, get_test_data: Callable[[str], Path]) -> None:
    '''CUJ 3: a game MUST be put together from an archive and a disk, and MUST be incomplete without the disk.'''
    sha1 = bytes.fromhex('6c96e06d b071f85d a8bb601b e46c1e67 974a65c5').hex()
    library.dat('MAME', {'game': {'rom.1': b'1', 'rom.2': b'2', 'disk': sha1}})
    library.zip('game.zip', {'rom.1': b'1', 'rom.2': b'2'})

    summary = _manage(library, target)
    assert summary == {'skipped': {'incomplete': 2}, 'incomplete': [{'group': 'MAME', 'name': 'game', 'missing': ['disk']}]}
    assert _files(target) == {}

    disk = library.roms / 'chds' / 'x.chd'
    disk.parent.mkdir()
    shutil.copyfile(get_test_data('chd-raw.chd'), disk)
    assert _manage(library, target) == {'games_written': 1, 'files_written': 3, 'header_only_disks': 1, 'cache_preloaded': 1, 'cache_reused': 1}
    assert _files(target) == {'MAME/game/rom.1': b'1', 'MAME/game/rom.2': b'2', 'MAME/game/disk.chd': disk.read_bytes()}


def test_disc_image(library: Library, target: Path, get_test_data: Callable[[str], Path]) -> None:
    '''CUJ 4: a CHD whose tracks match MUST be written whole with the name of the game, without checking the sheet.'''
    chd = library.roms / 'image.chd'
    shutil.copyfile(get_test_data('dreamcast-synthetic.chd'), chd)
    views = [view for view in cast('Callable[[Path], ROM]', FORMAT_REGISTRY['sega-dreamcast-chd'])(chd).match_views if view.derivations]
    tracks = {f'Game (Track {index}).bin': view.data.read() for index, view in enumerate(views, 1)}
    library.dat('Redump', {'Game': {**tracks, 'Game.cue': b'sheet'}})

    assert _manage(library, target) == {'games_written': 1, 'files_written': 1, 'cache_preloaded': 1, 'cache_reused': 1}
    assert _files(target) == {'Redump/Game.chd': chd.read_bytes()}


def test_clash(library: Library, target: Path) -> None:
    '''CUJ 5: the game that comes first MUST be written, and the other MUST be skipped with a warning.'''
    library.dat('DAT', {'First': {'game.gb': b'1'}, 'Second': {'GAME.gb': b'2'}})
    library.write('1', b'1')
    library.write('2', b'2')
    result = _invoke(library, target)
    summary = json.loads(result.stdout)

    assert _files(target) == {'DAT/game.gb': b'1'}
    assert summary['skipped'] == {'clash': 1}
    assert summary['clashes'] == [
        {'path': 'DAT/GAME.gb', 'games': [{'group': 'DAT', 'name': 'First'}, {'group': 'DAT', 'name': 'Second'}]},
    ]
    assert log_messages(result.stderr) == [
        ('WARNING', "Skipping 'Second' of 'DAT': 'First' of 'DAT' already needs the path 'DAT/GAME.gb' for other data"),
    ]


def test_mismatch(library: Library, target: Path) -> None:
    '''CUJ 6: only the file that was damaged MUST be replaced.'''
    library.dat('DAT', {'A': {'a': b'aa'}, 'B': {'b': b'bb', 'c': b'cc'}})
    for name in ('aa', 'bb', 'cc'):
        library.write(name, name.encode())
    _manage(library, target)
    (target / 'DAT' / 'B' / 'b').write_bytes(b'??')

    assert _manage(library, target) == {'files_present': 3}
    assert _manage(library, target, '--overwrite', 'MISMATCH') == {'games_written': 1, 'files_replaced': 1, 'files_present': 2}
    assert _files(target) == {'DAT/a': b'aa', 'DAT/B/b': b'bb', 'DAT/B/c': b'cc'}
    assert _manage(library, target, '--overwrite', 'always') == {'games_written': 2, 'files_replaced': 3}


def test_partial_failure(library: Library, target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The status MUST tell that files could not be written, or that the disk is full, with the summary still printed.'''
    library.dat('DAT', {'A': {'a': b'a'}, 'B': {'b': b'b'}})
    library.write('a', b'a')
    library.write('b', b'b')
    (target / 'DAT' / 'a').mkdir(parents=True)
    result = _invoke(library, target, status=ExitStatus.PARTIAL_FAILURE)

    summary = json.loads(result.stdout)
    assert summary['errors'] == [{'path': str(target / 'DAT' / 'a'), 'error': 'There is a directory with the name of the file'}]
    assert summary['files_written'] == 1
    assert f'Failed to write {target / "DAT" / "a"}: There is a directory' in result.stderr

    def full(*_: object) -> None:
        raise OSError(errno.ENOSPC, 'No space')

    shutil.rmtree(target)
    monkeypatch.setattr(write, 'copy_file_data', full)
    summary = _manage(library, target, '--reflink', 'never', status=ExitStatus.PARTIAL_FAILURE)
    assert (summary['stopped'], summary['files_not_attempted']) == ('disk-full', 1)


def test_unreadable_source(library: Library, target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A file in the source that cannot be scanned MUST give the status for a partial failure, while other files are written.'''
    library.dat('DAT', {'A': {'a': b'a'}})
    library.write('a', b'a')
    broken = library.write('broken', b'b')
    match = DatabaseCollection.match_subject_filtered

    def one(self: DatabaseCollection, subject: Any, /, **kwargs: Any) -> Any:
        if subject.rom.path == broken:
            raise OSError('unreadable')
        return match(self, subject, **kwargs)

    def batch(*_: object, **__: object) -> None:
        raise OSError('unreadable')

    monkeypatch.setattr(DatabaseCollection, 'match_subject_filtered', one)
    monkeypatch.setattr(DatabaseCollection, 'match_subjects_filtered', batch)
    summary = _manage(library, target, status=ExitStatus.PARTIAL_FAILURE)

    assert summary == {'games_written': 1, 'files_written': 1, 'errors': [{'path': str(broken), 'error': 'unreadable'}]}
    assert _files(target) == {'DAT/a': b'a'}


@pytest.mark.parametrize(('args', 'message'), (
    (('--dat', 'none', '--dat', 'default'), 'none cannot be combined'),
    (('--dat', 'none', '--db', 'nointro'), '--dat and --db cannot be used together'),
    (('--dir-mirror', '--dir-dat-mirror'), '--dir-mirror and --dir-dat-mirror cannot be used together'),
    (('--dir-letter-count', '2'), '--dir-letter-count cannot be used without --dir-letter'),
    (('--dat', 'none', '--dir-dat-mirror'), '--dir-dat-mirror cannot be used without a DAT'),
    (('--dat', 'none', '--dir-dat-description'), '--dir-dat-description cannot be used without a DAT'),
    (('--dat', 'none', '--dir-dat-description', '--no-device'), '--dir-dat-description, --no-device cannot be used without a DAT'),
    (('--dat', 'none', '--no-device', '--filter-category-regex', 'x'), '--filter-category-regex, --no-device cannot be used without a DAT'),
))
def test_bad_arguments(args: tuple[str, ...], message: str, library: Library, target: Path) -> None:
    '''Options that contradict each other MUST be refused.'''
    assert message in _invoke(library, target, *args, status=ExitStatus.BAD_ARGUMENTS).stderr
    assert not target.exists()


def test_bad_directories(library: Library, target: Path) -> None:
    '''Directories that overlap, a source that does not exist, and a target that is a file MUST be refused.'''
    assert 'inside it' in _invoke(library, library.roms / 'sub', status=ExitStatus.BAD_ARGUMENTS).stderr
    target.touch()

    for source, name in ((library.roms, 'TARGET'), (library.roms / 'missing', 'SOURCE')):
        result = CliRunner().invoke(CLI, ('manage', str(source), str(target)))
        assert result.exit_code == 2
        assert f"Invalid value for '{name}'" in result.stderr


def test_bad_dat(library: Library, target: Path) -> None:
    '''DATs that do not exist MUST be an error, for the configured path and for databases alike.'''
    assert 'No DATs found' in _invoke(library, target, status=ExitStatus.BAD_DAT).stderr
    assert 'no-such' in _invoke(library, target, '--db', 'no-such', status=ExitStatus.BAD_DAT).stderr
    assert not target.exists()


def test_damaged_dat(library: Library, target: Path) -> None:
    '''A DAT of which only the header can be read MUST be an error with the DATs, and not with the files in the source.'''
    library.write('a', b'a')
    dat = library.dat('DAT', {'A': {'a': b'a'}})
    dat.write_text(dat.read_text().replace('</datafile>', '<game name="cut">'))
    result = _invoke(library, target, status=ExitStatus.BAD_DAT)

    assert f'{dat.name}: Invalid XML' in result.stderr.replace('\n', '')
    assert 'Failed to process' not in result.stderr
    assert not target.exists()


def test_options(library: Library, target: Path) -> None:
    '''Each option MUST reach the run.'''
    library.dat('DAT', {'A: 1': {'ab: 1': b'a'}, 'B': {'b': b'b'}})
    library.write('a', b'a')
    library.write('b', b'b')

    args = ('--portable-names', '--no-dir-dat-name', '--no-space-check', '--no-autopatch', '--match-hashes', 'sha1')
    assert _manage(library, target, *args, '-x', '^A')['games_written'] == 1
    assert set(_files(target)) == {'ab_ 1'}

    for number, formats in enumerate(('none', 'unknown-raw')):
        summary = _manage(library, target / str(number), '--dat', 'none', '--raw-fallback', '--exclude-rom-formats', formats)
        assert summary.get('skipped') == ({'unrecognized': 2} if formats == 'unknown-raw' else None)


@pytest.mark.parametrize(('args', 'tried'), (((), True), (('--reflink', 'never'), False), (('--reflink', 'ALWAYS'), True)))
def test_reflink(args: tuple[str, ...], tried: bool, library: Library, target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The option for reflinks MUST reach the run.'''
    calls: list[str] = []

    def unsupported(source: Path, _target: Path) -> None:
        calls.append(source.name)
        raise ReflinkUnsupported(errno.EOPNOTSUPP, 'Not supported')

    monkeypatch.setattr(write, 'reflink_file', unsupported)
    library.dat('DAT', {'A': {'a': b'1'}})
    library.write('1', b'1')

    if 'ALWAYS' in args:
        summary = _manage(library, target, *args, status=ExitStatus.PARTIAL_FAILURE)
        assert summary['errors'] == [{'path': str(target / 'DAT' / 'a'), 'error': 'A reflink is not possible: Not supported'}]
    else:
        assert _manage(library, target, *args) == {'games_written': 1, 'files_written': 1}

    assert calls == (['1'] if tried else [])


@pytest.mark.parametrize(('args', 'expected'), (
    ((), 'DAT/a.b'),
    (('--dir-mirror',), 'in/DAT/a.b'),
    (('--dir-dat-mirror',), 'dats/DAT/a.b'),
    (('--no-dir-dat-name',), 'a.b'),
    (('--dir-dat-description',), 'DAT/About/a.b'),
    (('--dir-letter',), 'DAT/A/a.b'),
    (('--dir-letter', '--dir-letter-count', '3'), 'DAT/AAA/a.b'),
    (('--dir-game-subdir', 'never'), 'DAT/a.b'),
    (('--dir-game-subdir', 'ALWAYS'), 'DAT/Game/a.b'),
    (
        ('--dir-mirror', '--dir-dat-name', '--dir-dat-description', '--dir-letter', '--dir-letter-count', '2', '--dir-game-subdir', 'always'),
        'in/DAT/About/GA/Game/a.b',
    ),
))
def test_folders(args: tuple[str, ...], expected: str, library: Library, target: Path) -> None:
    '''Each option for folders MUST reach the run.'''
    library.dat('dats/DAT', {'Game': {'a.b': b'a'}}, description='About')
    library.write('in/a', b'a')
    _manage(library, target, *args)
    assert set(_files(target)) == {expected}


@pytest.mark.parametrize('args', (('--dir-letter', '--dir-letter-count', '0'), ('--dir-game-subdir', 'some')))
def test_bad_folders(args: tuple[str, ...], library: Library, target: Path) -> None:
    '''Values that are not valid by themselves MUST be refused.'''
    result = CliRunner().invoke(CLI, ('manage', *args, str(library.roms), str(target)))
    assert result.exit_code == 2
    assert f"Invalid value for '{args[-2]}'" in result.stderr


def test_template(library: Library, target: Path) -> None:
    '''The template MUST select the folders, and one that is not valid MUST be a usage error.'''
    library.write('1', b'1')
    library.dat('dat', {'G (USA, Europe)': {'g': b'1'}})
    assert _manage(library, target, '--dir-template', '{region}')['games_written'] == 1
    assert _files(target) == {'EUR/g': b'1', 'USA/g': b'1'}
    _manage(library, target, '--dir-template', 'x', '--dir-dat-name')
    assert 'x/dat/g' in _files(target)

    result = _invoke(library, target, '--dir-template', '{genre}', status=ExitStatus.BAD_ARGUMENTS)
    assert '--dir-template: unknown token {genre}' in ' '.join(result.output.split())


def test_raw_fallback(library: Library, target: Path) -> None:
    '''Unrecognized files MUST only be written without a DAT if the option is given.'''
    library.write('file', b'?')
    assert _manage(library, target, '--dat', 'none') == {'skipped': {'unrecognized': 1}}
    assert _manage(library, target, '--dat', 'none', '--raw-fallback') == {'games_written': 1, 'files_written': 1}
    assert set(_files(target)) == {'Unknown/file'}


@pytest.mark.parametrize('output_format', ('human', 'yaml', 'json', 'json-terse', 'shell'))
def test_summary_formats(output_format: str, library: Library, target: Path) -> None:
    '''The summary MUST be printed in every output format, with nothing else on stdout.'''
    library.dat('DAT', {'A': {'a': b'1'}, 'B': {'A': b'2'}, 'C': {'c': b'3', 'gone': b'4'}})
    for name in '123':
        library.write(name, name.encode())
    text = _invoke(library, target, output_format=output_format).stdout

    if output_format in {'human', 'shell'}:
        assert 'games_written' in text
        assert 'gone' in text
        return

    summary = yaml.safe_load(text) if output_format == 'yaml' else json.loads(text)
    assert summary == {
        'cache_preloaded': 0, 'cache_reused': 0,
        'games_written': 1, 'files_written': 1, 'files_replaced': 0, 'files_present': 0, 'files_not_attempted': 0,
        'files_untrimmed': 0, 'files_kept_trimmed': 0, 'files_header_stripped': 0, 'files_header_kept': 0, 'files_unverified': 0,
        'auxiliary_written': 0, 'auxiliary_replaced': 0, 'auxiliary_present': 0, 'auxiliary_not_attempted': 0, 'auxiliary_skipped': 0,
        'auxiliary_warnings': [],
        'skipped': {'clash': 1, 'incomplete': 1}, 'incomplete': [{'group': 'DAT', 'name': 'C', 'missing': ['gone']}],
        'clashes': [{'path': 'DAT/A', 'games': [{'group': 'DAT', 'name': 'A'}, {'group': 'DAT', 'name': 'B'}]}],
        'header_only_disks': 0, 'not_converted': 0, 'errors': [], 'stopped': None,
    }


def test_progress(library: Library, target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The number of files written MUST be shown if progress is shown.'''
    library.dat('DAT', {'A': {'a': b'a', 'b': b'b'}})
    library.write('a', b'a')
    library.write('b', b'b')
    monkeypatch.setattr(manage_module, 'show_progress', lambda _stream: True)
    result = _invoke(library, target)

    assert 'Writing files' in result.stderr
    assert '2/2' in result.stderr
    assert json.loads(result.stdout)['files_written'] == 2


@pytest.mark.parametrize('show_progress', (True, False))
def test_cache_preload_progress(library: Library, target: Path, monkeypatch: pytest.MonkeyPatch, show_progress: bool) -> None:
    '''Full preloading reports its own phase for terminals and plain status displays.'''
    from contextlib import nullcontext

    library.write('game.gb', synthetic_gb_rom(0))
    statuses: list[str] = []

    def status(message: str) -> nullcontext[None]:
        statuses.append(message)
        return nullcontext()

    monkeypatch.setattr(manage_module, 'show_progress', lambda _stream: show_progress)
    monkeypatch.setattr(manage_module, 'processing_status', status)
    result = _invoke(library, target, '--dat', 'none', '--cache-preload', 'full')
    if show_progress:
        assert 'Pre-loading ROM cache' in result.stderr
        assert '1/1' in result.stderr
    else:
        assert statuses[-1] == 'Pre-loading ROM cache'
    assert json.loads(result.stdout)['cache_preloaded'] == 1


def test_managed_database(library: Library, target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The databases that FRIT manages MUST be loaded by their IDs.'''
    library.dat('DAT', {'A': {'a': b'a'}})
    library.write('a', b'a')
    monkeypatch.setattr(manage_module, 'get_database', lambda db_id: db_id)
    monkeypatch.setattr(manage_module, 'database_collection', lambda plugin, label: DatabaseCollection.scan(library.dats))

    for number, args in enumerate((('--db', 'test'), ('--dat', 'db:test'))):
        assert _manage(library, target / str(number), *args)['files_written'] == 1


def _members(target: Path) -> dict[str, dict[str, bytes]]:
    '''Return the members of each archive in the target.'''
    result = {}

    for name in _files(target):
        with ZipFile(target / name) as archive:
            result[name] = {member: archive.read(member) for member in archive.namelist()}

    return result


def test_containers(library: Library, target: Path) -> None:
    '''Each option for archives MUST reach the run.'''
    files = {'a': b'a', 'b': b'b'}
    library.dat('DAT', {'Game': files})
    source = library.zip('x.zip', files)
    archive = target / 'DAT' / 'Game.zip'
    plain = ('--container', 'zip', '--container-flag', 'type=zip')

    assert _manage(library, target, *plain) == {'games_written': 1, 'files_written': 1}
    assert archive.read_bytes() == source.read_bytes()
    assert _manage(library, target, *plain, '--copy-containers', 'NONE', '--overwrite', 'always') == {'games_written': 1, 'files_replaced': 1}
    assert archive.read_bytes() != source.read_bytes()
    assert _members(target) == {'DAT/Game.zip': files}
    assert _manage(library, target, *plain, '--overwrite', 'invalid') == {'files_present': 1}
    archive.write_bytes(b'damaged')
    assert _manage(library, target, *plain) == {'files_present': 1}
    assert _manage(library, target, *plain, '--overwrite', 'invalid') == {'games_written': 1, 'files_replaced': 1}
    assert _members(target) == {'DAT/Game.zip': files}

    for number, args in enumerate((('--container-exclude', 'A'), ('--container-exclude-regex', '^b$'))):
        _manage(library, target / str(number), *plain, *args)
        assert set(_files(target / str(number))) == {'DAT/Game/a', 'DAT/Game/b'}


@requires_native('zip')
@pytest.mark.parametrize(('args', 'kind'), (
    (('torrentzip',), 'torrentzip'),
    (('RVZSTD',), 'rvzstd'),
    (('zip',), 'torrentzip'),
    (('torrentzip', '--container-flag', 'type=torrentzip'), 'torrentzip'),
))
def test_container_aliases(args: tuple[str, ...], kind: str, library: Library, target: Path) -> None:
    '''The aliases MUST select the type of the ZIP archives, and running it again MUST find them identical.'''
    library.dat('DAT', {'Game': {'a': b'a'}})
    library.write('a', b'a')
    _manage(library, target, '--container', *args)
    assert Zip.is_valid_output(target / 'DAT' / 'Game.zip', {'type': kind})
    assert _manage(library, target, '--container', *args, '--overwrite', 'mismatch') == {'files_present': 1}


@pytest.mark.parametrize(('args', 'message'), (
    (('--container-flag', 'type=zip'), '--container-flags cannot be used without --container'),
    (('--copy-containers', 'none'), '--copy-containers cannot be used without --container'),
    (('--container-exclude', 'x', '--container-exclude-regex', 'x'), '--container-exclude, --container-exclude-regex cannot be used without'),
    (('--container', 'zip', '--container-flag', 'type=other'), 'must be one of'),
    (('--container', 'zip', '--container-exclude-regex', '('), 'regular expression'),
    (('--container', 'torrentzip', '--container-flag', 'type=zip'), 'cannot be combined with the flag type=zip'),
))
def test_bad_containers(args: tuple[str, ...], message: str, library: Library, target: Path) -> None:
    '''Options for archives that cannot be used together MUST be refused.'''
    assert message in _invoke(library, target, *args, status=ExitStatus.BAD_ARGUMENTS).stderr
    assert not target.exists()


@pytest.mark.parametrize(('args', 'name'), (
    (('--container', 'no-such'), '--container'),
    (('--container', 'zip', '--container-flag', 'unknown'), '--container-flag'),
    (('--container', 'zip', '--copy-containers', 'some'), '--copy-containers'),
    (('--container', 'gzip'), '--container'),
))
def test_bad_container_values(args: tuple[str, ...], name: str, library: Library, target: Path) -> None:
    '''Values that are not valid by themselves MUST be refused, naming the option.'''
    result = CliRunner().invoke(CLI, ('manage', *args, str(library.roms), str(target)))
    assert result.exit_code == 2
    assert name in result.stderr
    assert not target.exists()


def test_unavailable_aliases(library: Library, target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The names for types of ZIP archives MUST be refused like an unknown format if the ZIP format is not available.'''
    monkeypatch.setattr(manage_module, 'archive_aliases', tuple)
    result = CliRunner().invoke(CLI, ('manage', '--container', 'torrentzip', str(library.roms), str(target)))
    assert result.exit_code == 2
    assert 'Unknown container format' in result.stderr


def test_convert_and_pack(library: Library, target: Path, tmp_path: Path, get_test_data: Callable[[str], Path]) -> None:
    '''CUJ 8: discs MUST be converted and cartridges patched before each game is written to an archive of its own.'''
    disc = write_dreamcast_sheet(get_test_data('dreamcast-synthetic.chd'), library.roms, 'Disc')
    library.dat('Redump', {'Disc': disc})

    plain, listed, unlisted = (synthetic_gb_rom(flag) for flag in (0, 0x80, 0xc0))
    patched = {name: data[:-1] + b'?' for name, data in (('listed', listed), ('unlisted', unlisted))}
    library.write('plain.gb', plain)
    for name, data in (('listed', listed), ('unlisted', unlisted)):
        library.write(f'{name}.gb', data)
        library.write(f'{name}.ips', IPSPatch.generate(BytesIO(data), BytesIO(patched[name])))
    library.dat('No-Intro', {'Plain': {'Plain.gb': plain}, 'Hack': {'Hack.gb': patched['listed']}, 'Other': {'Other.gb': unlisted}})

    args = ('--convert', 'sega-dreamcast-cue=dc-chd', '--container', 'zip', '--container-flag', 'type=zip')
    summary = _manage(library, target, *args)
    assert (summary['games_written'], summary['files_written'], summary['skipped']['patched']) == (3, 3, 1)
    members = _members(target)
    assert {name: list(files) for name, files in members.items()} == {
        'No-Intro/Hack.zip': ['Hack.gb'], 'No-Intro/Plain.zip': ['Plain.gb'], 'Redump/Disc.zip': ['Disc.chd'],
    }
    assert members['No-Intro/Hack.zip']['Hack.gb'] == patched['listed']
    converted = tmp_path / 'Disc.chd'
    converted.write_bytes(members['Redump/Disc.zip']['Disc.chd'])
    rom = cast('Callable[[Path], ROM]', FORMAT_REGISTRY['sega-dreamcast-chd'])(converted)
    assert [view.data.read() for view in rom.match_views if view.derivations] == [disc[name] for name in sorted(disc) if name != 'Disc.cue']


@pytest.mark.parametrize(('values', 'status', 'message'), (
    (('sega-dreamcast-cue',), 2, 'not of the form FROM=TO'),
    (('no-such=sega-dreamcast-cue',), 2, 'Unknown ROM format ID'),
    (('sega-dreamcast-cue=',), 2, 'Unknown ROM format ID'),
    (('sega-dreamcast-chd=sega-dreamcast-cue', 'DC-CHD=sega-dreamcast-gdi'), 2, 'more than one format'),
    (('sega-dreamcast-chd=nintendo-64-native',), 1, 'is not supported'),
))
def test_convert_errors(values: tuple[str, ...], status: int, message: str, library: Library, target: Path) -> None:
    '''Conversions that are not valid MUST be refused.'''
    args = [arg for value in values for arg in ('--convert', value)]
    result = CliRunner().invoke(CLI, ('manage', *args, str(library.roms), str(target)))
    assert (result.exit_code, target.exists()) == (status, False)
    assert message in ' '.join(result.output.replace('│', ' ').split())


def test_convert_repeated(library: Library, target: Path) -> None:
    '''The same conversion MAY be given again, also by an alias.'''
    library.dat('DAT', {})
    args = ('--convert', 'sega-dreamcast-chd=sega-dreamcast-cue', '--convert', 'dc-chd=sega-dreamcast-cue')
    assert _manage(library, target, *args) == {}


def test_convert_completion() -> None:
    '''The shell MUST complete the first format, and then the second.'''
    parameter = next(param for param in manage_module.manage.params if param.name == 'convert')
    context = click.Context(manage_module.manage)

    def complete(text: str) -> list[str]:
        return [item.value for item in parameter.type.shell_complete(context, parameter, text)]

    assert 'sega-dreamcast-cue=' in complete('sega-dreamcast-C')
    assert set(complete('x=sega-dreamcast-c')) == {'x=sega-dreamcast-cdi', 'x=sega-dreamcast-chd', 'x=sega-dreamcast-cue'}


def test_convert_options(library: Library, target: Path, get_test_data: Callable[[str], Path]) -> None:
    '''CUJ 2: options for a target format MUST apply to all of its conversions, unless they are given for a single one.'''
    write_dreamcast_sheet(get_test_data('dreamcast-synthetic.chd'), library.roms, 'Disc')
    args = (
        '--dat', 'none', '--convert', 'sega-dreamcast-cue=dc-chd', '--convert-option', 'DC-CHD:hunk-size=0x1320',
        '--convert-option', 'dc-chd:codecs=cdzl', '--convert-option', 'sega-dreamcast-cue=sega-dreamcast-chd:codecs=',
    )
    _manage(library, target, *args)
    written, = target.rglob('*.chd')
    data = written.read_bytes()
    # The header of a CHD v5 image holds four codecs at offset 16, and the hunk size at offset 56.
    assert (data[16:32], int.from_bytes(data[56:60])) == (bytes(16), 0x1320)


@pytest.mark.parametrize(('value', 'message'), (
    ('codecs=cdzl', 'not of the form TARGET:NAME[=VALUE]'),
    ('no-such:codecs=cdzl', 'Unknown ROM format ID'),
    ('no-such=dc-chd:codecs=cdzl', 'Unknown ROM format ID'),
    ('sega-dreamcast-gdi:bin-layout=rom', 'sega-dreamcast-gdi does not match any conversion given with --convert'),
    ('sega-dreamcast-gdi=dc-chd:codecs=', 'sega-dreamcast-gdi=dc-chd does not match any conversion'),
    ('dc-chd:no-such=1', "Unknown flag 'no-such' for conversion to sega-dreamcast-chd"),
    ('sega-dreamcast-cue=dc-chd:hunk-size=a:b', "Invalid value for flag 'hunk-size'"),
    ('sega-dreamcast-chd:hunk-size=4896', "Flag 'hunk-size' given more than once"),
    ('dc-chd:codecs=cdzl,,cdfl', 'Empty items are not allowed'),
))
def test_convert_option_errors(value: str, message: str, library: Library, target: Path) -> None:
    '''Options that cannot be parsed, or that are for no conversion, MUST be refused.'''
    args = ('--convert', 'sega-dreamcast-cue=dc-chd', '--convert-option', 'dc-chd:hunk-size=2448', '--convert-option', value)
    result = CliRunner().invoke(CLI, ('manage', *args, str(library.roms), str(target)))
    assert (result.exit_code, target.exists()) == (2, False)
    assert message in ' '.join(result.output.replace('│', ' ').split())


@pytest.mark.parametrize(('pair', 'scope', 'message'), (
    ('sega-dreamcast-chd=nintendo-64-native', 'sega-dreamcast-chd=nintendo-64-native', 'from sega-dreamcast-chd to nintendo-64-native'),
    ('sega-dreamcast-chd=unknown-raw', 'unknown-raw', 'Conversion to unknown-raw is not supported'),
))
def test_convert_option_unsupported_conversion(pair: str, scope: str, message: str, library: Library, target: Path) -> None:
    result = CliRunner().invoke(CLI, ('manage', '--convert', pair, '--convert-option', f'{scope}:a=b', str(library.roms), str(target)))
    assert (result.exit_code, target.exists()) == (2, False)
    assert message in ' '.join(result.output.replace('│', ' ').split())


def test_convert_option_rejected_by_format(library: Library, target: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Values that the format does not allow MUST be refused before the source is scanned.'''
    args = ('--convert', 'sega-dreamcast-cue=dc-chd', '--convert-option', 'dc-chd:hunk-size=100')
    result = CliRunner().invoke(CLI, ('manage', *args, str(library.roms), str(target)))
    assert (result.exit_code, target.exists()) == (ExitStatus.BAD_ARGUMENTS, False)
    assert 'Invalid options for the conversion to sega-dreamcast-chd' in caplog.text + ' '.join(result.output.split())


def _write_auxiliaries(library: Library) -> None:
    '''Write a DOSBox Pure package with an overlay, and a ROM with two patches, of which the DAT lists the unpatched data.'''
    library.zip('pack.dosc', {'SAVE.DAT': b'save'})
    package = library.zip('pack.dosz', {'GAME.EXE': b'game'}).read_bytes()
    data = synthetic_gb_rom(0)
    library.write('rom.gb', data)
    for name in ('rom.ips', 'rom.ips1'):
        library.write(name, IPSPatch.generate(BytesIO(data), BytesIO(data[:-1] + b'?')))
    library.dat('DAT', {'Pack': {'Pack.dosz': package}, 'Game': {'Game.gb': data}})


@pytest.mark.parametrize(('args', 'expected'), (
    ((), ['Pack.dosc']),
    (('--auxiliary-files', 'none'), []),
    (('--auxiliary-files=-.dosc',), []),
    (('--auxiliary-files', 'all'), ['Game.ips', 'Game.ips1', 'Pack.dosc']),
    (('--auxiliary-files', 'patch'), ['Game.ips']),
    (('--auxiliary-files', '+autopatch, -ips'), ['Game.ips1', 'Pack.dosc']),
    (('--auxiliary-files', 'none', '--dir-game-subdir', 'multi-aux'), []),
    (('--dir-game-subdir', 'multi-aux'), ['Pack/Pack.dosc']),
    (('--dir-game-subdir', 'multi-aux', '--container', 'zip', '--container-flag', 'type=zip'), ['Pack/Pack.dosc']),
))
def test_auxiliary_files(args: tuple[str, ...], expected: list[str], library: Library, target: Path) -> None:
    '''The selected auxiliary files MUST be written with their ROM, and counted apart from the other files.'''
    _write_auxiliaries(library)
    summary = _manage(library, target, '--no-autopatch', '--no-dir-dat-name', *args)

    assert summary['files_written'] == 2
    assert summary.get('auxiliary_written', 0) == len(expected)
    files = set(_files(target))
    assert {name for name in files if not name.endswith(('.gb', '.dosz', '.zip'))} == set(expected)
    folder = 'Pack/' if 'Pack/Pack.dosc' in expected else ''
    assert f'{folder}Pack.{"zip" if "--container" in args else "dosz"}' in files


@pytest.mark.parametrize('value', ('', 'dosc,', 'none,dosc', '-all', '+dosc,ips', 'a/b'))
def test_bad_auxiliary_files(value: str, library: Library, target: Path) -> None:
    '''A list of auxiliary files that is not valid MUST be an error that names the option.'''
    result = _invoke(library, target, f'--auxiliary-files={value}', status=ExitStatus.BAD_ARGUMENTS)
    (_, message), = log_messages(result.stderr)
    assert message.startswith('--auxiliary-files: ')
    assert not target.exists()


def test_auxiliary_failure(library: Library, target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''An auxiliary file that cannot be written MUST give the exit status for a partial failure, and MUST keep the game.'''
    _write_auxiliaries(library)
    copy = write.copy_file_data

    def fail(source: Any, output: Any) -> None:
        if Path(str(getattr(source, 'name', ''))).name == 'pack.dosc':
            raise OSError(errno.EIO, 'Broken')
        copy(source, output)

    monkeypatch.setattr(write, 'copy_file_data', fail)
    summary = _manage(library, target, '--reflink', 'never', '--no-autopatch', status=ExitStatus.PARTIAL_FAILURE)

    assert (summary['games_written'], [error['path'] for error in summary['errors']]) == (2, [str(target / 'DAT' / 'Pack.dosc')])
    assert 'auxiliary_written' not in summary
    assert set(_files(target)) == {'DAT/Pack.dosz', 'DAT/Game.gb'}


@pytest.mark.parametrize('output_format', ('human', 'json', 'yaml'))
def test_auxiliary_warnings(output_format: str, library: Library, target: Path) -> None:
    '''An auxiliary file that is left out MUST be logged once, and MUST be part of the summary in every format.'''
    games = {}
    for name in ('one', 'two'):
        library.zip(f'{name}/pack.dosc', {'SAVE.DAT': name.encode() * len(name)})
        games[name] = {f'Pack.{name}': library.zip(f'{name}/pack.dosz', {'GAME.EXE': name.encode()}).read_bytes()}
    library.dat('DAT', games)
    result = _invoke(library, target, output_format=output_format)
    text = result.stdout

    (_, message), = log_messages(result.stderr)
    assert 'already needs the path' in message
    if output_format == 'human':
        assert 'auxiliary_warnings' in text
        return
    summary = yaml.safe_load(text) if output_format == 'yaml' else json.loads(text)
    assert (summary['auxiliary_written'], summary['auxiliary_skipped'], len(summary['auxiliary_warnings'])) == (1, 1, 1)


def test_split_rar(library: Library, target: Path) -> None:
    '''The later volumes of a split RAR archive MUST only be errors if its first volume is missing.'''
    rars = pytest.importorskip('rars')
    game = synthetic_gb_rom(1)
    builder = rars.RarBuilder(level=0, volume_size=16_384)
    builder.add_bytes(game, 'game.gb')
    first, *others = builder.write(library.roms / 'set.rar')
    assert others
    result = _manage(library, target, '--dat', 'none')
    assert 'errors' not in result
    assert (result['games_written'], result['skipped']) == (1, {'unrecognized': len(others)})
    assert list(_files(target).values()) == [game]

    first.unlink()
    result = _manage(library, target, '--dat', 'none', status=ExitStatus.PARTIAL_FAILURE)
    assert [error['path'] for error in result['errors']] == [str(path) for path in others]


@pytest.mark.parametrize(('args', 'untrimmed'), (((), True), (('--untrim',), True), (('--no-untrim',), False)))
def test_untrim(args: tuple[str, ...], untrimmed: bool, library: Library, target: Path) -> None:
    '''A trimmed ROM MUST be written as its full dump unless this is turned off, and the summary MUST count it.'''
    used = synthetic_gba_rom(0x4000) + b'\x5a' * 0x4000
    full = used.ljust(0x20000, b'\xff')
    library.dat('DAT', {'Game': {'game.gba': full}})
    library.write('trimmed.gba', used)
    counted = 'files_untrimmed' if untrimmed else 'files_kept_trimmed'

    assert _manage(library, target, *args) == {'games_written': 1, 'files_written': 1, counted: 1, 'cache_preloaded': 1, 'cache_reused': 1}
    assert _files(target) == {'DAT/game.gba': full if untrimmed else used}
    assert _manage(library, target, *args) == {'files_present': 1, counted: 1}


@pytest.mark.parametrize(('args', 'result'), (
    ((), 'kept'), (('--strip-headers', 'always'), 'stripped'), (('--strip-headers', 'ALWAYS'), 'stripped'), (('--no-match-headered',), None),
))
def test_header_options(
    args: tuple[str, ...], result: str | None, library: Library, target: Path, get_test_data: Callable[[str], Path],
) -> None:
    '''The CLI MUST pass both header options to manage and report the chosen output.'''
    stored = get_test_data('240pee.nes').read_bytes()
    library.write('source.nes', stored)
    library.dat('headerless', {'Game': {'game.nes': stored[16:]}})
    summary = _manage(library, target, *args)
    if result is None:
        assert not _files(target)
        assert 'files_header_kept' not in summary
    else:
        assert summary[f'files_header_{result}'] == 1
        assert _files(target) == {'headerless/game.nes': stored if result == 'kept' else stored[16:]}


@pytest.mark.parametrize('command', (
    ('dat', 'match'), ('dat', 'report'), ('dat', 'fixdat'), ('manage',), ('lr', 'lookup'), ('lr', 'report'),
))
def test_match_headered_help(command: tuple[str, ...]) -> None:
    '''Every DAT matching command MUST expose the header matching opt-out.'''
    result = CliRunner().invoke(CLI, (*command, '--help'))
    assert result.exit_code == 0
    assert '--no-match-headered' in result.output
