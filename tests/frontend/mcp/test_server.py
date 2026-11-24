# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.frontend.mcp server creation and tool registration.'''

from typing import TYPE_CHECKING
lazy import importlib.util

lazy import anyio
lazy import pytest

lazy from mcp.server.mcpserver.exceptions import ToolError
lazy from mcp.types import CallToolResult

lazy import frit.frontend.mcp.server as server_module

lazy from frit.config import Config, ConfigError
lazy from frit.core.rom.hash import HASH_SELECTORS
lazy from frit.frontend.mcp.server import create_server, create_server_controller

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_CORE_TOOL_NAMES: Final = frozenset({
    'features',
    'rom_format_list',
    'rom_format_info',
    'rom_format_detect',
    'rom_info',
    'lr_crc',
    'ra_hash',
    'rom_fs_list',
    'rom_fs_stat',
    'rom_fs_cat',
    'patch_format_list',
    'patch_format_info',
    'patch_format_detect',
    'patch_info',
    'container_format_list',
    'container_format_info',
    'container_format_detect',
    'container_info',
})

_DAT_TOOL_NAMES: Final = frozenset({
    'dat_format_list',
    'dat_format_info',
    'dat_format_detect',
    'dat_info',
    'dat_match',
    'lr_lookup',
    'ra_lookup',
})

_ALL_TOOL_NAMES: Final = _CORE_TOOL_NAMES | _DAT_TOOL_NAMES


def test_create_server_defaults() -> None:
    '''create_server MUST register all default tools when none are disabled.'''
    server = create_server()
    registered_tools = {tool.name for tool in server._tool_manager.list_tools()}
    assert registered_tools == _ALL_TOOL_NAMES


def test_create_server_disabled_tools() -> None:
    '''create_server MUST NOT register tools listed in disabled_tools.'''
    disabled = ('features', 'rom_info', 'patch_info', 'container_info', 'rom_fs_list', 'rom_fs_stat', 'rom_fs_cat')
    config = Config.model_validate({
        'version': 0,
        'mcp': {
            'disabled-tools': list(disabled),
        },
    })
    server = create_server(config)
    registered_tools = {tool.name for tool in server._tool_manager.list_tools()}
    assert registered_tools == _ALL_TOOL_NAMES - frozenset(disabled)


def test_server_call_tool() -> None:
    '''server.call_tool MUST execute registered tools and raise ToolError for unknown ones.'''
    server = create_server()

    async def _test() -> None:
        result = await server.call_tool('rom_format_list', {'aliases': False})
        assert isinstance(result, CallToolResult)
        assert not result.is_error
        assert result.structured_content is not None
        assert 'result' in result.structured_content

        with pytest.raises(ToolError):
            await server.call_tool('unknown_tool', {})

    anyio.run(_test)


def test_features_tool(tmp_path: Path) -> None:
    '''Report current configuration, including after a reload, without exposing the key or CLI remedies.'''
    config_file = tmp_path / 'config.yaml'
    config_file.write_text('version: 0\n')
    controller = create_server_controller(config_file=config_file)

    async def _report() -> object:
        call = await controller.server.call_tool('features', {})
        assert isinstance(call, CallToolResult)
        assert not call.is_error
        assert call.structured_content is not None
        report = call.structured_content['result']
        assert report['dat']['available']
        assert report['hashes'] == list(HASH_SELECTORS)
        assert 'fake-credential' not in str(report)
        assert 'remedies' not in report
        return report['dat']['retroachievements_web_api']

    async def _test() -> None:
        assert await _report() is False
        config_file.write_text('version: 0\nretroachievements:\n  api-key: fake-credential\n')
        assert await controller.reload()
        assert await _report() is True

    anyio.run(_test)


def test_create_server_without_dat(monkeypatch: pytest.MonkeyPatch) -> None:
    '''create_server MUST omit DAT tools when frit.dat is not installed.'''
    orig_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, package: str | None = None) -> object:
        if name == 'frit.dat':
            return None
        return orig_find_spec(name, package)

    monkeypatch.setattr(importlib.util, 'find_spec', _fake_find_spec)
    server = create_server()
    registered_tools = {tool.name for tool in server._tool_manager.list_tools()}
    assert registered_tools == _CORE_TOOL_NAMES

    async def _test() -> None:
        call = await server.call_tool('features', {})
        assert isinstance(call, CallToolResult)
        assert call.structured_content is not None
        assert call.structured_content['result']['dat'] == {'available': False}

    anyio.run(_test)


def test_create_server_loads_plugins(monkeypatch: pytest.MonkeyPatch) -> None:
    '''create_server MUST load the plugin modules selected by the configuration.'''
    loaded: list[Config] = []
    monkeypatch.setattr(server_module, 'load_plugin_modules', loaded.append)
    config = Config.model_validate({'version': 0, 'plugins': {'some_module': False}})

    create_server(config)

    assert loaded == [config]


def test_create_server_plugin_failure() -> None:
    '''create_server MUST raise ConfigError when a configured plugin module cannot be loaded.'''
    with pytest.raises(ConfigError, match='_frit_test_missing_module'):
        create_server(Config.model_validate({'version': 0, 'plugins': {'_frit_test_missing_module': True}}))
