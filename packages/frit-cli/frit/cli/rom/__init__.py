# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM handling commands for frit CLI.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.cli._group',
    'frit.core.types.frozen',
    'typing',
)

from typing import Final

from frit.core.types.frozen import frozendict

from .._group import Group

ROM: Final = Group(
    name='rom',
    help='Commands for handling ROM files.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'convert': 'frit.cli.rom.convert.convert',
        'format': 'frit.cli.rom.format.FORMAT_CMD',
        'fs': 'frit.cli.rom.fs.FS',
        'info': 'frit.cli.rom.info.INFO',
    }),
)
