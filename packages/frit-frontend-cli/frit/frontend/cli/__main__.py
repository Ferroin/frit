# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''frit CLI interface entry point.'''

from typing import TYPE_CHECKING

lazy from frit.core.util import raise_open_file_limit

lazy from . import core

if TYPE_CHECKING:
    from typing import Any


def main() -> Any:
    '''Main entrypoint for the frit CLI interface.'''
    raise_open_file_limit()
    return core.CLI()


if __name__ == '__main__':
    main()
