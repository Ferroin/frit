# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''RetroAchievements commands for frit CLI.'''

from __future__ import annotations

__lazy_modules__: Final = ('frit.cli._group', 'frit.core.types.frozen', 'importlib.util', 'typing')

import importlib.util

from typing import TYPE_CHECKING

from frit.core.types.frozen import frozendict

from .._group import Group

if TYPE_CHECKING:
    from typing import Final

RA: Final = Group(
    name='ra',
    help='Commands for RetroAchievements.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'hash': 'frit.cli.rom.info.rahash',
        **({
            'lookup': 'frit.cli.ra.lookup.lookup',
            'offline': 'frit.cli.ra.offline.offline',
        } if importlib.util.find_spec('frit.dat') is not None else {}),
    }),
)
