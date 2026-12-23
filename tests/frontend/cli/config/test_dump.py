# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the configuration dump commands.'''

import json
import tomllib

from typing import TYPE_CHECKING
lazy import logging.config

lazy from pathlib import Path

import pytest
import yaml

lazy from click.testing import CliRunner

lazy from frit.config import Config, MCPConfig, load_config_file
lazy from frit.frontend.cli.config.dump import DUMP
lazy from frit.frontend.cli.core import CLI

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

#: Parsers for the output of each dump command.
LOADERS: Final[tuple[tuple[str, Callable[[str], object]], ...]] = (
    ('yaml', yaml.safe_load),
    ('toml', tomllib.loads),
    ('json', json.loads),
)

#: Dumped value of the `concurrency` key with its default values.
DEFAULT_CONCURRENCY_DUMP: Final = {'readers': -1, 'workers': -1}
#: Dumped value of the `exclude-formats` key when no formats are excluded.
NO_EXCLUDES: Final[dict[str, list[str]]] = {'rom': [], 'patch': [], 'container': [], 'dat': []}
DEFAULT_LIMITS_DUMP: Final[dict[str, int | dict[str, int]]] = {
    'max-expanded-size': 16 << 30,
    'patch': {
        'max-patch-size': 1 << 30,
        'max-decoded-size': 1 << 30,
        'max-output-size': 8 << 30,
        'max-normalization-size': 64 << 20,
        'max-records': 1_000_000,
        'max-metadata-size': 1 << 20,
    },
}
#: Dumped value of the `hashes` key when all hashes are selected.
DEFAULT_HASHES_DUMP: Final = ['crc32', 'md5', 'sha1', 'sha256', 'ra_hash', 'lr_crc']


def _default_mcp() -> dict[str, object]:
    '''Return the dumped value of the `mcp` key with its default values.'''
    return MCPConfig().model_dump(mode='json', exclude_none=True)


def _default_cache() -> dict[str, object]:
    '''Return the dump of the default cache configuration.'''
    return {
        'path': str(Config(version=1).cache.path), 'dat': {'disk-entries': 1000, 'mem-entries': 16},
        'rom-info': {'disk-entries': 10000, 'compression': 'auto'}, 'file-check-interval': 10.0,
    }


