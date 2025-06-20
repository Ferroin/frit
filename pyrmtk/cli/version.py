# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Version command for PyRMTK CLI'''

from __future__ import annotations

import click

from ..version import VERSION


@click.command()
def version() -> None:
    '''Print the version of PyRMTK and then exit.'''
    click.echo(f'pyrmtk {VERSION}')
