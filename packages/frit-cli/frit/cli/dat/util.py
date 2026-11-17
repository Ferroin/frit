# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Utility functions for DAT commands for the frit CLI.'''

import logging

from typing import TYPE_CHECKING

import click

from frit.dat.registry import DATABASE_REGISTRY

lazy from frit.core.types.exceptions import FRITException
lazy from frit.dat.diskcache import DiskCache

from ..util import ExitStatus, exclude_formats_option, get_config, log_message

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path
    from typing import Final

    from frit.dat.base import FileDatabase

_LOGGER: Final = logging.getLogger(__name__)

DAT_ID_TYPE: Final = click.Choice(sorted({*DATABASE_REGISTRY.keys(), *DATABASE_REGISTRY.aliases.keys()}), case_sensitive=False)

#: Decorator adding the `--exclude-dat-formats` option to a command.
EXCLUDE_DAT_FORMATS: Final = exclude_formats_option(
    DAT_ID_TYPE.choices, 'dat', lambda config: config.exclude_formats.dat,
)


def dat_disk_cache() -> DiskCache:
    '''Return the DAT disk cache configured for the current invocation.'''
    config = get_config()
    return DiskCache(config.cache.dat_path, max_entries=config.cache.dat.disk_entries)


def load_dat(fmt: type[FileDatabase], path: Path, skip_container_formats: Sequence[str] = ()) -> FileDatabase:
    '''Load a DAT as the given format through the configured DAT disk cache.

       Failures to use the cache are logged, and the DAT is then loaded
       directly. Exceptions raised by loading the DAT itself are passed on.'''
    cache = dat_disk_cache()
    database = cache.load(path, fmt, skip_container_formats=skip_container_formats, mem_entries=get_config().cache.dat.mem_entries)

    try:
        cache.flush()
    except OSError as exc:
        _LOGGER.warning(f'Could not update the DAT cache in {cache.directory}: {exc}')

    return database


def get_dat(
    ctx: click.Context,
    path: Path,
    fmt: str | None = None,
    skip_formats: Sequence[str] = (),
    skip_container_formats: Sequence[str] = (),
) -> FileDatabase:
    '''Get a FileDatabase instance for the given path.

       fmt should be a format ID for the format to try to use for the
       DAT. If fmt is None (the default) then format autodetection will
       be done. If autodetection returns exactly _one_ format, then that
       format will be used, otherwise the user will be prompted to choose
       from the detected formats. Formats listed in skip_formats are
       not checked during autodetection, and container formats listed in
       skip_container_formats are never used when detecting or loading
       the DAT.

       DATs on the filesystem are loaded through the configured DAT disk
       cache, as described for load_dat().

       If autodetection fails or the DAT cannot be parsed as a given
       format, exit.'''
    if fmt is not None:
        if fmt in DATABASE_REGISTRY:
            try:
                _LOGGER.info(f'Parsing {path} as a {fmt} DAT')
                return load_dat(DATABASE_REGISTRY[fmt], path, skip_container_formats)
            except (OSError, IOError):
                log_message(_LOGGER, logging.ERROR, f'Failed to open file {path}')
                ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
            except (FRITException, ValueError, IndexError):
                log_message(_LOGGER, logging.ERROR, f'Parsing {path} as {fmt} DAT failed')
                ctx.exit(ExitStatus.BAD_DAT)
        else:
            log_message(_LOGGER, logging.ERROR, f'{fmt} is not a recognized DAT format')
            ctx.exit(ExitStatus.INVALID_FORMAT)

    try:
        match DATABASE_REGISTRY.detect_format(path, skip_formats=skip_formats, skip_container_formats=skip_container_formats):
            case []:
                log_message(_LOGGER, logging.ERROR, f'Could not determine format of {path}')
                ctx.exit(ExitStatus.AUTODETECTION_FAILED)
            case [(matched_fmt, _)]:
                f = matched_fmt
            case formats:
                log_message(_LOGGER, logging.ERROR, f'Multiple DAT formats detected: {" ".join(tuple(map(lambda x: x[0].META.id, formats)))}')
                f = DATABASE_REGISTRY[click.prompt(
                    'Select format to use',
                    type=click.Choice(sorted(tuple(map(lambda x: x[0].META.id, formats))), case_sensitive=False),
                    show_choices=True,
                    err=True,
                )]

        try:
            _LOGGER.info(f'Parsing {path} as a {f.META.id} DAT')
            return load_dat(f, path, skip_container_formats)
        except (FRITException, ValueError, IndexError):
            log_message(_LOGGER, logging.ERROR, f'Parsing {path} as {f.META.id} DAT failed')
            ctx.exit(ExitStatus.BAD_DAT)
    except (OSError, IOError):
        log_message(_LOGGER, logging.ERROR, f'Failed to open file {path}')
        ctx.exit(ExitStatus.FAILED_TO_OPEN_FILE)
