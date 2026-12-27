# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.frontend.mcp command-line interface.'''


from typing import TYPE_CHECKING, Any
lazy import json
lazy import logging
lazy import warnings

import pytest
lazy import anyio

lazy from click.testing import CliRunner

lazy from frit.frontend.mcp.cli import main
lazy from frit.frontend.mcp.server import MCPServerController

if TYPE_CHECKING:
    from pathlib import Path


def test_cli_help() -> None:
    '''The CLI MUST display help information with --help.'''
    runner = CliRunner()
    result = runner.invoke(main, ['--help'])
    assert result.exit_code == 0
    assert '--transport' in result.output
    assert '--host' in result.output
    assert '--port' in result.output
    assert '--config-file' in result.output
    assert '--log-file' in result.output
    assert '--log-level' in result.output


def test_cli_stdio_transport(monkeypatch: Any) -> None:
    '''The CLI MUST invoke controller.run_async with transport='stdio' when selected.'''
    calls: list[dict[str, Any]] = []

    async def mock_run(self: MCPServerController, transport: str = 'stdio', **kwargs: Any) -> None:
        await anyio.lowlevel.checkpoint()
        calls.append({'transport': transport, **kwargs})

    monkeypatch.setattr(MCPServerController, 'run_async', mock_run)

    runner = CliRunner()
    result = runner.invoke(main, ['--transport', 'stdio'])
    assert result.exit_code == 0
    assert len(calls) == 1
    assert calls[0]['transport'] == 'stdio'


def test_cli_raises_open_file_limit(monkeypatch: Any) -> None:
    '''The CLI MUST raise the limit on open files before starting the server.'''
    import frit.frontend.mcp.cli as cli

    calls: list[str] = []

    async def mock_run(self: MCPServerController, transport: str = 'stdio', **kwargs: Any) -> None:
        await anyio.lowlevel.checkpoint()
        calls.append('run')

    monkeypatch.setattr(cli, 'raise_open_file_limit', lambda: calls.append('limit'))
    monkeypatch.setattr(MCPServerController, 'run_async', mock_run)
    result = CliRunner().invoke(main, ['--transport', 'stdio'])
    assert result.exit_code == 0
    assert calls == ['limit', 'run']


def test_cli_http_transport(monkeypatch: Any) -> None:
    '''The CLI MUST invoke controller.run_async with streamable-http and custom host/port.'''
    calls: list[dict[str, Any]] = []

    async def mock_run(self: MCPServerController, transport: str = 'stdio', **kwargs: Any) -> None:
        await anyio.lowlevel.checkpoint()
        calls.append({'transport': transport, **kwargs})

    monkeypatch.setattr(MCPServerController, 'run_async', mock_run)

    runner = CliRunner()
    result = runner.invoke(main, ['--transport', 'http', '--host', '0.0.0.0', '--port', '9090'])
    assert result.exit_code == 0
    assert len(calls) == 1
    assert calls[0] == {'transport': 'streamable-http', 'host': '0.0.0.0', 'port': 9090}


def test_cli_sse_transport(monkeypatch: Any) -> None:
    '''The CLI MUST invoke controller.run_async with sse transport when specified.'''
    calls: list[dict[str, Any]] = []

    async def mock_run(self: MCPServerController, transport: str = 'stdio', **kwargs: Any) -> None:
        await anyio.lowlevel.checkpoint()
        calls.append({'transport': transport, **kwargs})

    monkeypatch.setattr(MCPServerController, 'run_async', mock_run)

    runner = CliRunner()
    result = runner.invoke(main, ['--transport', 'sse', '--host', '127.0.0.2', '--port', '8081'])
    assert result.exit_code == 0
    assert len(calls) == 1
    assert calls[0] == {'transport': 'sse', 'host': '127.0.0.2', 'port': 8081}


