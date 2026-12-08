# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility functions for container commands for the frit CLI.'''

import logging

from typing import TYPE_CHECKING

import rich_click as click

from frit.core.file.container import REGISTRY
lazy from frit.core.util import open_shared

from ..format_id import FormatIDType
from ..util import ExitStatus, exclude_formats_option, log_message
lazy from .._status import awaiting_input

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path
    from typing import Final

    from frit.core.file.node import Container

_LOGGER: Final = logging.getLogger(__name__)

CONTAINER_ID_TYPE: Final = FormatIDType(lambda: REGISTRY, 'container')

#: Decorator adding the `--exclude-container-formats` option to a command.
EXCLUDE_CONTAINER_FORMATS: Final = exclude_formats_option(
    lambda: REGISTRY, 'container', lambda config: config.exclude_formats.container,
)


def _load_container(ctx: click.Context, path: Path, fmt: type[Container], *, check_structure: bool) -> Container:
    '''Load a container in the given format, exiting if it cannot be opened or parsed.'''
    try:
        with open_shared(path):
            pass
    except OSError:
        log_message(_LOGGER, logging.ERROR, f'Failed to open file {path}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)

    _LOGGER.info(f'Parsing {path} as a {fmt.META.id} container')

    try:
        if not check_structure or fmt.check_structure(path):
            return fmt(path)
    # Container backends raise their own library-specific exceptions for files they cannot parse.
    except Exception:
        _LOGGER.debug(f'Error parsing {path} as {fmt.META.id} container', exc_info=True)

    log_message(_LOGGER, logging.ERROR, f'Parsing {path} as {fmt.META.id} container failed')
    ctx.exit(ExitStatus.BAD_CONTAINER)


def get_container(
    ctx: click.Context, path: Path, fmt: str | None = None, skip_formats: Sequence[str] = (), *, check_structure: bool = True,
) -> Container:
    '''Get a Container instance for the given path.

       fmt should be a format ID for the format to try to use for the
       container. If fmt is None (the default) then format autodetection
       will be done. If autodetection returns exactly _one_ format, then
       that format will be used, otherwise the user will be prompted to
       choose from the detected formats. Formats listed in skip_formats
       are not checked during autodetection. Unless check_structure is
       False, the structure of the file is checked before the container
       is loaded.

       If autodetection fails or the file can't be parsed as a given
       format, exit.'''
    if fmt is not None:
        if fmt in REGISTRY:
            return _load_container(ctx, path, REGISTRY[fmt], check_structure=check_structure)

        log_message(_LOGGER, logging.ERROR, f'{fmt} is not a recognized container format')
        ctx.exit(ExitStatus.INVALID_FORMAT)

    try:
        detected = REGISTRY.detect_format(path, skip_formats=skip_formats)
    except OSError:
        log_message(_LOGGER, logging.ERROR, f'Failed to open file {path}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)

    match detected:
        case []:
            log_message(_LOGGER, logging.ERROR, f'Could not determine format of {path}')
            ctx.exit(ExitStatus.AUTODETECTION_FAILED)
        case [(matched_fmt, _)]:
            f = matched_fmt
        case formats:
            log_message(_LOGGER, logging.ERROR, f'Multiple container formats detected: {" ".join(tuple(map(lambda x: x[0].META.id, formats)))}')
            with awaiting_input():
                choice = click.prompt(
                    'Select format to use',
                    type=click.Choice(sorted(tuple(map(lambda x: x[0].META.id, formats))), case_sensitive=False),
                    show_choices=True,
                    err=True,
                )
            f = REGISTRY[choice]

    return _load_container(ctx, path, f, check_structure=check_structure)
