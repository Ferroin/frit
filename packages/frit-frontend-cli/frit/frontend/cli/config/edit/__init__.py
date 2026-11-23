# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Commands for editing configuration files.'''

lazy from typing import Final

from ..._group import Group

EDIT: Final = Group(
    name='edit',
    help='Commands for editing configuration files.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'menu': 'frit.frontend.cli.config.edit.menu.menu',
    }),
)
