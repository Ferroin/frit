# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Remove the local files of managed databases.'''

from typing import TYPE_CHECKING

import rich_click as click

lazy from frit.core.types.exceptions import FRITException

from .._databases import DATABASE_IDS_ARGUMENT
lazy from .._databases import DatabaseFailure, get_database, run_for_databases
lazy from ..util import ExitStatus

if TYPE_CHECKING:
    from collections.abc import Sequence


@click.command()
@click.option('--parsed', is_flag=True, help='Also remove the parsed data used for matching.')
@DATABASE_IDS_ARGUMENT
@click.pass_context
def clean(ctx: click.Context, db_ids: Sequence[str], parsed: bool = False) -> None:
    '''Remove FRIT's local DAT files for the databases DB_IDS.

       DB_IDS are one or more database IDs, each of which may be a
       comma-separated list, and several databases are cleaned in
       parallel. DAT files discovered elsewhere are left in place.
       Use `frit db list` to see the available database IDs.'''
    def clean_one(db_id: str) -> dict[str, object]:
        try:
            get_database(db_id).clean(parsed=parsed)
        except (FRITException, OSError) as exc:
            raise DatabaseFailure(f'Cleaning the {db_id} database failed: {exc}', ExitStatus.BAD_DAT) from exc

        return {'database': db_id, 'parsed': parsed}

    run_for_databases(ctx, db_ids, clean_one)
