# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Remove the local files of a managed database.'''

import logging

from typing import TYPE_CHECKING

import rich_click as click

lazy from frit.core.types.exceptions import FRITException

lazy from .._databases import get_database
lazy from ..util import ExitStatus, emit_output, log_message

if TYPE_CHECKING:
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


@click.command()
@click.option('--parsed', is_flag=True, help='Also remove the parsed data used for matching.')
@click.argument('DB_ID')
@click.pass_context
def clean(ctx: click.Context, db_id: str, parsed: bool = False) -> None:
    '''Remove FRIT's local DAT files for the database DB_ID.

       DAT files discovered elsewhere are left in place.
       Use `frit db list` to see the available database IDs.'''
    try:
        get_database(db_id).clean(parsed=parsed)
    except (FRITException, OSError) as exc:
        log_message(_LOGGER, logging.ERROR, f'Cleaning the {db_id} database failed: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)

    emit_output({'database': db_id, 'parsed': parsed})
