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

lazy from frit.core.dat.diskcache import DiskCache
lazy from frit.core.dat.libretro import LibretroFetchError, fetch_database
lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.core.rom.hash import LibRetroCRC
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.rom.info import info

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final, Self

    from frit.core.dat.libretro import FetchProgress


class _Packer(Protocol):
    def packb(self: Self, value: object, /) -> bytes: ...


_MSGPACK: Final = cast('_Packer', import_module('msgpack'))


def _make_rdb(records: tuple[dict[str, object], ...]) -> bytes:
    body = b''.join(_MSGPACK.packb(record) for record in records) + _MSGPACK.packb(None)
    offset = 0x10 + len(body)
    return b'RARCHDB\0' + offset.to_bytes(8, 'big') + body + _MSGPACK.packb({'count': len(records)})


@pytest.fixture
def lr_config(tmp_path: Path) -> Path:
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({
        'version': 0,
        'libretro': {'local-db': 'lr_db', 'db-source': 'https://example.com/database-rdb.zip'},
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
    assert loading_options <= {p.name for p in module.lookup.params}


def test_lookup(lr_config: Path, get_test_data: Callable[[str], Path]) -> None:
    '''lr lookup MUST match ROMs against local RDB files and fail when local-db is missing.'''
    path = get_test_data('synthetic.sms')
    rom = SMSModern(path, autopatch=False)
    runner = CliRunner()

    missing = runner.invoke(CLI, ('-c', str(lr_config), 'lr', 'lookup', '--no-autopatch', str(path)))
    assert missing.exit_code != 0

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


@pytest.mark.parametrize('workers', (0, 2))
def test_lookup_worker_pool(workers: int, lr_config: Path, get_test_data: Callable[[str], Path], cache_home: Path) -> None:
    '''lr lookup MUST cache uncached databases with `concurrency.workers` worker processes, with the same result.'''
    path = get_test_data('synthetic.sms')
    rom = SMSModern(path, autopatch=False)
    crc = rom.hashes['crc32']
    assert crc is not None
    config = json.loads(lr_config.read_text())
    config['concurrency'] = {'workers': workers}
    lr_config.write_text(json.dumps(config))
    root = lr_config.parent / 'lr_db'
    root.mkdir()
    record = {'name': 'Synthetic Game', 'rom_name': 'synthetic.sms', 'size': path.stat().st_size, 'crc': bytes.fromhex(crc)}
    (root / 'Sega - Master System.rdb').write_bytes(_make_rdb((record,)))
    (root / 'Sega - Game Gear.rdb').write_bytes(_make_rdb(({'name': 'Other', 'crc': bytes.fromhex('01234567')},)))
    module = import_module('frit.frontend.cli.lr.lookup')
    pools: list[object] = []
    real = module.get_executor

    def get_executor() -> object:
        pool = real()
        pools.append(pool)
        return pool

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(module, 'get_executor', get_executor)
        result = CliRunner().invoke(CLI, ('-c', str(lr_config), '--output-format', 'json', 'lr', 'lookup', '--no-autopatch', str(path)))

    assert result.exit_code == 0, result.output
    assert len(pools) == 1
    assert (pools[0] is not None) == bool(workers)
    data = json.loads(result.stdout)
    assert [match['entry'] for match in data['matches']] == ['Synthetic Game']
    assert data['errors'] == []
    assert DiskCache(cache_home / 'dats').stat().entries == 2


@pytest.mark.parametrize(('report_format', 'workers', 'override'), (('csv', 0, False), ('json', 2, True), ('yaml', 0, True)))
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
    assert json.loads(result.stdout) == {'reported': 2, 'matched': 1, 'ignored': 1, 'errors': 0}

    output = tmp / f'frit-lr-report.{report_format}'
    archive_path = os.path.join('archive.zip', 'game.sms')
    identifier = None if report_format == 'yaml' else f'{crc.hex()}|crc'
    other_id = None if report_format == 'yaml' else f'{zlib.crc32(other):08x}|crc'
    columns = ['path', 'libretro_id', 'database', 'name', 'rom_name']
    expected = [
        [archive_path, identifier, 'Master System', 'Game', 'original.sms'],
        [archive_path, identifier, 'Master System', None, 'alternate.sms'],
        [archive_path, identifier, 'Other', 'Name only', None],
        [os.path.join('nested', 'other.sms'), other_id, None, None, None],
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


@pytest.mark.parametrize(('command', 'workers'), (('lookup', 2), ('report', 0), ('report', 2)))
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
        args = ('--no-autopatch', str(rom))
    else:
        roms = lr_config.parent / 'roms'
        roms.mkdir()
        (roms / rom.name).write_bytes(rom.read_bytes())
        args = (str(roms), str(lr_config.parent / 'report.csv'))

    result = CliRunner().invoke(CLI, ('-c', str(lr_config), '--output-format', output_format, 'lr', command, *args))
    assert result.exit_code == 0, result.output
    stdout = unstyle(result.stdout)
    label = 'Loading database files'
    stage = 'Querying libretro database' if command == 'lookup' else 'Generating Report'
    assert stage not in result.stdout
    assert (stage in result.stderr) is (output_format == 'human' and terminal)
    if output_format == 'human' and terminal:
        assert any(label in line and '2/2' in line for line in stdout.splitlines())
        if command == 'report':
            assert stdout.index(label) < stdout.index('Scanning paths')
    else:
        assert label not in stdout
        if output_format == 'json':
            assert isinstance(json.loads(stdout), dict)


def test_report_missing_database(lr_config: Path) -> None:
    '''An absent default database directory MUST fail without creating the report.'''
    tmp = lr_config.parent
    output = tmp / 'report.csv'
    result = CliRunner().invoke(CLI, ('-c', str(lr_config), 'lr', 'report', str(tmp), str(output)))
    assert result.exit_code != 0
    assert 'Local libretro database directory does not exist' in result.output
    assert not output.exists()


def test_fetch(lr_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''lr fetch MUST download to configured or explicit path, prompt on existing files, and support --force without -f.'''
    module = import_module('frit.frontend.cli.lr.fetch')
    calls: list[tuple[str, Path]] = []

    def fake_fetch(
        source_url: str, target_dir: Path, *, connection_retries: int, progress: FetchProgress | None,
    ) -> tuple[Path, ...]:
        assert connection_retries == 3
        assert progress is None
        calls.append((source_url, target_dir))
        target_dir.mkdir(parents=True, exist_ok=True)
        out = target_dir / 'Test.rdb'
        out.write_bytes(b'rdb')
        return (out,)

    monkeypatch.setattr(module, 'fetch_database', fake_fetch)
    runner = CliRunner()

    # Fresh directory: no prompt needed
    res1 = runner.invoke(CLI, ('-c', str(lr_config), 'lr', 'fetch'))
    assert res1.exit_code == 0, res1.output
    assert calls == [('https://example.com/database-rdb.zip', lr_config.parent / 'lr_db')]

    # Existing files, user declines prompt
    calls.clear()
    res2 = runner.invoke(CLI, ('-c', str(lr_config), 'lr', 'fetch'), input='n\n')
    assert res2.exit_code == 0, res2.output
    assert calls == []

    # Existing files, user accepts prompt
    res3 = runner.invoke(CLI, ('-c', str(lr_config), 'lr', 'fetch'), input='y\n')
    assert res3.exit_code == 0, res3.output
    assert calls == [('https://example.com/database-rdb.zip', lr_config.parent / 'lr_db')]

    # Existing files, --force skips prompt
    calls.clear()
    res4 = runner.invoke(CLI, ('-c', str(lr_config), 'lr', 'fetch', '--force'))
    assert res4.exit_code == 0, res4.output
    assert calls == [('https://example.com/database-rdb.zip', lr_config.parent / 'lr_db')]

    # -f alias MUST NOT exist
    res5 = runner.invoke(CLI, ('-c', str(lr_config), 'lr', 'fetch', '-f'))
    assert res5.exit_code != 0

    # Explicit PATH argument
    calls.clear()
    custom = lr_config.parent / 'custom_db'
    res6 = runner.invoke(CLI, ('-c', str(lr_config), 'lr', 'fetch', str(custom)))
    assert res6.exit_code == 0, res6.output
    assert calls == [('https://example.com/database-rdb.zip', custom)]

    # Fetch error exits non-zero
    def failing_fetch(
        source_url: str, target_dir: Path, *, connection_retries: int, progress: FetchProgress | None,
    ) -> tuple[Path, ...]:
        raise LibretroFetchError('download failed')

    monkeypatch.setattr(module, 'fetch_database', failing_fetch)
    res7 = runner.invoke(CLI, ('-c', str(lr_config), 'lr', 'fetch', '--force'))
    assert res7.exit_code != 0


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
    '''Fetch MUST show both progress bars only for human output on a terminal.'''
    from click import unstyle
    from click.testing import _NamedTextIOWrapper

    module = import_module('frit.frontend.cli.lr.fetch')
    buf = io.BytesIO()
    with ZipFile(buf, 'w') as archive:
        archive.writestr('First.rdb', b'first')
        archive.writestr('Second.rdb', b'second')
    monkeypatch.setattr(module, 'fetch_database', partial(fetch_database, transport=lambda _: buf.getvalue()))
    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: interactive)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('COLUMNS', '100')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')

    result = CliRunner().invoke(CLI, ('-c', str(lr_config), '--output-format', output_format, 'lr', 'fetch'))
    assert result.exit_code == 0, result.output
    assert ('Loading plugins' in result.stderr) is visible
    if visible:
        lines = unstyle(result.stdout).splitlines()
        assert any('Downloading database archive' in line and f'{buf.tell()}/? bytes' in line for line in lines)
        assert any('Extracting database archive' in line and '2/2' in line for line in lines)
    else:
        assert result.stdout == ''
