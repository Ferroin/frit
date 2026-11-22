# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared helpers for the tests of frit.frontend.mcp.'''

from typing import TYPE_CHECKING

from frit.config import ConcurrencyConfig

if TYPE_CHECKING:
    from typing import Final

#: Concurrency settings that run the work of tool calls in the test process, so that monkeypatching affects it.
IN_PROCESS: Final = ConcurrencyConfig(workers=0)
