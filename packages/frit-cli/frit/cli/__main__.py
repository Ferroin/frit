# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''frit CLI interface entry point.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.cli',
    'typing',
)

from typing import TYPE_CHECKING

from . import core

if TYPE_CHECKING:
    from typing import Any, Final


def main() -> Any:
    '''Main entrypoint for the frit CLI interface.'''
    return core.CLI()


if __name__ == '__main__':
    main()
