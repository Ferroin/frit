# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CLI command for reporting available plugins and their configuration status.'''

import rich_click as click

lazy from frit.frontend._common.plugins import plugin_report

lazy from .util import emit_output, get_config


@click.command()
def plugins() -> None:
    '''List plugins, their versions, and their configuration status.

    Includes disabled plugins. Reports which options needed for particular functionality were explicitly supplied,
    along with a description of that functionality.
    '''
    emit_output(plugin_report(get_config()))
