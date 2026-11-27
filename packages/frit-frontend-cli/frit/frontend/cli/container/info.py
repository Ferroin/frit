# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container information commands for frit.'''

from pathlib import Path

import rich_click as click

lazy from frit.core.verify import Step, Verification, verify_container

from .util import CONTAINER_ID_TYPE, EXCLUDE_CONTAINER_FORMATS, get_container
from ..util import progress_option
lazy from .._verify import run_verification
lazy from ..util import ExitStatus, emit_output


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=CONTAINER_ID_TYPE,
    help='Assume the container is the specified format instead of attempting to auto-detect.',
)
@EXCLUDE_CONTAINER_FORMATS
@click.argument('CONTAINERFILE', type=click.Path(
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
    containerfile: Path,
    fmt: str | None = None,
    exclude_container_formats: tuple[str, ...] = (),
) -> None:
    '''Dump information about a container.

       For a list of supported container formats, run `frit container format list`.'''
    container = get_container(ctx, containerfile, fmt, exclude_container_formats)
    emit_output(container.serializable_info)


@click.command()
@click.option(
    '--format', 'fmt', default=None,
    type=CONTAINER_ID_TYPE,
    help='Assume the container is the specified format instead of attempting to auto-detect.',
)
@EXCLUDE_CONTAINER_FORMATS
@click.argument('CONTAINERFILE', type=click.Path(
    exists=True,
    file_okay=True,
    dir_okay=False,
    readable=True,
    allow_dash=False,
    path_type=Path,
))
@progress_option()
@click.pass_context
def verify(
    ctx: click.Context,
    containerfile: Path,
    fmt: str | None = None,
    exclude_container_formats: tuple[str, ...] = (),
) -> None:
    '''Verify container structure, payload integrity, and stored checksums.'''
    def run(step: Step) -> Verification:
        with step('Reading container'):
            container = get_container(ctx, containerfile, fmt, exclude_container_formats, check_structure=False)
        return verify_container(container, step)

    run_verification(ctx, fmt, run, ExitStatus.BAD_CONTAINER)
