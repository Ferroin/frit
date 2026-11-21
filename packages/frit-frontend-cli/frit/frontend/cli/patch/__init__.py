# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch handling commands for frit CLI.'''

lazy from typing import Final

from .._group import Group

PATCH: Final = Group(
    name='patch',
    help='Commands for handling patch files.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'apply': 'frit.frontend.cli.patch.apply.apply',
        'auto': 'frit.frontend.cli.patch.auto.AUTO_CMD',
        'check': 'frit.frontend.cli.patch.check.check',
        'create': 'frit.frontend.cli.patch.create.create',
        'convert': 'frit.frontend.cli.patch.create.convert',
        'format': 'frit.frontend.cli.patch.format.FORMAT_CMD',
        'info': 'frit.frontend.cli.patch.info.info',
    }),
)
