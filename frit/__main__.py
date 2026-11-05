# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''frit CLI interface entry point.'''

from __future__ import annotations

import sys

from typing import cast

from . import cli


def main() -> object:
    '''Main entrypoint for the frit CLI interface.'''
    if cli.SUPPORTED:
        from .cli import core

        return cast(object, core.cli())
    else:
        sys.stderr.write('ERROR: CLI dependencies are not available.')
        sys.exit(255)


if __name__ == '__main__':
    main()
