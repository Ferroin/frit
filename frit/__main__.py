# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''frit CLI interface entry point.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit',
    'sys',
    'typing',
)

import sys

from typing import TYPE_CHECKING

from . import cli

if TYPE_CHECKING:
    from typing import Any, Final


def main() -> Any:
    '''Main entrypoint for the frit CLI interface.'''
    if cli.SUPPORTED:
        from .cli import core

        return core.CLI()
    else:
        sys.stderr.write('ERROR: CLI dependencies are not available.')
        sys.exit(255)


if __name__ == '__main__':
    main()