@pytest.fixture(autouse=True)
def no_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Keep logging configuration from being applied to the test process.'''
    monkeypatch.setattr(logging.config, 'dictConfig', lambda config: None)


@pytest.mark.parametrize(('name', 'load'), LOADERS)
def test_dump_default(name: str, load: Callable[[str], object]) -> None:
    '''The default configuration MUST be dumped without unset values.'''
    result = CliRunner().invoke(CLI, ('config', 'dump', name))
    assert result.exit_code == 0, result.output
    assert load(result.stdout) == {
        'version': 1,
        'concurrency': DEFAULT_CONCURRENCY_DUMP,
        'cache': _default_cache(),
        'state-dir': str(Config(version=1).state_dir),
        'logging': {'level': 'NONE'},
        'exclude-formats': NO_EXCLUDES,
        'limits': DEFAULT_LIMITS_DUMP,
        'hashes': DEFAULT_HASHES_DUMP,
        'raw-fallback': True,
        'verify-container-hashes': False,
        'sqlite': {'journal_mode': Config(version=1).sqlite.journal_mode, 'journal_size_limit': 0},
        'temp-files': {'compression-level': -16, 'max-memory-size': 134217728},
        'cli': {'autopatch': True, 'units': 'iec'},
        'mcp': _default_mcp(),
        'plugins': {},
    }


@pytest.mark.parametrize(('name', 'load'), LOADERS)
def test_dump_config_file(name: str, load: Callable[[str], object], config_home: Path) -> None:
    '''Values from the configuration file MUST be dumped.'''
    (config_home / 'config.yaml').write_text(
        'version: 1\ndats: dats\nlogging:\n  level: info\n  file: frit.log\nexclude-formats:\n  rom: [GBA]\n  patch: [ips]\n'
        'plugins:\n  frit.core.formats:\n    nintendo_wii:\n      wii_common_key: 00112233445566778899aabbccddeeff\n'
        'cli:\n  autopatch: false\n  units: MiB\n',
    )
    result = CliRunner().invoke(CLI, ('config', 'dump', name))
    assert result.exit_code == 0, result.output
    assert load(result.stdout) == {
        'version': 1,
        'concurrency': DEFAULT_CONCURRENCY_DUMP,
        'cache': _default_cache(),
        'state-dir': str(Config(version=1).state_dir),
        'dats': str(config_home / 'dats'),
        'logging': {'level': 'INFO', 'file': str(config_home / 'frit.log')},
        'exclude-formats': {'rom': ['GBA'], 'patch': ['ips'], 'container': [], 'dat': []},
        'limits': DEFAULT_LIMITS_DUMP,
        'hashes': DEFAULT_HASHES_DUMP,
        'raw-fallback': True,
        'verify-container-hashes': False,
        'sqlite': {'journal_mode': Config(version=1).sqlite.journal_mode, 'journal_size_limit': 0},
        'temp-files': {'compression-level': -16, 'max-memory-size': 134217728},
        'cli': {'autopatch': False, 'units': 'MiB'},
        'mcp': _default_mcp(),
        'plugins': {'frit.core.formats': {'nintendo_wii': {'wii_common_key': '00112233445566778899aabbccddeeff'}}},  # pragma: allowlist secret
    }


@pytest.mark.parametrize(('name', 'load'), LOADERS)
def test_dump_options(name: str, load: Callable[[str], object], config_home: Path, tmp_path: Path) -> None:
    '''Global options given on the command line MUST be applied to the dumped configuration, with absolute paths.'''
    (config_home / 'config.yaml').write_text('version: 1\nlogging:\n  level: info\ncli:\n  units: iso\n')
    result = CliRunner().invoke(CLI, ('-l', 'debug', '--log-file', 'frit.log', '--units', 'kB', 'config', 'dump', name))
    assert result.exit_code == 0, result.output
    assert load(result.stdout) == {
        'version': 1,
        'concurrency': DEFAULT_CONCURRENCY_DUMP,
        'cache': _default_cache(),
        'state-dir': str(Config(version=1).state_dir),
        'logging': {'level': 'DEBUG', 'file': str(Path('frit.log').absolute())},
        'exclude-formats': NO_EXCLUDES,
        'limits': DEFAULT_LIMITS_DUMP,
        'hashes': DEFAULT_HASHES_DUMP,
        'raw-fallback': True,
        'verify-container-hashes': False,
        'sqlite': {'journal_mode': Config(version=1).sqlite.journal_mode, 'journal_size_limit': 0},
        'temp-files': {'compression-level': -16, 'max-memory-size': 134217728},
        'cli': {'autopatch': True, 'units': 'kB'},
        'mcp': _default_mcp(),
        'plugins': {},
    }


@pytest.mark.parametrize('name', ('yaml', 'toml', 'json'))
def test_dump_round_trip(name: str, tmp_path: Path) -> None:
    '''Dumped configurations MUST load as the same configuration.'''
    source = tmp_path / 'source.json'
    source.write_text(json.dumps({
        'version': 1,
        'concurrency': DEFAULT_CONCURRENCY_DUMP,
        'cache': _default_cache(),
        'state-dir': str(Config(version=1).state_dir),
        'logging': {'level': 'error', 'file': 'logs/frit.log'},
        'exclude-formats': {'rom': ['nds'], 'container': ['zip']},
        'cli': {'autopatch': False},
        'plugins': {'off': None, 'also_off': False,
                    'frit.core.formats': {'nintendo_wii': {'wii_common_key': '00112233445566778899aabbccddeeff'}}},  # pragma: allowlist secret
    }))
    result = CliRunner().invoke(CLI, ('-c', str(source), 'config', 'dump', name))
    assert result.exit_code == 0, result.output
    dumped = tmp_path / 'dumped' / f'config.{name}'
    dumped.parent.mkdir()
    dumped.write_text(result.stdout)
    assert load_config_file(dumped) == load_config_file(source)


def test_dump_ignores_output_format() -> None:
    '''Dump commands MUST NOT be affected by `--output-format`.'''
    plain = CliRunner().invoke(CLI, ('config', 'dump', 'toml')).stdout
    result = CliRunner().invoke(CLI, ('--output-format', 'json', 'config', 'dump', 'toml'))
    assert result.exit_code == 0, result.output
    assert result.stdout == plain


def test_dump_yaml_document_start() -> None:
    '''YAML output MUST start with a document start marker.'''
    result = CliRunner().invoke(CLI, ('config', 'dump', 'yaml'))
    assert result.stdout.startswith('---\n')


@pytest.mark.parametrize(('name', 'load'), LOADERS)
def test_dump_standalone(name: str, load: Callable[[str], object]) -> None:
    '''Dump commands invoked without the top-level group MUST dump the default configuration.'''
    result = CliRunner().invoke(DUMP, (name,))
    assert result.exit_code == 0, result.output
    assert load(result.stdout) == {
        'version': 1,
        'concurrency': DEFAULT_CONCURRENCY_DUMP,
        'cache': _default_cache(),
        'state-dir': str(Config(version=1).state_dir),
        'logging': {'level': 'NONE'},
        'exclude-formats': NO_EXCLUDES,
        'limits': DEFAULT_LIMITS_DUMP,
        'hashes': DEFAULT_HASHES_DUMP,
        'raw-fallback': True,
        'verify-container-hashes': False,
        'sqlite': {'journal_mode': Config(version=1).sqlite.journal_mode, 'journal_size_limit': 0},
        'temp-files': {'compression-level': -16, 'max-memory-size': 134217728},
        'cli': {'autopatch': True, 'units': 'iec'},
        'mcp': _default_mcp(),
        'plugins': {},
    }


def test_groups() -> None:
    '''The `config` group MUST provide the `dump` group, which MUST provide a command for each configuration format.'''
    result = CliRunner().invoke(CLI, ('config', '--help'))
    assert result.exit_code == 0, result.output
    assert '\n│ dump ' in result.output
    result = CliRunner().invoke(CLI, ('config', 'dump', '--help'))
    assert result.exit_code == 0, result.output
    for name in ('json', 'toml', 'yaml'):
        assert f'\n│ {name} ' in result.output
