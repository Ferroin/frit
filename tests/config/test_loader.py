# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for locating and loading configuration files.'''

from typing import TYPE_CHECKING
lazy import re

lazy from pathlib import Path

import pytest
lazy import platformdirs

from frit.config.loader import CONFIG_FILE_NAMES, ConfigError, _parse_reason, config_dir, find_config_file, load_config, load_config_file
lazy from frit.config.model import Config, LoggingConfig

if TYPE_CHECKING:
    from typing import Final

#: Configuration file contents that select the DEBUG log level, keyed by extension.
CONTENTS: Final = (
    ('.yaml', 'version: 1\nlogging:\n  level: debug\n'),
    ('.yml', 'version: 1\nlogging:\n  level: debug\n'),
    ('.toml', 'version = 1\n[logging]\nlevel = "debug"\n'),
    ('.json', '{"version": 1, "logging": {"level": "debug"}}'),
)


def test_config_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The configuration directory MUST be the roaming user configuration directory for `frit` with no app author.'''
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def user_config_path(*args: object, **kwargs: object) -> Path:
        calls.append((args, kwargs))
        return Path('/config')

    monkeypatch.setattr(platformdirs, 'user_config_path', user_config_path)
    assert config_dir() == Path('/config')
    assert calls == [(('frit', None), {'roaming': True})]


def test_find_none(config_home: Path) -> None:
    '''No configuration file MUST be found in an empty directory.'''
    assert find_config_file() is None
    assert find_config_file(config_home) is None


def test_find_ignores_directories(config_home: Path) -> None:
    '''Directories with configuration file names MUST be ignored.'''
    (config_home / 'config.yaml').mkdir()
    (config_home / 'config.json').write_text('{}')
    assert find_config_file() == config_home / 'config.json'


@pytest.mark.parametrize('index', range(len(CONFIG_FILE_NAMES)))
def test_find_precedence(index: int, tmp_path: Path) -> None:
    '''Configuration files MUST be found in the order `.yaml`, `.yml`, `.toml`, `.json`.'''
    for name in CONFIG_FILE_NAMES[index:]:
        (tmp_path / name).write_text('')
    assert find_config_file(tmp_path) == tmp_path / CONFIG_FILE_NAMES[index]


def test_names() -> None:
    '''The configuration file names MUST be in the documented order of precedence.'''
    assert CONFIG_FILE_NAMES == ('config.yaml', 'config.yml', 'config.toml', 'config.json')


@pytest.mark.parametrize(('suffix', 'content'), CONTENTS)
def test_load_formats(suffix: str, content: str, tmp_path: Path) -> None:
    '''Configuration files MUST be parsed according to their extension.'''
    path = tmp_path / f'config{suffix}'
    path.write_text(content)
    assert load_config_file(path) == Config(version=1, logging=LoggingConfig(level='DEBUG'))


def test_load_uppercase_suffix(tmp_path: Path) -> None:
    '''Extensions MUST be matched case-insensitively.'''
    path = tmp_path / 'config.JSON'
    path.write_text('{"version": 1}')
    assert load_config_file(path) == Config(version=1)


def test_load_relative_file(tmp_path: Path) -> None:
    '''Relative log file paths MUST be resolved against the directory containing the configuration file.'''
    path = tmp_path / 'config.toml'
    path.write_text('version = 1\n[logging]\nfile = "logs/frit.log"\n')
    assert load_config_file(path).logging.file == tmp_path / 'logs' / 'frit.log'


@pytest.mark.parametrize(('name', 'content'), (
    ('config.ini', 'version = 1'),
    ('config', 'version: 1'),
    ('config.yaml', 'version: [0'),
    ('config.yaml', '{}'),
    ('config.yaml', ''),
    ('config.toml', 'version = '),
    ('config.json', '{'),
    ('config.json', '{"version": 0}'),
    ('config.json', '{"version": 2}'),
))
def test_load_invalid(name: str, content: str, tmp_path: Path) -> None:
    '''Unsupported, malformed, and invalid configuration files MUST raise `ConfigError` naming the file.'''
    path = tmp_path / name
    path.write_text(content)
    with pytest.raises(ConfigError, match=re.escape(str(path))):
        load_config_file(path)


def test_load_unknown_keys(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    '''Unknown keys at any depth MUST warn and MUST NOT appear in the effective configuration.'''
    path = tmp_path / 'config.yaml'
    path.write_text('version: 1\nmax-threads: 2\nlogging: {level: debug, extra: secret-value}\ncache: {dat: {future: true}}\n')
    assert load_config_file(path) == Config(version=1, logging=LoggingConfig(level='DEBUG'))
    assert caplog.messages == [
        "Unrecognized configuration key 'max-threads' in Config",
        "Unrecognized configuration key 'extra' in LoggingConfig",
        "Unrecognized configuration key 'future' in DatCacheConfig",
    ]


def test_load_invalid_encoding(tmp_path: Path) -> None:
    '''Configuration files that are not valid UTF-8 MUST raise `ConfigError`.'''
    path = tmp_path / 'config.json'
    path.write_bytes(b'\xff\xfe')
    with pytest.raises(ConfigError):
        load_config_file(path)


def test_load_missing(tmp_path: Path) -> None:
    '''Missing configuration files MUST raise `ConfigError` when given explicitly.'''
    with pytest.raises(ConfigError):
        load_config_file(tmp_path / 'config.yaml')
    with pytest.raises(ConfigError):
        load_config(tmp_path / 'config.yaml')


def test_load_config_default() -> None:
    '''The default configuration MUST be used when no configuration file is found.'''
    assert load_config() == Config(version=1)


def test_load_config_search(config_home: Path) -> None:
    '''The configuration file found in the configuration directory MUST be loaded when no path is given.'''
    (config_home / 'config.yml').write_text('version: 1\nlogging:\n  level: info\n')
    (config_home / 'config.json').write_text('{"version": 1, "logging": {"level": "error"}}')
    assert load_config().logging.level == 'INFO'


def test_load_config_explicit(config_home: Path, tmp_path: Path) -> None:
    '''An explicitly given configuration file MUST be used instead of searching for one.'''
    (config_home / 'config.yaml').write_text('version: 1\nlogging:\n  level: info\n')
    path = tmp_path / 'other.json'
    path.write_text('{"version": 1, "logging": {"level": "error"}}')
    assert load_config(path).logging.level == 'ERROR'


def test_parse_reason_fallback_and_plugin_validation_redaction(tmp_path: Path) -> None:
    '''_parse_reason MUST fall back for unknown errors, and plugin validation errors MUST redact plugin keys.'''
    assert _parse_reason(ValueError('unexpected')) == 'Invalid configuration syntax'

    path = tmp_path / 'config.json'
    path.write_text('{"version": 1, "plugins": {"custom_mod": "invalid"}}', encoding='utf-8')
    with pytest.raises(ConfigError) as exc_info:
        load_config_file(path)
    assert 'plugins:' in exc_info.value.reason
    assert 'custom_mod' not in exc_info.value.reason
