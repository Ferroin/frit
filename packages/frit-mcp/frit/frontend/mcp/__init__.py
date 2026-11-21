# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Model Context Protocol (MCP) frontend for FRIT.'''

from typing import TYPE_CHECKING

lazy from .cli import main
lazy from .server import create_server

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'create_server',
    'main',
)
