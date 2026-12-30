# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Integration tests for libretro CLI commands.'''

from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast
lazy import csv
lazy import io
lazy import json
lazy import os
lazy import zlib

lazy from functools import partial
lazy from zipfile import ZipFile

import pytest
lazy import yaml

lazy from click.testing import CliRunner

lazy from frit.core.dat.databases import libretro as dblibretro
lazy from frit.core.dat.libretro import LibretroFetchError, fetch_database
lazy from frit.core.dat.plugin import database_plugin
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.rom.hash import LibRetroCRC
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.rom.info import info
lazy from frit.frontend.cli.util import ExitStatus
lazy from tests.dolphin_images import build_gamecube_image
lazy from tests.frontend.cli.helpers import log_messages
lazy from tests.frontend.report_library import make_report_library
lazy from tests.helpers import FetchGeneration

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any, Final, Self

    from frit.core.dat.plugin import FetchProgress


class _Packer(Protocol):
    __slots__ = ()

    def packb(self: Self, value: object, /) -> bytes: ...


_MSGPACK: Final = cast('_Packer', import_module('msgpack'))


def _make_rdb(records: tuple[dict[str, object], ...]) -> bytes:
    body = b''.join(_MSGPACK.packb(record) for record in records) + _MSGPACK.packb(None)
    offset = 0x10 + len(body)
    return b'RARCHDB\0' + offset.to_bytes(8, 'big') + body + _MSGPACK.packb({'count': len(records)})


@pytest.fixture
def lr_config(tmp_path: Path, database_manager: object) -> Path:
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({
        'version': 1,
        'state-dir': str(tmp_path / 'state'),
        'plugins': {'frit.core.dat.databases': {'libretro': {
            'source_url': 'https://example.com/database-rdb.zip', 'discover_paths': [str(tmp_path / 'lr_db')],
        }}},
    }))
    return config


def test_crc_and_options(get_test_data: Callable[[str], Path]) -> None:
    '''lr crc MUST print the libretro CRC of the ROM.'''
    path = get_test_data('synthetic.sms')
    expected = SMSModern(path, autopatch=False).hashes['libretro_crc']
    runner = CliRunner()
    for output in ('human', 'yaml', 'json', 'json-terse'):
        result = runner.invoke(CLI, ('--output-format', output, 'lr', 'crc', '--no-autopatch', str(path)))
        assert result.exit_code == 0, result.output
        if output == 'human':
            assert result.stdout == f'{expected}\n'
    module = import_module('frit.frontend.cli.lr.lookup')
    loading_options = {p.name for p in info.params} - {'skip_hashes', 'hashes'}
    assert loading_options - {'raw_fallback'} <= {p.name for p in module.lookup.params}


def test_lookup(lr_config: Path, get_test_data: Callable[[str], Path]) -> None:
    '''lr lookup MUST match ROMs against the libretro database kept by RetroArch, and fail when there is none.'''
    path = get_test_data('synthetic.sms')
    rom = SMSModern(path, autopatch=False)
    runner = CliRunner()

    missing = runner.invoke(CLI, ('-c', str(lr_config), 'lr', 'lookup', '--no-autopatch', str(path)))
    assert missing.exit_code != 0
    assert 'frit db update libretro' in missing.stderr

    root = lr_config.parent / 'lr_db'
    root.mkdir()
    crc = rom.hashes['crc32']
    assert crc is not None
    (root / 'Sega - Master System.rdb').write_bytes(_make_rdb(({
        'name': 'Synthetic Game',
        'rom_name': 'synthetic.sms',
        'size': path.stat().st_size,
        'crc': bytes.fromhex(crc),
    },)))
    result = runner.invoke(CLI, ('-c', str(lr_config), '--output-format', 'json', 'lr', 'lookup', '--no-autopatch', str(path)))
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data['matched'] is True
    assert data['matches'][0]['entry'] == 'Synthetic Game'
    assert data['errors'] == []


