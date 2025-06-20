# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch handling commands for PyRMTK CLI.'''

from typing import Final

from .._group import Group

patch: Final = Group(
    name='patch',
    help='Commands for handling patch files.',
    callback=lambda x: None,
    lazy_commands={
        'apply': 'pyrmtk.cli.patch.apply.apply',
        'auto': 'pyrmtk.cli.patch.auto.auto_cmd',
        'check': 'pyrmtk.cli.patch.check.check',
        'create': 'pyrmtk.cli.patch.create.create',
        'convert': 'pyrmtk.cli.patch.create.convert',
        'format': 'pyrmtk.cli.patch.format.format_cmd',
        'info': 'pyrmtk.cli.patch.info.info',
    },
)
