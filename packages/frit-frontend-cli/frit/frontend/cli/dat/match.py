# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DAT matching commands for frit CLI.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING

import rich_click as click

from frit.core.dat.match import MatchKind
from frit.core.dat.types import FILE_HASHES
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.match import MatchSubject
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common.dat_source import DatabaseID, DatSelection
lazy from frit.frontend._common.scan import raw_fallback_exclusions

from .util import (
    DAT_ID_TYPE,
    DATABASE_OPTION,
    DATPATH_TYPE,
    EXCLUDE_DAT_FORMATS,
    dat_disk_cache,
    dat_filter_options,
    database_collections,
    resolve_dat_path,
)
from .._paths import ArchivePath
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS, PATCH_ID_TYPE
from ..rom.util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, get_rom
from ..util import (
    ExitStatus,
    autopatch_option,
    emit_output,
    get_config,
    get_executor,
    log_message,
    match_hashes_option,
    processing_status,
    progress_option,
    raw_fallback_option,
    warn_match_hashes,
)
lazy from .util import dat_load_progress

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final, Literal

    from frit.core.dat.filter import EntryFilter
    from frit.core.rom.base import ROM
    from frit.frontend._common.dat_source import DatSource

_LOGGER: Final = logging.getLogger(__name__)

_ROMFILE_TYPE: Final = ArchivePath(exists=True, file_okay=True, dir_okay=True, readable=True, allow_dash=False, path_type=Path)
_MATCH_KIND_TYPE: Final = click.Choice(tuple(m.name for m in MatchKind), case_sensitive=False)


