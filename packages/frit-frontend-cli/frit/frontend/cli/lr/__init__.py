# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Libretro database commands for frit CLI.'''

from typing import TYPE_CHECKING

from frit.frontend._common.dat_filter import KINDS

from .._group import Group

if TYPE_CHECKING:
    from typing import Final

#: Kinds of releases that can be filtered on in the libretro database, which does not record which entries are MAME devices.
LIBRETRO_KINDS: Final = tuple(kind for kind in KINDS if kind != 'device')

LR: Final = Group(
    name='lr',
    help='Commands for libretro databases.',
    callback=lambda x: None,
    lazy_commands=frozendict({
        'crc': 'frit.frontend.cli.rom.info.lrid',
        'lookup': 'frit.frontend.cli.lr.lookup.lookup',
        'report': 'frit.frontend.cli.lr.report.report',
    }),
)
