# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container handling commands for frit CLI.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.cli._group',
    'frit.core.types.frozen',
    'typing',
)

from typing import Final

from frit.core.types.frozen import frozendict

from .._group import Group

CONTAINER: Final = Group(
    name='container',
    help='Commands for handling container files, such as archives and compressed files.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'format': 'frit.cli.container.format.FORMAT_CMD',
        'info': 'frit.cli.container.info.info',
    }),
)
