# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''List the databases managed by database plugins and report their status.'''

import logging

from typing import TYPE_CHECKING

import rich_click as click

lazy from frit.core.dat.plugin import database_plugins
lazy from frit.core.types.exceptions import FRITException

lazy from .._databases import get_database
lazy from ..util import ExitStatus, emit_output, log_message

if TYPE_CHECKING:
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


@click.command('list')
def list_databases() -> None:
    '''List the databases that FRIT manages, by database ID.

       Each database is listed with its description, the DAT format of its
       files, its homepage, whether it can be queried remotely, whether its
       files can be exported with db export, and whether a local copy has been fetched or found, parsed, and needs to be
       parsed again.'''
    emit_output({db_id: plugin.status() for db_id, plugin in sorted(database_plugins().items())})


@click.command()
@click.argument('DB_ID')
@click.pass_context
def status(ctx: click.Context, db_id: str) -> None:
    '''Report the status of the database DB_ID.

       Reports what db list does, along with the directories its files are
       fetched to and parsed into, and the files or directories it is
       parsed from.'''
    try:
        plugin = get_database(db_id)
    except FRITException as exc:
        log_message(_LOGGER, logging.ERROR, str(exc))
        ctx.exit(ExitStatus.BAD_DAT)

    emit_output(plugin.status(paths=True))
