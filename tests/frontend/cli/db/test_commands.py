# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Integration tests for the database CLI commands.'''

from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast
lazy import dataclasses
lazy import json
lazy import logging
lazy import os
lazy import zipfile
lazy import zlib

lazy from contextlib import contextmanager

import pytest

lazy from click.testing import CliRunner

lazy from frit.core.dat.databases import libretro as dblibretro
lazy from frit.core.dat.plugin import DatabaseError
lazy from frit.frontend.cli import _databases
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.db import status as status_module
lazy from frit.frontend.cli.util import ExitStatus
lazy from tests.helpers import fetched_files_path, require_executables

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from typing import Any, Final, Self



class _Packer(Protocol):
    __slots__ = ()

    def packb(self: Self, value: object, /) -> bytes: ...


_MSGPACK: Final = cast('_Packer', import_module('msgpack'))


def _make_rdb(name: str) -> bytes:
    body = _MSGPACK.packb({'name': name, 'crc': bytes(4)}) + _MSGPACK.packb(None)
    return b'RARCHDB\0' + (0x10 + len(body)).to_bytes(8, 'big') + body + _MSGPACK.packb({'count': 1})


@pytest.fixture
def config(tmp_path: Path, database_manager: object) -> Path:
    path = tmp_path / 'config.json'
    path.write_text(json.dumps({
        'version': 1,
        'state-dir': str(tmp_path / 'state'),
        'plugins': {'frit.core.dat.databases': {'libretro': {'discover_paths': [str(tmp_path / 'lr_db')]}}},
    }))
    return path


def _invoke(config: Path, *args: str) -> object:
    result = CliRunner().invoke(CLI, ('-c', str(config), '--output-format', 'json', 'db', *args))
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_list(config: Path) -> None:
    '''db list MUST describe every database and the state of its local copy.'''
    report = cast('dict[str, dict[str, object]]', _invoke(config, 'list'))
    assert list(report) == ['bizhawk', 'fbneo', 'libretro', 'lost_level_archive', 'mame', 'nointro', 'redump', 'retroachievements', 'tosec']
    assert report['libretro'] == {
        'description': 'The libretro game database, as used by RetroArch',
        'format': 'libretro-rdb',
        'homepage': 'https://github.com/libretro/libretro-database',
        'remote': False,
        'exportable': True,
        'fetchable': True,
        'fetched': False,
        'populated': False,
        'incomplete': False,
        'needs_update': False,
    }
    assert report['retroachievements']['remote'] is True
    assert report['retroachievements']['exportable'] is False


def test_status(config: Path) -> None:
    '''db status MUST report database paths and sizes, and fail for an unknown database.'''
    local = config.parent / 'lr_db'
    local.mkdir()
    (local / 'A.rdb').write_bytes(_make_rdb('A'))
    state = config.parent / 'state' / 'libretro'
    assert _invoke(config, 'status', 'libretro') == {
        'description': 'The libretro game database, as used by RetroArch',
        'format': 'libretro-rdb',
        'homepage': 'https://github.com/libretro/libretro-database',
        'remote': False,
        'exportable': True,
        'fetchable': True,
        'fetched': True,
        'populated': False,
        'incomplete': False,
        'needs_update': True,
        'fetch_path': str(state / 'fetched'),
        'parsed_path': str(state / 'parsed'),
        'sources': [str(local)],
        'parse_errors': [],
        'dat_size': 0,
        'parsed_size': 0,
    }

    fetch = state / 'dats'
    fetch.mkdir(parents=True)
    dat_size = (fetch / 'B.rdb').write_bytes(_make_rdb('B'))
    parsed = state / 'parsed' / 'generation'
    parsed.mkdir(parents=True)
    (parsed / 'data').write_bytes(b'test data')
    report = cast('dict[str, object]', _invoke(config, 'status', 'libretro'))
    assert report['dat_size'] == dat_size
    assert report['parsed_size'] == 9

    result = CliRunner().invoke(CLI, ('-c', str(config), 'db', 'status', 'missing'))
    assert result.exit_code != 0
    assert 'Unknown database' in result.stderr


