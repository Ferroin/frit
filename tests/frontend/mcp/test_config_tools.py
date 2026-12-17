# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the MCP `config_get` and `config_set` tools.'''

from typing import TYPE_CHECKING
lazy import tomllib

import pytest
lazy import anyio
lazy import yaml

lazy from mcp.server.mcpserver.exceptions import ToolError
lazy from mcp.types import CallToolResult

lazy from frit.config import ConcurrencyConfig, Config, load_config_file
lazy from frit.frontend.mcp.server import create_server_controller
lazy from frit.frontend.mcp.tools import ToolState, create_tools

from .helpers import IN_PROCESS

if TYPE_CHECKING:
    from pathlib import Path


def test_config_get_sources_and_redaction(tmp_path: Path) -> None:
    '''config_get MUST support effective, file, and default sources while redacting plugin option values.'''
    cfg_path = tmp_path / 'config.yaml'
    cfg_path.write_text(
        'version: 1\nconcurrency:\n  workers: 0\ncache:\n  rom-info:\n    disk-entries: 777\n'
        'plugins:\n  frit.core.formats:\n    nintendo_wii:\n      rvz_compression: lzma2\n',
    )
    loaded = load_config_file(cfg_path)
    state = ToolState(loaded, config_file=cfg_path)
    tools = create_tools(loaded, state=state)

    assert tools['config_get'](key='cache.rom_info.disk_entries')['result'] == 777
    assert tools['config_get'](key='cache.rom-info.disk-entries', source='file')['result'] == 777
    assert tools['config_get'](key='cache.rom-info.disk-entries', source='default')['result'] == 10_000
    assert tools['config_get'](key='hashes[0]')['result'] == 'crc32'

    # Plugin option mappings collapse to True just like config_dump, and indexing into options is rejected.
    assert tools['config_get'](key='plugins["frit.core.formats"]')['result'] == {'nintendo_wii': True}
    assert tools['config_get'](key='plugins["frit.core.formats"].nintendo_wii', source='file')['result'] is True

    with pytest.raises(ToolError, match='Plugin option values are omitted'):
        tools['config_get'](key='plugins["frit.core.formats"].nintendo_wii.rvz_compression')

    with pytest.raises(ToolError, match='Key cli is not set'):
        tools['config_get'](key='cli.units', source='file')


def test_config_set_mutations_secrets_and_warnings(tmp_path: Path) -> None:
    '''config_set MUST write validated changes, support []/[+] and unset, report warnings, and reject secrets.'''
    cfg_path = tmp_path / 'config.toml'
    config = Config(version=1, concurrency=IN_PROCESS)
    state = ToolState(config, config_file=cfg_path)
    tools = create_tools(config, state=state)

    saved = tools['config_set'](key='cache.rom_info.disk_entries', value=1234)['result']
    assert saved == {'status': 'saved', 'path': str(cfg_path), 'warnings': []}
    assert tomllib.loads(cfg_path.read_text()) == {'version': 1, 'cache': {'rom-info': {'disk-entries': 1234}}}

    # Append single element and extend list.
    tools['config_set'](key='exclude_formats.rom[]', value='nds')
    tools['config_set'](key='exclude-formats.rom[+]', value=['gba', 'snes'])
    assert load_config_file(cfg_path).exclude_formats.rom == ('nds', 'gba', 'snes')

    # Unset removes setting and prunes empty table.
    tools['config_set'](key='cache.rom-info.disk-entries', unset=True)
    assert 'cache' not in tomllib.loads(cfg_path.read_text())

    # Non-secret plugin option succeeds; secret plugin option is rejected.
    tools['config_set'](key='plugins["frit.core.formats"].nintendo_wii.rvz_compression', value='zstd')
    with pytest.raises(ToolError, match='Secret option'):
        tools['config_set'](
            key='plugins["frit.core.dat.databases"].retroachievements.api_key',
            value='fake-credential',  # pragma: allowlist secret
        )
    with pytest.raises(ToolError, match='Secret option'):
        tools['config_set'](
            key='plugins["frit.core.formats"].nintendo_wii.wii_common_key',
            value='0000' * 8,
        )

    # Secret options MUST also be rejected inside values set for any enclosing key.
    before = cfg_path.read_text()
    for key, value in (
        ('plugins["frit.core.formats"].nintendo_wii', {'wii_common_key': '0000' * 8}),
        ('plugins["frit.core.formats"]', {'nintendo_wii': {'rvz_compression': 'zstd', 'wii_common_key': '0000' * 8}}),
        ('plugins', {'frit.core.dat.databases': {'retroachievements': {'api_key': 'fake-credential'}}}),  # pragma: allowlist secret
    ):
        with pytest.raises(ToolError, match='sets a secret option'):
            tools['config_set'](key=key, value=value)
    assert cfg_path.read_text() == before
    # Enclosing keys without secrets are still accepted.
    tools['config_set'](key='plugins["frit.core.formats"].nintendo_wii', value={'rvz_compression': 'lzma2'})

    # Unknown tool in disabled-tools returns a warning.
    warn_res = tools['config_set'](key='mcp.disabled-tools[]', value='unknown_tool_xyz')['result']
    assert warn_res['warnings'] == ['mcp.disabled-tools lists unknown tools: unknown_tool_xyz']

    # Invalid arguments and invalid values raise ToolError without corrupting file.
    before = cfg_path.read_text()
    with pytest.raises(ToolError, match='value must be omitted when unset is true'):
        tools['config_set'](key='cli.units', value='iec', unset=True)
    with pytest.raises(ToolError, match='value must be omitted when unset is true'):
        tools['config_set'](key='cli.units', value=None, unset=True)
    with pytest.raises(ToolError, match='value is required unless unset is true'):
        tools['config_set'](key='cli.units')
    # An explicit null MUST be used as the value instead of being treated as an omitted value. TOML cannot store this one.
    with pytest.raises(ToolError, match='TOML cannot represent null at limits.max-expanded-size'):
        tools['config_set'](key='limits.max-expanded-size', value=None)

    with pytest.raises(ToolError, match='Invalid configuration'):
        tools['config_set'](key='cli.units', value='invalid_unit')
    assert cfg_path.read_text() == before


