# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM handling commands for PyRMTK CLI.'''

from typing import Final

from .._group import Group

rom: Final = Group(
    name='rom',
    help='Commands for handling ROM files.',
    callback=lambda x: None,
    lazy_commands={
        'convert': 'pyrmtk.cli.rom.convert.convert',
        'format': 'pyrmtk.cli.rom.format.format_cmd',
        'info': 'pyrmtk.cli.rom.info.info',
    },
)
