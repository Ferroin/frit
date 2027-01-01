# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Look up a ROM in the local libretro database.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING

import rich_click as click

lazy from frit.core.dat.match import MatchSubject
lazy from frit.core.types.exceptions import FRITException

from . import LIBRETRO_KINDS
from .._paths import ArchivePath
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..dat.util import dat_filter_options
from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from ..rom.util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, open_rom
from ..util import ExitStatus, autopatch_option, emit_output, processing_status, progress_option
lazy from .._databases import database_collection, get_database

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

    from frit.core.dat.filter import EntryFilter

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
@click.option(
    '--match-headered/--no-match-headered', default=True, show_default=True,
    help='Try matching header-stripped data when no database matches the intact data.',
)
@autopatch_option()
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@dat_filter_options(category=False, kinds=LIBRETRO_KINDS)
@click.argument('ROMFILE', type=ArchivePath(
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
    match_headered: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
    entry_filter: EntryFilter | None = None,
) -> None:
    '''Look up a ROM in the local libretro database.

       Supports the same softpatching and format options as rom info.
       Lookups use the libretro database, as fetched by `frit db update
       libretro` or kept by RetroArch, which is parsed first if needed.

       The ROM filtering options select the database entries to look the
       ROM up in, as the options of the same names of igir do; see
       https://igir.io/roms/filtering/. Regular expressions use Python
       syntax. The number of matches left out by them is reported as
       `filtered`.'''
    with open_rom(
        ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats,
    ) as rom:
        try:
            collection = database_collection(get_database('libretro'), label='Parsing libretro database').with_filter(entry_filter)
            with processing_status('Querying libretro database'):
                result = collection.match_subject_filtered(MatchSubject(rom, match_headered=match_headered))
        except (FRITException, OSError, ValueError) as exc:
            _LOGGER.error(f'Libretro lookup failed: {exc}')
            ctx.exit(ExitStatus.BAD_DAT)
    output = {
        'matched': bool(result.matches),
        'matches': [m.serializable_info for m in result.matches],
        'filtered': len(result.filtered),
        'errors': [e.serializable_info for e in collection.errors],
    }
    emit_output(output)
