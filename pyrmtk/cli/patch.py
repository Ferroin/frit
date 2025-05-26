# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch commands for pyrmtk.'''

from __future__ import annotations

import logging
import logging.config

from pathlib import Path
from typing import Final, cast

import click
import yaml

from .util import ExitStatus, dump_yaml, log_message
from ..file.patch import REGISTRY, ApplyFailed, InvalidPatch, InvalidSource, Patch, get_autopatches
from ..types.exceptions import PyRMTKException
from ..types.file import ROBinaryFile, RWBinaryFile

_logger: Final = logging.getLogger(__name__)

PATCH_ID_TYPE: Final = click.Choice(sorted(list(REGISTRY.keys())), case_sensitive=False)


def get_patch(ctx: click.Context, path: Path, fmt: str | None = None) -> Patch:
    '''Get a Patch instance for the given path.

       fmt should be a format ID for the format to try to use for the
       patch. If fmt is None (the default) then format autodetection will
       be done. If autodetection returns exactly _one_ format, then that
       format will be used, otherwise the user will be prompted to choose
       from the detected formats.

       If autodetection fails or the patch can't be parsed as a given
       format, exit.'''
    if fmt is not None:
        if fmt in REGISTRY:
            try:
                logging.info(f'Parsing {path} as a {fmt} patch')
                return REGISTRY[fmt](path)
            except (OSError, IOError):
                log_message(_logger, logging.ERROR, f'Failed to open file {path}')
                ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
            except InvalidPatch:
                log_message(_logger, logging.ERROR, f'Parsing {path} as {fmt} patch failed')
                ctx.exit(ExitStatus.BAD_PATCH)
        else:
            log_message(_logger, logging.ERROR, f'{fmt} is not a recognized patch format')
            ctx.exit(ExitStatus.INVALID_FORMAT)

    try:
        match REGISTRY.detect_format(path):
            case []:
                log_message(_logger, logging.ERROR, f'Could not determine format of {path}')
                ctx.exit(ExitStatus.AUTODETECTION_FAILED)
            case [(matched_fmt, _)]:
                f = matched_fmt
            case formats:
                log_message(_logger, logging.ERROR, f'Multiple patch formats detected: {" ".join([x[0].META.id for x in formats])}')
                f = REGISTRY[click.prompt(
                    'Select format to use',
                    type=click.Choice(sorted([x[0].META.id for x in formats]), case_sensitive=False),
                    show_choices=True,
                )]

        try:
            return f(path)
        except PyRMTKException:
            log_message(_logger, logging.ERROR, f'Parsing {path} as {fmt} failed')
            ctx.exit(ExitStatus.BAD_ROM)
    except (OSError, IOError):
        log_message(_logger, logging.ERROR, f'Failed to open file {path}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)


@click.group()
def patch() -> None:
    '''Commands for working with patches.'''
    pass


@patch.group('format')
def format_cmd() -> None:
    '''Commands for querying information about supported patch formats.'''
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
    '''List supported patch formats.'''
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
        log_message(_logger, logging.ERROR, f'{format_id} is not a recognized format ID')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    click.echo(REGISTRY[format_id].META.yaml)


@format_cmd.command()
@click.option(
    '--format', 'fmt', multiple=True, default=[],
    type=PATCH_ID_TYPE, metavar='FORMAT',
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
@click.argument('PATCHFILE', type=click.Path(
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
    patchfile: Path,
    fmt: list[str] = [],
    include_all: bool = False,
    quiet: bool = False,
) -> None:
    '''Run format patch autodetection.

       Scans the contents of PATCHFILE to determine what format it is.

       Individual format detection lines consist of the format ID
       and detection level separated by a ':', and then the name of
       the format.'''
    try:
        detected = REGISTRY.detect_format(
            path=patchfile,
            formats=fmt,
            return_all=include_all,
        )
    except (OSError, IOError) as e:
        ctx.fail(f'{e.filename}: {e.strerror}')

    if not quiet:
        if detected:
            click.echo(yaml.dump(
                {
                    x.META.id: {'match': y.name, 'name': x.META.name} for x, y in detected
                },
                default_flow_style=False,
            ))
        else:
            log_message(_logger, logging.ERROR, f'No known patch formats detected for {patchfile}')

    if detected:
        ctx.exit(ExitStatus.SUCCESS)
    else:
        ctx.exit(ExitStatus.AUTODETECTION_FAILED)


@patch.command()
@click.option(
    '--format', 'fmt', default=None,
    type=PATCH_ID_TYPE,
    help='Assume the patch is the specified format instead of attempting to auto-detect.',
)
@click.argument('PATCHFILE', type=click.Path(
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
    patchfile: Path,
    fmt: str | None = None,
) -> None:
    '''Dump information about a patch.

       For a list of supported patch formats, run `pyrmtk patch format list`.'''
    patch = get_patch(ctx, patchfile, fmt)
    click.echo(patch.yaml)


@patch.command()
@click.option(
    '--format', 'fmt', default=None,
    type=PATCH_ID_TYPE,
    help='Assume the patch is the specified format instead of attempting to auto-detect.',
)
@click.argument('INPUTFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('PATCHFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def check(
    ctx: click.Context,
    inputfile: Path,
    patchfile: Path,
    fmt: str | None = None,
) -> None:
    '''Check if a patch can be applied to a file.

       This performs verification of INPUTFILE based on information
       embedded in PATCHFILE (usually this checks the size and checksum
       of the file).

       For a list of supported patch formats, run `pyrmtk patch format list`.'''
    patch = get_patch(ctx, patchfile, fmt)

    with inputfile.open('rb') as infile:
        if patch.verify(
            cast(ROBinaryFile, infile),
        ):
            log_message(_logger, logging.INFO, f'{inputfile} is a valid input file for {patchfile}')
            ctx.exit(ExitStatus.SUCCESS)
        else:
            log_message(_logger, logging.ERROR, f'{inputfile} is not a valid input file for {patchfile}')
            ctx.exit(ExitStatus.PATCH_FAILED)


@patch.command()
@click.option(
    '--format', 'fmt', default=None,
    type=PATCH_ID_TYPE,
    help='Assume the patch is the specified format instead of attempting to auto-detect.',
)
@click.argument('INPUTFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('PATCHFILE', type=click.Path(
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
def apply(
    ctx: click.Context,
    inputfile: Path,
    patchfile: Path,
    outputfile: Path,
    fmt: str | None = None,
) -> None:
    '''Apply a patch to a file.

       Apply PATCHFILE to INPUTFILE and write the result to OUTPUTFILE.

       If the patch embeds information about the expected properties
       of the input file, then INPUTFILE will be verified against those
       properties prior to applying the patch. Similarly, if the patch
       embeds information about the expected state of the output file,
       it will be verified prior to the command exiting.

       For a list of supported patch formats, run `pyrmtk patch format list`.'''
    patch = get_patch(ctx, patchfile, fmt)

    with inputfile.open('rb') as infile, outputfile.open('w+b') as outfile:
        try:
            patch.apply(
                cast(ROBinaryFile, infile),
                cast(RWBinaryFile, outfile),
            )
        except InvalidSource:
            log_message(_logger, logging.ERROR, 'Source file is not valid for patch')
            ctx.exit(ExitStatus.INVALID_SOURCE)
        except ApplyFailed:
            log_message(_logger, logging.ERROR, 'Failed to apply patch correctly')
            ctx.exit(ExitStatus.PATCH_FAILED)


@patch.command('create')
@click.argument('FORMAT', type=PATCH_ID_TYPE)
@click.argument('INPUTFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('OUTPUTFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('PATCHFILE', type=click.Path(
    exists=False,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def create(
    ctx: click.Context,
    fmt: str,
    inputfile: Path,
    outputfile: Path,
    patchfile: Path,
) -> None:
    '''Create a patch.

       Create a patch with the given format from INPUTFILE and OUTPUTFILE, and write it to PATCHFILE.

       For a list of supported patch formats, run `pyrmtk patch format list`.'''
    with inputfile.open('rb') as f1, outputfile.open('rb') as f2:
        data = REGISTRY[fmt].generate(f1, f2)

    patchfile.write_bytes(data)


@patch.command('convert')
@click.option(
    '--source-format', 'sfmt', default=None,
    type=PATCH_ID_TYPE,
    help='Assume the source patch is the specified format instead of attempting to auto-detect.',
)
@click.argument('FORMAT', type=PATCH_ID_TYPE)
@click.argument('INPUTFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('PATCHFILE', type=click.Path(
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
    fmt: str,
    sfmt: str,
    inputfile: Path,
    patchfile: Path,
    outputfile: Path,
) -> None:
    '''Convert a patch file from one format to another.

       Convert PATCHFILE for INPUTFILE to the specified FORMAT, and write the new patch to OUTPUTFILE.

       For a list of supported patch formats, run `pyrmtk patch format list`.'''
    patch = get_patch(ctx, patchfile, sfmt)

    with inputfile.open('rb') as f:
        patch = patch.with_source(f)

        data = REGISTRY[fmt].convert(patch)

    outputfile.write_bytes(data)


@patch.group('auto')
def auto_cmd() -> None:
    '''Commands for handling automatic softpatching.'''
    pass


@auto_cmd.command('list')
@click.argument('INPUTFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def auto_list(
    ctx: click.Context,
    inputfile: Path,
) -> None:
    '''List patches that would be used for automatic softpatching.

       This searches for patches that would be used for automatic
       softpatching of INPUTFILE and prints a list of those patches.'''
    autopatches = get_autopatches(inputfile)
    click.echo(yaml.dump(
        autopatches,
        default_flow_style=False,
        sort_keys=False,
    ))


@auto_cmd.command('apply')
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
def auto_apply(
    ctx: click.Context,
    inputfile: Path,
    outputfile: Path,
) -> None:
    '''Automatically apply patches.

       Detect patches for INPUTFILE, apply them, and then write the result to OUTPUTFILE.

       If no patches are detected, this command will exit with a non-zero exit status.

       This uses the same logic as pyrmtk's automatic softpatching. You
       can list the patches that would be applied using the `patch auto
       list` command.'''
    autopatches = get_autopatches(inputfile)

    if not autopatches:
        log_message(_logger, logging.ERROR, f'No patches found for {inputfile}')
        ctx.exit(ExitStatus.NO_PATCHES)

    with outputfile.open('w+b') as outfile:
        with inputfile.open('rb') as infile:
            p = get_patch(ctx, Path(autopatches[0]))
            try:
                p.apply(
                    cast(ROBinaryFile, infile),
                    cast(RWBinaryFile, outfile),
                )
            except InvalidSource:
                log_message(_logger, logging.ERROR, 'Source file is not valid for patch')
                ctx.exit(ExitStatus.INVALID_SOURCE)
            except ApplyFailed:
                log_message(_logger, logging.ERROR, 'Failed to apply patch correctly')
                ctx.exit(ExitStatus.PATCH_FAILED)

        for item in autopatches[1:]:
            p = get_patch(ctx, Path(item))
            try:
                p.apply(
                    cast(RWBinaryFile, outfile),
                )
            except InvalidSource:
                log_message(_logger, logging.ERROR, 'Source file is not valid for patch')
                ctx.exit(ExitStatus.INVALID_SOURCE)
            except ApplyFailed:
                log_message(_logger, logging.ERROR, 'Failed to apply patch correctly')
                ctx.exit(ExitStatus.PATCH_FAILED)


COMMANDS: Final = (
    patch,
)
