# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container handling commands for PyRMTK CLI.'''

from typing import Final

from .._group import Group

container: Final = Group(
    name='container',
    help='Commands for handling container files.',
    callback=lambda x: None,
    lazy_commands={
        'create': 'pyrmtk.cli.container.create.create',
        'convert': 'pyrmtk.cli.container.create.convert',
        'extract': 'pyrmtk.cli.container.extract.extract',
        'format': 'pyrmtk.cli.container.format.format_cmd',
        'list': 'pyrmtk.cli.container.list.list_members',
    },
)
