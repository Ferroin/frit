# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility functions for patch commands for the frit CLI.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'click',
    'frit.cli.util',
    'frit.file.patch',
    'frit.types.exceptions',
    'logging',
    'typing',
)

import logging

from typing import TYPE_CHECKING

import click

from ..util import ExitStatus, log_message
from ...file.patch import REGISTRY, CreatablePatch, Patch, load_patch
from ...types.exceptions import FRITException

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

_LOGGER: Final = logging.getLogger(__name__)

PATCH_ID_TYPE: Final = click.Choice(sorted(list(REGISTRY.keys())), case_sensitive=False)


def get_creatable_patch(ctx: click.Context, fmt: str) -> type[CreatablePatch]:
    '''Get the registered patch class if it supports creation.'''
    p = REGISTRY[fmt]

    if not issubclass(p, CreatablePatch):
        log_message(_LOGGER, logging.ERROR, f'{fmt} does not support patch creation')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    return p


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
                _LOGGER.info(f'Parsing {path} as a {fmt} patch')
                return load_patch(path, REGISTRY[fmt])
            except (OSError, IOError):
                log_message(_LOGGER, logging.ERROR, f'Failed to open file {path}')
                ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
            except (FRITException, ValueError, IndexError):
                log_message(_LOGGER, logging.ERROR, f'Parsing {path} as {fmt} patch failed')
                ctx.exit(ExitStatus.BAD_PATCH)
        else:
            log_message(_LOGGER, logging.ERROR, f'{fmt} is not a recognized patch format')
            ctx.exit(ExitStatus.INVALID_FORMAT)

    try:
        match REGISTRY.detect_format(path):
            case []:
                log_message(_LOGGER, logging.ERROR, f'Could not determine format of {path}')
                ctx.exit(ExitStatus.AUTODETECTION_FAILED)
            case [(matched_fmt, _)]:
                f = matched_fmt
            case formats:
                log_message(_LOGGER, logging.ERROR, f'Multiple patch formats detected: {" ".join(tuple(map(lambda x: x[0].META.id, formats)))}')
                f = REGISTRY[click.prompt(
                    'Select format to use',
                    type=click.Choice(sorted(tuple(map(lambda x: x[0].META.id, formats))), case_sensitive=False),
                    show_choices=True,
                )]

        try:
            _LOGGER.info(f'Parsing {path} as a {f.META.id} patch')
            return load_patch(path, f)
        except (FRITException, ValueError, IndexError):
            log_message(_LOGGER, logging.ERROR, f'Parsing {path} as {f.META.id} patch failed')
            ctx.exit(ExitStatus.BAD_PATCH)
    except (OSError, IOError):
        log_message(_LOGGER, logging.ERROR, f'Failed to open file {path}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
