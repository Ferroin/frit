# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DAT conversion command for frit.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING

import rich_click as click

lazy from frit.core.dat.base import SourceChanged
lazy from frit.core.dat.write import (
    DATConversionError,
    DATWriteLossError,
    check_source_format,
    convert_collection,
    convert_database,
    output_name,
    writable_format,
)
lazy from frit.core.types.exceptions import FRITException

from .util import DAT_ID_TYPE, EXCLUDE_DAT_FORMATS, get_dat
from .._paths import ArchivePath
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..util import progress_option
lazy from .._databases import database_collection, get_database
lazy from ..util import ExitStatus, emit_output, log_message, parse_flags

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

    from frit.core.dat.base import ROMDatabase
    from frit.core.dat.write import WritableDatabase, WriteReport
    from frit.core.file.node import CreateFlagValue

_LOGGER: Final = logging.getLogger(__name__)


def _write_options(fmt: str, values: Sequence[str]) -> tuple[type[WritableDatabase], frozendict[str, CreateFlagValue]]:
    '''Get the writable DAT format and parse the flags it declares.'''
    try:
        cls = writable_format(fmt)
    except DATConversionError as error:
        raise click.BadParameter(str(error), param_hint='OUTPUTFORMAT') from error

    flags = parse_flags(cls._meta().write_flags, values, f'{fmt} DAT files')

    try:
        return cls, cls.check_flags(flags)
    except ValueError as error:
        raise click.BadParameter(str(error), param_hint='--flags') from error


def _file_output(output: Path, name: str, cls: type[WritableDatabase]) -> Path:
    '''Return the file to write, which is named after the database in `output` if it is an existing directory.'''
    if not output.is_dir():
        return output

    extension = min(cls._meta().file_extensions, key=lambda extension: (len(extension), extension), default='')
    return output / output_name(name, extension, set())


def _log_losses(reports: Sequence[WriteReport]) -> None:
    for report in reports:
        for loss in report.losses:
            _LOGGER.warning(f'{report.name}: {loss}')


def _managed_databases(ctx: click.Context, db_id: str, dat_name: str | None) -> tuple[ROMDatabase, ...]:
    '''Return the databases of a managed database to convert, or only the one named `dat_name`.'''
    try:
        plugin = get_database(db_id)
        check_source_format(plugin.DB_INFO.dat_format)
    except DATConversionError as error:
        log_message(_LOGGER, logging.ERROR, f'The {db_id} database cannot be converted: {error}')
        ctx.exit(ExitStatus.NOT_SUPPORTED)
    except FRITException as error:
        log_message(_LOGGER, logging.ERROR, str(error))
        ctx.exit(ExitStatus.BAD_DAT)

    try:
        collection = database_collection(plugin, label=f'Parsing {db_id} database')
    except (FRITException, OSError) as error:
        log_message(_LOGGER, logging.ERROR, f'Failed to load the {db_id} database: {error}')
        ctx.exit(ExitStatus.BAD_DAT)

    if dat_name is None:
        return tuple(collection)

    match collection.by_name(dat_name):
        case ():
            log_message(_LOGGER, logging.ERROR, f'The {db_id} database has no DAT named {dat_name!r}')
            ctx.exit(ExitStatus.BAD_ARGUMENTS)
        case (database,):
            return (database,)
        case _:
            log_message(_LOGGER, logging.ERROR, f'The {db_id} database has more than one DAT named {dat_name!r}')
            ctx.exit(ExitStatus.BAD_ARGUMENTS)


