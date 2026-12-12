# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.frontend.mcp server creation and tool registration.'''

import logging

from typing import TYPE_CHECKING

import pytest
lazy import anyio

lazy from mcp.server.mcpserver.exceptions import ToolError
lazy from mcp.types import CallToolResult

lazy import frit.frontend.mcp.server as server_module

lazy from frit.config import Config, ConfigError
lazy from frit.core.dat import REMOTE_AVAILABLE
lazy from frit.core.rom.hash import available_hashes
lazy from frit.frontend.mcp.server import create_server, create_server_controller

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Literal

_CORE_TOOL_NAMES: Final = frozenset({
    'features',
    'rom_format_list',
    'rom_format_info',
    'rom_format_detect',
    'rom_info',
    'rom_verify',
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
    'container_verify',
})

_DAT_TOOL_NAMES: Final = frozenset({
    'dat_format_list',
    'dat_format_info',
    'dat_format_detect',
    'dat_info',
    'dat_match',
    'lr_lookup',
    'ra_lookup',
    'db_list',
    'db_update',
})

_LOCAL_TOOLS: Final = frozenset({
    'cache_prune', 'config_get', 'config_set', 'config_setup', 'container_cp', 'dat_report', 'db_clean', 'db_update',
    'lr_report', 'patch_auto_apply', 'patch_auto_list', 'ra_report', 'rom_fs_cp', 'rom_report',
})

_ALL_TOOL_NAMES: Final = _CORE_TOOL_NAMES | _DAT_TOOL_NAMES | _LOCAL_TOOLS | frozenset({
    'cache_stat', 'config_dump', 'container_cat', 'container_convert', 'container_create', 'dat_convert',
    'container_ls', 'container_stat', 'dat_cache', 'db_export', 'db_status', 'patch_apply', 'patch_check',
    'patch_convert', 'patch_create', 'plugins', 'rom_convert',
})


def test_create_server_defaults() -> None:
    '''create_server MUST register all default tools when none are disabled.'''
    server = create_server()
    registered_tools = {tool.name for tool in server._tool_manager.list_tools()}
    assert registered_tools == _ALL_TOOL_NAMES


def test_create_server_disabled_tools() -> None:
    '''create_server MUST NOT register tools listed in disabled_tools.'''
    disabled = ('features', 'rom_info', 'patch_info', 'container_info', 'rom_fs_list', 'rom_fs_stat', 'rom_fs_cat')
    config = Config.model_validate({
        'version': 1,
        'mcp': {
            'disabled-tools': list(disabled),
        },
    })
    server = create_server(config)
    registered_tools = {tool.name for tool in server._tool_manager.list_tools()}
    assert registered_tools == _ALL_TOOL_NAMES - frozenset(disabled)


def test_tool_names() -> None:
    '''TOOL_NAMES MUST list every tool the server provides.'''
    from frit.frontend.mcp.tools import TOOL_NAMES

    assert TOOL_NAMES == _ALL_TOOL_NAMES


@pytest.mark.parametrize(('local_files', 'disabled', 'unknown'), (
    (True, ('rom_info', 'no_such_tool', 'Rom_Info'), ('Rom_Info', 'no_such_tool')),
    (False, ('rom_report', 'db_update'), ()),
    (False, ('rom_report', 'bogus'), ('bogus',)),
))
def test_unknown_disabled_tools(
    local_files: bool, disabled: tuple[str, ...], unknown: tuple[str, ...], caplog: pytest.LogCaptureFixture,
) -> None:
    '''Unknown names in disabled-tools MUST be warned about, but tools only disabled by local-files MUST NOT be.'''
    from frit.frontend.mcp import unknown_disabled_tools

    config = Config.model_validate({'version': 1, 'mcp': {'local-files': local_files, 'disabled-tools': list(disabled)}})
    assert unknown_disabled_tools(config.mcp) == unknown

    with caplog.at_level(logging.WARNING, logger='frit.frontend.mcp.server'):
        create_server(config)

    warnings = [r.getMessage() for r in caplog.records if 'disabled-tools' in r.getMessage()]
    assert warnings == ([f'mcp.disabled-tools lists unknown tools: {", ".join(unknown)}'] if unknown else [])


