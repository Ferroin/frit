# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the top-level CLI command group.'''

import json

from typing import TYPE_CHECKING, ClassVar, Final, Self, cast
lazy import importlib
lazy import importlib.util
lazy import logging.config
lazy import sys
lazy import warnings

lazy from pathlib import Path
lazy from types import ModuleType
lazy from unittest.mock import ANY

import pytest
lazy import click
lazy import yaml

lazy from click.testing import CliRunner

from frit.core.plugin import FritPlugin
from frit.core.version import VERSION
lazy import frit.config.plugins as plugins_module
lazy import frit.frontend.cli.core as core_module

lazy from frit.config import ConcurrencyConfig
lazy from frit.core.file import DEFAULT_CHANGE_CHECK_INTERVAL, get_change_check_interval
lazy from frit.core.plugin import PLUGIN_API_VERSION, PluginManager
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.threads import get_max_threads, set_max_threads
lazy from frit.core.types.warnings import PluginWarning
lazy from frit.frontend._common.logging import NONE_LOG_LEVEL
lazy from frit.frontend.cli.core import CLI
lazy from frit.frontend.cli.util import ExitStatus
lazy from frit.frontend.mcp.cli import main as mcp_main
lazy from tests.frontend.cli.helpers import log_messages

if TYPE_CHECKING:
    from click import Command, Group


#: A command that uses the configuration, so that invoking it loads the configuration.
_CONFIG_COMMAND: Final = ('config', 'dump', 'json')