def test_lookup_parses_changes(lr_config: Path, get_test_data: Callable[[str], Path]) -> None:
    '''lr lookup MUST parse the database again only when its files change.'''
    path = get_test_data('synthetic.sms')
    crc = SMSModern(path, autopatch=False).hashes['crc32']
    assert crc is not None
    root = lr_config.parent / 'lr_db'
    root.mkdir()
    database = root / 'Sega - Master System.rdb'
    database.write_bytes(_make_rdb(({'name': 'First', 'crc': bytes.fromhex(crc)},)))
    args = ('-c', str(lr_config), '--output-format', 'json', 'lr', 'lookup', '--no-autopatch', str(path))
    runner = CliRunner()
    parsed = lr_config.parent / 'state' / 'libretro' / 'parsed'

    assert [m['entry'] for m in json.loads(runner.invoke(CLI, args).stdout)['matches']] == ['First']
    generations = sorted(p.name for p in parsed.iterdir() if p.is_dir())
    assert [m['entry'] for m in json.loads(runner.invoke(CLI, args).stdout)['matches']] == ['First']
    assert sorted(p.name for p in parsed.iterdir() if p.is_dir()) == generations

    database.write_bytes(_make_rdb(({'name': 'Second', 'crc': bytes.fromhex(crc)}, {'name': 'Other', 'crc': bytes(4)})))
    os.utime(database, ns=(1, 1))
    assert [m['entry'] for m in json.loads(runner.invoke(CLI, args).stdout)['matches']] == ['Second']
    assert sorted(p.name for p in parsed.iterdir() if p.is_dir()) != generations


