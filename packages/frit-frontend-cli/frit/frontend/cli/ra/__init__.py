# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''RetroAchievements commands for frit CLI.'''

import importlib.util

from typing import TYPE_CHECKING

from .._group import Group

if TYPE_CHECKING:
    from typing import Final

RA: Final = Group(
    name='ra',
    help='Commands for RetroAchievements.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'hash': 'frit.frontend.cli.rom.info.rahash',
        **({
            'lookup': 'frit.frontend.cli.ra.lookup.lookup',
            'offline': 'frit.frontend.cli.ra.offline.offline',
            'report': 'frit.frontend.cli.ra.report.report',
        } if importlib.util.find_spec('frit.dat') is not None else {}),
    }),
)
