# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''List the databases managed by database plugins and report their status.'''

import logging

from typing import TYPE_CHECKING, cast
lazy from pathlib import Path
lazy from stat import S_ISREG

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
       files can be exported with db export, whether it can be fetched or
       only found on this system, and whether a local copy has been
       fetched or found, parsed, and needs to be parsed again.'''
    emit_output({db_id: plugin.status() for db_id, plugin in sorted(database_plugins().items())})


def _files_size(root: Path) -> int:
    '''Sum the size in bytes of the regular files under a managed directory.'''
    total = 0

    for path in root.rglob('*'):
        try:
            info = path.stat(follow_symlinks=False)
        except FileNotFoundError:
            continue

        if S_ISREG(info.st_mode):
            total += info.st_size

    return total


@click.command()
@click.argument('DB_ID')
@click.pass_context
def status(ctx: click.Context, db_id: str) -> None:
    '''Report the status of the database DB_ID.

       Reports what db list does, along with the directories its files are
       fetched to and parsed into, and the files or directories it is
       parsed from. Includes the total sizes of the downloaded DAT files and parsed
       data.'''
    try:
        plugin = get_database(db_id)
    except FRITException as exc:
        log_message(_LOGGER, logging.ERROR, str(exc))
        ctx.exit(ExitStatus.BAD_DAT)

    report = plugin.status(paths=True)
    if 'fetch_path' in report:
        try:
            report |= {
                'dat_size': _files_size(Path(cast('str', report['fetch_path']))),
                'parsed_size': _files_size(Path(cast('str', report['parsed_path']))),
            }
        except OSError as exc:
            report['error'] = str(exc)

    emit_output(report)