@click.command()
@progress_option()
@click.option(
    '--format', 'fmt', default=None,
    type=DAT_ID_TYPE,
    help='Assume the source DAT is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--db', 'managed', is_flag=True, default=False,
    help='Treat SOURCE as the ID of a database that FRIT manages, as listed by `frit db list`, instead of a DAT file.',
)
@click.option(
    '--dat', 'dat_name', default=None, metavar='NAME',
    help='With --db, convert only the DAT of the database with this name, to a file, instead of every DAT to a directory.',
)
@click.option(
    '--flags', '--flag', 'flags', multiple=True, metavar='NAME[=VALUE]',
    help='Set a format-specific write flag. May be given multiple times. Run `frit dat format info FORMAT` to list supported flags.',
)
@click.option(
    '--strict', is_flag=True, default=False,
    help='Fail without writing anything if any data would be lost or changed in the conversion.',
)
@EXCLUDE_DAT_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.argument('SOURCE')
@click.argument('OUTPUTFORMAT', metavar='OUTPUTFORMAT', type=DAT_ID_TYPE)
@click.argument('OUTPUT', type=click.Path(path_type=Path))
@click.pass_context
def convert(
    ctx: click.Context,
    source: str,
    outputformat: str,
    output: Path,
    fmt: str | None = None,
    managed: bool = False,
    dat_name: str | None = None,
    flags: tuple[str, ...] = (),
    strict: bool = False,
    exclude_dat_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
) -> None:
    '''Convert the DAT file SOURCE to OUTPUTFORMAT, writing it to OUTPUT.

       OUTPUT must not exist. If it is an existing directory, the DAT is
       written inside it, named after the DAT with the extension of the
       output format.

       With --db, SOURCE is the ID of a database that FRIT manages, and
       each of its DATs is written to its own file in the directory
       OUTPUT, which is created if needed, named after the DAT. None of
       these files may exist. With --dat, only the DAT with that name is
       converted, to the file OUTPUT.

       Entries without any file that has a size or a hash of its data are
       left out. These, and any data the output format cannot hold where
       it was read from, are logged as warnings and listed in the output.
       With --strict, the conversion fails instead.

       DAT files internal to FRIT cannot be converted. Use SabreTools for
       conversions that FRIT does not support.

       For a list of supported DAT formats, run `frit dat format list`.'''
    cls, options = _write_options(outputformat, flags)

    if dat_name is not None and not managed:
        raise click.BadParameter('--dat requires --db', param_hint='--dat')

    if managed and (fmt is not None or exclude_dat_formats or exclude_container_formats):
        raise click.BadParameter('DAT and container format options cannot be used with --db', param_hint='--db')

    try:
        if managed:
            databases = _managed_databases(ctx, source, dat_name)

            if dat_name is None:
                reports = convert_collection(databases, cls, output, options, strict=strict)
            else:
                reports = (convert_database(databases[0], cls, _file_output(output, dat_name, cls), options, strict=strict),)
        else:
            path = ArchivePath(exists=True, dir_okay=False, readable=True, path_type=Path).convert(source, None, ctx)
            # The disk cache would return a copy in the internal frit DAT cache format, which cannot be converted.
            dat = get_dat(ctx, path, fmt, exclude_dat_formats, exclude_container_formats, cached=False)
            check_source_format(dat.META.id)
            reports = (convert_database(dat, cls, _file_output(output, dat.name, cls), options, strict=strict),)
    except DATWriteLossError as error:
        _log_losses((error.report,))
        log_message(_LOGGER, logging.ERROR, f'{error}; nothing was written for it')
        ctx.exit(ExitStatus.NOT_SUPPORTED)
    except DATConversionError as error:
        log_message(_LOGGER, logging.ERROR, str(error))
        ctx.exit(ExitStatus.NOT_SUPPORTED)
    except FileExistsError as error:
        raise click.ClickException(f'Output already exists: {error.filename}') from error
    except (SourceChanged, FRITException, ValueError) as error:
        log_message(_LOGGER, logging.ERROR, f'Reading {source} failed: {error}')
        ctx.exit(ExitStatus.BAD_DAT)
    except OSError as error:
        raise click.ClickException(f'Could not write {output}: {error}') from error

    _log_losses(reports)
    emit_output([report.serializable_info for report in reports] if managed and dat_name is None else reports[0].serializable_info)
