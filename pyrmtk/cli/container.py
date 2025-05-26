# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container information commands for pyrmtk.'''

from __future__ import annotations

import logging
import logging.config

from pathlib import Path
from typing import Final

import click

from .util import ExitStatus, dump_yaml, log_message
from ..file.container import REGISTRY, Container
from ..types.exceptions import PyRMTKException

_logger: Final = logging.getLogger(__name__)

CONTAINER_ID_TYPE: Final = click.Choice(sorted(list(REGISTRY.keys())), case_sensitive=False)


def select_container_format(
    ctx: click.Context,
    path: Path,
    fmt: str | None = None,
) -> type[Container]:
    '''Return a Container type appropriate for the given path.'''
    if fmt is not None:
        if f := REGISTRY.get(fmt, None):
            return f
        else:
            log_message(_logger, logging.ERROR, f'{fmt} is not a recognized container format')
            ctx.exit(ExitStatus.INVALID_FORMAT)
    try:
        match REGISTRY.detect_format(path):
            case []:
                log_message(_logger, logging.ERROR, f'Could not determine format of {path}')
                ctx.exit(ExitStatus.AUTODETECTION_FAILED)
            case [(Format, _)]:
                f = Format
            case formats:
                click.echo(f'Multiple container formats detected: {" ".join([x[0].META.id for x in formats])}')
                f = REGISTRY[click.prompt(
                    'Select format to use',
                    type=click.Choice(sorted([x[0].META.id for x in formats]), case_sensitive=False),
                    show_choices=True,
                )]

        return f
    except (OSError, IOError):
        log_message(_logger, logging.ERROR, f'Failed to open file {path}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)


def select_writable_container_format(
    ctx: click.Context,
    path: Path,
    fmt: str | None = None,
) -> type[Container]:
    '''Return a writable Container type for a given path.'''
    formats = sorted([
        x for x in REGISTRY.keys() if REGISTRY[x].META.writable
    ])

    if fmt is None:
        if possible := REGISTRY.extensions.get(path.suffix, tuple()):
            if len(possible) == 1:
                fmt = possible[0].META.id
            else:
                click.echo('Multiple possible container formats detected.')
                fmt = click.prompt(
                    'Select format to use',
                    type=click.Choice(sorted([x.META.id for x in possible]), case_sensitive=False),
                    show_choices=True,
                )
        else:
            click.echo('No recognized container format detected.')
            fmt = click.prompt(
                'Select format to use',
                type=click.Choice(formats, case_sensitive=False),
                show_choices=True,
            )

    if fmt not in formats:
        log_message(_logger, logging.ERROR, f'{fmt} is not a writable container format')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    return REGISTRY[fmt]


def get_container(
    ctx: click.Context,
    path: Path,
    fmt: str | None = None,
) -> Container:
    '''Get a Container instance for the given path.

       fmt should be a format ID for the format to try to use for the
       container. If fmt is None (the default) then format autodetection
       will be done. If autodetection returns exactly _one_ format, then
       that format will be used, otherwise the user will be prompted to
       choose from the detected formats.

       If autodetection fails or the Container can't be parsed as a
       given format, exit.'''
    f = select_container_format(ctx, path, fmt)

    try:
        return f(path)
    except (OSError, IOError):
        log_message(_logger, logging.ERROR, f'Failed to open file {path}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
    except PyRMTKException:
        log_message(_logger, logging.ERROR, f'Parsing {path} as {fmt} container failed')
        ctx.exit(ExitStatus.BAD_ROM)


@click.group()
def container() -> None:
    '''Commands for interacting with container files.'''
    pass


@container.group('format')
def format_cmd() -> None:
    '''Commands for querying information about supported container formats.'''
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
    '''List supported container formats.'''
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
        log_message(_logger, logging.ERROR, f'{format_id} is not a recognized container format ID')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    click.echo(REGISTRY[format_id].META.yaml)


@format_cmd.command()
@click.option(
    '--format', 'fmt', multiple=True, default=[],
    type=CONTAINER_ID_TYPE, metavar='FORMAT',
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
@click.argument('FILE', type=click.Path(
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
    file: Path,
    fmt: list[str] = [],
    include_all: bool = False,
    quiet: bool = False,
) -> None:
    '''Run format autodetection.

       Scans the contents of FILE to determine what format it is.'''
    try:
        detected = REGISTRY.detect_format(
            path=file,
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
            log_message(_logger, logging.ERROR, f'No known container formats detected for {file}')

    if detected:
        ctx.exit(ExitStatus.SUCCESS)
    else:
        ctx.exit(ExitStatus.AUTODETECTION_FAILED)


@container.command('list')
@click.option(
    '--format', 'fmt', multiple=True, default=[],
    type=CONTAINER_ID_TYPE, metavar='FORMAT',
    help='Assume the container is the specified format instead of attempting to autodetect.',
)
@click.argument('FILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def list_members(
    ctx: click.Context,
    file: Path,
    fmt: str | None = None,
) -> None:
    '''List the contents of the container FILE.

       If the container is an archive, this will list all members of
       the archive.

       If the container is not an archive, this will either produce an
       empty list (if the container does not store the filename of the
       file it contains) or a list with a single entry (if the container
       does store the filename of the file it contains).

       For a list of supported container formats, run `pyrmtk container format list`.'''
    container = select_container_format(ctx, file, fmt)
    dump_yaml(container.members(file))


@container.command()
@click.option(
    '--format', 'fmt', multiple=True, default=[],
    type=CONTAINER_ID_TYPE, metavar='FORMAT',
    help='Assume the container is the specified format instead of attempting to autodetect.',
)
@click.argument('INPUTFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('OUTPUTFILE', type=click.Path(
    exists=False,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def extract(
    ctx: click.Context,
    inputfile: Path,
    outputfile: Path,
    fmt: str | None = None,
) -> None:
    '''Extract a given file from a container.

       Extract the file referenced by INPUTFILE from any container file
       it is in and writes the contents to OUTPUTFILE.

       For a list of supported container formats, run `pyrmtk container format list`.'''
    container = select_container_format(ctx, inputfile, fmt)
    container.extract(inputfile, outputfile)


@container.command()
@click.option(
    '--format', 'fmt', multiple=True, default=[],
    type=CONTAINER_ID_TYPE, metavar='FORMAT',
    help='Create a container of the specified format instead of inferring from the file extension.',
)
@click.argument('OUTPUTFILE', type=click.Path(
    exists=False,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('INPUTFILE', nargs=-1, type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def create(
    ctx: click.Context,
    outputfile: Path,
    inputfiles: tuple[Path, ...],
    fmt: str | None = None,
) -> None:
    '''Create a new container file.

       Packs INPUTFILE into a container named OUTPUTFILE. If a format
       is not explicitly specified, the format will be inferred from
       the file extension of OUTPUTFILE.

       For a list of supported container formats, run `pyrmtk container format list`.'''
    C = select_writable_container_format(ctx, outputfile, fmt)
    C.create(inputfiles, outputfile)


@container.command()
@click.option(
    '--input-format', 'ifmt', multiple=True, default=[],
    type=CONTAINER_ID_TYPE, metavar='INPUT_FORMAT',
    help='Assume the input container is the specified format instead of attempting to autodetect.',
)
@click.option(
    '--output-format', 'ofmt', multiple=True, default=[],
    type=CONTAINER_ID_TYPE, metavar='OUTPUT_FORMAT',
    help='Create a container of the specified format instead of inferring from the file extension.',
)
@click.argument('INPUTFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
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
    outputfile: Path,
    ifmt: str | None = None,
    ofmt: str | None = None,
) -> None:
    '''Convert from one container format to another.

       This extracts the the ROM file from INPUTFILE and then packs it into
       a new container named OUTPUTFILE.

       If a format is not explicitly specified for INPUTFILE, it will be
       autodetected. If a format is not explicitly specified for OUTPUTFILE,
       it will be inferred from the file extension.

       For a list of supported container formats, run `pyrmtk container format list`.'''
    container = get_container(ctx, inputfile, ifmt)
    C = select_writable_container_format(ctx, outputfile, ofmt)
    C.convert(container, outputfile)


COMMANDS: Final = (
    container,
)
