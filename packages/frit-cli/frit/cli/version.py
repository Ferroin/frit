# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Version command for frit CLI'''


import click

lazy from frit.core.version import VERSION

lazy from .util import emit_output


@click.command()
def version() -> None:
    '''Print the version of frit and then exit.'''
    emit_output(f'frit {VERSION}', f'frit {VERSION}')