def test_cli_config_file(tmp_path: Path, monkeypatch: Any) -> None:
    '''The CLI MUST load defaults from the configuration file specified by --config-file.'''
    cfg_path = tmp_path / 'frit.yaml'
    cfg_path.write_text(
        'version: 1\n'
        'mcp:\n'
        '  transport: http\n'
        '  host: 192.168.1.5\n'
        '  port: 8585\n'
    )

    calls: list[dict[str, Any]] = []

    async def mock_run(self: MCPServerController, transport: str = 'stdio', **kwargs: Any) -> None:
        await anyio.lowlevel.checkpoint()
        calls.append({'transport': transport, **kwargs})

    monkeypatch.setattr(MCPServerController, 'run_async', mock_run)

    runner = CliRunner()
    result = runner.invoke(main, ['--config-file', str(cfg_path)])
    assert result.exit_code == 0
    assert len(calls) == 1
    assert calls[0] == {'transport': 'streamable-http', 'host': '192.168.1.5', 'port': 8585}


def test_cli_invalid_config(tmp_path: Path) -> None:
    '''The CLI MUST exit with an error on an invalid configuration file.'''
    cfg_path = tmp_path / 'invalid.yaml'
    cfg_path.write_text('version: 99\n')

    runner = CliRunner()
    result = runner.invoke(main, ['--config-file', str(cfg_path)])
    assert result.exit_code != 0


async def _noop_run(self: MCPServerController, transport: str = 'stdio', **kwargs: Any) -> None:
    await anyio.lowlevel.checkpoint()


def test_cli_logging_options(tmp_path: Path, monkeypatch: Any) -> None:
    '''The CLI MUST configure logging without error when log options are specified.'''
    log_file = tmp_path / 'server.log'
    monkeypatch.setattr(MCPServerController, 'run_async', _noop_run)

    runner = CliRunner()
    result_console = runner.invoke(main, ['--log-level', 'DEBUG'])
    assert result_console.exit_code == 0

    result = runner.invoke(main, ['--log-level', 'DEBUG', '--log-file', str(log_file)])
    assert result.exit_code == 0

    result_critical = runner.invoke(main, ['--log-level', 'CRITICAL', '--log-file', str(log_file)])
    assert result_critical.exit_code == 0


