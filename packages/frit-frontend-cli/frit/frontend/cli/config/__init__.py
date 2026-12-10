# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration handling commands for frit CLI.'''

lazy from typing import Final

from .._group import Group

CONFIG: Final = Group(
    name='config',
    help='Commands for handling frit configuration.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'check': 'frit.frontend.cli.config.check.check',
        'dump': 'frit.frontend.cli.config.dump.DUMP',
        'get': 'frit.frontend.cli.config.get.get',
        'set': 'frit.frontend.cli.config.set.set_command',
        'setup': 'frit.frontend.cli.config.setup.setup',
    }),
)
