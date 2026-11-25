# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Command for checking that the configuration file can be loaded.'''

import click

lazy from frit.config import ConfigError, find_config_file, load_config_file

lazy from ..util import CONFIG_FILE_KEY, ExitStatus, emit_output


@click.command(name='check')
@click.pass_context
def check(ctx: click.Context) -> None:
    '''Load and validate the configuration file.

    Checks the file given with --config-file, or else the file that would be loaded from the user configuration
    directory. Exits with status 14 and reports the problems on stderr if the file is invalid. Plugin options are only
    checked when the plugins are loaded, so they are not checked by this command.
    '''
    given = ctx.meta.get(CONFIG_FILE_KEY)
    path = find_config_file() if given is None else given

    if path is None:
        emit_output('No configuration file found; the default configuration is used')
        return

    try:
        load_config_file(path)
    except ConfigError as e:
        click.echo(str(e), err=True)
        ctx.exit(ExitStatus.BAD_CONFIGURATION)

    emit_output(f'{path} is valid')