@pytest.mark.parametrize(('parent', 'own', 'setting', 'expected'), (
    (None, None, None, 'INFO'), (None, None, 'ERROR', 'ERROR'), ('WARNING', None, 'ERROR', 'WARNING'),
    ('WARNING', 'DEBUG', 'ERROR', 'DEBUG'), ('NONE', None, 'ERROR', 'NONE'),
))
@pytest.mark.parametrize('log_file', (False, True))
def test_cli_log_level(
    parent: str | None, own: str | None, setting: str | None, expected: str, log_file: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''The level MUST be that of the command, else of `frit`, else of the configuration, else INFO, and MUST apply to all messages.'''
    from frit.frontend.cli.core import CLI
    from frit.frontend.mcp import cli as cli_module

    levels = ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')
    load_config = cli_module.load_config

    def load(path: Path | None) -> object:
        logging.getLogger('frit.config').warning('early message')
        return load_config(path)

    async def run(self: MCPServerController, transport: str = 'stdio', **kwargs: Any) -> None:
        await anyio.lowlevel.checkpoint()
        warnings.warn_explicit('python warning', UserWarning, 'here.py', 1)
        for level in levels:
            logging.getLogger('frit.test').log(logging.getLevelNamesMapping()[level], level)

    monkeypatch.setattr(cli_module, 'load_config', load)
    monkeypatch.setattr(MCPServerController, 'run_async', run)
    config = tmp_path / 'config.json'
    config.write_text(json.dumps({'version': 1, 'logging': {'level': setting}}))
    log = tmp_path / 'server.log'
    options = (*(('--log-level', parent) if parent else ()), *(('--log-file', str(log)) if log_file else ()))
    result = CliRunner().invoke(CLI, ('-c', str(config), *options, 'mcp', *(('--log-level', own) if own else ())))

    assert result.exit_code == 0, result.output
    assert result.stdout == ''
    output = log.read_text() if log.exists() else ''
    assert (result.stderr if log_file else output) == ''
    output = output if log_file else result.stderr
    shown = levels[levels.index(expected):] if expected in levels else ()
    assert tuple(line.split()[-1] for line in output.splitlines() if ' frit.test ' in line) == shown
    for message in ('early message', 'here.py:1: UserWarning: python warning'):
        assert (message in output) is ('WARNING' in shown)


def test_main_module(monkeypatch: Any) -> None:
    '''Invoking frit.frontend.mcp.__main__ MUST execute the CLI.'''
    import runpy

    monkeypatch.setattr(MCPServerController, 'run_async', _noop_run)
    monkeypatch.setattr('sys.argv', ['frit-mcp', '--transport', 'stdio'])
    with pytest.raises(SystemExit) as exc:
        runpy.run_module('frit.frontend.mcp', run_name='__main__')
    assert exc.value.code == 0


def test_cli_plugin_failure(tmp_path: Path) -> None:
    '''The CLI MUST exit with an error naming the module when a configured plugin module cannot be loaded.'''
    cfg_path = tmp_path / 'config.yaml'
    cfg_path.write_text('version: 1\nplugins:\n  _frit_test_missing_module: true\n')

    result = CliRunner().invoke(main, ['--config-file', str(cfg_path)])

    assert result.exit_code == 1
    assert 'Failed to load plugin module _frit_test_missing_module' in result.output


@pytest.mark.parametrize('log_file', (False, True), ids=('console', 'file'))
def test_cli_logging_keeps_existing_loggers(tmp_path: Path, monkeypatch: Any, log_file: bool) -> None:
    '''Configuring logging MUST NOT disable loggers that already exist.'''
    monkeypatch.setattr(MCPServerController, 'run_async', _noop_run)
    existing = logging.getLogger('frit.test.existing_logger')
    monkeypatch.setattr(existing, 'disabled', False)

    args = ['--log-level', 'WARNING', *(('--log-file', str(tmp_path / 'server.log')) if log_file else ())]
    result = CliRunner().invoke(main, args)

    assert result.exit_code == 0, result.output
    assert not existing.disabled


@pytest.mark.parametrize('port', ('0', '65536'))
def test_cli_rejects_out_of_range_port(port: str) -> None:
    result = CliRunner().invoke(main, ('--port', port))
    assert result.exit_code == 2
    assert '--port' in result.output


def test_cli_tty_keeps_help_color(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Standalone help MUST keep color configuration when stdout is a TTY and NO_COLOR is unset.'''
    import sys

    monkeypatch.delenv('NO_COLOR', raising=False)
    monkeypatch.setattr(sys.stdout, 'isatty', lambda: True)
    result = CliRunner().invoke(main, ['--help'])
    assert result.exit_code == 0


def test_cli_inherits_parent_config_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''When invoked under a parent Click group, mcp MUST inherit a Path config_file from the parent.'''
    from pathlib import Path as _Path

    import rich_click as click

    cfg_path = tmp_path / 'parent.yaml'
    cfg_path.write_text('version: 1\nmcp:\n  transport: stdio\n')
    seen: list[Path | None] = []

    def fake_load_config(path: Path | None = None) -> Any:
        from frit.config import load_config

        seen.append(path)
        return load_config(path)

    monkeypatch.setattr('frit.frontend.mcp.cli.load_config', fake_load_config)
    monkeypatch.setattr(MCPServerController, 'run_async', _noop_run)

    @click.group()
    @click.option('--config-file', type=click.Path(path_type=_Path), default=None)
    def root(config_file: Path | None) -> None:
        del config_file

    root.add_command(main)
    runner = CliRunner()

    result = runner.invoke(root, ['--config-file', str(cfg_path), 'mcp'])
    assert result.exit_code == 0, result.output
    assert seen[-1] == cfg_path

    result_none = runner.invoke(root, ['mcp'])
    assert result_none.exit_code == 0, result_none.output
    assert seen[-1] is None
