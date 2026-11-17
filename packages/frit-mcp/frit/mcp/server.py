# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Server creation and management for the frit MCP server frontend.'''


lazy from mcp.server import MCPServer

lazy from frit.config import Config, load_config, load_plugin_modules
lazy from frit.core.version import VERSION

lazy from .tools import create_tools


def create_server(config: Config | None = None) -> MCPServer:
    '''Create and configure an MCPServer instance for FRIT.

    Tools specified in config.mcp.disabled_tools are excluded from registration. The plugin modules selected by the
    configuration are loaded first, raising ConfigError if a configured module cannot be loaded.
    '''
    resolved_config = config if config is not None else load_config()
    load_plugin_modules(resolved_config)
    server = MCPServer(
        name='frit',
        title='FRIT MCP Server',
        description='Model Context Protocol (MCP) server frontend for Ferroin’s ROM Indexing Tool',
        version=VERSION,
    )

    tools = create_tools(resolved_config)
    disabled = frozenset(resolved_config.mcp.disabled_tools) if resolved_config.mcp is not None else frozenset()

    for name, tool_func in tools.items():
        if name not in disabled:
            server.add_tool(tool_func, name=name, description=tool_func.__doc__)

    return server
