# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container handling commands for frit CLI.'''

lazy from typing import Final

from .._group import Group

CONTAINER: Final = Group(
    name='container',
    help='Commands for handling container files, such as archives and compressed files.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'convert': 'frit.frontend.cli.container.create.convert',
        'create': 'frit.frontend.cli.container.create.create',
        'extract': 'frit.frontend.cli.container.extract.extract',
        'format': 'frit.frontend.cli.container.format.FORMAT_CMD',
        'info': 'frit.frontend.cli.container.info.info',
    }),
)