@click.command()
@progress_option()
@click.option(
    '--format', 'fmt', default=None,
    type=ROM_ID_TYPE, metavar='FORMAT',
    help='Assume the ROM is the specified format instead of attempting to auto-detect.',
)
@click.option(
    '--patch', '-p', 'patch', default=(),
    multiple=True,
    type=ArchivePath(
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
@autopatch_option()
@raw_fallback_option()
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@click.option(
    '--dat-format', 'dat_fmt', multiple=True, default=(),
    type=DAT_ID_TYPE, metavar='FORMAT',
    help='Only check for the specified DAT format when scanning. If listed multiple times, all requested formats will be checked.',
)
@EXCLUDE_DAT_FORMATS
@click.option(
    '--min-match', 'min_match', default=MatchKind.IDENTIFIER.name,
    type=_MATCH_KIND_TYPE,
    help='Minimum match strength to report.',
)
@match_hashes_option()
@click.option(
    '--recursive/--no-recursive',
    default=True,
    help='Recursively scan directories for DAT files.',
)
@click.option(
    '--strict', is_flag=True, default=False,
    help='Fail if any detected DAT file cannot be loaded.',
)
@click.option(
    '--quiet', is_flag=True, default=False,
    help='Suppress normal output and exit with non-zero status if no match is found.',
)
@DATABASE_OPTION
@dat_filter_options()
@click.argument('ARGS', nargs=-1, required=True, metavar='[DATPATH] ROMFILE')
@click.pass_context
def match(
    ctx: click.Context,
    args: tuple[str, ...],
    patch: Sequence[Path] = (),
    fmt: str | None = None,
    pfmt: str | None = None,
    autopatch: bool = True,
    raw_fallback: bool = True,
    exclude_rom_formats: Sequence[str] = (),
    exclude_patch_formats: Sequence[str] = (),
    exclude_container_formats: Sequence[str] = (),
    dat_fmt: Sequence[str] = (),
    exclude_dat_formats: Sequence[str] = (),
    min_match: str = MatchKind.IDENTIFIER.name,
    match_hashes: Sequence[str] = FILE_HASHES,
    recursive: bool = True,
    strict: bool = False,
    quiet: bool = False,
    db_ids: Sequence[DatabaseID] = (),
    entry_filter: EntryFilter | None = None,
) -> None:
    '''Match a ROM against a DAT file or directory of DAT files.

       DATPATH accepts a path, `default` for the configured `dats` path,
       `db:ID` for one managed database, or `db:all` for all available
       managed databases. Omitting DATPATH uses `default` unless `--db`
       selects databases. See `frit db list` for IDs. Databases can
       overlap, so the same ROM may match entries from several databases.
       Use a path such as `./default` to select a file with a reserved name.

       When several DAT entries match the ROM, the order in which the
       matches are listed is not guaranteed.

       A file matches if every hash selected by the --match-hashes option
       that the DAT records for it is equal, and it records at least one
       of them. A message on stderr names each DAT that records none of
       them, even with --quiet.

       The ROM filtering options select the DAT entries to match against,
       as the options of the same names of igir do; see
       https://igir.io/roms/filtering/. Regular expressions use Python
       syntax. The number of matches left out by them is reported as
       `filtered`.

       This command supports softpatching of ROM images. Matching will
       use the ROM after it is modified by any patches that were either
       manually specified with the --patch option, or automatically
       detected.

       Automatic detection of patches uses frit's standard rules for
       finding patches. You can list what patches would be applied using
       the `patch auto list` command. Automatic softpatching can be
       disabled by specifying the `--no-autopatch` option.

       For a list of supported DAT formats, run `frit dat format list`.

       For a list of supported ROM formats, run `frit rom format list`.

       For a list of supported patch formats, run `frit patch format list`.'''
    if db_ids and len(args) > 1:
        raise click.UsageError('DATPATH cannot be given together with --db', ctx=ctx)

    param = next(param for param in ctx.command.params if param.name == 'args')
    match args:
        case (rom_arg,):
            datpath: DatSource | None = None
        case (dat_arg, rom_arg):
            datpath = DATPATH_TYPE.convert(dat_arg, param, ctx)
        case _:
            raise click.UsageError(f'Got unexpected extra arguments ({", ".join(args[2:])})', ctx=ctx)

    romfile = _ROMFILE_TYPE.convert(rom_arg, param, ctx)
    if isinstance(datpath, DatabaseID) or datpath is DatSelection.ALL:
        database_sources: Sequence[DatabaseID | Literal[DatSelection.ALL]] = (datpath,)
        datpath = None
    else:
        database_sources = db_ids

    skip_rom = raw_fallback_exclusions(exclude_rom_formats, raw_fallback)

    if database_sources:
        rom = get_rom(
            ctx, romfile, fmt, pfmt, patch, autopatch, skip_rom, exclude_patch_formats, exclude_container_formats,
            quiet=quiet, last_resort=raw_fallback,
        )
        collection = database_collections(ctx, database_sources).with_filter(entry_filter)
        _emit_matches(ctx, collection, rom, min_match, match_hashes, quiet)
        return

    datpath = resolve_dat_path(ctx, datpath)

    rom = get_rom(
        ctx, romfile, fmt, pfmt, patch, autopatch, skip_rom, exclude_patch_formats, exclude_container_formats,
        quiet=quiet, last_resort=raw_fallback,
    )
    config = get_config()

    try:
        with dat_load_progress(quiet=quiet) as progress:
            collection = DatabaseCollection.scan(
                datpath,
                recursive=recursive,
                formats=dat_fmt,
                skip_formats=exclude_dat_formats,
                skip_container_formats=exclude_container_formats,
                strict=strict,
                mem_entries=config.cache.dat.mem_entries,
                disk_cache=dat_disk_cache(),
                executor_factory=get_executor if datpath.is_dir() else None,
                progress=progress,
            )
    except (FRITException, OSError, ValueError) as exc:
        log_message(_LOGGER, logging.ERROR, f'Failed to load DATs from {datpath}: {exc}')
        ctx.exit(ExitStatus.BAD_DAT)

    _emit_matches(ctx, collection.with_filter(entry_filter), rom, min_match, match_hashes, quiet)


def _emit_matches(
    ctx: click.Context, collection: DatabaseCollection, rom: ROM, min_match: str, match_hashes: Sequence[str], quiet: bool,
) -> None:
    '''Match a ROM against a collection and report the matches, or exit with the status for `--quiet`.'''
    warn_match_hashes(collection, match_hashes)

    with processing_status('Hashing ROM', quiet=quiet):
        result = collection.match_subject_filtered(MatchSubject(rom, match_hashes), minimum=MatchKind[min_match.upper()])

    if quiet:
        ctx.exit(ExitStatus.SUCCESS if result.matches else ExitStatus.NO_MATCH)

    output = {
        'matched': bool(result.matches),
        'matches': [m.serializable_info for m in result.matches],
        'filtered': len(result.filtered),
        'errors': [e.serializable_info for e in collection.errors],
    }
    emit_output(output)
