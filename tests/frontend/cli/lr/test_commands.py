# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Integration tests for libretro CLI commands.'''

from importlib import import_module
from typing import TYPE_CHECKING, Protocol, cast
lazy import json

import pytest

lazy from click.testing import CliRunner

lazy from frit.core.formats.sega.sms import SMSModern
lazy from frit.dat.diskcache import DiskCache
lazy from frit.dat.libretro import LibretroFetchError
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.rom.info import info

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Final, Self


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
    assert {p.name for p in info.params} <= {p.name for p in module.lookup.params}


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


def test_fetch(lr_config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''lr fetch MUST download to configured or explicit path, prompt on existing files, and support --force without -f.'''
    module = import_module('frit.frontend.cli.lr.fetch')
    calls: list[tuple[str, Path]] = []

    def fake_fetch(source_url: str, target_dir: Path) -> tuple[Path, ...]:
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
    def failing_fetch(source_url: str, target_dir: Path) -> tuple[Path, ...]:
        raise LibretroFetchError('download failed')

    monkeypatch.setattr(module, 'fetch_database', failing_fetch)
    res7 = runner.invoke(CLI, ('-c', str(lr_config), 'lr', 'fetch', '--force'))
    assert res7.exit_code != 0
