# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration handling commands for frit CLI.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.cli._group',
    'frit.core.types.frozen',
    'typing',
)

from typing import Final

from frit.core.types.frozen import frozendict

from .._group import Group

CONFIG: Final = Group(
    name='config',
    help='Commands for handling frit configuration.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'dump': 'frit.cli.config.dump.DUMP',
    }),
)
