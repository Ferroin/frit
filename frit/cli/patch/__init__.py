# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch handling commands for frit CLI.'''

from typing import Final

from frozendict import frozendict

from .._group import Group

patch: Final = Group(
    name='patch',
    help='Commands for handling patch files.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'apply': 'frit.cli.patch.apply.apply',
        'auto': 'frit.cli.patch.auto.auto_cmd',
        'check': 'frit.cli.patch.check.check',
        'create': 'frit.cli.patch.create.create',
        'convert': 'frit.cli.patch.create.convert',
        'format': 'frit.cli.patch.format.format_cmd',
        'info': 'frit.cli.patch.info.info',
    }),
)
