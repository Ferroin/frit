# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility functions for container commands for pyrmtk.'''

from __future__ import annotations

import logging

from pathlib import Path
from typing import Final

import click

from ..util import ExitStatus, log_message
from ...file.container import REGISTRY, Container
from ...types.exceptions import PyRMTKException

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
