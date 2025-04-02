# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''PyRMTK CLI interface entry point.'''

from __future__ import annotations

import sys

from typing import Any

from . import cli


def main() -> Any:
    '''Main entrypoint for PyRMTK CLI interface.'''
    if cli.SUPPORTED:
        from .cli import core, formats, rom

        for mod in (formats, rom):
            for cmd in mod.COMMANDS:
                core.cli.add_command(cmd)

        return core.cli()
    else:
        sys.stderr.write('ERROR: CLI dependencies are not available.')
        sys.exit(255)


if __name__ == '__main__':
    main()
