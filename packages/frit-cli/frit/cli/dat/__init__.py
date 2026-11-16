# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DAT handling commands for frit CLI.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.cli._group',
    'frit.core.types.frozen',
    'typing',
)

from typing import Final

from frit.core.types.frozen import frozendict

from .._group import Group

DAT: Final = Group(
    name='dat',
    help='Commands for handling DAT files.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'format': 'frit.cli.dat.format.FORMAT_CMD',
        'info': 'frit.cli.dat.info.info',
        'match': 'frit.cli.dat.match.match',
    }),
)
