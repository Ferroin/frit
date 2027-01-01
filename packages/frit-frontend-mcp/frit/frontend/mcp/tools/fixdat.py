# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''The tool that writes DATs of the files that a collection lacks, as a job that outlives the call that starts it.'''

from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
lazy from functools import partial

from frit.frontend._common.fixdat import FixdatFrontend
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.dat.write import DATConversionError
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.frontend._common.fixdat import FixdatDatError, FixdatOptions, check_options, run_fixdat
lazy from frit.frontend._common.manage import first_format
lazy from frit.frontend._common.match_hashes import select_match_hashes
lazy from mcp.server.mcpserver import Context
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from ._context import _database_collection
lazy from ._filter import DatFilters, entry_filter
lazy from ._job import ScanProgress, check_databases, dat_sources, job_result, start_job, uses_configured_dats
lazy from .._io import excluded
lazy from .._jobs import JobError, JobPhase

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from concurrent.futures import Executor
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from frit.core.dat.collection import DatabaseCollection
    from frit.frontend._common.fixdat import FixdatSummary
    from frit.frontend._common.scan import ChooseFormat, ScanObserver
    from frit.frontend._common.write import StopReason

    from ._context import ToolContext
    from .._jobs import Job


class _Frontend(FixdatFrontend):
    '''Reports the progress of a run to its job.'''
    __slots__ = ('__job',)

    def __init__(self: Self, job: Job) -> None:
        self.__job = job

    def load_database(self: Self, db_id: str, /) -> DatabaseCollection:
        try:
            return _database_collection(db_id)
        except ToolError as error:
            raise FixdatDatError(str(error)) from error

    def scanning(self: Self) -> AbstractContextManager[tuple[ChooseFormat, ScanObserver | None]]:
        return nullcontext((first_format, ScanProgress(self.__job)))

    def writing(self: Self, total: int, /) -> AbstractContextManager[Callable[[], None] | None]:
        self.__job.begin(JobPhase.WRITE, total)
        return nullcontext(self.__job.advance)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Summary:
    '''The summary of a run for the status of its job, which only gives the number of games with files that cannot be checked.'''
    summary: FixdatSummary

    @property
    def data(self: Self) -> dict[str, object]:
        dats = [dat.data | {'games_uncheckable': len(dat.games_uncheckable)} for dat in self.summary.dats]
        return self.summary.data | {'dats': dats}

    @property
    def stopped(self: Self) -> StopReason | None:
        return self.summary.stopped