@pytest.mark.parametrize(('report_format', 'workers', 'override'), (
    ('csv', 0, False),
    pytest.param('json', 2, True, marks=pytest.mark.sandbox_unsafe),
    ('yaml', 0, True),
))
def test_report(
    report_format: str,
    workers: int,
    override: bool,
    lr_config: Path,
    get_test_data: Callable[[str], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The report MUST include every match and keep ROMs with no match or no ID.'''
    tmp = lr_config.parent
    monkeypatch.chdir(tmp)
    config = json.loads(lr_config.read_text())
    config['concurrency'] = {'workers': workers}
    lr_config.write_text(json.dumps(config), encoding='utf-8')
    roms = tmp / 'roms'
    (roms / 'nested').mkdir(parents=True)
    data = get_test_data('synthetic.sms').read_bytes()
    with ZipFile(roms / 'archive.zip', 'w') as archive:
        archive.writestr('game.sms', data)
    other = bytes([data[0] ^ 1]) + data[1:]
    (roms / 'nested' / 'other.sms').write_bytes(other)
    (roms / 'readme.txt').write_text('not a ROM', encoding='utf-8')
    databases = tmp / ('alternate' if override else 'lr_db')
    (databases / 'nested').mkdir(parents=True)
    crc = zlib.crc32(data).to_bytes(4, 'big')
    (databases / 'Master System.rdb').write_bytes(_make_rdb((
        {'name': 'Game', 'rom_name': 'original.sms', 'crc': crc, 'size': len(data)},
        {'rom_name': 'alternate.sms', 'crc': crc, 'size': len(data)},
    )))
    (databases / 'nested' / 'Other.rdb').write_bytes(_make_rdb(({'name': 'Name only', 'crc': crc, 'size': len(data)},)))

    if report_format == 'yaml':
        monkeypatch.setattr(LibRetroCRC, 'value', property(lambda self: 'Not Supported'))

    args = ('-c', str(lr_config), '--output-format', 'json', 'lr', 'report', '--report-format', report_format)
    alternate = ('--database-path', str(databases)) if override else ()
    runner = CliRunner()
    result = runner.invoke(CLI, (*args, *alternate, str(roms)))
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {'reported': 2, 'matched': 1, 'filtered': 0, 'ignored': 1, 'errors': 0}

    output = tmp / f'frit-lr-report.{report_format}'
    archive_path = os.path.join('archive.zip', 'game.sms')
    identifier = None if report_format == 'yaml' else f'{crc.hex().upper()}|crc'
    other_id = None if report_format == 'yaml' else f'{zlib.crc32(other):08X}|crc'
    columns = ['path', 'libretro_id', 'libretro_derived_id', 'database', 'name', 'rom_name']
    expected = [
        [archive_path, identifier, identifier, 'Master System', 'Game', 'original.sms'],
        [archive_path, identifier, identifier, 'Master System', None, 'alternate.sms'],
        [archive_path, identifier, identifier, 'Other', 'Name only', None],
        [os.path.join('nested', 'other.sms'), other_id, other_id, None, None, None],
    ]
    if report_format == 'csv':
        with output.open(encoding='utf-8', newline='') as stream:
            assert list(csv.reader(stream)) == [columns, *[['' if value is None else value for value in row] for row in expected]]
    else:
        decode = json.loads if report_format == 'json' else yaml.safe_load
        rows = decode(output.read_text(encoding='utf-8'))
        assert all(list(row) == columns for row in rows)
        assert [list(row.values()) for row in rows] == expected

    duplicate = runner.invoke(CLI, (*args, *alternate, str(roms)))
    assert duplicate.exit_code != 0
    assert 'Output already exists' in duplicate.output


@pytest.mark.parametrize(('command', 'workers'), (
    ('lookup', 2),
    ('report', 0),
    pytest.param('report', 2, marks=pytest.mark.sandbox_unsafe),
    ('report-path', 0),
))
@pytest.mark.parametrize(('output_format', 'terminal'), (('human', True), ('human', False), ('json', True)))
def test_database_load_progress(
    command: str,
    workers: int,
    output_format: str,
    terminal: bool,
    lr_config: Path,
    get_test_data: Callable[[str], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Database loading progress MUST count database files and appear only for human terminal output.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: terminal)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')

    config = json.loads(lr_config.read_text())
    config['concurrency'] = {'workers': workers}
    lr_config.write_text(json.dumps(config), encoding='utf-8')
    root = lr_config.parent / 'lr_db'
    root.mkdir()
    for name in ('First.rdb', 'Second.rdb'):
        (root / name).write_bytes(_make_rdb(({'name': 'Other', 'crc': bytes.fromhex('01234567')},)))
    (root / 'readme.txt').write_text('Database files', encoding='utf-8')

    rom = get_test_data('synthetic.sms')
    if command == 'lookup':
        args: tuple[str, ...] = ('--no-autopatch', str(rom))
    else:
        roms = lr_config.parent / 'roms'
        roms.mkdir()
        (roms / rom.name).write_bytes(rom.read_bytes())
        args = (str(roms), str(lr_config.parent / 'report.csv'))
        if command == 'report-path':
            args = ('--database-path', str(root), *args)

    name = command.removesuffix('-path')
    result = CliRunner().invoke(CLI, ('-c', str(lr_config), '--output-format', output_format, 'lr', name, *args))
    assert result.exit_code == 0, result.output
    stderr = unstyle(result.stderr)
    # Databases given with --database-path are loaded through the DAT cache instead of being parsed by the database plugin.
    label = 'Loading database files' if command == 'report-path' else 'Parsing libretro database'
    stage = 'Querying libretro database' if command == 'lookup' else 'Generating Report'
    assert stage not in result.stdout
    assert label not in result.stdout
    if output_format == 'human' and terminal:
        assert any(label in line and '2/2' in line for line in stderr.splitlines())
        if name == 'report':
            assert stderr.index(label) < stderr.index('Scanning paths')
    else:
        assert label not in stderr
        assert stage not in stderr or output_format == 'human'
        if output_format == 'json':
            assert isinstance(json.loads(unstyle(result.stdout)), dict)


def test_report_missing_database(lr_config: Path) -> None:
    '''An absent default database directory MUST fail without creating the report.'''
    tmp = lr_config.parent
    output = tmp / 'report.csv'
    result = CliRunner().invoke(CLI, ('-c', str(lr_config), 'lr', 'report', str(tmp), str(output)))
    assert result.exit_code != 0
    assert 'The libretro database has not been fetched' in result.output
    assert not output.exists()


def test_fetch(lr_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''db update MUST fetch the libretro database from the configured URL and parse it.'''
    calls: list[tuple[str, Path, bool]] = []
    patterns: list[str | None] = []
    # The libretro database is fetched into a new generation holding a copy of the fetched files.
    target = cast('Path', FetchGeneration(lr_config.parent / 'state' / 'libretro' / 'fetched'))

    def fake_fetch(
        source_url: str, target_dir: Path, *, pattern: str | None, connection_retries: int, progress: FetchProgress | None, skip_unchanged: bool,
    ) -> tuple[Path, ...]:
        assert connection_retries == 3
        assert progress is None
        calls.append((source_url, target_dir, skip_unchanged))
        patterns.append(pattern)
        out = target_dir / 'Test.rdb'
        # Staged files may be shared with the published ones, so they are replaced rather than written in place.
        out.unlink(missing_ok=True)
        out.write_bytes(_make_rdb(({'name': 'Game', 'crc': bytes(4)},)))
        # Two seconds apart, as file systems such as FAT store times in units of 2 seconds.
        os.utime(out, (1_000_000_000 + 2 * len(calls), 1_000_000_000 + 2 * len(calls)))
        return (out,)

    monkeypatch.setattr(dblibretro, 'fetch_database', fake_fetch)
    runner = CliRunner()
    args = ('-c', str(lr_config), '--output-format', 'json', 'db', 'update', 'libretro')

    result = runner.invoke(CLI, args)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {'database': 'libretro', 'updated': True, 'databases': 1, 'incomplete': False, 'errors': []}
    assert calls == [('https://example.com/database-rdb.zip', target, True)]

    result = runner.invoke(CLI, (*args, '--force'))
    assert result.exit_code == 0, result.output
    assert patterns == [None, None]
    assert calls[1] == ('https://example.com/database-rdb.zip', target, False)

    # -f alias MUST NOT exist
    assert runner.invoke(CLI, (*args, '-f')).exit_code != 0

    # A destination PATH argument MUST NOT be accepted; it is taken as the ID of another database, which is unknown
    result = runner.invoke(CLI, (*args, str(lr_config.parent / 'custom_db')))
    assert result.exit_code == ExitStatus.BAD_DAT
    assert set(json.loads(result.stdout)) == {'libretro'}

    # Fetch error exits non-zero
    def failing_fetch(
        source_url: str, target_dir: Path, *, pattern: str | None, connection_retries: int, progress: FetchProgress | None,
        skip_unchanged: bool,
    ) -> tuple[Path, ...]:
        raise LibretroFetchError('download failed')

    monkeypatch.setattr(dblibretro, 'fetch_database', failing_fetch)
    result = runner.invoke(CLI, args)
    assert result.exit_code != 0
    assert 'Updating the libretro database failed: download failed' in result.stderr


@pytest.mark.parametrize(('output_format', 'interactive', 'visible'), (
    ('human', True, True),
    ('human', False, False),
    ('json', True, False),
    ('json-terse', True, False),
    ('yaml', True, False),
))
def test_fetch_progress(
    output_format: str, interactive: bool, visible: bool, lr_config: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Fetch MUST show progress bars for downloading, extracting, and parsing only for human output on a terminal.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    buf = io.BytesIO()
    with ZipFile(buf, 'w') as archive:
        archive.writestr('First.rdb', _make_rdb(({'name': 'First', 'crc': bytes(4)},)))
        archive.writestr('Second.rdb', _make_rdb(({'name': 'Second', 'crc': bytes(4)},)))
    monkeypatch.setattr(dblibretro, 'fetch_database', partial(fetch_database, transport=lambda _: buf.getvalue()))
    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: interactive)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')

    result = CliRunner().invoke(CLI, ('-c', str(lr_config), '--output-format', output_format, 'db', 'update', 'libretro'))
    assert result.exit_code == 0, result.output
    assert ('Loading plugins' in result.stderr) is visible
    lines = unstyle(result.stderr).splitlines()
    assert any('Downloading database archive' in line and f'{buf.tell()}/? bytes' in line for line in lines) is visible
    assert any('Extracting database archive' in line and '2/2' in line for line in lines) is visible
    assert any('Parsing database files' in line and '2/2' in line for line in lines) is visible


def test_worker_collection(lr_config: Path, tmp_path: Path) -> None:
    '''Scan workers MUST load the parsed libretro database, or the databases in the given directory.'''
    module = import_module('frit.frontend.cli.lr.report')
    root = tmp_path / 'lr_db'
    root.mkdir()
    (root / 'First.rdb').write_bytes(_make_rdb(({'name': 'First', 'crc': bytes(4)},)))
    # Listing the databases loads the database plugins with the configuration.
    assert CliRunner().invoke(CLI, ('-c', str(lr_config), 'db', 'list')).exit_code == 0
    database_plugin('libretro').populate()
    module._worker_collection.cache_clear()
    try:
        parsed = module._worker_collection((None, (), 1, tmp_path / 'cache', 0, None))
        assert [db.name for db in parsed] == ['First']
        module._worker_collection.cache_clear()
        scanned = module._worker_collection((root, (), 1, tmp_path / 'cache', 10, None))
        assert [db.name for db in scanned] == ['First']
        # Also exercise _describe with collection=None so it resolves via _worker_collection.
        from typing import cast

        from frit.core.types.exceptions import FRITException
        from frit.core.types.format import FormatMatch
        from frit.frontend._common.scan import ScanOptions

        rom_path = tmp_path / 'dummy.bin'
        rom_path.write_bytes(b'data')
        options = ScanOptions(
            root=tmp_path, autopatch=False, skip_formats=(), skip_patch_formats=(), skip_container_formats=(),
            patch_limits=cast('Any', None),
        )
        with pytest.raises(FRITException):
            module._describe(
                rom_path, FormatMatch.NO_MATCH, (), options, (root, (), 1, tmp_path / 'cache', 10, None), None, chosen=None,
            )
    finally:
        module._worker_collection.cache_clear()


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)))
def test_filtered(workers: int, lr_config: Path, get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''The ROM filtering options MUST select the records ROMs are looked up in and matched against, and be counted.'''
    tmp = lr_config.parent
    monkeypatch.chdir(tmp)
    config = json.loads(lr_config.read_text())
    config['concurrency'] = {'workers': workers}
    lr_config.write_text(json.dumps(config), encoding='utf-8')
    path = get_test_data('synthetic.sms')
    data = path.read_bytes()
    crc = zlib.crc32(data).to_bytes(4, 'big')
    databases = tmp / 'lr_db'
    databases.mkdir()
    (databases / 'Master System.rdb').write_bytes(_make_rdb((
        {'name': 'Game (USA)', 'crc': crc, 'size': len(data)},
        {'name': 'Game (Japan) (Beta)', 'crc': crc, 'size': len(data)},
    )))
    runner = CliRunner()
    lookup = ('-c', str(lr_config), '--output-format', 'json', 'lr', 'lookup', '--no-autopatch')

    result = runner.invoke(CLI, (*lookup, '--no-beta', '-R', 'usa', str(path)))
    assert result.exit_code == 0, result.output
    found = json.loads(result.stdout)
    assert ([match['entry'] for match in found['matches']], found['filtered']) == (['Game (USA)'], 1)

    result = runner.invoke(CLI, (*lookup, '-L', 'fr', str(path)))
    assert json.loads(result.stdout) | {'errors': []} == {'matched': False, 'matches': [], 'filtered': 2, 'errors': []}

    assert runner.invoke(CLI, (*lookup, '--no-device', str(path))).exit_code == 2
    assert runner.invoke(CLI, (*lookup, '--filter-category-regex', 'x', str(path))).exit_code == 2

    roms = tmp / 'roms'
    roms.mkdir()
    (roms / 'game.sms').write_bytes(data)
    report = ('-c', str(lr_config), '--output-format', 'json', 'lr', 'report', '--report-format', 'json')
    result = runner.invoke(CLI, (*report, '--only-beta', str(roms), str(tmp / 'beta.json')))
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {'reported': 1, 'matched': 1, 'filtered': 0, 'ignored': 0, 'errors': 0}
    assert [row['name'] for row in json.loads((tmp / 'beta.json').read_text(encoding='utf-8'))] == ['Game (Japan) (Beta)']

    result = runner.invoke(CLI, (*report, '-X', 'Game', str(roms), str(tmp / 'none.json')))
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {'reported': 1, 'matched': 0, 'filtered': 1, 'ignored': 0, 'errors': 0}
    identifier = f'{crc.hex().upper()}|crc'
    assert json.loads((tmp / 'none.json').read_text(encoding='utf-8')) == [{
        'path': 'game.sms', 'libretro_id': identifier, 'libretro_derived_id': identifier, 'database': None, 'name': None, 'rom_name': None,
    }]


def test_derived_identifier(lr_config: Path, tmp_path: Path) -> None:
    '''Images RetroArch identifies by the CRC32 of the file MUST match the entry for the serial number of the disc by default.'''
    roms = tmp_path / 'roms'
    roms.mkdir()
    path = roms / 'game.gcm'
    path.write_bytes(build_gamecube_image())
    databases = tmp_path / 'lr_db'
    databases.mkdir()
    database = databases / 'Nintendo - GameCube.rdb'
    database.write_bytes(_make_rdb(({'name': 'Test Game', 'serial': b'DL-DOL-GTSE-USA'},)))

    def run(*args: str) -> Any:
        result = CliRunner().invoke(CLI, ('-c', str(lr_config), '--output-format', 'json', *args))
        assert result.exit_code == ExitStatus.SUCCESS, result.output
        return json.loads(result.stdout)

    identifier = f'{zlib.crc32(path.read_bytes()):08X}|crc'
    assert (run('lr', 'crc', str(path)), run('lr', 'crc', '--derived', str(path))) == (identifier, 'DL-DOL-GTSE-USA|serial')

    for command in (('lr', 'lookup'), ('dat', 'match', str(database)), ('dat', 'match', '--min-match', 'derived_identifier', str(database))):
        assert [(match['entry'], match['kind']) for match in run(*command, str(path))['matches']] == [('Test Game', 'DERIVED_IDENTIFIER')]
    assert run('dat', 'match', '--min-match', 'IDENTIFIER', str(database), str(path))['matches'] == []

    output = tmp_path / 'lr.json'
    assert run('lr', 'report', '--report-format', 'json', str(roms), str(output))['matched'] == 1
    assert json.loads(output.read_text(encoding='utf-8')) == [{
        'path': 'game.gcm', 'libretro_id': identifier, 'libretro_derived_id': 'DL-DOL-GTSE-USA|serial',
        'database': 'Nintendo - GameCube', 'name': 'Test Game', 'rom_name': None,
    }]

    output = tmp_path / 'dat.json'
    assert run('dat', 'report', '--report-format', 'json', str(database), str(roms), str(output))['matched'] == 1
    assert [(row['game'], row['status']) for row in json.loads(output.read_text(encoding='utf-8'))] == [('Test Game', 'DERIVED_IDENTIFIER')]
    strict = run('dat', 'report', '--min-match', 'IDENTIFIER', str(database), str(roms), str(tmp_path / 'strict.csv'))
    assert (strict['matched'], strict['ignored']) == (0, 1)


@pytest.mark.parametrize('workers', (0, pytest.param(2, marks=pytest.mark.sandbox_unsafe)))
def test_recorded_report(workers: int, lr_config: Path, tmp_path: Path) -> None:
    '''The full output of the report for the report library MUST be as recorded.'''
    library = make_report_library(tmp_path / 'library')
    config = json.loads(lr_config.read_text()) | {'concurrency': {'workers': workers}}
    lr_config.write_text(json.dumps(config), encoding='utf-8')
    output = tmp_path / 'report.json'
    result = CliRunner().invoke(CLI, (
        '-c', str(lr_config), '--output-format', 'json', 'lr', 'report', '--report-format', 'json',
        '--database-path', str(library.rdbs), str(library.roms), str(output),
    ))
    assert result.exit_code == ExitStatus.SUCCESS, result.output
    library.check('cli-lr', {
        'errors': sorted(message for _, message in log_messages(result.stderr)),
        'rows': json.loads(output.read_text(encoding='utf-8')),
        'summary': json.loads(result.stdout),
    }, concurrent=workers > 0)
