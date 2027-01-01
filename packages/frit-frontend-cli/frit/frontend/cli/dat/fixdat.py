# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fixdat command for frit.'''

import logging

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
lazy import sys

import rich_click as click

lazy from rich.progress import MofNCompleteColumn

from frit.frontend._common.fixdat import FixdatFrontend
lazy from frit.core.dat.write import DATConversionError
lazy from frit.frontend._common.fixdat import FixdatDatError, FixdatOptions, FixdatUsageError, run_fixdat
lazy from frit.frontend._common.rom_cache import close_rom_caches

from .util import DAT_ID_TYPE, DATABASE_OPTION, DATPATH_TYPE, EXCLUDE_DAT_FORMATS, WRITE_FLAGS_OPTION, dat_filter_options
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS
from ..rom.util import EXCLUDE_ROM_FORMATS
from ..util import autopatch_option, match_hashes_option, progress_option, raw_fallback_option
lazy from .util import dat_load_progress, write_options
lazy from .._databases import database_collection, get_database
lazy from .._report import scan_display
lazy from ..util import CLIError, ExitStatus, emit_output, get_config, get_executor, make_progress, processing_status, show_progress

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.filter import EntryFilter
    from frit.frontend._common.dat_source import DatabaseID, DatSource
    from frit.frontend._common.scan import ChooseFormat, ScanObserver

_LOGGER: Final = logging.getLogger(__name__)


class _Frontend(FixdatFrontend):
    '''Shows the progress of a run on stderr, and logs its warnings.'''
    __slots__ = ()

    def load_database(self: Self, db_id: str, /) -> DatabaseCollection:
        return database_collection(get_database(db_id), label=f'Parsing {db_id} database')

    def loading(self: Self) -> AbstractContextManager[Callable[[int, int], None] | None]:
        return dat_load_progress()

    def scanning(self: Self) -> AbstractContextManager[tuple[ChooseFormat, ScanObserver | None]]:
        return scan_display('Scanning paths', 'Scanning paths')

    @contextmanager
    def writing(self: Self, total: int, /) -> Iterator[Callable[[], None] | None]:
        stderr = sys.stderr

        if not show_progress(stderr):
            with processing_status('Writing fixdats'):
                yield None
            return

        with make_progress(stderr, MofNCompleteColumn()) as display:
            task = display.add_task('Writing fixdats', total=total)
            display.refresh()
            yield lambda: display.update(task, advance=1, refresh=True)


