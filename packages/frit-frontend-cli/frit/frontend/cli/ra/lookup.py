# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Look up a ROM in RetroAchievements.'''

import logging

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
lazy import sys

import click

lazy from rich.progress import MofNCompleteColumn

lazy from frit.core.types.exceptions import FRITException
lazy from frit.dat.retroachievements.lookup import lookup as lookup_rom

from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from ..rom.util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, get_rom
from ..util import ExitStatus, autopatch_option, emit_output, get_config, log_message
lazy from ..util import OutputFormat, get_output_format, make_progress

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


@contextmanager
def _lookup_progress() -> Iterator[Callable[[int], None] | None]:
    '''Show the two lookup stages for human output on a terminal.'''
    stdout = sys.stdout
    if get_output_format() is not OutputFormat.HUMAN or stdout is None or not stdout.isatty():
        yield None
        return

    with make_progress(stdout, MofNCompleteColumn()) as display:
        task = display.add_task('Hashing ROM', total=2, visible=False)

        def update(completed: int) -> None:
            description = 'Hashing ROM' if completed == 0 else 'Querying RetroAchievements database'
            display.update(task, completed=completed, description=description, visible=True, refresh=True)

        yield update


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
) -> None:
    '''Look up a ROM by its RetroAchievements hash.

       Supports the same softpatching and format options as rom info.
       Local lookups use retroachievements.local-db from configuration.
       Remote lookups require an API key from --api-key or configuration.'''
    config = get_config().retroachievements
    rom = get_rom(ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats)
    try:
        with _lookup_progress() as progress:
            matches = lookup_rom(
                rom, local_db=config.local_db, source=source, api_key=config.api_key if api_key is None else api_key,
                connection_retries=3, progress=progress,
            )
    except (FRITException, OSError, ValueError) as exc:
        log_message(_LOGGER, logging.ERROR, f'RetroAchievements lookup failed: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)
    output = {'matched': bool(matches), 'matches': [m.serializable_info for m in matches], 'errors': []}
    emit_output(output)
