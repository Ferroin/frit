# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Cache handling commands for frit CLI.'''

from typing import TYPE_CHECKING

from .._group import Group

if TYPE_CHECKING:
    from typing import Final

CACHE: Final = Group(
    name='cache',
    help='Commands for inspecting and cleaning the caches kept by frit.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'prune': 'frit.frontend.cli.cache.commands.prune',
        'stat': 'frit.frontend.cli.cache.commands.stat',
    }),
)
