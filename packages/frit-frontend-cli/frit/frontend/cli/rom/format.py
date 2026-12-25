# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format commands for frit CLI.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING
lazy from dataclasses import replace

import rich_click as click

lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import FormatMatch

from .util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE
from .._group import Group
from .._paths import ArchivePath
from ..container.util import EXCLUDE_CONTAINER_FORMATS
lazy from ..format_id import resolve_format_id
lazy from ..util import ExitStatus, emit_output, log_message, processing_status

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)


@click.command('list')
@click.option(
    '--aliases/--no-aliases',
    default=False,
    help='Control whether format ID aliases are listed or not.',
)
def format_list(
    aliases: bool = False
) -> None:
    '''List supported ROM formats.'''
    formats = set(FORMAT_REGISTRY.keys())

    if aliases:
        formats |= set(FORMAT_REGISTRY.aliases.keys())

    output = sorted(tuple(formats))
    emit_output(output)


@click.command('info')
@click.argument('format_id')
@click.pass_context
def format_info(
    ctx: click.Context,
    format_id: str,
) -> None:
    '''Print information about the specified FORMAT_ID.'''
    format_id = resolve_format_id(FORMAT_REGISTRY, format_id)

    if format_id not in FORMAT_REGISTRY:
        log_message(_LOGGER, logging.ERROR, f'{format_id} is not a recognized ROM format ID')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    fmt = FORMAT_REGISTRY[format_id]
    emit_output(replace(fmt.META, preferred_extension=FORMAT_REGISTRY.preferred_extension(fmt)).serializable_info)


@click.command()
@click.option(
    '--format', 'fmt', multiple=True, default=(),
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Only run detection for the specified format. If listed multiple times, all requested formats will be checked.',
)
@click.option(
    '--all', 'include_all', is_flag=True, default=False,
    help='Show all format detection status, not just the best detected matches.',
)
@click.option(
    '--quiet', is_flag=True, default=False,
    help='Only use exit code to indicate if the ROM is recognized as one of the requested formats.',
)
@click.option(
    '--ignore-extensions', is_flag=True, default=False,
    help='Ignore file extensions during format detection.',
)
@EXCLUDE_ROM_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('ROMFILE', type=ArchivePath(
    exists=True,
    file_okay=True,
    dir_okay=True,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def detect(
    ctx: click.Context,
    romfile: Path,
    fmt: Sequence[str] = (),
    include_all: bool = False,
    quiet: bool = False,
    ignore_extensions: bool = False,
    exclude_rom_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
) -> None:
    '''Run format autodetection.

       Scans the contents of ROMFILE to determine what format it is.'''
    try:
        with processing_status('Detecting ROM formats', quiet=quiet):
            detected = FORMAT_REGISTRY.detect_format(
                file=romfile,
                formats=fmt,
                skip_formats=exclude_rom_formats,
                skip_container_formats=exclude_container_formats,
                return_all=include_all,
                ignore_extensions=ignore_extensions,
            )
    except (OSError, IOError) as e:
        ctx.fail(f'{e.filename}: {e.strerror}')

    # As in detect_format(), the file is undetectable when some format cannot check it and no format matches it well.
    undetectable = any(map(lambda x: x[1] == FormatMatch.UNDETECTABLE, detected)) and \
        all(map(lambda x: x[1] <= FormatMatch.POSSIBLE_MATCH, detected))

    if not quiet:
        if detected:
            output = {x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected}
            emit_output(output)
        else:
            log_message(_LOGGER, logging.ERROR, f'No known ROM formats detected for {romfile}')

        if undetectable:
            log_message(_LOGGER, logging.ERROR, f'Cannot determine format of {romfile}: the archive holds more than one file that may be the ROM')

    if detected and not undetectable:
        ctx.exit(ExitStatus.SUCCESS)
    else:
        ctx.exit(ExitStatus.AUTODETECTION_FAILED)


def cb(ctx: click.Context) -> None:
    pass


FORMAT_CMD: Final = Group(
    name='format',
    help='Commands for querying ROM format information',
    callback=cb,
    commands=(
        detect,
        format_info,
        format_list,
    ),
)
