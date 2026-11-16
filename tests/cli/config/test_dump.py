# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the configuration dump commands.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click.testing',
    'frit.cli.config.dump',
    'frit.cli.core',
    'frit.config',
    'json',
    'logging.config',
    'pathlib',
    'pytest',
    'tomllib',
    'typing',
    'yaml',
)

import json
import logging.config
import tomllib

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml

from click.testing import CliRunner

from frit.cli.config.dump import DUMP
from frit.cli.core import CLI
from frit.config import Config, load_config_file

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

#: Parsers for the output of each dump command.
LOADERS: Final[tuple[tuple[str, Callable[[str], object]], ...]] = (
    ('yaml', yaml.safe_load),
    ('toml', tomllib.loads),
    ('json', json.loads),
)

#: Dumped value of the `exclude-formats` key when no formats are excluded.
NO_EXCLUDES: Final[dict[str, list[str]]] = {'rom': [], 'patch': [], 'container': [], 'dat': []}
DEFAULT_LIMITS_DUMP: Final[dict[str, dict[str, int]]] = {
    'patch': {
        'max-patch-size': 1 << 30,
        'max-decoded-size': 1 << 30,
        'max-output-size': 8 << 30,
        'max-normalization-size': 64 << 20,
        'max-records': 1_000_000,
        'max-metadata-size': 1 << 20,
    },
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
        'version': 0,
        'retroachievements': {'local-db': str(Config(version=0).retroachievements.local_db)},
        'logging': {'level': 'NONE'},
        'exclude-formats': NO_EXCLUDES,
        'limits': DEFAULT_LIMITS_DUMP,
        'keys': {},
        'cli': {'autopatch': True},
    }


@pytest.mark.parametrize(('name', 'load'), LOADERS)
def test_dump_config_file(name: str, load: Callable[[str], object], config_home: Path) -> None:
    '''Values from the configuration file MUST be dumped.'''
    (config_home / 'config.yaml').write_text(
        'version: 0\ndats: dats\nlogging:\n  level: info\n  file: frit.log\nexclude-formats:\n  rom: [GBA]\n  patch: [ips]\n'
        'keys:\n  wii-common-key: 00112233445566778899aabbccddeeff\ncli:\n  autopatch: false\n',
    )
    result = CliRunner().invoke(CLI, ('config', 'dump', name))
    assert result.exit_code == 0, result.output
    assert load(result.stdout) == {
        'version': 0,
        'retroachievements': {'local-db': str(Config(version=0).retroachievements.local_db)},
        'dats': str(config_home / 'dats'),
        'logging': {'level': 'INFO', 'file': str(config_home / 'frit.log')},
        'exclude-formats': {'rom': ['gba'], 'patch': ['ips'], 'container': [], 'dat': []},
        'limits': DEFAULT_LIMITS_DUMP,
        'keys': {'wii-common-key': '00112233445566778899aabbccddeeff'},
        'cli': {'autopatch': False},
    }


@pytest.mark.parametrize(('name', 'load'), LOADERS)
def test_dump_options(name: str, load: Callable[[str], object], config_home: Path, tmp_path: Path) -> None:
    '''Global options given on the command line MUST be applied to the dumped configuration, with absolute paths.'''
    (config_home / 'config.yaml').write_text('version: 0\nlogging:\n  level: info\n')
    result = CliRunner().invoke(CLI, ('-l', 'debug', '--log-file', 'frit.log', 'config', 'dump', name))
    assert result.exit_code == 0, result.output
    assert load(result.stdout) == {
        'version': 0,
        'retroachievements': {'local-db': str(Config(version=0).retroachievements.local_db)},
        'logging': {'level': 'DEBUG', 'file': str(Path('frit.log').absolute())},
        'exclude-formats': NO_EXCLUDES,
        'limits': DEFAULT_LIMITS_DUMP,
        'keys': {},
        'cli': {'autopatch': True},
    }


@pytest.mark.parametrize('name', ('yaml', 'toml', 'json'))
def test_dump_round_trip(name: str, tmp_path: Path) -> None:
    '''Dumped configurations MUST load as the same configuration.'''
    source = tmp_path / 'source.json'
    source.write_text(json.dumps({
        'version': 0,
        'retroachievements': {'local-db': str(Config(version=0).retroachievements.local_db)},
        'logging': {'level': 'error', 'file': 'logs/frit.log'},
        'exclude-formats': {'rom': ['nds'], 'container': ['zip']},
        'keys': {'wii-common-key': '00112233445566778899aabbccddeeff'},
        'cli': {'autopatch': False},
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
        'version': 0,
        'retroachievements': {'local-db': str(Config(version=0).retroachievements.local_db)},
        'logging': {'level': 'NONE'},
        'exclude-formats': NO_EXCLUDES,
        'limits': DEFAULT_LIMITS_DUMP,
        'keys': {},
        'cli': {'autopatch': True},
    }


def test_groups() -> None:
    '''The `config` group MUST provide the `dump` group, which MUST provide a command for each configuration format.'''
    result = CliRunner().invoke(CLI, ('config', '--help'))
    assert result.exit_code == 0, result.output
    assert '\n  dump ' in result.output
    result = CliRunner().invoke(CLI, ('config', 'dump', '--help'))
    assert result.exit_code == 0, result.output
    for name in ('json', 'toml', 'yaml'):
        assert f'\n  {name} ' in result.output
