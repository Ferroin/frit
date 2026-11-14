# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Model Context Protocol (MCP) frontend for FRIT.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.mcp.cli',
    'frit.mcp.server',
    'typing',
)

from typing import TYPE_CHECKING

from .cli import main
from .server import create_server

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'create_server',
    'main',
)
