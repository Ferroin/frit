# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Look up a ROM in the local libretro database.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING

import rich_click as click

lazy from frit.core.dat.libretro import load_database
lazy from frit.core.types.exceptions import FRITException

from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..dat.util import dat_disk_cache
from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from ..rom.util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, get_rom
from ..util import ExitStatus, autopatch_option, emit_output, get_config, get_executor, log_message, processing_status, progress_option
lazy from ._progress import database_load_progress

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


@click.command()
@progress_option()
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=(),
    multiple=True,
    type=click.Path(
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        allow_dash=False,
        path_type=Path,
    ),
    help='Specify patches to softpatch the ROM with. May be specified more than once.',
)
@click.option(
    '--patch-format', 'pfmt', default=None,
    type=PATCH_ID_TYPE, metavar='PATCH_FORMAT',
    help='Assume that any patches are in the specified format instead of attempting to auto-detect.',
)
@autopatch_option()
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('ROMFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=True,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def lookup(
    ctx: click.Context,
    romfile: Path,
    patch: Sequence[Path] = (),
    fmt: str | None = None,
    pfmt: str | None = None,
    autopatch: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
) -> None:
    '''Look up a ROM in the local libretro database.

       Supports the same softpatching and format options as rom info.
       Lookups use libretro.local-db from configuration. Databases that are
       not in the DAT cache yet are parsed and cached in parallel with
       `concurrency.workers` worker processes.'''
    config = get_config()
    rom = get_rom(ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats)
    try:
        with database_load_progress() as progress:
            collection = load_database(
                local_db=config.libretro.local_db,
                skip_container_formats=exclude_container_formats,
                mem_entries=config.cache.dat.mem_entries,
                disk_cache=dat_disk_cache(),
                executor_factory=get_executor,
                progress=progress,
            )
        with processing_status('Querying libretro database'):
            matches = collection.match(rom)
    except (FRITException, OSError, ValueError) as exc:
        log_message(_LOGGER, logging.ERROR, f'Libretro lookup failed: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)
    output = {
        'matched': bool(matches),
        'matches': [m.serializable_info for m in matches],
        'errors': [e.serializable_info for e in collection.errors],
    }
    emit_output(output)
