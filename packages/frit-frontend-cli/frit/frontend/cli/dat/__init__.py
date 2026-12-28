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
        'cache': 'frit.frontend.cli.dat.cache.cache',
        'convert': 'frit.frontend.cli.dat.convert.convert',
        'fixdat': 'frit.frontend.cli.dat.fixdat.fixdat',
        'format': 'frit.frontend.cli.dat.format.FORMAT_CMD',
        'generate': 'frit.frontend.cli.dat.generate.generate',
        'info': 'frit.frontend.cli.dat.info.info',
        'match': 'frit.frontend.cli.dat.match.match',
        'report': 'frit.frontend.cli.dat.report.report',
    }),
)