@pytest.mark.sandbox_unsafe
def test_config_tools_local_files_and_worker_pool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''config_get and config_set MUST honor mcp.local-files and work across worker processes with config_file.'''
    cfg_path = tmp_path / 'config.yaml'
    cfg_path.write_text('version: 1\nconcurrency:\n  workers: 1\n')
    state = ToolState(load_config_file(cfg_path), config_file=cfg_path)
    tools = create_tools(load_config_file(cfg_path), state=state)
    try:
        saved = tools['config_set'](key='cli.units', value='GiB')['result']
        assert saved['status'] == 'saved'
        assert tools['config_get'](key='cli.units', source='file')['result'] == 'GiB'
    finally:
        state.close()

    controller = create_server_controller(config_file=cfg_path)

    async def serve(**_kwargs: int | str) -> None:
        set_call = await controller.server.call_tool(
            'config_set',
            {'key': 'cli.units', 'value': 'MiB'},
        )
        assert isinstance(set_call, CallToolResult)
        assert not set_call.is_error
        assert yaml.safe_load(cfg_path.read_text())['cli']['units'] == 'MiB'

        assert await controller.reload()
        get_call = await controller.server.call_tool('config_get', {'key': 'cli.units'})
        assert isinstance(get_call, CallToolResult)
        assert not get_call.is_error
        assert get_call.structured_content == {'result': 'MiB'}

        # value is optional in the schema without advertising its internal default, and an explicit null is passed on.
        schema = next(t for t in controller.server._tool_manager.list_tools() if t.name == 'config_set').parameters
        assert schema['required'] == ['key']
        assert 'default' not in schema['properties']['value']
        null_call = await controller.server.call_tool('config_set', {'key': 'mcp.max-cat-size', 'value': None})
        assert isinstance(null_call, CallToolResult)
        assert not null_call.is_error
        assert yaml.safe_load(cfg_path.read_text())['mcp']['max-cat-size'] is None
        with pytest.raises(ToolError, match='value is required unless unset is true'):
            await controller.server.call_tool('config_set', {'key': 'mcp.max-cat-size'})

        # Disabling local-files removes both tools and blocks direct calls.
        await controller.server.call_tool('config_set', {'key': 'mcp.local-files', 'value': False})
        assert await controller.reload()
        exposed = {tool.name for tool in controller.server._tool_manager.list_tools()}
        assert 'config_get' not in exposed
        assert 'config_set' not in exposed
        for tool_name in ('config_get', 'config_set'):
            with pytest.raises(ToolError):
                await controller.server.call_tool(tool_name, {'key': 'version'})

    monkeypatch.setattr(controller.server, 'run_stdio_async', serve)
    anyio.run(controller.run_async)


def test_config_tools_rejected_when_local_files_false(tmp_path: Path) -> None:
    '''Wrapped config_get and config_set functions MUST refuse calls when local_files is False.'''
    cfg = Config.model_validate({'version': 1, 'concurrency': {'workers': 0}, 'mcp': {'local-files': False}})
    tools = create_tools(cfg, state=ToolState(cfg, config_file=tmp_path / 'config.yaml'))
    assert isinstance(ConcurrencyConfig(workers=0), ConcurrencyConfig)
    with pytest.raises(ToolError, match='config_get requires mcp.local-files'):
        tools['config_get'](key='version')
    with pytest.raises(ToolError, match='config_set requires mcp.local-files'):
        tools['config_set'](key='cli.units', value='iec')


def test_reporting_tools_use_effective_config() -> None:
    config = Config.model_validate({
        'version': 1,
        'concurrency': {'workers': 0},
        'mcp': {'local-files': False},
        'plugins': {'frit.core.formats': {'nintendo_wii': {'rvz_compression': 'lzma2'}}, 'fixture.disabled': False},
    })
    tools = create_tools(config)
    features = tools['features']()['result']
    assert features['local_files'] is False
    assert 'crc32' in features['hashes']
    plugins = tools['plugins']()['result']
    assert plugins['frit.core.formats']['status'] == 'enabled'
    assert plugins['fixture.disabled']['status'] == 'disabled'
    dumped = tomllib.loads(tools['config_dump'](format='toml')['result'])
    assert dumped['plugins'] == {'frit.core.formats': {'nintendo_wii': True}, 'fixture.disabled': False}