def test_update_reports_errors(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''db update MUST report files that could not be parsed, and parse again while any could not be parsed.'''
    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        (target / 'Good.rdb').write_bytes(_make_rdb('Good'))
        (target / 'Bad.rdb').write_bytes(b'RARCHDB\0' + bytes(8))
        for path in target.iterdir():
            os.utime(path, ns=(1, 1))
        return tuple(target.rglob('*.rdb'))

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    first = cast('dict[str, object]', _invoke(config, 'update', 'libretro'))
    assert (first['updated'], first['databases'], first['incomplete']) == (True, 1, True)
    fetched = config.parent / 'state' / 'libretro' / 'fetched'

    def error_paths(result: dict[str, object]) -> list[str]:
        return [error['path'] for error in cast('list[dict[str, str]]', result['errors'])]

    assert error_paths(first) == [str(next(fetched.glob('*/Bad.rdb')))]
    # Each update fetches into a new generation, so only the paths of the errors change.
    second = cast('dict[str, object]', _invoke(config, 'update', 'libretro'))
    assert error_paths(second) == [str(next(fetched.glob('*/Bad.rdb')))]
    assert {**second, 'errors': None} == {**first, 'errors': None}
    assert cast('dict[str, object]', _invoke(config, 'update', 'libretro', '--force'))['updated'] is True


def test_update_local_only(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''db update MUST only parse the local copy of a database that is not fetchable, and report a missing copy.'''
    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        raise AssertionError('fetched a database that is not fetchable')

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    plugin_type = dblibretro.LibretroDatabasePlugin
    monkeypatch.setattr(plugin_type, 'DB_INFO', dataclasses.replace(plugin_type.DB_INFO, fetchable=False))
    CliRunner().invoke(CLI, ('-c', str(config), 'db', 'list'))

    with pytest.raises(DatabaseError, match='No local copy of the libretro database'):
        _databases.database_collection(_databases.get_database('libretro'), label='Parsing')

    local = config.parent / 'lr_db'
    local.mkdir()
    (local / 'A.rdb').write_bytes(_make_rdb('A'))
    assert _invoke(config, 'update', 'libretro') == {'database': 'libretro', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': []}


def test_get_database_overrides(config: Path) -> None:
    '''Overrides MUST give a copy of the plugin with the options that are not None replaced.'''
    CliRunner().invoke(CLI, ('-c', str(config), 'db', 'list'))
    plugin = _databases.get_database('libretro')
    assert _databases.get_database('libretro', source_url=None) is plugin
    copy = _databases.get_database('libretro', source_url='https://example.invalid/')
    assert copy is not plugin and type(copy) is type(plugin)
    assert copy.config.source_url == 'https://example.invalid/'
    assert copy.config.state_dir == plugin.config.state_dir


def test_database_collection_unparsable(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A database whose parsed data cannot be loaded MUST raise DatabaseError.'''
    local = config.parent / 'lr_db'
    local.mkdir()
    (local / 'A.rdb').write_bytes(_make_rdb('A'))
    CliRunner().invoke(CLI, ('-c', str(config), 'db', 'list'))
    plugin = _databases.get_database('libretro')
    monkeypatch.setattr(type(plugin), 'collection', property(lambda self: None))

    with pytest.raises(DatabaseError, match='could not be parsed'):
        _databases.database_collection(plugin, label='Parsing')


def test_shared_fetch_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Shared fetch progress MUST show every step as a task of one display, removing each step when it ends.'''
    monkeypatch.setattr(_databases, 'show_progress', lambda stream: True)
    tasks: list[object] = []

    class _Display:
        __slots__ = ()

        def __enter__(self: Self) -> Self:
            return self

        def __exit__(self: Self, *args: object) -> None:
            pass

        def add_task(self: Self, label: str, **kwargs: object) -> str:
            tasks.append(('add', label, kwargs))
            return label

        def update(self: Self, task: str, **kwargs: object) -> None:
            tasks.append(('update', task, kwargs))

        def remove_task(self: Self, task: str) -> None:
            tasks.append(('remove', task))

    monkeypatch.setattr(_databases, 'make_progress', lambda *args: _Display())
    with _databases.fetch_progress(shared=True) as progress:
        assert progress is not None
        with progress('A\tB', 2, _databases.ProgressUnit.ITEMS) as step:
            step.advance()
            step.update(2, 2)

    assert tasks == [
        ('add', 'A B', {'total': 2, 'unit': 'items', 'group': None}),
        ('update', 'A B', {'advance': 1, 'refresh': True}),
        ('update', 'A B', {'completed': 2, 'total': 2, 'refresh': True}),
        ('remove', 'A B'),
    ]


def test_unconfigured_plugin(database_manager: object) -> None:
    '''Plugins without a state directory MUST report the error in db list.'''
    from frit.core.dat.plugin import database_plugins

    assert 'error' in database_plugins()['libretro'].status()


def _local_database(local: Path, rom: Path) -> None:
    '''Write a libretro database matching `rom` by its CRC32.'''
    crc = zlib.crc32(rom.read_bytes()).to_bytes(4, 'big')
    body = _MSGPACK.packb({'name': 'Synthetic Game', 'crc': crc}) + _MSGPACK.packb(None)
    local.mkdir(parents=True)
    (local / 'Sega - Master System.rdb').write_bytes(b'RARCHDB\0' + (0x10 + len(body)).to_bytes(8, 'big') + body + _MSGPACK.packb({'count': 1}))


def test_dat_match_db(config: Path, get_test_data: Callable[[str], Path]) -> None:
    '''dat match MUST match against managed databases listed with --db, and reject a DATPATH or an unknown database with it.'''
    rom = get_test_data('synthetic.sms')
    _local_database(config.parent / 'lr_db', rom)
    runner = CliRunner()
    args = ('-c', str(config), '--output-format', 'json', 'dat', 'match', '--no-autopatch')

    result = runner.invoke(CLI, (*args, '--db', 'libretro', '--db', 'libretro', str(rom)))
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert [match['entry'] for match in data['matches']] == ['Synthetic Game']

    result = runner.invoke(CLI, (*args, '--db', ' libretro , libretro', str(rom)))
    assert result.exit_code == 0, result.output
    assert [match['entry'] for match in json.loads(result.stdout)['matches']] == ['Synthetic Game']

    for source in ('db:libretro', 'db:all'):
        result = runner.invoke(CLI, (*args, source, str(rom)))
        assert result.exit_code == 0, result.output
        assert [match['entry'] for match in json.loads(result.stdout)['matches']] == ['Synthetic Game']

    result = runner.invoke(CLI, (*args, 'db:nointro', str(rom)))
    assert result.exit_code == ExitStatus.BAD_DAT
    assert 'has not been fetched' in result.stderr

    for selection in ('', 'libretro,', ',libretro', 'libretro,,libretro'):
        result = runner.invoke(CLI, (*args, '--db', selection, str(rom)))
        assert result.exit_code == 2
        assert 'Expected a comma-separated list of database IDs' in result.output

    result = runner.invoke(CLI, (*args, '--db', 'libretro,missing', str(rom)))
    assert result.exit_code != 0
    assert 'Failed to load the missing database: Unknown database' in result.stderr

    result = runner.invoke(CLI, (*args, '--db', 'libretro', str(rom), str(rom)))
    assert result.exit_code == 2
    assert 'DATPATH cannot be given together with --db' in result.output

    result = runner.invoke(CLI, (*args, '--db', 'missing', str(rom)))
    assert result.exit_code != 0
    assert 'Failed to load the missing database: Unknown database' in result.stderr


def test_dat_all_after_clean(config: Path, get_test_data: Callable[[str], Path]) -> None:
    '''db:all must include a database whose fetched files were cleaned after parsing.'''
    rom = get_test_data('synthetic.sms')
    fetched = config.parent / 'state' / 'libretro' / 'dats'
    _local_database(fetched, rom)
    runner = CliRunner()
    args = ('-c', str(config), '--output-format', 'json', 'dat', 'match', '--no-autopatch')

    result = runner.invoke(CLI, (*args, 'db:libretro', str(rom)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert _invoke(config, 'clean', 'libretro') == {'database': 'libretro', 'parsed': False}
    plugin = _databases.get_database('libretro')
    assert not plugin.fetched
    assert plugin.populated

    result = runner.invoke(CLI, (*args, 'db:all', str(rom)))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    assert [match['entry'] for match in json.loads(result.stdout)['matches']] == ['Synthetic Game']


@pytest.mark.parametrize('command', ('match', 'report'))
def test_dat_all_unavailable(command: str, config: Path, get_test_data: Callable[[str], Path]) -> None:
    '''An empty db:all selection must exit with a DAT error.'''
    rom = get_test_data('synthetic.sms')
    paths = (str(rom),) if command == 'match' else (str(config.parent), str(config.parent / 'report.csv'))
    result = CliRunner().invoke(CLI, ('-c', str(config), 'dat', command, 'db:all', *paths))
    assert result.exit_code == ExitStatus.BAD_DAT
    assert 'No databases with local source files or parsed data are available for db:all' in result.stderr


@pytest.mark.sandbox_unsafe
def test_dat_report_db(config: Path, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''dat report MUST match against managed databases with --db, and check its arguments as without it.'''
    rom = get_test_data('synthetic.sms')
    _local_database(config.parent / 'lr_db', rom)
    roms = config.parent / 'roms'
    roms.mkdir()
    (roms / 'game.sms').write_bytes(rom.read_bytes())
    monkeypatch.chdir(config.parent)
    # Usage errors are wrapped to the width of the terminal.
    runner = CliRunner(env={'COLUMNS': '240'})
    args = ('-c', str(config), '--output-format', 'json', 'dat', 'report', '--report-format', 'json')

    result = runner.invoke(CLI, (*args, '--db', 'libretro', str(roms)))
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {'matched': 1, 'ignored': 0, 'filtered': 0, 'filtered_entries': 0, 'missing': 0, 'errors': 0}
    rows = json.loads((config.parent / 'frit-dat-report.json').read_text())
    assert [(row['dat'], row['game'], row['path']) for row in rows] == [('Sega - Master System', 'Synthetic Game', 'game.sms')]

    for source in ('db:libretro', 'db:all'):
        output = f'{source.replace(":", "-")}.json'
        result = runner.invoke(CLI, (*args, source, str(roms), output))
        assert result.exit_code == 0, result.output
        assert json.loads((config.parent / output).read_text()) == rows

    for extra, message in (
        ((str(roms), 'a.json', 'b.json'), 'Got unexpected extra arguments (b.json)'),
        ((), "Missing argument 'DIRECTORY'"),
        ((str(config.parent / 'missing'),), 'does not exist'),
    ):
        result = runner.invoke(CLI, (*args, '--db', 'libretro', *extra))
        assert result.exit_code == 2
        assert message in result.output

    # Without --db, a lone DIRECTORY is matched against the configured dats, which are not set here.
    result = runner.invoke(CLI, (*args, str(roms)))
    assert result.exit_code == ExitStatus.BAD_ARGUMENTS
    assert 'no default `dats` path configured' in result.output


def test_mame_glob(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''--match MUST select the machines that MAME lists for mame.'''
    from frit.core.dat.databases import mame

    patterns: list[str | None] = []

    @contextmanager
    def parse_sources(plugin: mame.MAMEDatabasePlugin, sources: object, /) -> Iterator[tuple[Path, ...]]:
        patterns.append(plugin.config.pattern)
        path = config.parent / 'list.xml'
        path.write_text('<mame build="1"><machine name="pacman"><rom name="a" size="1" crc="00000000"/></machine></mame>')
        yield (path,)

    require_executables(config.parent)
    executable = config.parent / 'bin' / mame.EXECUTABLE_NAMES[0]
    executable.parent.mkdir()
    executable.write_bytes(b'')
    executable.chmod(0o755)
    monkeypatch.setattr(mame.MAMEDatabasePlugin, '_parse_sources', parse_sources)
    monkeypatch.setattr(mame.MAMEDatabasePlugin, '_default_discover_paths', lambda self: (executable,))
    assert _invoke(config, 'update', 'mame', '--match', 'pac*') == {
        'database': 'mame', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': [],
    }
    assert patterns == ['pac*']


def test_libretro_glob_override(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A libretro match overrides the configured archive glob for one update.'''
    settings = json.loads(config.read_text())
    settings['plugins']['frit.core.dat.databases']['libretro']['pattern'] = 'Sega*.rdb'
    config.write_text(json.dumps(settings))
    patterns: list[object] = []

    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        patterns.append(kwargs['pattern'])
        path = target / 'Game.rdb'
        path.write_bytes(_make_rdb('Game'))
        return (path,)

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    _invoke(config, 'update', 'libretro', '--match', 'Nintendo*.rdb')
    _invoke(config, 'update', 'libretro')
    assert patterns == ['Nintendo*.rdb', 'Sega*.rdb']


def test_redump_glob_override(config: Path) -> None:
    '''A glob given to --match MUST override the configured pattern for the current command.'''
    local = config.parent / 'redump'
    local.mkdir()
    for name in ('Alpha', 'Beta'):
        (local / f'{name}.dat').write_text(f'''<?xml version="1.0"?>
<!DOCTYPE datafile PUBLIC "-//Logiqx//DTD ROM Management Datafile//EN" "http://www.logiqx.com/Dats/datafile.dtd">
<datafile><header><name>{name}</name><description>{name}</description></header>
<game name="Sample"><description>Sample</description><rom name="sample.bin" size="1" crc="d202ef8d"/></game>
</datafile>''')
    settings = json.loads(config.read_text())
    settings['plugins']['frit.core.dat.databases']['redump'] = {'discover_paths': [str(local)], 'pattern': 'Alpha*'}
    config.write_text(json.dumps(settings))

    status = cast('dict[str, object]', _invoke(config, 'status', 'redump'))
    assert status['sources'] == [str(local / 'Alpha.dat')]
    assert _invoke(config, 'update', 'redump', '--match', 'Beta*') == {
        'database': 'redump', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': [],
    }
    assert _invoke(config, 'update', 'redump') == {'database': 'redump', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': []}

    for args, message in (
        (('bizhawk', '--match', '*'), 'does not support match values'),
        (('libretro', '--match', 'A*', '--match', 'B*'), 'accepts only one match value'),
        (('tosec', '--match', 'A*', '--match', 'B*'), 'accepts only one match value'),
        (('redump', '--match', 'A*', '--match', 'B*'), 'accepts only one shell glob'),
    ):
        result = CliRunner().invoke(CLI, ('-c', str(config), 'db', 'update', *args))
        assert result.exit_code == 2
        assert message in ' '.join(result.output.replace('│', ' ').split())

    result = CliRunner().invoke(CLI, ('-c', str(config), 'db', 'update', 'missing', '--match', '*'))
    assert result.exit_code != 0
    assert 'does not support match values' not in result.output


def test_nointro_interactive_update(
    config: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The CLI MUST pass No-Intro overrides and prompt on a terminal only.'''
    from click.testing import _NamedTextIOWrapper

    from frit.core.dat.databases import nointro

    def download(
        options: nointro.NoIntroDatabaseConfig, receipt: Path, progress: object, retries: int,
        confirm: Callable[[str], bool] | None,
    ) -> bytes:
        import io
        import zipfile

        assert options.pattern == 'Example*'
        assert not options.parent_clone and options.include_source_code and not options.include_unofficial
        assert not options.include_non_redump and options.include_non_game
        if confirm is None:
            raise DatabaseError('No interactive callback')
        if not confirm('https://datomatic.no-intro.org/terms.html'):
            raise DatabaseError('Terms declined')
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr('Example.dat', '''<datafile><header><name>Example</name><description>Example</description></header>
<game name="Sample"><description>Sample</description><rom name="sample.bin" size="1" crc="d202ef8d"/></game>
</datafile>''')
        return data.getvalue()

    monkeypatch.setattr(nointro, 'download_daily_pack', download)
    command = (
        '-c', str(config), '--output-format', 'json', 'db', 'update', 'nointro',
        '--match', 'Example*', '--regular', '--include-source-code', '--exclude-unofficial', '--exclude-non-redump', '--include-non-game',
    )
    runner = CliRunner()
    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: False)
    noninteractive = runner.invoke(CLI, command)
    assert noninteractive.exit_code != 0
    assert 'No interactive callback' in noninteractive.stderr

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: self.name == '<stdin>')
    declined = runner.invoke(CLI, command, input='n\n')
    assert declined.exit_code != 0
    assert 'Accept these terms?' in declined.stderr

    accepted = runner.invoke(CLI, command, input='y\n')
    assert accepted.exit_code == 0, accepted.output
    assert json.loads(accepted.stdout)['databases'] == 1


def test_lost_level_archive_update_flags(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Lost Level Archive flags MUST override only the corresponding plugin configuration.'''
    from frit.core.dat.databases import lost_level_archive

    def fetch(
        plugin: lost_level_archive.LostLevelArchiveDatabasePlugin, target: Path, progress: object, options: object, /,
    ) -> None:
        assert plugin.config.pattern == 'Example*.xml'
        assert plugin.config.include_legacy and plugin.config.force_zip
        (target / 'Example.xml').write_text('''<datafile><header><name>Example</name><description>Example</description></header>
<game name="Sample"><description>Sample</description><rom name="sample.bin" size="1" crc="d202ef8d"/></game>
</datafile>''')

    monkeypatch.setattr(lost_level_archive.LostLevelArchiveDatabasePlugin, '_fetch', fetch)
    assert _invoke(config, 'update', 'lost_level_archive', '--match', 'Example*.xml', '--include-legacy', '--force-zip') == {
        'database': 'lost_level_archive', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': [],
    }


def test_redump_system_override(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Repeated --match values without glob characters MUST select the Redump systems, alongside a filename glob.'''
    from frit.core.dat.databases import redump

    def fetch(plugin: redump.RedumpDatabasePlugin, target: Path, progress: object, options: object, /) -> None:
        assert plugin.config.systems == ('PSX', 'PS2')
        assert plugin.config.pattern == 'Example*'
        (target / 'Example.dat').write_text('''<datafile><header><name>Example</name><description>Example</description></header>
<game name="Sample"><description>Sample</description><rom name="sample.bin" size="1" crc="d202ef8d"/></game>
</datafile>''')

    monkeypatch.setattr(redump.RedumpDatabasePlugin, '_fetch', fetch)
    assert _invoke(config, 'update', 'redump', '--match', 'psx', '--match', 'Example*', '--match', 'PS2') == {
        'database': 'redump', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': [],
    }


def _lr_files(config: Path) -> Path:
    local = config.parent / 'lr_db'
    (local / 'sub').mkdir(parents=True)
    (local / 'A.rdb').write_bytes(_make_rdb('A'))
    (local / 'sub' / 'B.rdb').write_bytes(_make_rdb('B'))
    return local


def test_clean(config: Path) -> None:
    '''db clean MUST remove only managed files and include parsed data only on request.'''
    local = _lr_files(config)
    state = config.parent / 'state'
    fetch = state / 'libretro' / 'dats'
    fetch.mkdir(parents=True)
    (fetch / 'Fetched.rdb').write_bytes(_make_rdb('Fetched'))
    other = state / 'redump' / 'dats'
    other.mkdir(parents=True)
    (other / 'Other.dat').touch()
    cli = CliRunner()
    args = ('-c', str(config), '--output-format', 'json', 'db')
    cli.invoke(CLI, (*args, 'list'))
    plugin = _databases.get_database('libretro')
    plugin.populate()

    assert _invoke(config, 'clean', 'libretro') == {'database': 'libretro', 'parsed': False}
    assert not fetch.exists()
    assert plugin.status()['populated'] is True

    assert _invoke(config, 'clean', 'libretro', '--parsed') == {'database': 'libretro', 'parsed': True}
    assert plugin.status()['populated'] is False
    assert (local / 'sub' / 'B.rdb').is_file()
    assert (other / 'Other.dat').is_file()

    result = cli.invoke(CLI, (*args, 'clean', 'missing'))
    assert result.exit_code == 12
    assert 'Unknown database' in result.stderr


def test_export_directory(config: Path) -> None:
    '''db export MUST copy the database files to a new directory, or into an existing one under the database ID.'''
    local = _lr_files(config)
    output = config.parent / 'out'
    assert _invoke(config, 'export', 'libretro', str(output)) == {'database': 'libretro', 'path': str(output), 'files': 2}
    assert (output / 'sub' / 'B.rdb').read_bytes() == (local / 'sub' / 'B.rdb').read_bytes()

    assert cast('dict[str, object]', _invoke(config, 'export', 'libretro', str(output)))['path'] == str(output / 'libretro')
    assert (output / 'libretro' / 'A.rdb').is_file()


def test_export_archive(config: Path) -> None:
    '''db export --archive MUST write the database files to an archive, named after the database in an existing directory.'''
    _lr_files(config)
    output = config.parent / 'out.zip'
    assert _invoke(config, 'export', '--archive', 'zip', 'libretro', str(output)) == {
        'database': 'libretro', 'path': str(output), 'files': 2,
    }
    with zipfile.ZipFile(output) as archive:
        assert sorted(archive.namelist()) == ['A.rdb', 'sub/B.rdb']

    report = cast('dict[str, object]', _invoke(config, 'export', '--archive', 'zip', 'libretro', str(config.parent)))
    assert report['path'] == str(config.parent / 'libretro.zip')
    assert [p.name for p in config.parent.iterdir() if p.name.startswith('.frit-')] == []


@pytest.mark.parametrize(('args', 'status', 'message'), [
    (('retroachievements', 'out'), 10, 'does not support exporting'),
    (('missing', 'out'), 12, 'Unknown database'),
    (('libretro', 'config.json'), 12, 'already exists'),
    (('--archive', 'zip', 'libretro', 'config.json'), 12, 'already exists'),
    (('--archive', 'gzip', 'libretro', 'out'), 2, 'not an archive format'),
    (('--flags', 'x', 'libretro', 'out'), 2, 'require --archive'),
])
def test_export_errors(config: Path, args: tuple[str, ...], status: int, message: str) -> None:
    '''db export MUST fail for unexportable or unknown databases, existing outputs, and invalid archive options.'''
    _lr_files(config)
    args = tuple(str(config.parent / arg) if arg in ('out', 'config.json') else arg for arg in args)
    result = CliRunner().invoke(CLI, ('-c', str(config), 'db', 'export', *args))
    assert result.exit_code == status, result.output
    assert message in result.stderr
    assert not (config.parent / 'out').exists()


def _redump_files(config: Path) -> None:
    '''Configure a local copy of the redump database holding one DAT.'''
    local = config.parent / 'redump'
    local.mkdir()
    (local / 'Alpha.dat').write_text('''<?xml version="1.0"?>
<datafile><header><name>Alpha</name><description>Alpha</description></header>
<game name="Sample"><description>Sample</description><rom name="sample.bin" size="1" crc="d202ef8d"/></game>
</datafile>''')
    settings = json.loads(config.read_text())
    settings['plugins']['frit.core.dat.databases']['redump'] = {'discover_paths': [str(local)]}
    settings['concurrency'] = {'readers': 4}
    config.write_text(json.dumps(settings))


def test_several_databases_in_parallel(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Commands given several database IDs MUST run on them at once, keying the output by database ID.'''
    from threading import Barrier

    from frit.core.dat.plugin import DatabasePlugin

    _lr_files(config)
    _redump_files(config)
    barrier = Barrier(2, timeout=10)
    original = DatabasePlugin.clean

    def clean(self: DatabasePlugin[Any], *, parsed: bool = False) -> None:
        barrier.wait()
        original(self, parsed=parsed)

    monkeypatch.setattr(DatabasePlugin, 'clean', clean)
    assert _invoke(config, 'clean', 'libretro,redump', '--parsed') == {
        'libretro': {'database': 'libretro', 'parsed': True},
        'redump': {'database': 'redump', 'parsed': True},
    }

    report = cast('dict[str, dict[str, object]]', _invoke(config, 'status', 'redump', 'libretro', 'redump'))
    assert list(report) == ['redump', 'libretro']
    assert report['redump']['sources'] == [str(config.parent / 'redump' / 'Alpha.dat')]
    assert cast('dict[str, object]', _invoke(config, 'status', 'libretro,libretro'))['format'] == 'libretro-rdb'


def test_update_several_databases(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''db update MUST update several databases into one shared progress display, and check flags against all of them.'''
    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        (target / 'A.rdb').write_bytes(_make_rdb('A'))
        return tuple(target.rglob('*.rdb'))

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    # Rich draws no live frames on a dumb terminal, which the caller's TERM may select.
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    _redump_files(config)
    expected = {
        'libretro': {'database': 'libretro', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': []},
        'redump': {'database': 'redump', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': []},
    }
    result = CliRunner().invoke(CLI, ('-c', str(config), 'db', 'update', '--progress', 'libretro', 'redump'))
    assert result.exit_code == 0, result.output
    assert 'libretro: Parsing database files' in result.stderr
    assert 'redump: Parsing database files' in result.stderr
    assert _invoke(config, 'update', '--force', 'libretro,redump') == expected

    for args, message in (
        (('libretro', 'redump', '--include-legacy'), 'only supported for lost_level_archive'),
        (('libretro', 'redump', '--regular'), 'only supported for nointro'),
        (('redump', 'bizhawk', '--match', '*'), 'does not support match values'),
    ):
        result = CliRunner().invoke(CLI, ('-c', str(config), 'db', 'update', *args))
        assert result.exit_code == 2
        assert message in ' '.join(result.output.replace('│', ' ').split())


@pytest.mark.parametrize('selection', [(), ('--match', '1,11')])
@pytest.mark.usefixtures('stub_ra_transport')
def test_update_retroachievements_progress(config: Path, monkeypatch: pytest.MonkeyPatch, selection: tuple[str, ...]) -> None:
    '''RetroAchievements updates MUST show console names and count completed consoles.'''
    from frit.core.dat.retroachievements.api import HTTPReply, RetroAchievementsClient

    def request(
        self: RetroAchievementsClient, endpoint: str, *, last_modified: str | None = None, **params: int,
    ) -> tuple[HTTPReply, object]:
        if endpoint == 'API_GetConsoleIDs.php':
            return HTTPReply(body=b''), [{'ID': 1, 'Name': 'Mega Drive'}, {'ID': 11, 'Name': 'Master System'}]
        return HTTPReply(body=b''), []

    monkeypatch.setattr(RetroAchievementsClient, 'request_cached', request)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    settings = json.loads(config.read_text())
    settings['plugins']['frit.core.dat.databases']['retroachievements'] = {'api_key': 'k' * 4}
    config.write_text(json.dumps(settings))
    result = CliRunner().invoke(CLI, ('-c', str(config), 'db', 'update', '--progress', *selection, 'retroachievements'))
    assert result.exit_code == 0, result.output
    assert 'Mega Drive' in result.stderr
    assert 'Master System' in result.stderr
    assert any('Fetching consoles' in line and '1/2' in line for line in result.stderr.splitlines())
    assert any('Fetching consoles' in line and '2/2' in line for line in result.stderr.splitlines())


def test_update_progress_dumb_terminal(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''db update --progress MUST succeed on a dumb terminal without drawing live progress rows.'''
    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        (target / 'A.rdb').write_bytes(_make_rdb('A'))
        return tuple(target.rglob('*.rdb'))

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    monkeypatch.setenv('TERM', 'dumb')
    monkeypatch.setenv('COLUMNS', '100')
    _redump_files(config)
    result = CliRunner().invoke(CLI, ('-c', str(config), 'db', 'update', '--progress', 'libretro', 'redump'))
    assert result.exit_code == 0, result.output
    assert 'Parsing database files' not in result.stderr
    assert 'libretro' in result.stdout
    assert 'redump' in result.stdout


def test_several_databases_failures(config: Path) -> None:
    '''A failing database MUST NOT stop the others, and MUST give the exit status of the first failure.'''
    _lr_files(config)
    result = CliRunner().invoke(CLI, ('-c', str(config), '--output-format', 'json', 'db', 'status', 'missing', 'libretro'))
    assert result.exit_code == 12
    assert list(json.loads(result.stdout)) == ['libretro']
    assert 'Unknown database' in result.stderr

    result = CliRunner().invoke(CLI, ('-c', str(config), '--output-format', 'json', 'db', 'clean', 'missing', 'other'))
    assert result.exit_code == 12
    assert result.stdout == ''

    for value in ('libretro,', ','):
        result = CliRunner(env={'COLUMNS': '240'}).invoke(CLI, ('-c', str(config), 'db', 'status', value))
        assert result.exit_code == 2
        assert 'Expected a comma-separated list of database IDs' in result.output

    assert CliRunner().invoke(CLI, ('-c', str(config), 'db', 'status')).exit_code == 2


def test_export_several_databases(config: Path) -> None:
    '''db export MUST export several databases into the directory DEST, creating it, each named after its database.'''
    _lr_files(config)
    _redump_files(config)
    output = config.parent / 'out'
    assert _invoke(config, 'export', 'libretro', 'redump', str(output)) == {
        'libretro': {'database': 'libretro', 'path': str(output / 'libretro'), 'files': 2},
        'redump': {'database': 'redump', 'path': str(output / 'redump'), 'files': 1},
    }
    assert (output / 'redump' / 'Alpha.dat').is_file()

    archives = config.parent / 'archives'
    result = CliRunner().invoke(CLI, (
        '-c', str(config), '--output-format', 'json', 'db', 'export', '--progress', '--archive', 'zip',
        'libretro,retroachievements', 'redump', str(archives),
    ))
    assert result.exit_code == 10
    assert json.loads(result.stdout) == {
        'libretro': {'database': 'libretro', 'path': str(archives / 'libretro.zip'), 'files': 2},
        'redump': {'database': 'redump', 'path': str(archives / 'redump.zip'), 'files': 1},
    }
    assert 'does not support exporting' in result.stderr

    result = CliRunner().invoke(CLI, ('-c', str(config), 'db', 'export', '--archive', 'zip', 'libretro', 'redump', str(archives)))
    assert result.exit_code == 12
    assert 'already exists' in result.stderr

    result = CliRunner().invoke(CLI, ('-c', str(config), 'db', 'export', 'libretro', 'redump', str(config)))
    assert result.exit_code == 2
    assert 'Cannot create the directory' in result.output


def test_dat_match_several_databases(config: Path, get_test_data: Callable[[str], Path]) -> None:
    '''dat match MUST load several databases given with --db, and fail if any of them cannot be loaded.'''
    rom = get_test_data('synthetic.sms')
    _local_database(config.parent / 'lr_db', rom)
    _redump_files(config)
    args = ('-c', str(config), '--output-format', 'json', 'dat', 'match', '--no-autopatch', '--progress')

    result = CliRunner().invoke(CLI, (*args, '--db', 'libretro,redump', str(rom)))
    assert result.exit_code == 0, result.output
    assert [match['entry'] for match in json.loads(result.stdout[result.stdout.index('{'):])['matches']] == [
        'Synthetic Game',
    ]

    result = CliRunner().invoke(CLI, (*args, '--db', 'redump,missing', str(rom)))
    assert result.exit_code == 12
    assert 'Failed to load the missing database' in result.stderr


def test_terms_prompt_pauses_display(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The DAT-o-MATIC prompt MUST pause a shared progress display while it waits for an answer.'''
    from frit.frontend.cli.db import update

    calls: list[str] = []

    class _Display:
        __slots__ = ()

        def stop(self: Self) -> None:
            calls.append('stop')

        def start(self: Self) -> None:
            calls.append('start')

    def confirm(url: str) -> bool:
        calls.append(url)
        return True

    monkeypatch.setattr(update, '_confirm_dat_o_matic_terms', confirm)
    assert update._terms_prompt(cast('Any', _Display()))('url') is True
    assert update._terms_prompt(None)('other') is True
    assert calls == ['stop', 'url', 'start', 'other']


def test_databases_progress_status(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Several databases without a progress display MUST show a status, and one database MUST get no shared display.'''
    labels: list[str] = []

    @contextmanager
    def status(label: str) -> Iterator[None]:
        labels.append(label)
        yield

    monkeypatch.setattr(_databases, 'show_progress', lambda stream: False)
    monkeypatch.setattr(_databases, 'processing_status', status)
    with _databases.databases_progress(('a',), 'one') as display:
        assert display is None
    with _databases.databases_progress(('a', 'b'), 'two') as display:
        assert display is None
    assert labels == ['two']


def test_prefixed_fetch_progress() -> None:
    '''Fetch progress on a shared display MUST label each step with the database ID.'''
    tasks: list[object] = []

    class _Display:
        __slots__ = ()

        def add_task(self: Self, label: str, **kwargs: object) -> str:
            tasks.append(('add', label))
            return label

        def update(self: Self, task: str, **kwargs: object) -> None:
            tasks.append(('update', task))

        def remove_task(self: Self, task: str) -> None:
            tasks.append(('remove', task))

    with _databases.fetch_progress(display=cast('Any', _Display()), prefix='redump') as progress:
        assert progress is not None
        with progress('Fetching', 1, _databases.ProgressUnit.ITEMS) as step:
            step.advance()

    assert tasks == [('add', 'redump: Fetching'), ('update', 'redump: Fetching'), ('remove', 'redump: Fetching')]


def test_export_container_failure(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''db export MUST report a failure to write an archive for the database it happened for.'''
    from frit.frontend.cli.db import export
    from frit.frontend.cli.util import CLIError

    def fail(*args: object) -> None:
        raise CLIError('synthetic write failure')

    _lr_files(config)
    monkeypatch.setattr(export, '_write_container', fail)
    result = CliRunner().invoke(CLI, ('-c', str(config), 'db', 'export', '--archive', 'zip', 'libretro', str(config.parent / 'x.zip')))
    assert result.exit_code == 12
    assert 'Exporting the libretro database failed: synthetic write failure' in result.stderr


@pytest.mark.parametrize('terminal', (True, False))
def test_databases_progress_display(monkeypatch: pytest.MonkeyPatch, terminal: bool) -> None:
    '''The shared display MUST group the rows of each database, and print stderr and Rich log records above it on a terminal.'''
    import io
    import logging
    import sys

    from rich.console import Console
    from rich.logging import RichHandler

    from frit.frontend.cli._progress import GroupedProgress

    class _Stream(io.StringIO):
        __slots__ = ()

        def isatty(self: Self) -> bool:
            return terminal

    stdout, stderr = _Stream(), _Stream()
    monkeypatch.setattr(sys, 'stdout', stdout)
    monkeypatch.setattr(sys, 'stderr', stderr)
    monkeypatch.setattr(_databases, 'show_progress', lambda stream: True)
    to_stderr = RichHandler(console=Console(stderr=True))
    to_file = RichHandler(console=Console(file=io.StringIO()))
    root = logging.getLogger()
    monkeypatch.setattr(root, 'handlers', [to_stderr, to_file, logging.NullHandler()])
    original = to_stderr.console

    with _databases.databases_progress(('a', 'b'), 'label') as display:
        assert isinstance(display, GroupedProgress)
        assert (to_stderr.console is display.console) is terminal
        assert to_file.console is not display.console
        assert display.live._redirect_stderr is terminal

    assert to_stderr.console is original


def test_implicit_parse_failures(config: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    '''Implicit parsing MUST keep using the previous data if no file can be parsed, and warn about it and incomplete data.'''
    def fetch(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        (target / 'Good.rdb').write_bytes(_make_rdb('Good'))
        return tuple(target.rglob('*.rdb'))

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch)
    assert cast('dict[str, object]', _invoke(config, 'update', 'libretro'))['databases'] == 1
    # Invoking the CLI replaced the handlers of the root logger.
    logging.getLogger().addHandler(caplog.handler)
    plugin = _databases.get_database('libretro')
    good = fetched_files_path(plugin) / 'Good.rdb'
    good.write_bytes(b'RARCHDB\0' + bytes(8))
    os.utime(good, ns=(1, 1))

    collection = _databases.database_collection(plugin, label='Parsing', quiet=True)
    assert [database.name for database in collection] == ['Good']
    assert 'previously parsed data is used' in caplog.text

    (fetched_files_path(plugin) / 'Other.rdb').write_bytes(_make_rdb('Other'))
    caplog.clear()
    collection = _databases.database_collection(plugin, label='Parsing', quiet=True)
    assert [database.name for database in collection] == ['Other']
    assert 'is incomplete, as 1 of its files could not be parsed' in caplog.text

    (fetched_files_path(plugin) / 'Other.rdb').unlink()
    plugin.clean(parsed=True)
    good = fetched_files_path(plugin) / 'Good.rdb'
    good.write_bytes(b'RARCHDB\0' + bytes(8))

    with pytest.raises(DatabaseError, match=r'could not be parsed \(None of the files'):
        _databases.database_collection(plugin, label='Parsing', quiet=True)

    def fetch_bad(url: str, target: Path, /, **kwargs: object) -> tuple[Path, ...]:
        (target / 'Good.rdb').write_bytes(b'RARCHDB\0' + bytes(8))
        return tuple(target.rglob('*.rdb'))

    monkeypatch.setattr(dblibretro, 'fetch_database', fetch_bad)
    result = CliRunner().invoke(CLI, ('-c', str(config), '--output-format', 'json', 'db', 'update', 'libretro', '--force'))
    assert result.exit_code == ExitStatus.BAD_DAT
    assert 'None of the files' in result.output


def test_status_reports_size_error(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def inaccessible(_root: Path) -> int:
        raise OSError('size unavailable')

    monkeypatch.setattr(status_module, '_files_size', inaccessible)
    report = cast('dict[str, object]', _invoke(config, 'status', 'libretro'))
    assert report['error'] == 'size unavailable'


def test_files_size_ignores_disappearing_entries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    retained = tmp_path / 'retained'
    retained.write_bytes(b'data')
    vanished = tmp_path / 'vanished'

    def entries(_root: Path, pattern: str) -> Iterator[Path]:
        assert pattern == '*'
        yield vanished
        yield retained

    monkeypatch.setattr(type(tmp_path), 'rglob', entries)
    assert status_module._files_size(tmp_path) == 4


def test_status_reports_unavailable_state_without_sizes(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable(_root: Path) -> int:
        pytest.fail('A database with unavailable state should not have its files scanned')

    def status(_self: object, *, paths: bool = False) -> dict[str, object]:
        assert paths
        return {'error': 'state unavailable'}

    monkeypatch.setattr(status_module, '_files_size', unavailable)
    monkeypatch.setattr(dblibretro.LibretroDatabasePlugin, 'status', status)
    assert _invoke(config, 'status', 'libretro') == {'error': 'state unavailable'}
