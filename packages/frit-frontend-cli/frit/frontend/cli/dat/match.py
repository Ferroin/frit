# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DAT matching commands for frit CLI.'''

import logging

from pathlib import Path
from typing import TYPE_CHECKING

import rich_click as click

from frit.core.dat.match import DEFAULT_MIN_MATCH, MatchKind
from frit.core.dat.types import FILE_HASHES
lazy from frit.core.dat.collection import DatabaseCollection
lazy from frit.core.dat.match import MatchSubject
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common.dat_source import DatabaseID, DatSelection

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
from ..rom.util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE, open_rom
from ..util import (
    ExitStatus,
    autopatch_option,
    emit_output,
    get_config,
    get_executor,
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
    '--min-match', 'min_match', default=DEFAULT_MIN_MATCH.name,
    type=_MATCH_KIND_TYPE,
    help='Minimum match strength to report. IDENTIFIER leaves out ROMs that libretro databases only have in another format.',
)
@click.option(
    '--match-headered/--no-match-headered', default=True, show_default=True,
    help='Try matching header-stripped data when no database matches the intact data.',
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
    min_match: str = DEFAULT_MIN_MATCH.name,
    match_hashes: Sequence[str] = FILE_HASHES,
    match_headered: bool = True,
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
       of them. A logged warning names each DAT that records none of
       them, even with --quiet.

       Each match lists the names of required files that the ROM does not
       have, or has with other data, as `missing`, and those that could
       not be checked as `unverified`. The latter are the sheets, such as
       a CUE sheet, of discs in images that cannot reproduce them, and
       sheets for which the DAT records neither a size nor hashes. A ROM
       with a sheet of the same kind still matches as DERIVED.

       If a DAT does not have the data of the ROM, but its format has
       known cartridge sizes, frit also looks for the full dump that it
       may have been trimmed from. This needs a strong hash, such as
       SHA-1, in the DAT. Such a match is DERIVED, and its `view` gives the
       size of the data that is present as `stored_size`, that of the full
       dump as `full_size`, and the value of the byte that pads it as
       `padding_byte`.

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

    source = None if database_sources else resolve_dat_path(ctx, datpath)

    with open_rom(
        ctx, romfile, fmt, pfmt, patch, autopatch, exclude_rom_formats, exclude_patch_formats, exclude_container_formats,
        raw_fallback=raw_fallback, quiet=quiet,
    ) as rom:
        if source is None:
            collection = database_collections(ctx, database_sources)
        else:
            config = get_config()

            try:
                with dat_load_progress(quiet=quiet) as progress:
                    collection = DatabaseCollection.scan(
                        source,
                        recursive=recursive,
                        formats=dat_fmt,
                        skip_formats=exclude_dat_formats,
                        skip_container_formats=exclude_container_formats,
                        strict=strict,
                        read_entries=True,
                        mem_entries=config.cache.dat.mem_entries,
                        disk_cache=dat_disk_cache(),
                        executor_factory=get_executor if source.is_dir() else None,
                        progress=progress,
                    )
            except (FRITException, OSError, ValueError) as exc:
                _LOGGER.error(f'Failed to load DATs from {source}: {exc}')
                ctx.exit(ExitStatus.BAD_DAT)

        collection = collection.with_filter(entry_filter)
        warn_match_hashes(collection, match_hashes)

        with processing_status('Hashing ROM', quiet=quiet):
            subject = MatchSubject(rom, match_hashes, match_headered=match_headered)
            result = collection.match_subject_filtered(subject, minimum=MatchKind[min_match.upper()])

    if quiet:
        ctx.exit(ExitStatus.SUCCESS if result.matches else ExitStatus.NO_MATCH)

    output = {
        'matched': bool(result.matches),
        'matches': [m.serializable_info for m in result.matches],
        'filtered': len(result.filtered),
        'errors': [e.serializable_info for e in collection.errors],
    }
    emit_output(output)