def job_tools(context: ToolContext, /) -> dict[str, Callable[..., Awaitable[dict[str, Any]]]]:
    '''Return the tool that starts jobs, using the state and helpers of `context`.'''
    state = context.state

    def start(options: Callable[[], FixdatOptions]) -> Job:
        '''Check the options, and start a job with the current configuration.'''
        config = state.snapshot.config
        checked = options()
        check_databases(check_options(checked, config=config).sources)
        configured = uses_configured_dats(checked.dats, config)

        def run(job: Job, executor: Executor | None, cancelled: Callable[[], bool]) -> _Summary:
            if configured:
                state.wait_for_dats(cancelled)

            try:
                return _Summary(summary=run_fixdat(
                    checked, config=config, frontend=_Frontend(job), executor=executor, cancelled=cancelled, shared=True,
                ))
            except (OSError, DATConversionError) as error:
                raise JobError(f'Could not make the fixdats: {error}') from error

        return state.start_job(run)

    async def dat_fixdat(
        ctx: Context[Any, Any], source: str, output_path: str, dats: list[str] | None = None, db_ids: list[str] | None = None, *,
        wait: bool = False, dat_format: str = 'fdat', flags: dict[str, str | int | bool] | None = None, skip_absent_dats: bool = False,
        match_headered: bool = True, match_hashes: list[str] | None = None, autopatch: bool = True, raw_fallback: bool | None = None,
        filters: DatFilters | None = None, exclude_rom_formats: list[str] | None = None,
        exclude_patch_formats: list[str] | None = None, exclude_container_formats: list[str] | None = None,
        exclude_dat_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Write DATs, called fixdats, that list only the files that the collection in the local directory source lacks.

        This starts a job and returns its job_id at once. Call job_status with it to follow the job and to get the
        summary, and job_cancel to stop it. With wait, the call returns when the job ends, and sends progress
        notifications until then. The job continues if a waiting client gives up. Only one job runs at a time, which
        includes those of manage and dat_generate.

        source is compared with each of the selected DATs, and one fixdat is written for each DAT that lists files which
        source lacks. Use dat_match or dat_report with a fixdat to check files that were found: a file that matches is one
        that is missing. Every game in a fixdat has only its missing files, so an EXACT match does not mean that the game is
        complete, and manage needs the original DAT to put the files in place.

        dats lists paths of DAT files or directories of them, default for the configured DATs, db:ID for a managed
        database, or db:all for all that are available. db_ids lists IDs of managed databases instead. If both are omitted,
        the configured DATs are used. match_hashes and match_headered work as in dat_report. With skip_absent_dats,
        nothing is written for a DAT if no file in source matched it, such as for a platform that is not collected.

        output_path is a directory, which is created if it does not exist. It may be inside source, but must not be source or
        contain it, and must not be inside a directory of source DATs. Fixdats are named after their DAT and the time the job
        was started, and earlier ones are kept. dat_format is fdat, logiqx-xml, which other ROM managers read as well, or
        clrmamepro-txt. flags sets its write flags, as listed by dat_format_info.

        A file is present if any file in source holds its data, wherever it is: in an archive or a disc image, with an added
        header, trimmed, or before or after a patch beside it is applied. autopatch turns the latter off.
        Files that cannot be read count as missing. The CUE or GDI sheet of a disc is not listed if disc images such
        as CHD files hold all of its tracks. raw_fallback also compares files that no format recognizes. If omitted, the
        raw-fallback configuration key is used. Without it, files of incomplete discs may be listed needlessly.

        filters selects the games to compare, with the ROM filtering options of igir (https://igir.io/roms/filtering/) as
        keys. Regular expressions in it use Python syntax. Games that are left out are neither missing nor present.

        In summary, dats has an object for each DAT with its status: written if files are missing, with the fixdat as path;
        complete if none is; unchecked if none of its files can be checked, with the reason; skipped because of
        skip_absent_dats; or unwritable if the format can hold no hashes of the missing files. games_missing and
        files_missing count what is missing, which only the fixdat lists. files_uncheckable counts files that are never
        listed, because the DAT has none of the selected hashes for them, and games_uncheckable their games.
        files_headered counts files supplied only by header-stripped matches. files_trimmed
        counts files that are present only in trimmed ROMs. unrecordable
        names missing files that the format could not hold. errors lists the paths that could not be read, whose files are
        listed as missing. matched is the number of files that matched any DAT; if it is 0, source may be wrong.
        '''
        def options() -> FixdatOptions:
            snapshot = state.snapshot
            return FixdatOptions(
                source=context.inputs.local_path(source),
                output=context.inputs.local_path(output_path),
                dats=dat_sources(context, dats, db_ids),
                dat_format=dat_format,
                flags=flags or {},
                match_hashes=select_match_hashes(match_hashes),
                match_headered=match_headered,
                skip_absent_dats=skip_absent_dats,
                entry_filter=entry_filter(filters),
                autopatch=autopatch,
                raw_fallback=raw_fallback,
                exclude_rom_formats=excluded(FORMAT_REGISTRY, exclude_rom_formats, snapshot.default_exclude_rom),
                exclude_patch_formats=context.inputs.patch_exclusions(exclude_patch_formats),
                exclude_container_formats=context.inputs.container_exclusions(exclude_container_formats),
                exclude_dat_formats=excluded(DATABASE_REGISTRY, exclude_dat_formats, snapshot.default_exclude_dat),
                option_name=lambda name: {'output': 'output_path', 'dat': 'dats', 'db': 'db_ids'}.get(name, name),
            )

        return await job_result(ctx, await start_job(state, 'dat_fixdat', partial(start, options)), wait=wait)

    return {'dat_fixdat': dat_fixdat}


__all__: Final = ('job_tools',)
