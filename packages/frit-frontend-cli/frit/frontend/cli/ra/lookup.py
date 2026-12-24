# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Look up a ROM in RetroAchievements.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING, cast

import rich_click as click

lazy from frit.core.dat.retroachievements.lookup import lookup as lookup_rom
lazy from frit.core.types.exceptions import FRITException

from .._paths import ArchivePath
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..dat.util import dat_filter_options
from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from ..rom.util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, open_rom
from ..util import ExitStatus, autopatch_option, emit_output, log_message, processing_status
lazy from .._databases import get_database

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

    from frit.core.dat.databases.retroachievements import RetroAchievementsDatabasePlugin
    from frit.core.dat.filter import EntryFilter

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
    type=ArchivePath(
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
@dat_filter_options(name_only=True)
@click.argument('ROMFILE', type=ArchivePath(
    exists=True,
    file_okay=True,
    dir_okay=True,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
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
    api_key: str | None = None,
    console: int | None = None,
    entry_filter: EntryFilter | None = None,
) -> None:
    '''Look up a ROM by its RetroAchievements hash.

       Supports the same softpatching and format options as rom info.
       The cache is refreshed on demand using --api-key or the configured Web API key.

       --filter-regex and --filter-regex-exclude select the games to look
       the ROM up in by their titles, as the options of the same names of
       igir select DAT entries by their names; see
       https://igir.io/roms/filtering/. Regular expressions use Python
       syntax. The number of matches left out by them is reported as
       `filtered`.'''
    with open_rom(
        ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats,
    ) as rom:
        try:
            plugin = cast('RetroAchievementsDatabasePlugin', get_database('retroachievements'))
            query = 'Querying RetroAchievements'
            with processing_status(query) as status:
                def update(completed: int) -> None:
                    if status is not None and completed < 2:
                        status.update('Hashing ROM' if completed == 0 else query, spinner='dots')

                matches = lookup_rom(
                    rom, cache=plugin.cache(api_key=api_key), consoles=plugin.config.consoles,
                    progress=update if status is not None else None, console=console,
                )
        except (FRITException, OSError, ValueError) as exc:
            log_message(_LOGGER, logging.ERROR, f'RetroAchievements lookup failed: {exc}')
            ctx.exit(ExitStatus.BAD_DAT)
    kept = [m for m in matches if entry_filter is None or entry_filter(m.entry)]
    output = {
        'matched': bool(kept),
        'matches': [m.serializable_info for m in kept],
        'filtered': len(matches) - len(kept),
        'errors': [],
    }
    emit_output(output)
