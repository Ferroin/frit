# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Version command for frit CLI'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli.util',
    'frit.core.version',
    'typing',
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

import click

from frit.core.version import VERSION

from .util import emit_output


@click.command()
def version() -> None:
    '''Print the version of frit and then exit.'''
    emit_output(f'frit {VERSION}', f'frit {VERSION}')
