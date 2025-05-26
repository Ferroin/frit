# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM information commands for pyrmtk.'''

from __future__ import annotations

import logging
import logging.config

from pathlib import Path
from typing import TYPE_CHECKING, Final

import click

from .patch import PATCH_ID_TYPE, get_patch
from .util import ExitStatus, dump_yaml, log_message
from ..formats import REGISTRY
from ..types.exceptions import PyRMTKException
from ..types.format import CompoundFormat

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ..formats.base import BaseROM

_logger: Final = logging.getLogger(__name__)

ROM_ID_TYPE: Final = click.Choice(
    sorted(
        list(set(
            list(REGISTRY.formats.keys()) +
            list(REGISTRY.compound.keys()) +
            list(REGISTRY.aliases.keys())
        ))
    ),
    case_sensitive=False,
)


def get_rom(
    ctx: click.Context,
    path: Path,
    fmt: str | None = None,
    pfmt: str | None = None,
    patches: Sequence[Path] = [],
    autopatch: bool = True,
) -> BaseROM:
    '''Get a BaseROM instance for the given path.

       fmt should be a format ID for the format to try to use for the
       ROM. If fmt is None (the default) then format autodetection will
       be done. If autodetection returns exactly _one_ format, then that
       format will be used, otherwise the user will be prompted to choose
       from the detected formats.

       If autodetection fails or the ROM can't be parsed as a given
       format, exit.'''
    if patches:
        apply_patches = [
            get_patch(ctx, x, pfmt) for x in patches
        ]
    else:
        apply_patches = []

    if fmt is not None:
        if f := REGISTRY.get(fmt, None):
            try:
                return f(path, apply_patches, autopatch)
            except (OSError, IOError):
                log_message(_logger, logging.ERROR, f'Failed to open file {path}')
                ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
            except PyRMTKException:
                log_message(_logger, logging.ERROR, f'Parsing {path} as {fmt} ROM failed')
                ctx.exit(ExitStatus.BAD_ROM)
        else:
            log_message(_logger, logging.ERROR, f'{fmt} is not a recognized ROM format')
            ctx.exit(ExitStatus.INVALID_FORMAT)

    try:
        match REGISTRY.detect_format(path):
            case []:
                log_message(_logger, logging.ERROR, f'Could not determine format of {path}')
                ctx.exit(ExitStatus.AUTODETECTION_FAILED)
            case [(Format, _)]:
                f = Format
            case formats:
                click.echo(f'Multiple ROM formats detected: {" ".join([x[0].META.id for x in formats])}')
                f = REGISTRY[click.prompt(
                    'Select format to use',
                    type=click.Choice(sorted([x[0].META.id for x in formats]), case_sensitive=False),
                    show_choices=True,
                )]

        try:
            return f(path, apply_patches, autopatch)
        except PyRMTKException:
            log_message(_logger, logging.ERROR, f'Parsing {path} as {fmt} ROM failed')
            ctx.exit(ExitStatus.BAD_ROM)
    except (OSError, IOError):
        log_message(_logger, logging.ERROR, f'Failed to open file {path}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)


@click.group()
def rom() -> None:
    '''Commands for querying ROM information.'''
    pass


@rom.group('format')
def format_cmd() -> None:
    '''Commands for querying information about supported ROM formats.'''
    pass


@format_cmd.command('list')
@click.option(
    '--aliases/--no-aliases',
    default=False,
    help='Control whether format ID aliases are listed or not.',
)
def format_list(
    aliases: bool = False
) -> None:
    '''List supported ROM formats.'''
    formats = set(REGISTRY.keys())

    if aliases:
        formats |= set(REGISTRY.aliases.keys())

    click.echo(dump_yaml(sorted([x for x in formats])))


@format_cmd.command('info')
@click.argument('format_id')
@click.pass_context
def format_info(
    ctx: click.Context,
    format_id: str,
) -> None:
    '''Print information about the specified FORMAT_ID.'''
    if format_id not in REGISTRY:
        log_message(_logger, logging.ERROR, f'{format_id} is not a recognized ROM format ID')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    click.echo(REGISTRY[format_id].META.yaml)


@format_cmd.command()
@click.option(
    '--format', 'fmt', multiple=True, default=[],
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
@click.argument('ROMFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def detect(
    ctx: click.Context,
    romfile: Path,
    fmt: list[str] = [],
    include_all: bool = False,
    quiet: bool = False,
) -> None:
    '''Run format autodetection.

       Scans the contents of ROMFILE to determine what format it is.'''
    try:
        detected = REGISTRY.detect_format(
            path=romfile,
            formats=fmt,
            return_all=include_all,
        )
    except (OSError, IOError) as e:
        ctx.fail(f'{e.filename}: {e.strerror}')

    if not quiet:
        if detected:
            click.echo(dump_yaml({
                x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected
            }))
        else:
            log_message(_logger, logging.ERROR, f'No known ROM formats detected for {romfile}')

    if detected:
        ctx.exit(ExitStatus.SUCCESS)
    else:
        ctx.exit(ExitStatus.AUTODETECTION_FAILED)


@rom.command()
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=[],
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
@click.option(
    '--autopatch/--no-autopatch', default=True,
    help='Automaticaly softpatch the ROM with discovered patches.',
)
@click.argument('ROMFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def info(
    ctx: click.Context,
    romfile: Path,
    patch: list[Path] = [],
    fmt: str | None = None,
    pfmt: str | None = None,
    autopatch: bool = True,
) -> None:
    '''Dump information about a ROM.

       This command supports softpatching of ROM images. The output will
       reflect the values after the ROM is modified by any patches for the
       ROM that were either manually specified with the --patch option,
       or automatically detected.

       Automatic detection of patches uses PyRMTK's standard rules for
       finding patches. YOu can list what patches would be applied using
       the `patch auto list` command. Automatic softpatching can be
       disabled by specifying the `--no-autopatch` option.

       For a list of supported ROM formats, run `pyrmtk rom format list`.

       For a list of supported patch formats, run `pyrmtk patch format list`.'''
    rom = get_rom(ctx, romfile, fmt, pfmt, patch, autopatch)
    click.echo(rom.yaml)


@rom.command()
@click.option(
    '--input-format', 'ifmt', default=None,
    type=ROM_ID_TYPE, metavar='INPUTFORMAT',
    help='Assume the source ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=[],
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
    type=PATCH_ID_TYPE,
    help='Assume that any patches are in the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--autopatch/--no-autopatch', default=True,
    help='Automaticaly softpatch the ROM with discovered patches.',
)
@click.argument('INPUTFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('OUTPUTFORMAT', metavar='OUTPUTFORMAT', type=ROM_ID_TYPE)
@click.argument('OUTPUTFILE', type=click.Path(
    exists=False,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def convert(
    ctx: click.Context,
    inputfile: Path,
    outputformat: str,
    outputfile: Path,
    patch: list[Path] = [],
    ifmt: str | None = None,
    pfmt: str | None = None,
    autopatch: bool = True,
) -> None:
    '''Convert a ROM file from one format to another.

       Converts INPUTFILE to the format specified by OUTPUTFORMAT, and writes
       the result to OUTPUTFILE.

       This command supports softpatching of ROM images. The output will
       reflect the values after the ROM is modified by any patches for the
       ROM that were either manually specified with the --patch option,
       or automatically detected.

       Automatic detection of patches uses PyRMTK's standard rules for
       finding patches. YOu can list what patches would be applied using
       the `patch auto list` command. Automatic softpatching can be
       disabled by specifying the `--no-autopatch` option.

       For a list of supported ROM formats, run `pyrmtk rom format list`.

       For a list of supported patch formats, run `pyrmtk patch format list`.

       For information about what formats can be converted to a given
       output format, see the output of `pyrmtk rom format info` for
       the output format.'''
    R = REGISTRY[outputformat]
    rom = get_rom(ctx, inputfile, ifmt, pfmt, patch, autopatch)

    if isinstance(R, CompoundFormat) or R.META.converter is None or rom.META.id not in R.META.converter.formats:
        log_message(_logger, logging.ERROR, f'Conversion from {rom.META.id} to {outputformat} is not supported')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    R.convert(rom, outputfile)


COMMANDS: Final = (
    rom,
)
