# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch handling commands for frit CLI.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.cli._group',
    'frit.types.frozen',
    'typing',
)

from typing import Final

from .._group import Group
from ...types.frozen import frozendict

PATCH: Final = Group(
    name='patch',
    help='Commands for handling patch files.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'apply': 'frit.cli.patch.apply.apply',
        'auto': 'frit.cli.patch.auto.AUTO_CMD',
        'check': 'frit.cli.patch.check.check',
        'create': 'frit.cli.patch.create.create',
        'convert': 'frit.cli.patch.create.convert',
        'format': 'frit.cli.patch.format.FORMAT_CMD',
        'info': 'frit.cli.patch.info.info',
    }),
)
