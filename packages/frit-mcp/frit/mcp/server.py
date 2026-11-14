# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Server creation and management for the frit MCP server frontend.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.config',
    'frit.core.version',
    'frit.mcp.tools',
    'mcp.server',
    'typing',
)

from typing import TYPE_CHECKING

from mcp.server import MCPServer

from frit.config import Config, load_config
from frit.core.version import VERSION

from .tools import create_tools

if TYPE_CHECKING:
    from typing import Final


def create_server(config: Config | None = None) -> MCPServer:
    '''Create and configure an MCPServer instance for FRIT.

    Tools specified in config.mcp.disabled_tools are excluded from registration.
    '''
    resolved_config = config if config is not None else load_config()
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
