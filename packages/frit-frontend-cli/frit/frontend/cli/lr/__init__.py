# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Libretro database commands for frit CLI.'''

import importlib.util

from typing import TYPE_CHECKING

from .._group import Group

if TYPE_CHECKING:
    from typing import Final

LR: Final = Group(
    name='lr',
    help='Commands for libretro databases.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'crc': 'frit.frontend.cli.rom.info.lrid',
        **({
            'fetch': 'frit.frontend.cli.lr.fetch.fetch',
            'lookup': 'frit.frontend.cli.lr.lookup.lookup',
            'report': 'frit.frontend.cli.lr.report.report',
        } if importlib.util.find_spec('frit.dat') is not None else {}),
    }),
)
