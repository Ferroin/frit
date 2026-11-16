# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DAT matching commands for frit CLI.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli.container.util',
    'frit.cli.dat.util',
    'frit.cli.patch.util',
    'frit.cli.rom.util',
    'frit.cli.util',
    'frit.core.types.exceptions',
    'frit.dat.collection',
    'frit.dat.match',
    'logging',
    'os',
    'pathlib',
    'typing',
)

import logging
import os

from pathlib import Path
from typing import TYPE_CHECKING

import click

from frit.core.types.exceptions import FRITException
from frit.dat.collection import DatabaseCollection
from frit.dat.match import MatchKind

from .util import DAT_ID_TYPE, EXCLUDE_DAT_FORMATS
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from ..rom.util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, get_rom
from ..util import ExitStatus, autopatch_option, dump_yaml, emit_output, get_config, log_message

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)

_MATCH_KIND_TYPE: Final = click.Choice(tuple(m.name for m in MatchKind), case_sensitive=False)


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
@click.option(
    '--dat-format', 'dat_fmt', multiple=True, default=(),
    type=DAT_ID_TYPE, metavar='FORMAT',
    help='Only check for the specified DAT format when scanning. If listed multiple times, all requested formats will be checked.',
)
@EXCLUDE_DAT_FORMATS
@click.option(
    '--minimum', default=MatchKind.IDENTIFIER.name,
    type=_MATCH_KIND_TYPE,
    help='Minimum match strength to report.',
)
@click.option(
    '--recursive/--no-recursive',
    default=True,
    help='Recursively scan directories for DAT files.',
)
@click.option(
    '--strict', is_flag=True, default=False,
    help='Fail if any detected DAT file cannot be loaded.',
)
@click.option(
    '--quiet', is_flag=True, default=False,
    help='Suppress normal output and exit with non-zero status if no match is found.',
)
@click.argument('ARGS', nargs=-1, required=True, metavar='[DATPATH] ROMFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=True,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def match(
    ctx: click.Context,
    args: tuple[Path, ...],
    patch: Sequence[Path] = (),
    fmt: str | None = None,
    pfmt: str | None = None,
    autopatch: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
    dat_fmt: Sequence[str] = (),
    exclude_dat_formats: Sequence[str] = (),
    minimum: str = MatchKind.IDENTIFIER.name,
    recursive: bool = True,
    strict: bool = False,
    quiet: bool = False,
) -> None:
    '''Match a ROM against a DAT file or directory of DAT files.

       If DATPATH is omitted, the `dats` path from the configuration is
       used instead.

       This command supports softpatching of ROM images. Matching will
       use the ROM after it is modified by any patches that were either
       manually specified with the --patch option, or automatically
       detected.

       Automatic detection of patches uses frit's standard rules for
       finding patches. You can list what patches would be applied using
       the `patch auto list` command. Automatic softpatching can be
       disabled by specifying the `--no-autopatch` option.

       For a list of supported DAT formats, run `frit dat format list`.

       For a list of supported ROM formats, run `frit rom format list`.

       For a list of supported patch formats, run `frit patch format list`.'''
    match args:
        case (romfile,):
            datpath: Path | None = None
        case (datpath, romfile):
            pass
        case _:
            raise click.UsageError(f'Got unexpected extra arguments ({", ".join(str(p) for p in args[2:])})', ctx=ctx)

    if romfile.is_dir():
        raise click.BadParameter(f"Path '{romfile}' is a directory.", ctx=ctx, param_hint="'ROMFILE'")

    if datpath is None:
        configured_dats = get_config().dats
        if configured_dats is None:
            log_message(_LOGGER, logging.ERROR, 'No DAT path specified and no default `dats` path configured')
            ctx.exit(ExitStatus.BAD_ARGUMENTS)
        if not configured_dats.exists():
            log_message(_LOGGER, logging.ERROR, f'Configured DAT path {configured_dats} does not exist')
            ctx.exit(ExitStatus.BAD_CONFIGURATION)
        if not os.access(configured_dats, os.R_OK):
            log_message(_LOGGER, logging.ERROR, f'Configured DAT path {configured_dats} is not readable')
            ctx.exit(ExitStatus.BAD_CONFIGURATION)
        datpath = configured_dats

    rom = get_rom(ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats)

    try:
        collection = DatabaseCollection.scan(
            datpath,
            recursive=recursive,
            formats=dat_fmt,
            skip_formats=exclude_dat_formats,
            skip_container_formats=exclude_container_formats,
            strict=strict,
        )
    except (FRITException, OSError, ValueError) as exc:
        log_message(_LOGGER, logging.ERROR, f'Failed to load DATs from {datpath}: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)

    matches = collection.match(rom, minimum=MatchKind[minimum.upper()])

    if quiet:
        ctx.exit(ExitStatus.SUCCESS if matches else ExitStatus.NO_MATCH)

    output = {
        'matched': bool(matches),
        'matches': [m.serializable_info for m in matches],
        'errors': [e.serializable_info for e in collection.errors],
    }
    emit_output(output, dump_yaml(output))