@pytest.mark.parametrize(
    ('transport', 'configured_transport', 'local_files', 'enabled', 'warns'),
    (
        ('streamable-http', 'stdio', '', False, False),
        ('streamable-http', 'http', '', False, False),
        ('streamable-http', 'http', ', local-files: true', True, True),
        ('streamable-http', 'http', ', local-files: false', False, False),
        ('stdio', 'http', '', True, False),
        ('stdio', 'stdio', ', local-files: true', True, False),
    ),
)
def test_local_files_follow_active_transport(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    transport: Literal['stdio', 'streamable-http'],
    configured_transport: str,
    local_files: str,
    enabled: bool,
    warns: bool,
) -> None:
    path = tmp_path / 'config.yaml'
    path.write_text(f'version: 1\nmcp: {{transport: {configured_transport}{local_files}}}\n')
    controller = create_server_controller(config_file=path)

    async def serve(**_kwargs: int | str) -> None:
        assert ('config_setup' in {tool.name for tool in controller.server._tool_manager.list_tools()}) is enabled
        result = await controller.server.call_tool('features', {})
        assert isinstance(result, CallToolResult)
        assert result.structured_content is not None
        assert result.structured_content['result']['local_files'] is enabled
        assert ('Anyone with access to the MCP server socket' in caplog.text) is warns

        caplog.clear()
        assert await controller.reload()
        assert ('config_setup' in {tool.name for tool in controller.server._tool_manager.list_tools()}) is enabled
        assert ('Anyone with access to the MCP server socket' in caplog.text) is warns

    monkeypatch.setattr(controller.server, 'run_stdio_async', serve)
    monkeypatch.setattr(controller.server, 'run_streamable_http_async', serve)
    anyio.run(lambda: controller.run_async(transport=transport))


def test_local_tools_follow_configuration(tmp_path: Path) -> None:
    '''Local-only tools disappear from discovery and cannot be called while local access is disabled.'''
    config = tmp_path / 'config.yaml'
    config.write_text('version: 1\nmcp: {local-files: false, disabled-tools: [db_update]}\n')
    controller = create_server_controller(config_file=config)
    server = controller.server

    async def check() -> None:
        assert {tool.name for tool in server._tool_manager.list_tools()} == _ALL_TOOL_NAMES - _LOCAL_TOOLS
        for name in _LOCAL_TOOLS:
            with pytest.raises(ToolError):
                await server.call_tool(name, {})
        config.write_text('version: 1\nmcp: {local-files: true, disabled-tools: [db_update]}\n')
        assert await controller.reload()
        assert {tool.name for tool in server._tool_manager.list_tools()} == _ALL_TOOL_NAMES - {'db_update'}
        config.write_text('version: 1\nmcp: {local-files: false}\n')
        assert await controller.reload()
        assert {tool.name for tool in server._tool_manager.list_tools()} == _ALL_TOOL_NAMES - _LOCAL_TOOLS

    anyio.run(check)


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


def test_features_tool(tmp_path: Path, database_manager: object) -> None:
    '''Report current configuration, including after a reload, without exposing the key or CLI remedies.'''
    config_file = tmp_path / 'config.yaml'
    config_file.write_text('version: 1\n')
    controller = create_server_controller(config_file=config_file)

    async def _report() -> object:
        call = await controller.server.call_tool('features', {})
        assert isinstance(call, CallToolResult)
        assert not call.is_error
        assert call.structured_content is not None
        report = call.structured_content['result']
        assert report['dat']['remote_supported'] is REMOTE_AVAILABLE
        assert report['hashes'] == list(available_hashes())
        assert 'fake-credential' not in str(report)
        assert 'remedies' not in report
        return report['dat']['default_source_configured'], report['local_files']

    async def _test() -> None:
        assert await _report() == (False, True)
        config_file.write_text(
            f'version: 1\ndats: {tmp_path / "dats"}\nmcp:\n  local-files: false\n'
            'plugins:\n  frit.core.dat.databases:\n    retroachievements:\n      api_key: fake-credential\n',
        )
        assert await controller.reload()
        assert await _report() == (True, False)

    anyio.run(_test)


def test_create_server_loads_plugins(monkeypatch: pytest.MonkeyPatch) -> None:
    '''create_server MUST load the plugin modules selected by the configuration.'''
    loaded: list[Config] = []
    monkeypatch.setattr(server_module, 'load_plugin_modules', loaded.append)
    config = Config.model_validate({'version': 1, 'plugins': {'some_module': False}})

    create_server(config)

    assert loaded == [config]


def test_create_server_plugin_failure() -> None:
    '''create_server MUST raise ConfigError when a configured plugin module cannot be loaded.'''
    with pytest.raises(ConfigError, match='_frit_test_missing_module'):
        create_server(Config.model_validate({'version': 1, 'plugins': {'_frit_test_missing_module': True}}))
