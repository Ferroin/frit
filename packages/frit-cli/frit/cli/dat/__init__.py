# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DAT handling commands for frit CLI.'''

lazy from typing import Final

from .._group import Group

DAT: Final = Group(
    name='dat',
    help='Commands for handling DAT files.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'cache': 'frit.cli.dat.cache.cache',
        'format': 'frit.cli.dat.format.FORMAT_CMD',
        'info': 'frit.cli.dat.info.info',
        'match': 'frit.cli.dat.match.match',
    }),
)
