# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Commands for the databases managed by database plugins.'''

lazy from typing import Final

from .._group import Group

DB: Final = Group(
    name='db',
    help='Commands for the databases that FRIT manages.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'clean': 'frit.frontend.cli.db.clean.clean',
        'export': 'frit.frontend.cli.db.export.export',
        'list': 'frit.frontend.cli.db.status.list_databases',
        'status': 'frit.frontend.cli.db.status.status',
        'update': 'frit.frontend.cli.db.update.update',
    }),
)
