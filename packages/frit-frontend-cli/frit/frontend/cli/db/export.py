# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Export the files of the databases managed by database plugins.'''

from pathlib import Path
from typing import TYPE_CHECKING
lazy from tempfile import TemporaryDirectory

import rich_click as click

lazy from frit.core.dat.plugin import copy_sources
lazy from frit.core.file.container import REGISTRY
lazy from frit.core.file.node import Archive
lazy from frit.core.types.exceptions import FRITException

from .._databases import DATABASE_IDS_ARGUMENT
from ..container.create import _CREATION_FLAGS
from ..container.util import CONTAINER_ID_TYPE
from ..util import progress_option
lazy from .._databases import DatabaseFailure, get_database, run_for_databases
lazy from ..container.create import _creation_options, _write_container
lazy from ..util import PROGRESS_KEY, ExitStatus, processing_status

if TYPE_CHECKING:
    from collections.abc import Sequence


def _archive_path(fmt: str, db_id: str, dest: Path) -> Path:
    '''Return the archive to write, which is named after the database in `dest` if it is an existing directory.'''
    if not dest.is_dir():
        return dest

    suffix = min(REGISTRY[fmt].META.file_extensions, key=lambda extension: (len(extension), extension), default='')
    return dest / f'{db_id}{suffix}'


@click.command('export')
@progress_option()
@click.option('--archive', 'fmt', metavar='FORMAT', type=CONTAINER_ID_TYPE, default=None,
              help='Write an archive in this container format instead of copying the files to a directory.')
@_CREATION_FLAGS
@DATABASE_IDS_ARGUMENT
@click.argument('DEST', type=click.Path(path_type=Path))
@click.pass_context
def export(ctx: click.Context, db_ids: Sequence[str], dest: Path, fmt: str | None = None, flags: tuple[str, ...] = ()) -> None:
    '''Export the files of the databases DB_IDS to DEST.

       DB_IDS are one or more database IDs, each of which may be a
       comma-separated list. The files that a database is parsed from,
       whether fetched by `frit db update` or found locally, are copied in
       their own DAT format to the new directory DEST, keeping their
       layout. For mame, this is the output of `mame -listxml`, as
       mame.xml. With `--archive`, they are written to an archive of that
       format at DEST instead; `--flags` sets its creation flags, as for
       `frit container create`. If DEST is an existing directory, the
       export is written inside it, named after the database.

       With several databases, DEST is a directory, which is created if
       it does not exist, and the databases are exported into it in
       parallel. Some databases cannot be exported; `frit db list` shows
       which.'''
    if flags and fmt is None:
        raise click.BadParameter('Creation flags require --archive', param_hint='--flags')

    creation = None if fmt is None else (fmt, *_creation_options(fmt, flags))

    if creation is not None and not issubclass(creation[1], Archive):
        raise click.BadParameter(f'{fmt} is not an archive format', param_hint='--archive')

    if len(db_ids) > 1:
        try:
            dest.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise click.BadParameter(f'Cannot create the directory {dest}: {exc}', param_hint='DEST') from exc

    def export_one(db_id: str) -> dict[str, object]:
        try:
            plugin = get_database(db_id)
        except FRITException as exc:
            raise DatabaseFailure(str(exc), ExitStatus.BAD_DAT) from exc

        if not plugin.DB_INFO.exportable:
            raise DatabaseFailure(f'The {db_id} database does not support exporting its files.', ExitStatus.NOT_SUPPORTED)

        try:
            if creation is None:
                output = dest / db_id if dest.is_dir() else dest
                count = plugin.export(output)
            else:
                archive_format, cls, options = creation
                output = _archive_path(archive_format, db_id, dest)

                if output.exists() or output.is_symlink():
                    raise FileExistsError(f'{output} already exists')

                output.parent.mkdir(parents=True, exist_ok=True)

                with plugin.export_sources() as sources, TemporaryDirectory(prefix='.frit-', dir=output.parent) as directory:
                    # The staged files are only read, so they are linked to the sources where possible instead of being copied.
                    staging = Path(directory) / db_id
                    count = copy_sources(sources, staging, link=True)
                    _write_container(staging, cls, output, options)
        except (FRITException, OSError) as exc:
            raise DatabaseFailure(f'Exporting the {db_id} database failed: {exc}', ExitStatus.BAD_DAT) from exc
        except click.ClickException as exc:
            raise DatabaseFailure(f'Exporting the {db_id} database failed: {exc.format_message()}', ExitStatus.BAD_DAT) from exc

        return {'database': db_id, 'path': str(output), 'files': count}

    if len(db_ids) == 1:
        run_for_databases(ctx, db_ids, export_one)
        return

    # The progress of archives written at once cannot share one display, so a status is shown instead.
    ctx.meta[PROGRESS_KEY] = False

    with processing_status(f'Exporting {len(db_ids)} databases'):
        run_for_databases(ctx, db_ids, export_one)
