# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Look up a ROM in RetroAchievements.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING, cast

import rich_click as click

lazy from frit.core.dat.retroachievements.lookup import default_source, lookup as lookup_rom
lazy from frit.core.types.exceptions import FRITException

from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from ..rom.util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, get_rom
from ..util import ExitStatus, autopatch_option, emit_output, log_message, processing_status
lazy from .._databases import get_database

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

    from frit.core.dat.databases.retroachievements import RetroAchievementsDatabasePlugin

_LOGGER: Final = logging.getLogger(__name__)


@click.command()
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
@click.option('--source', type=click.Choice(('remote', 'local')), default=None,
              help='Database source; defaults to local when console directories exist, otherwise remote.')
@click.option('--console', type=click.IntRange(min=1), help='Restrict lookup to this RetroAchievements console ID.')
@click.option('--api-key', default=None, help='RetroAchievements web API key; overrides configuration.')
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
    source: str | None = None,
    api_key: str | None = None,
    console: int | None = None,
) -> None:
    '''Look up a ROM by its RetroAchievements hash.

       Supports the same softpatching and format options as rom info.
       Local lookups use the snapshots fetched by `frit db update
       retroachievements`. Remote lookups require an API key from --api-key
       or the configuration of the retroachievements database plugin.'''
    rom = get_rom(ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats)
    try:
        plugin = cast('RetroAchievementsDatabasePlugin', get_database('retroachievements'))
        with plugin.snapshot_sources() as local_db:
            source = default_source(local_db) if source is None else source
            query = 'Querying RetroAchievements (local)' if source == 'local' else 'Querying RetroAchievements (web)'
            with processing_status(query) as status:
                def update(completed: int) -> None:
                    if status is not None and completed < 2:
                        # Supplying the spinner refreshes the display immediately.
                        status.update('Hashing ROM' if completed == 0 else query, spinner='dots')

                matches = lookup_rom(
                    rom, local_db=local_db, source=source, api_key=plugin.config.api_key if api_key is None else api_key,
                    connection_retries=3, progress=update if status is not None else None, console=console, base_url=plugin.source_url,
                )
    except (FRITException, OSError, ValueError) as exc:
        log_message(_LOGGER, logging.ERROR, f'RetroAchievements lookup failed: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)
    output = {'matched': bool(matches), 'matches': [m.serializable_info for m in matches], 'errors': []}
    emit_output(output)
