# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Export the files of the databases managed by database plugins.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING
lazy from tempfile import TemporaryDirectory

import rich_click as click

lazy from frit.core.dat.plugin import copy_sources
lazy from frit.core.file.container import REGISTRY
lazy from frit.core.file.node import Archive
lazy from frit.core.types.exceptions import FRITException

from ..container.create import _CREATION_FLAGS
from ..container.util import CONTAINER_ID_TYPE
from ..util import progress_option
lazy from .._databases import get_database
lazy from ..container.create import _creation_options, _write_container
lazy from ..util import ExitStatus, emit_output, log_message

if TYPE_CHECKING:
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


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
@click.argument('DB_ID')
@click.argument('DEST', type=click.Path(path_type=Path))
@click.pass_context
def export(ctx: click.Context, db_id: str, dest: Path, fmt: str | None = None, flags: tuple[str, ...] = ()) -> None:
    '''Export the files of the database DB_ID to DEST.

       The files that the database is parsed from, whether fetched by
       `frit db update` or found locally, are copied in their own DAT
       format to the new directory DEST, keeping their layout. For mame,
       this is the output of `mame -listxml`, as mame.xml. With
       `--archive`, they are written to an archive of that format at DEST
       instead; `--flags` sets its creation flags, as for
       `frit container create`. If DEST is an existing directory, the
       export is written inside it, named after the database.

       Some databases cannot be exported; `frit db list` shows which.'''
    if flags and fmt is None:
        raise click.BadParameter('Creation flags require --archive', param_hint='--flags')

    creation = None if fmt is None else (fmt, *_creation_options(fmt, flags))

    if creation is not None and not issubclass(creation[1], Archive):
        raise click.BadParameter(f'{fmt} is not an archive format', param_hint='--archive')

    try:
        plugin = get_database(db_id)
    except FRITException as exc:
        log_message(_LOGGER, logging.ERROR, str(exc))
        ctx.exit(ExitStatus.BAD_DAT)

    if not plugin.DB_INFO.exportable:
        log_message(_LOGGER, logging.ERROR, f'The {db_id} database does not support exporting its files.')
        ctx.exit(ExitStatus.NOT_SUPPORTED)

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
        log_message(_LOGGER, logging.ERROR, f'Exporting the {db_id} database failed: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)

    emit_output({'database': db_id, 'path': str(output), 'files': count})
