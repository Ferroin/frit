# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM handling commands for frit CLI.'''

lazy from typing import Final

from .._group import Group

ROM: Final = Group(
    name='rom',
    help='Commands for handling ROM files.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'convert': 'frit.frontend.cli.rom.convert.convert',
        'format': 'frit.frontend.cli.rom.format.FORMAT_CMD',
        'fs': 'frit.frontend.cli.rom.fs.FS',
        'info': 'frit.frontend.cli.rom.info.info',
        'report': 'frit.frontend.cli.rom.report.report',
        'verify': 'frit.frontend.cli.rom.info.verify',
    }),
)
