# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Patch creation commands for frit.'''

import logging
import sys

from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

import rich_click as click

lazy from rich.progress import DownloadColumn

lazy from frit.core.file.patch import REGISTRY, ApplyFailed, InvalidSource, observe_generation
lazy from frit.core.file.patch.exceptions import InvalidTarget
lazy from frit.core.util import file_size, write_all

from .util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE, CountingOutput, get_creatable_patch, get_patch, parse_generate_flags, write_progress
from .._paths import ArchivePath, open_raw_input, output_stem
from ..util import progress_option
lazy from ..util import ExitStatus, log_message, make_progress, new_output, processing_status, show_progress

if TYPE_CHECKING:
    from collections.abc import Iterator

    from frit.core.types.file import RWBinaryFile


_LOGGER: Final = logging.getLogger(__name__)


@contextmanager
def _patch_errors(ctx: click.Context) -> Iterator[None]:
    try:
        yield
    except InvalidSource as exc:
        log_message(_LOGGER, logging.ERROR, str(exc) or 'Source file is not valid for patch')
        ctx.exit(ExitStatus.INVALID_SOURCE)
    except (ApplyFailed, InvalidTarget) as exc:
        log_message(_LOGGER, logging.ERROR, str(exc) or 'Failed to apply patch correctly')
        ctx.exit(ExitStatus.PATCH_FAILED)
    except OSError as exc:
        log_message(_LOGGER, logging.ERROR, str(exc))
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)


@contextmanager
def _generate_progress(total: int) -> Iterator[None]:
    '''Show how far into the target the generated patch data reaches, on stderr when show_progress() allows it.

       Generators report positions through `observe_generation()`; the bar
       shows the furthest one reported so far, out of `total`.'''
    stderr = sys.stderr
    if not show_progress(stderr):
        yield
        return

    with make_progress(stderr, DownloadColumn()) as display:
        task = display.add_task('Generating Patch', total=total)
        display.refresh()
        furthest = 0

        def update(position: int) -> None:
            nonlocal furthest
            position = min(position, total)
            if position > furthest:
                furthest = position
                display.update(task, completed=position, refresh=True)

        with observe_generation(update):
            yield

        # Generators are not required to report the end of the target.
        display.update(task, completed=total, refresh=True)


@click.command('create')
@progress_option()
@click.option(
    '--flag', 'flags', multiple=True, default=(), metavar='NAME[=VALUE]',
    help='Set a generation flag for the patch format. May be given multiple times. '
         'Run `frit patch format info FORMAT` to list the flags a format supports.',
)
@click.argument('fmt', metavar='FORMAT', type=PATCH_ID_TYPE)
@click.argument('INPUTFILE', type=ArchivePath(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('OUTPUTFILE', type=ArchivePath(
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
    dir_okay=True,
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
    flags: tuple[str, ...] = (),
) -> None:
    '''Create a patch.

       On success, this command prints nothing to standard output.

       Create a patch with the given format from INPUTFILE and OUTPUTFILE, and write it to PATCHFILE.
       PATCHFILE must not already exist. If it is an existing directory, the patch is written inside it, named after
       INPUTFILE with the preferred extension of the format, as automatic softpatching expects.

       Generation flags for the format may be set with --flag. Choosing the xdelta3 alias of
       the VCDIFF format sets its xdelta3 flag unless that flag is given explicitly.

       For human output on a terminal, a progress bar on standard error
       shows how far into OUTPUTFILE the patch data generated so far
       reaches.

       For a list of supported patch formats, run `frit patch format list`.'''
    cls = get_creatable_patch(ctx, fmt)
    options = parse_generate_flags(cls, fmt, flags)

    if patchfile.is_dir():
        patchfile /= output_stem(inputfile.stem, inputfile) + REGISTRY.output_extension(cls)

    with _patch_errors(ctx):
        with open_raw_input(inputfile) as f1, open_raw_input(outputfile) as f2:
            with _generate_progress(file_size(f2)):
                data = cls.generate(f1, f2, options)

        with processing_status('Writing Patch'), new_output(patchfile) as output:
            write_all(output, data)


@click.command('convert')
@progress_option()
@click.option(
    '--flag', 'flags', multiple=True, default=(), metavar='NAME[=VALUE]',
    help='Set a generation flag for the patch format. May be given multiple times. '
         'Run `frit patch format info FORMAT` to list the flags a format supports.',
)
@click.option(
    '--source-format', 'sfmt', default=None,
    type=PATCH_ID_TYPE,
    help='Assume the source patch is the specified format instead of attempting to auto-detect.',
)
@EXCLUDE_PATCH_FORMATS
@click.argument('fmt', metavar='FORMAT', type=PATCH_ID_TYPE)
@click.argument('INPUTFILE', type=ArchivePath(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.argument('PATCHFILE', type=ArchivePath(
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
    dir_okay=True,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@click.pass_context
def convert(
    ctx: click.Context,
    fmt: str,
    sfmt: str | None,
    inputfile: Path,
    patchfile: Path,
    outputfile: Path,
    flags: tuple[str, ...] = (),
    exclude_patch_formats: tuple[str, ...] = (),
) -> None:
    '''Convert a patch file from one format to another.

       On success, this command prints nothing to standard output.

       Convert PATCHFILE for INPUTFILE to the specified FORMAT, and write the new patch to OUTPUTFILE.
       OUTPUTFILE must not already exist. If it is an existing directory, the patch is written inside it, named after
       PATCHFILE with the preferred extension of the target format.

       Generation flags for the target format may be set with --flag, as for `frit patch create`.

       For human output on a terminal, a progress bar on standard error
       shows how far into the patched file the new patch data generated
       so far reaches. For source patch formats that must be applied in
       full before their patched data can be read, it is preceded by a
       bar showing the bytes written while applying PATCHFILE, as for
       `frit patch apply`.

       For a list of supported patch formats, run `frit patch format list`.'''
    cls = get_creatable_patch(ctx, fmt)
    options = parse_generate_flags(cls, fmt, flags)
    patch = get_patch(ctx, patchfile, sfmt, exclude_patch_formats)

    if outputfile.is_dir():
        outputfile /= output_stem(patchfile.stem, patchfile) + REGISTRY.output_extension(cls)

    with _patch_errors(ctx):
        with open_raw_input(inputfile) as f, ExitStack() as stack:
            attached = patch.with_source(f)
            if attached is not patch:
                stack.enter_context(attached)

            if attached.requires_application:
                with write_progress(attached.size) as progress:
                    attached.populate(None if progress is None else lambda target: cast('RWBinaryFile', CountingOutput(target, progress)))

            with _generate_progress(file_size(attached)):
                data = cls.convert(attached, options)

        with processing_status('Writing Patch'), new_output(outputfile) as output:
            write_all(output, data)
