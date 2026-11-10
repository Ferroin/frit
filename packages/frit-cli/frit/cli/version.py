# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Version command for frit CLI'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.core.version',
    'typing',
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

import click

from frit.core.version import VERSION


@click.command()
def version() -> None:
    '''Print the version of frit and then exit.'''
    click.echo(f'frit {VERSION}')