@click.command()
@progress_option()
@click.option(
    '--dat', 'dats', multiple=True, default=(), type=DATPATH_TYPE, metavar='PATH|default|db:ID|db:all',
    help='DAT file or directory of DAT files to compare SOURCE with, `default` for the configured `dats` path, `db:ID` for a database '
         'that FRIT manages, or `db:all` for all available ones. May be given more than once. Defaults to `default`.',
)
@DATABASE_OPTION
@click.option(
    '--dat-format', 'dat_format', type=DAT_ID_TYPE, default='fdat', show_default=True, metavar='FORMAT',
    help='DAT format to write. Use `logiqx-xml` for fixdats that other ROM managers read as well.',
)
@click.option(
    '--skip-absent-dats', is_flag=True, default=False,
    help='Write nothing for a DAT if no file in SOURCE matched it, such as for platforms that are not collected.',
)
@click.option(
    '--match-headered/--no-match-headered', default=True, show_default=True,
    help='Try matching header-stripped data when no database matches the intact data.',
)
@match_hashes_option()
@WRITE_FLAGS_OPTION
@autopatch_option()
@raw_fallback_option('This defaults to the raw-fallback configuration key. Without it, files of incomplete discs may be listed needlessly.')
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@EXCLUDE_DAT_FORMATS
@dat_filter_options()
@click.argument('SOURCE', type=click.Path(exists=True, file_okay=False, readable=True, allow_dash=False, path_type=Path))
@click.argument('OUTPUT', type=click.Path(allow_dash=False, path_type=Path))
@click.pass_context
def fixdat(
    ctx: click.Context,
    source: Path,
    output: Path,
    dats: tuple[DatSource, ...],
    db_ids: tuple[DatabaseID, ...],
    dat_format: str,
    skip_absent_dats: bool,
    match_hashes: tuple[str, ...],
    match_headered: bool,
    flags: tuple[str, ...],
    autopatch: bool,
    raw_fallback: bool | None,
    exclude_rom_formats: tuple[str, ...],
    exclude_patch_formats: tuple[str, ...],
    exclude_container_formats: tuple[str, ...],
    exclude_dat_formats: tuple[str, ...],
    entry_filter: EntryFilter | None,
) -> None:
    '''Write DATs that list only the files missing from the collection in SOURCE.

       SOURCE is a directory, which is compared with one or more DATs. For
       each of them that lists files which SOURCE lacks, a fixdat is written
       to the directory OUTPUT. It is named after the DAT and the time the
       command was started, so earlier fixdats are never replaced. Nothing is
       written for a DAT of which no file is missing.

       Use a fixdat to check files that you found, with `frit dat match` or
       `frit dat report`: a file that matches is one that you lack. As each
       game lists only its missing files, `frit manage` needs the original
       DAT and not the fixdat to put the files in place.

       A file is present if any file in SOURCE holds its data, wherever it
       is: in an archive or a disc image, with an added header, without the
       padding at its end that was trimmed, or before or after a patch is
       applied. The summary field `files_trimmed` counts the files that are
       present only in trimmed ROMs. This is more than `frit manage` can use. The
       sheet of a disc, such as a `.cue` file, is not listed if a disc image
       such as a CHD holds all tracks. Files that cannot be read are listed
       as missing. Files for which a DAT has none of the selected hashes
       cannot be checked. They are never listed, but the summary names their
       games.

       OUTPUT may be inside SOURCE, but not the other way around. It is
       created if it does not exist.

       The command prints a summary with the result for each DAT. It exits
       with status 15 if files could not be read or a missing file could not
       be recorded, and with status 10 if no DAT could be checked.'''
    options = FixdatOptions(
        source=source,
        output=output,
        dats=dats or db_ids,
        dat_format=dat_format,
        flags=write_options(dat_format, flags, param_hint='--dat-format')[1],
        match_hashes=match_hashes,
        match_headered=match_headered,
        skip_absent_dats=skip_absent_dats,
        entry_filter=entry_filter,
        autopatch=autopatch,
        raw_fallback=raw_fallback,
        exclude_rom_formats=exclude_rom_formats,
        exclude_patch_formats=exclude_patch_formats,
        exclude_container_formats=exclude_container_formats,
        exclude_dat_formats=exclude_dat_formats,
        option_name=lambda name: name.upper() if name in {'source', 'output'} else f'--{name.replace("_", "-")}',
    )

    try:
        if dats and db_ids:
            raise FixdatUsageError('--dat and --db cannot be used together')

        summary = run_fixdat(options, config=get_config(), frontend=_Frontend(), executor=get_executor())
    except FixdatUsageError as error:
        _LOGGER.error(str(error))
        ctx.exit(ExitStatus.BAD_ARGUMENTS)
    except FixdatDatError as error:
        _LOGGER.error(str(error))
        ctx.exit(ExitStatus.BAD_DAT)
    except FileExistsError as error:
        raise CLIError(f'Output already exists: {error.filename}') from error
    except (OSError, DATConversionError) as error:
        raise CLIError(f'Could not make the fixdats: {error}') from error
    finally:
        close_rom_caches()

    emit_output(summary.data)

    if summary.stopped is not None:
        ctx.exit(ExitStatus.BAD_ARGUMENTS)
    if summary.unchecked:
        _LOGGER.error('None of the DATs can be checked, so nothing was compared')
        ctx.exit(ExitStatus.NOT_SUPPORTED)
    if summary.incomplete:
        ctx.exit(ExitStatus.PARTIAL_FAILURE)