@pytest.fixture
def configs(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    '''Record logging configurations instead of applying them to the test process.'''
    recorded: list[object] = []
    monkeypatch.setattr(logging.config, 'dictConfig', recorded.append)
    return recorded


def _get(value: object, *keys: str) -> object:
    '''Return the value at the path given by `keys` in nested dictionaries.'''
    for key in keys:
        value = cast(dict[str, object], value)[key]
    return value


def _logging_config(level: str | int, handler: dict[str, object]) -> dict[str, object]:
    '''Return the logging configuration expected for a level and handler.'''
    return {
        'version': 1,
        'formatters': {
            'file': {
                'format': '%(asctime)s %(levelname)-7s %(name)-20s %(message)s',
                'datefmt': '%Y-%m-%d %H:%M:%S',
            },
        },
        'handlers': {'output': handler},
        'root': {'handlers': ['output'], 'level': level},
        'disable_existing_loggers': False,
    }


@pytest.mark.parametrize('arguments', (('--log-level', 'none'), ('--log-file', 'frit.log', '--log-level', 'none')))
def test_no_logging(arguments: tuple[str, ...], configs: list[object]) -> None:
    '''The level NONE MUST discard all messages, without creating a log file.'''
    result = CliRunner().invoke(CLI, (*arguments, 'version'))
    assert result.exit_code == 0, result.output
    assert result.output == f'frit {VERSION}\n'
    assert configs == [_logging_config(NONE_LOG_LEVEL, {'class': 'logging.NullHandler'})]


@pytest.mark.parametrize('arguments', (
    ('version',), (), ('--help',), ('help',), ('help', 'rom', 'fs'), ('help', 'rom', 'fs', 'cat'),
    ('rom', 'format', '--help'), ('rom', 'info', '--help'), ('rom', '--', 'fs', '--help'),
))
def test_status_excluded(arguments: tuple[str, ...], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Version and help invocations MUST produce no status output even on a terminal.'''
    from click.testing import _NamedTextIOWrapper

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: True)
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    monkeypatch.setenv('TTY_INTERACTIVE', '1')
    result = CliRunner().invoke(CLI, arguments)
    assert result.exit_code == 0, result.output
    assert result.stderr == ''


@pytest.mark.parametrize(('arguments', 'level'), (
    ((), 'WARNING'), *(((('-l', level)), level.upper()) for level in ('debug', 'INFO', 'Warning', 'ERROR', 'critical')),
))
def test_logging(arguments: tuple[str, ...], level: str, configs: list[object]) -> None:
    '''Messages MUST be shown on the console at the given level, which is WARNING by default.'''
    result = CliRunner().invoke(CLI, (*arguments, 'version'))
    assert result.exit_code == 0, result.output
    assert configs == [_logging_config(level, {'class': 'rich.logging.RichHandler', 'console': ANY, 'level': level})]


@pytest.mark.parametrize(('arguments', 'level'), (
    ((), 'WARNING'), *(((('-l', level)), level.upper()) for level in ('debug', 'INFO', 'Warning', 'ERROR', 'critical')),
))
def test_logging_file(arguments: tuple[str, ...], level: str, configs: list[object], tmp_path: Path) -> None:
    '''Messages MUST only be written to the log file if there is one.'''
    log_file = tmp_path / 'frit.log'
    result = CliRunner().invoke(CLI, (*arguments, '--log-file', str(log_file), 'version'))
    assert result.exit_code == 0, result.output
    assert configs == [_logging_config(level, {
        'class': 'logging.FileHandler', 'filename': log_file, 'formatter': 'file', 'level': level,
    })]


@pytest.fixture
def problems(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    '''Make loading plugins emit a Python warning, and return a configuration file with an unknown plugin key.'''
    def load(_config: object) -> None:
        warnings.warn_explicit('broken plugin', PluginWarning, 'plugin.py', 1)

    monkeypatch.setattr(core_module, 'load_plugin_modules', load)
    config = tmp_path / 'config.yaml'
    config.write_text('version: 1\nconcurrency:\n  workers: 0\n')
    original = core_module.load_config

    def load_config(path: Path | None) -> object:
        logging.getLogger('frit.config').warning('early message')
        return original(path)

    monkeypatch.setattr(core_module, 'load_config', load_config)
    return config


_PROBLEMS: Final = ('early message', 'plugin.py:1: PluginWarning: broken plugin')


@pytest.mark.parametrize('destination', ('console', 'file', 'none'))
def test_message_destination(destination: str, problems: Path, tmp_path: Path) -> None:
    '''Errors, warnings, Python warnings, and early messages MUST all go to stderr, or only to the log file, or nowhere.'''
    log_file = tmp_path / 'frit.log'
    arguments = {'console': (), 'file': ('--log-file', str(log_file)), 'none': ('--log-level', 'none')}[destination]
    archive = tmp_path / 'existing.zip'
    archive.write_bytes(b'')
    result = CliRunner().invoke(CLI, (
        '-c', str(problems), *arguments, 'container', 'create', 'zip', str(problems), str(archive),
    ))
    assert result.exit_code == ExitStatus.BAD_ARGUMENTS, result.output
    assert result.stdout == ''
    expected = [*(('WARNING', message) for message in _PROBLEMS), ('ERROR', f'Output already exists: {archive}')]
    assert log_messages(result.stderr) == (expected if destination == 'console' else [])

    if destination == 'file':
        lines = log_file.read_text(encoding='utf-8').splitlines()
        assert len(lines) == len(expected)
        assert all(level in line and line.endswith(f' {message}') for line, (level, message) in zip(lines, expected, strict=True))
    else:
        assert not log_file.exists()


def test_early_messages_dropped(problems: Path) -> None:
    '''Messages logged while loading an invalid configuration MUST NOT be shown in addition to the usage error.'''
    problems.write_text('version: 0\n')
    result = CliRunner().invoke(CLI, ('-c', str(problems), '--log-level', 'none', *_CONFIG_COMMAND))
    assert result.exit_code == 2
    assert '--config-file' in result.stderr
    assert 'early message' not in result.stderr


def test_warnings_not_captured_afterwards(problems: Path) -> None:
    '''Python warnings MUST only be logged while a command runs.'''
    original = warnings.showwarning
    CliRunner().invoke(CLI, ('-c', str(problems), 'features'))
    assert warnings.showwarning is original


def test_log_file_directory(tmp_path: Path) -> None:
    '''Specifying a directory as a log file MUST be rejected.'''
    result = CliRunner().invoke(CLI, ('--log-file', str(tmp_path), 'version'))
    assert result.exit_code == 2


def test_log_file_missing_directories(tmp_path: Path, configs: list[object]) -> None:
    '''Missing directories of the log file MUST be created.'''
    log_file = tmp_path / 'a' / 'b' / 'frit.log'
    result = CliRunner().invoke(CLI, ('-l', 'info', '--log-file', str(log_file), 'version'))
    assert result.exit_code == 0, result.output
    assert log_file.parent.is_dir()
    assert _get(configs[0], 'handlers', 'output', 'filename') == log_file


def test_log_file_directory_not_created(tmp_path: Path, configs: list[object]) -> None:
    '''Log files whose directory cannot be created MUST be reported as a usage error naming the option.'''
    (tmp_path / 'file').write_text('')
    log_file = tmp_path / 'file' / 'frit.log'
    result = CliRunner(env={'COLUMNS': '240'}).invoke(CLI, ('-l', 'info', '--log-file', str(log_file), 'version'))
    assert result.exit_code == 2, result.output
    assert f"Invalid value for '--log-file': Cannot create the directory of log file {log_file}:" in result.output
    assert configs == []


def _fail_to_open(config: object) -> None:
    try:
        raise IsADirectoryError('Is a directory')
    except OSError as e:
        raise ValueError("Unable to configure handler 'file'") from e


def test_log_file_not_opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Log files from the configuration file that cannot be opened MUST be reported as a usage error naming the option.'''
    (config := tmp_path / 'config.yaml').write_text('version: 1\nlogging:\n  file: frit.log\n')
    monkeypatch.setattr(logging.config, 'dictConfig', _fail_to_open)
    result = CliRunner(env={'COLUMNS': '240'}).invoke(CLI, ('-c', str(config), '-l', 'info', *_CONFIG_COMMAND))
    assert result.exit_code == 2, result.output
    assert (f"Invalid value for 'logging.file' in the configuration file: Cannot open log file {tmp_path / 'frit.log'}: "
            'Is a directory') in result.output


def test_logging_other_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Errors configuring logging that are not caused by the log file MUST NOT be reported as log file errors.'''
    monkeypatch.setattr(logging.config, 'dictConfig', _fail_to_open)
    result = CliRunner().invoke(CLI, ('-l', 'info', 'version'))
    assert isinstance(result.exception, ValueError)

    def fail(config: object) -> None:
        raise ValueError('other')

    monkeypatch.setattr(logging.config, 'dictConfig', fail)
    result = CliRunner().invoke(CLI, ('-l', 'info', '--log-file', 'frit.log', 'version'))
    assert isinstance(result.exception, ValueError)


def test_plugin_load_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A ConfigError while loading plugin modules MUST be reported as a usage error.'''
    from frit.config import ConfigError
    from frit.frontend.cli import core as core_mod

    def fail(_config: object) -> None:
        raise ConfigError('broken plugin config')

    monkeypatch.setattr(core_mod, 'load_plugin_modules', fail)
    result = CliRunner().invoke(CLI, ('rom', 'format', 'list'))
    assert result.exit_code == 2
    assert 'broken plugin config' in result.output


@pytest.mark.parametrize('arguments', ((), ('help',), ('--help',)))
def test_lazy_commands(arguments: tuple[str, ...]) -> None:
    '''The top-level group MUST list its commands.'''
    result = CliRunner().invoke(CLI, arguments)
    assert result.exit_code == 0, result.output
    for name in ('config', 'container', 'help', 'manage', 'mcp', 'patch', 'plugins', 'rom', 'version'):
        assert f'\n│ {name} ' in result.output
    assert '\n│ frit-mcp ' not in result.output


@pytest.mark.parametrize(('arguments', 'expected'), (
    ((), f'frit {VERSION}\n'),
    (('--output-format', 'human'), f'frit {VERSION}\n'),
    (('--output-format', 'shell'), f'frit {VERSION}\n'),
    (('--output-format', 'YAML'), f"--- 'frit {VERSION}'\n...\n"),
    (('--output-format', 'json'), json.dumps(f'frit {VERSION}') + '\n'),
    (('--output-format', 'json-terse'), json.dumps(f'frit {VERSION}') + '\n'),
))
def test_output_format(arguments: tuple[str, ...], expected: str) -> None:
    '''The global output format option MUST default to human and apply to subcommand output.'''
    result = CliRunner().invoke(CLI, (*arguments, 'version'))
    assert result.exit_code == 0, result.output
    assert result.stdout == expected


def test_invalid_units() -> None:
    '''The global units option MUST reject an unknown unit.'''
    result = CliRunner().invoke(CLI, ('--units', 'invalid', 'version'))
    assert result.exit_code == 2
    assert "Invalid value for '--units'" in result.stderr


def test_output_format_structured() -> None:
    '''All output formats MUST list the same ROM formats.'''
    result = CliRunner().invoke(CLI, ('rom', 'format', 'list'))
    assert result.exit_code == 0, result.output
    root, *branches = result.stdout.splitlines()
    assert root == 'Results'
    assert all(branch.startswith('├── ') for branch in branches[:-1])
    assert branches[-1].startswith('└── ')
    human = [branch[4:] for branch in branches]
    for output_format, load in (('yaml', yaml.safe_load), ('json', json.loads), ('json-terse', json.loads), ('shell', str.splitlines)):
        result = CliRunner().invoke(CLI, ('--output-format', output_format, 'rom', 'format', 'list'))
        assert result.exit_code == 0, result.output
        assert load(result.stdout) == human


def test_shell_output_format_nested() -> None:
    '''The global shell format MUST flatten structured subcommand output.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'shell', 'patch', 'format', 'info', 'ips'))
    assert result.exit_code == 0, result.output
    assert 'generate_flags.ips32.default: false' in result.stdout.splitlines()


@pytest.mark.parametrize('output_format', ('yaml', 'json', 'json-terse'))
def test_output_format_terminal(output_format: str, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Structured output MUST preserve its text and highlight syntax only on color terminals.'''
    from click.testing import _NamedTextIOWrapper

    monkeypatch.delenv('NO_COLOR', raising=False)
    monkeypatch.setenv('COLUMNS', '20')
    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('TTY_COMPATIBLE', '1')
    arguments = ('--output-format', output_format, 'rom', 'format', 'list')
    runner = CliRunner()
    redirected = runner.invoke(CLI, arguments)
    assert redirected.exit_code == 0, redirected.output
    assert '\x1b[' not in redirected.stdout
    assert max(map(len, redirected.stdout.splitlines())) > 20

    monkeypatch.setattr(_NamedTextIOWrapper, 'isatty', lambda self: True)
    terminal = runner.invoke(CLI, arguments)
    assert terminal.exit_code == 0, terminal.output
    assert '\x1b[' in terminal.stdout
    assert click.unstyle(terminal.stdout) == redirected.stdout

    monkeypatch.setenv('TERM', 'dumb')
    assert runner.invoke(CLI, arguments).stdout == redirected.stdout

    monkeypatch.setenv('TERM', 'xterm')
    monkeypatch.setenv('NO_COLOR', '1')
    assert runner.invoke(CLI, arguments).stdout == redirected.stdout


def test_output_format_invalid() -> None:
    '''Unsupported output formats MUST be rejected.'''
    result = CliRunner().invoke(CLI, ('--output-format', 'toml', 'version'))
    assert result.exit_code == 2


def test_config_file_logging(configs: list[object], tmp_path: Path) -> None:
    '''Logging settings from a configuration file given with `--config-file` MUST be used as defaults.'''
    config = tmp_path / 'frit.toml'
    config.write_text('version = 1\n[logging]\nlevel = "info"\nfile = "frit.log"\n')
    result = CliRunner().invoke(CLI, ('--config-file', str(config), *_CONFIG_COMMAND))
    assert result.exit_code == 0, result.output
    assert len(configs) == 1
    assert _get(configs[0], 'root', 'level') == 'INFO'
    assert _get(configs[0], 'handlers', 'output', 'filename') == tmp_path / 'frit.log'


def test_config_file_search(configs: list[object], config_home: Path) -> None:
    '''A configuration file in the user configuration directory MUST be used when `--config-file` is not given.'''
    (config_home / 'config.yaml').write_text('version: 1\nlogging:\n  level: warning\n')
    result = CliRunner().invoke(CLI, _CONFIG_COMMAND)
    assert result.exit_code == 0, result.output
    assert len(configs) == 1
    assert _get(configs[0], 'root', 'level') == 'WARNING'


def test_config_file_override(configs: list[object], config_home: Path, tmp_path: Path) -> None:
    '''`-c` MUST replace the search, and command line options MUST take precedence over the configuration file.'''
    (config_home / 'config.yaml').write_text('version: 1\nlogging:\n  level: warning\n')
    config = tmp_path / 'frit.json'
    config.write_text(json.dumps({'version': 1, 'logging': {'level': 'debug', 'file': str(tmp_path / 'a.log')}}))

    result = CliRunner().invoke(CLI, ('-c', str(config), *_CONFIG_COMMAND))
    assert result.exit_code == 0, result.output
    assert _get(configs[0], 'root', 'level') == 'DEBUG'

    configs.clear()
    log_file = tmp_path / 'b.log'
    result = CliRunner().invoke(CLI, ('-c', str(config), '-l', 'error', '--log-file', str(log_file), *_CONFIG_COMMAND))
    assert result.exit_code == 0, result.output
    assert _get(configs[0], 'root', 'level') == 'ERROR'
    assert _get(configs[0], 'handlers', 'output', 'filename') == log_file

    configs.clear()
    result = CliRunner().invoke(CLI, ('-c', str(config), '-l', 'none', *_CONFIG_COMMAND))
    assert result.exit_code == 0, result.output
    assert configs == [_logging_config(NONE_LOG_LEVEL, {'class': 'logging.NullHandler'})]


@pytest.mark.parametrize('content', ('version: 0\n', 'version: [0\n', 'logging: {}\n'))
def test_config_file_invalid(content: str, config_home: Path, tmp_path: Path) -> None:
    '''Invalid configuration files MUST be rejected, whether given explicitly or found by searching.'''
    config = tmp_path / 'frit.yaml'
    config.write_text(content)
    result = CliRunner(env={'COLUMNS': '240'}).invoke(CLI, ('-c', str(config), *_CONFIG_COMMAND))
    assert result.exit_code == 2
    assert str(config) in result.output

    (config_home / 'config.yaml').write_text(content)
    result = CliRunner().invoke(CLI, _CONFIG_COMMAND)
    assert result.exit_code == 2


@pytest.mark.parametrize('arguments', (
    ('version',), (), ('help',), ('--help',), ('rom', '--help'), ('help', 'rom', 'info'), ('rom', 'info', '--help'),
    ('rom', '--', 'info', '--help'), ('config', 'setup', '--help'),
))
def test_config_not_loaded(arguments: tuple[str, ...], configs: list[object], config_home: Path) -> None:
    '''Commands that do not use the configuration, and help, MUST NOT load it, so that they work when it is invalid.'''
    (config_home / 'config.yaml').write_text('version: [0\n')
    result = CliRunner().invoke(CLI, arguments)
    assert result.exit_code == 0, result.output
    assert all(_get(config, 'root', 'level') == 'WARNING' for config in configs)

    (config_home / 'config.yaml').write_text('version: 1\nlogging:\n  level: info\n')
    result = CliRunner().invoke(CLI, arguments)
    assert result.exit_code == 0, result.output
    assert all(_get(config, 'root', 'level') == 'WARNING' for config in configs)


@pytest.mark.parametrize(('arguments', 'message'), (
    (('config',), 'Missing command'),
    (('rom',), 'Missing command'),
    (('rom', 'missing'), "No such command 'missing'"),
    (('rom', '--'), 'Missing command'),
))
def test_config_not_loaded_for_usage_errors(arguments: tuple[str, ...], message: str, config_home: Path) -> None:
    '''Invocations that do not name a command MUST report the usage error without loading the configuration.'''
    (config_home / 'config.yaml').write_text('version: [0\n')
    result = CliRunner().invoke(CLI, arguments)
    assert result.exit_code == 2
    assert message in result.output
    assert 'config.yaml' not in result.output


@pytest.mark.parametrize('arguments', (_CONFIG_COMMAND, ('plugins',), ('features',), ('rom', 'format', 'list')))
def test_config_loaded(arguments: tuple[str, ...], config_home: Path) -> None:
    '''Commands that use the configuration MUST load it, and MUST be rejected when it is invalid.'''
    (config_home / 'config.yaml').write_text('version: [0\n')
    result = CliRunner(env={'COLUMNS': '240'}).invoke(CLI, arguments)
    assert result.exit_code == 2
    assert str(config_home / 'config.yaml') in result.output


def test_log_file_from_config_directory_not_created(tmp_path: Path, configs: list[object]) -> None:
    '''Log files from the configuration file whose directory cannot be created MUST be reported naming the setting.'''
    (tmp_path / 'file').write_text('')
    (config := tmp_path / 'config.yaml').write_text('version: 1\nlogging:\n  file: file/frit.log\n  level: info\n')
    # Wide enough not to wrap the long temporary directory paths of macOS in the error message.
    result = CliRunner(env={'COLUMNS': '1000'}).invoke(CLI, ('-c', str(config), *_CONFIG_COMMAND))
    assert result.exit_code == 2, result.output
    assert ("Invalid value for 'logging.file' in the configuration file: Cannot create the directory of log file "
            f'{tmp_path / "file" / "frit.log"}:') in result.output
    assert configs == []


def test_config_file_missing(tmp_path: Path) -> None:
    '''Nonexistent configuration files and directories given with `--config-file` MUST be rejected.'''
    for path in (tmp_path / 'missing.yaml', tmp_path):
        result = CliRunner().invoke(CLI, ('--config-file', str(path), 'version'))
        assert result.exit_code == 2


_ROM_PATCHING_COMMANDS: Final = (('rom', 'convert'), ('rom', 'info'), ('ra', 'hash'), ('lr', 'crc'))


def _get_command(path: tuple[str, ...]) -> Command:
    '''Look up a CLI command by its path of command names.'''
    command: Command = CLI
    for name in path:
        command = cast('Command', cast('Group', command).get_command(click.Context(command), name))
    return command


@pytest.mark.parametrize('path', (('rom', 'format', 'detect'), *_ROM_PATCHING_COMMANDS))
def test_exclude_rom_formats_option(path: tuple[str, ...]) -> None:
    '''Every command that uses ROM formats MUST accept `--exclude-rom-formats`, without a short form.'''
    (param,) = (x for x in _get_command(path).params if x.name == 'exclude_rom_formats')
    assert param.opts == ['--exclude-rom-formats']
    assert param.secondary_opts == []


@pytest.mark.parametrize('path', (
    *_ROM_PATCHING_COMMANDS,
    ('patch', 'format', 'detect'),
    ('patch', 'info'),
    ('patch', 'check'),
    ('patch', 'apply'),
    ('patch', 'convert'),
    ('patch', 'auto', 'list'),
    ('patch', 'auto', 'apply'),
))
def test_exclude_patch_formats_option(path: tuple[str, ...]) -> None:
    '''Every command that uses patch formats MUST accept `--exclude-patch-formats`, without a short form.'''
    (param,) = (x for x in _get_command(path).params if x.name == 'exclude_patch_formats')
    assert param.opts == ['--exclude-patch-formats']
    assert param.secondary_opts == []


@pytest.mark.parametrize('path', (
    *_ROM_PATCHING_COMMANDS,
    ('rom', 'format', 'detect'),
    ('patch', 'auto', 'list'),
    ('patch', 'auto', 'apply'),
    ('container', 'cat'),
    ('container', 'convert'),
    ('container', 'cp'),
    ('container', 'format', 'detect'),
    ('container', 'info'),
    ('container', 'ls'),
    ('container', 'mount'),
    ('container', 'stat'),
))
def test_exclude_container_formats_option(path: tuple[str, ...]) -> None:
    '''Every command that detects containers MUST accept `--exclude-container-formats`, without a short form.'''
    (param,) = (x for x in _get_command(path).params if x.name == 'exclude_container_formats')
    assert param.opts == ['--exclude-container-formats']
    assert param.secondary_opts == []


def test_readers_from_config(tmp_path: Path) -> None:
    '''CLI MUST set the thread limit from `concurrency.readers`, and use its default when unset.'''
    cfg = tmp_path / 'config.yaml'
    cfg.write_text('version: 1\nconcurrency:\n  readers: 3\ncache:\n  file-check-interval: 25\n')
    try:
        result = CliRunner().invoke(CLI, ('-c', str(cfg), *_CONFIG_COMMAND))
        assert result.exit_code == 0, result.output
        assert get_max_threads() == 3
        assert get_change_check_interval() == 0.025

        empty_cfg = tmp_path / 'empty.yaml'
        empty_cfg.write_text('version: 1\n')
        result = CliRunner().invoke(CLI, ('-c', str(empty_cfg), *_CONFIG_COMMAND))
        assert result.exit_code == 0, result.output
        assert get_max_threads() == ConcurrencyConfig().reader_threads
        assert get_change_check_interval() == DEFAULT_CHANGE_CHECK_INTERVAL
    finally:
        set_max_threads(None)


def test_optional_command_availability(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The mcp command MUST be available only when frit.frontend.mcp is installed.'''
    name = 'mcp'
    assert name in CLI.lazy_commands
    orig_find_spec = importlib.util.find_spec

    target = 'frit.frontend.mcp'

    try:
        monkeypatch.setattr(importlib.util, 'find_spec', lambda module: None if module == target else orig_find_spec(module))
        reloaded = importlib.reload(core_module)
        assert name not in reloaded.CLI.lazy_commands
        result = CliRunner().invoke(reloaded.CLI, (name, '--help'))
        assert result.exit_code == 2
        assert f"No such command '{name}'" in result.output
    finally:
        monkeypatch.undo()
        importlib.reload(core_module)


def test_mcp_arguments(monkeypatch: pytest.MonkeyPatch, config_home: Path, tmp_path: Path) -> None:
    '''The MCP command MUST use the standalone parser and leave startup to the MCP frontend.'''
    (config_home / 'config.yaml').write_text('version: [0\n')
    config = tmp_path / 'mcp.yaml'
    config.write_text('version: 1\n')
    log_file = tmp_path / 'mcp.log'
    calls: list[dict[str, object]] = []

    def record_options(**options: object) -> None:
        calls.append(options)

    monkeypatch.setattr(mcp_main, 'callback', record_options)
    args = ('-c', str(config), '-t', 'http', '-h', 'localhost', '-p', '8000', '--log-file', str(log_file), '-l', 'DEBUG')
    runner = CliRunner()
    for command, arguments in ((CLI, ('mcp', *args)), (mcp_main, args)):
        result = runner.invoke(command, arguments)
        assert result.exit_code == 0, result.output

    assert calls == [{
        'config_file': config,
        'transport': 'http',
        'host': 'localhost',
        'port': 8000,
        'log_file': log_file,
        'log_level': 'DEBUG',
    }] * 2

    result = runner.invoke(CLI, ('mcp', '--help'))
    assert result.exit_code == 0, result.output
    standalone_help = runner.invoke(mcp_main, ('--help',), prog_name='frit-mcp')
    assert standalone_help.exit_code == 0, standalone_help.output
    assert result.output.replace('Usage: frit mcp ', 'Usage: frit-mcp ', 1) == standalone_help.output


class _StartupPlugin(FritPlugin, name='Startup Plugin'):
    '''ROM plugin recording when it is loaded.'''
    __slots__ = ()

    LOADS: ClassVar[list[str]] = []

    @property
    def plugin_provides_rom_formats(self: Self) -> bool:
        return True

    def plugin_load(self: Self) -> None:
        self.LOADS.append('rom')


_STARTUP_MODULE: Final = '_frit_test_cli_startup_plugins'


@pytest.fixture
def startup_manager(monkeypatch: pytest.MonkeyPatch) -> PluginManager:
    '''Provide a fresh plugin manager used by the CLI and ROM registry, with a synthetic plugin module installed.'''
    manager = PluginManager()
    module = ModuleType(_STARTUP_MODULE)
    vars(module).update(
        FRIT_PLUGIN_API_MIN_VERSION=PLUGIN_API_VERSION,
        FRIT_PLUGINS={'startup': _StartupPlugin},
        FRIT_PLUGIN_VERSION='1.0',
        FRIT_PLUGIN_MODULE_NAME='Startup Plugins',
    )
    monkeypatch.setitem(sys.modules, _STARTUP_MODULE, module)
    monkeypatch.setattr(plugins_module, 'PLUGIN_MANAGER', manager)
    monkeypatch.setattr(plugins_module, 'discover_plugin_modules', lambda: ())
    monkeypatch.setattr(FORMAT_REGISTRY, 'plugin_manager', manager)
    monkeypatch.setattr(_StartupPlugin, 'LOADS', [])
    return manager


def test_plugins_loaded_at_startup(startup_manager: PluginManager, tmp_path: Path) -> None:
    '''Configured plugin modules MUST be loaded at startup, and their plugins loaded when a registry of their kind is read.'''
    config = tmp_path / 'config.yaml'
    config.write_text(f'version: 1\nplugins:\n  {_STARTUP_MODULE}: true\n')

    result = CliRunner().invoke(CLI, ('-c', str(config), 'rom', 'format', 'list'))

    assert result.exit_code == 0, result.output
    assert [i.module for i in startup_manager.modules()] == [_STARTUP_MODULE]
    assert _StartupPlugin.LOADS == ['rom']


def test_plugins_disabled_at_startup(startup_manager: PluginManager, tmp_path: Path) -> None:
    '''Plugin modules disabled in the configuration MUST NOT be loaded at startup.'''
    config = tmp_path / 'config.yaml'
    config.write_text(f'version: 1\nplugins:\n  {_STARTUP_MODULE}: false\n')

    result = CliRunner().invoke(CLI, ('-c', str(config), *_CONFIG_COMMAND))

    assert result.exit_code == 0, result.output
    assert startup_manager.modules() == ()


def test_plugin_failure_at_startup(startup_manager: PluginManager, tmp_path: Path) -> None:
    '''A configured plugin module that cannot be loaded MUST be reported as a usage error.'''
    config = tmp_path / 'config.yaml'
    config.write_text('version: 1\nplugins:\n  _frit_test_missing_module: true\n')

    result = CliRunner().invoke(CLI, ('-c', str(config), *_CONFIG_COMMAND))

    assert result.exit_code == 2
    assert 'Failed to load plugin module _frit_test_missing_module' in result.output


def test_wii_plugin_config(startup_manager: PluginManager, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''CLI startup MUST pass the Wii key to its plugin without configuring the format directly.'''
    from frit.core.formats._plugin.wii import WiiPlugin, wii_keys
    from frit.core.plugin import PluginKind
    from frit.core.registry import ROMAutodetectionRegistry

    def configured_key() -> bytes | None:
        with startup_manager.activate():
            return wii_keys()[0]

    startup_manager.add_default_module('frit.core.formats')
    registry = ROMAutodetectionRegistry(plugin_manager=startup_manager)
    monkeypatch.setattr(WiiPlugin, 'REGISTRY', lambda: registry)
    cfg = tmp_path / 'wii.yaml'
    cfg.write_text('version: 1\nplugins:\n  frit.core.formats:\n    nintendo_wii:\n'
                   '      wii_common_key: 00112233445566778899aabbccddeeff\n')
    try:
        result = CliRunner().invoke(CLI, ('-c', str(cfg), *_CONFIG_COMMAND))
        assert result.exit_code == 0, result.output
        assert configured_key() is None
        startup_manager.load_plugins(PluginKind.ROM)
        assert configured_key() == bytes.fromhex('00112233445566778899aabbccddeeff')
    finally:
        startup_manager.shutdown()
    assert configured_key() is None


@pytest.mark.parametrize('path', (
    ('container', 'convert'), ('container', 'cp'), ('container', 'create'),
    ('dat', 'cache'), ('dat', 'info'), ('dat', 'match'), ('dat', 'report'),
    ('db', 'update'), ('lr', 'lookup'), ('lr', 'report'),
    ('patch', 'apply'), ('patch', 'convert'), ('patch', 'create'),
    ('ra', 'report'),
    ('rom', 'fs', 'cp'), ('rom', 'report'),
))
def test_progress_option_commands(path: tuple[str, ...]) -> None:
    '''Every command that may show a progress bar MUST accept --progress/--no-progress.'''
    command: click.Command = core_module.CLI
    with click.Context(command) as ctx:
        for name in path:
            found = cast('click.Group', command).get_command(ctx, name)
            assert found is not None, name
            command = found
    assert any('--progress' in param.opts and '--no-progress' in param.secondary_opts for param in command.params)


@pytest.mark.parametrize('child_override', (False, True))
def test_nested_mcp_inherits_root_config(
    child_override: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import frit.frontend.mcp.cli as mcp_cli

    root = tmp_path / 'root.yaml'
    root.write_text('version: 1\n')
    child = tmp_path / 'child.yaml'
    child.write_text('version: 1\n')
    loaded = []

    def stop(path: Path | None) -> None:
        loaded.append(path)
        raise click.ClickException('stop after loading configuration')

    monkeypatch.setattr(mcp_cli, 'load_config', stop)
    options = ('-c', str(child)) if child_override else ()
    result = CliRunner().invoke(CLI, ('-c', str(root), 'mcp', *options))
    assert 'stop after loading configuration' in result.output
    assert loaded == [child if child_override else root]


def test_command_names() -> None:
    '''Every subcommand MUST be named as it is invoked, so that help lists names that can be run.'''
    def visit(group: click.Group, ctx: click.Context) -> None:
        for name in group.list_commands(ctx):
            command = group.get_command(ctx, name)
            assert command is not None
            assert command.name == name, ctx.command_path
            if isinstance(command, click.Group):
                visit(command, click.Context(command, info_name=name, parent=ctx))

    visit(CLI, click.Context(CLI, info_name='frit'))
