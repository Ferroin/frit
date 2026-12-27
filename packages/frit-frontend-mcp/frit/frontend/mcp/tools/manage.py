# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tools that copy ROMs into an organized directory, as jobs that outlive the call that starts them.

   Unlike the other tools, these run in the server process, which holds
   the state of the jobs, and are asynchronous. They are therefore not
   passed through wrap_tool(), and check for themselves whether local
   files are enabled. job_status and job_cancel do not wait for the
   configuration lock, so that they answer at any time.'''

import logging

from contextlib import nullcontext
from typing import TYPE_CHECKING, Any, Literal
lazy from functools import partial

lazy import anyio

from frit.frontend._common.manage import ManageFrontend
from frit.frontend._common.scan import ScanObserver
from frit.frontend._common.write import WriteObserver
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.exceptions import FRITException
lazy from frit.frontend._common.archive_output import CopyContainers
lazy from frit.frontend._common.dat_filter import dat_only_filters
lazy from frit.frontend._common.dat_source import DatabaseID, DatSelection, parse_dat_source
lazy from frit.frontend._common.manage import ManageDatError, ManageOptions, check_options, first_format, run_manage
lazy from frit.frontend._common.match_hashes import select_match_hashes
lazy from frit.frontend._common.output_path import GameSubdir
lazy from frit.frontend._common.write import Overwrite, Reflink
lazy from mcp.server.mcpserver import Context
lazy from mcp.server.mcpserver.exceptions import ToolError

lazy from ._context import _database, _database_collection
lazy from ._filter import DatFilters, entry_filter
lazy from .._io import excluded
lazy from .._jobs import JobPhase

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from concurrent.futures import Executor
    from contextlib import AbstractContextManager
    from pathlib import Path
    from typing import Final, Self

    from frit.core.dat.collection import DatabaseCollection
    from frit.frontend._common.dat_source import DatSource
    from frit.frontend._common.scan import ChooseFormat
    from frit.frontend._common.write import ManageSummary

    from ._context import ToolContext
    from .._jobs import Job, JobStatus

#: The number of seconds between the progress notifications of a call that waits for its job.
_PROGRESS_INTERVAL: Final = 1.0

# Messages keep the logger of the tools module, which logging configurations may name.
_LOGGER: Final = logging.getLogger('frit.frontend.mcp.tools')


class _ScanProgress(ScanObserver):
    '''Counts the paths scanned as the progress of a job.'''
    __slots__ = ('__job',)

    def __init__(self: Self, job: Job) -> None:
        self.__job = job

    def advance(self: Self, found: int, /) -> None:
        self.__job.advance()


class _WriteProgress(WriteObserver):
    '''Counts the files finished as the progress of a job, and logs errors.'''
    __slots__ = ('__job',)

    def __init__(self: Self, job: Job) -> None:
        self.__job = job

    def advance(self: Self) -> None:
        self.__job.advance()

    def error(self: Self, path: Path, error: str, /) -> None:
        _LOGGER.error(f'Failed to write {path}: {error}')


class _Frontend(ManageFrontend):
    '''Reports the progress of a run to its job.'''
    __slots__ = ('__job',)

    def __init__(self: Self, job: Job) -> None:
        self.__job = job

    def load_database(self: Self, db_id: str, /) -> DatabaseCollection:
        try:
            return _database_collection(db_id)
        except ToolError as error:
            raise ManageDatError(str(error)) from error

    def scanning(self: Self) -> AbstractContextManager[tuple[ChooseFormat, ScanObserver | None]]:
        return nullcontext((first_format, _ScanProgress(self.__job)))

    def writing(self: Self, total: int, /) -> AbstractContextManager[WriteObserver | None]:
        self.__job.begin_writing(total)
        return nullcontext(_WriteProgress(self.__job))


def _progress_message(status: JobStatus, /) -> str:
    if status.phase is JobPhase.SCAN:
        return f'Scanning the source: {status.completed} paths checked'

    return f'Writing files: {status.completed} of {status.total} done'


def job_tools(context: ToolContext, /) -> dict[str, Callable[..., Awaitable[dict[str, Any]]]]:
    '''Return the tools that start and control jobs, using the state and helpers of `context`.'''
    state = context.state

    def check_local_files(name: str) -> None:
        if not state.snapshot.local_files:
            raise ToolError(f'{name} requires mcp.local-files')

    def dat_sources(dats: list[str] | None, db_ids: list[str] | None) -> tuple[DatSource, ...]:
        if dats and db_ids:
            raise ToolError('dats and db_ids cannot be given together')

        sources: list[DatSource] = [DatabaseID(id=db_id) for db_id in db_ids or ()]

        for value in dats or ():
            source = parse_dat_source(value, allow_none=True)

            if not isinstance(source, (DatabaseID, DatSelection)):
                source = context.inputs.local_path(value)

                if not source.exists():
                    raise ToolError(f'No such file or directory: {source}')

            sources.append(source)

        return tuple(sources)

    def start(options: Callable[[], ManageOptions]) -> Job:
        '''Check the options, and start a job with the current configuration.'''
        with state.read_lock():
            check_local_files('manage')
            config = state.snapshot.config

            try:
                checked = options()

                for source in check_options(checked, config=config):
                    if isinstance(source, DatabaseID):
                        # An ID that is not known would otherwise only be found by the job.
                        _database(source.id)
            except (FRITException, OSError, ValueError) as error:
                raise ToolError(str(error)) from error

            configured = DatSelection.DEFAULT in checked.dats or (not checked.dats and config.dats is not None)

            def run(job: Job, executor: Executor | None, cancelled: Callable[[], bool]) -> ManageSummary:
                if configured:
                    state.wait_for_dats(cancelled)

                return run_manage(checked, config=config, frontend=_Frontend(job), executor=executor, cancelled=cancelled, shared=True)

            try:
                return state.start_job(run)
            except FRITException as error:
                raise ToolError(str(error)) from error

    async def manage(
        ctx: Context[Any, Any], source: str, target: str, dats: list[str] | None = None, db_ids: list[str] | None = None, *,
        wait: bool = False, match_hashes: list[str] | None = None, overwrite: Literal['never', 'always', 'mismatch', 'invalid'] = 'never',
        dir_template: str | None = None, dir_mirror: bool = False, dir_dat_mirror: bool = False, dir_dat_name: bool | None = None,
        dir_dat_description: bool = False,
        dir_letter: bool = False, dir_letter_count: int | None = None,
        dir_game_subdir: Literal['never', 'multiple', 'multi-aux', 'always'] = 'multiple', container: str | None = None,
        container_flags: dict[str, str | int | bool] | None = None, copy_containers: Literal['none', 'always', 'valid'] | None = None,
        container_exclude: list[str] | None = None, container_exclude_regex: list[str] | None = None,
        convert: dict[str, str] | None = None, auxiliary_files: list[str] | None = None,
        portable_names: bool = False, reflink: Literal['auto', 'always', 'never'] = 'auto', space_check: bool = True,
        autopatch: bool = True, raw_fallback: bool | None = None,
        filters: DatFilters | None = None, exclude_rom_formats: list[str] | None = None,
        exclude_patch_formats: list[str] | None = None, exclude_container_formats: list[str] | None = None,
        exclude_dat_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Copy the ROMs under the local directory source into an organized collection in the local directory target.

        This starts a job and returns its job_id at once. Call job_status with it to follow the job and to get the
        summary, and job_cancel to stop it. With wait, the call returns when the job ends, and sends progress
        notifications until then. The job continues if a waiting client gives up. Only one job runs at a time.

        Every game in the selected DATs whose files are all found under source, in any mix of loose files, archives, and
        disc images, is written to target under the name of its DAT, with the names given in the DAT. Without DATs, each
        ROM is identified by its format, and written under the name of its platform with the name it has in source.
        source is never changed, and must not overlap with target, which is created if it does not exist.

        dats lists paths of DAT files or directories of them, default for the configured DATs, db:ID for a managed
        database, db:all for all that are available, or only none to use no DATs. db_ids lists IDs of managed databases
        instead. If both are omitted, the configured DATs are used if there are any, and otherwise none. A ROM is written
        for each entry it matches, so databases that overlap, which is most likely with db:all, make several copies.
        match_hashes works as in dat_report.

        overwrite selects the existing files to replace: never replaces none, always replaces every file that is
        written, and mismatch replaces files with a different size or hash. invalid does the same, but only replaces
        archives that cannot be read or do not hold the files of the game, and converted ROMs that cannot be read in
        their format. portable_names replaces the characters that any supported platform cannot store in names, instead
        of only those that target cannot store. space_check stops the job before a file that is larger than the free
        space.

        The arguments that start with dir select the folders between target and the files of a game, and are combined in
        this order. dir_template gives folders separated by /, in which tokens stand for data of the game: {datName} (the
        platform without a DAT), {region}, {language}, {type}, {inputDirname} (the folder in source), {outputBasename},
        {outputName}, {outputExt}, and with a DAT also {datFileName}, {datDescription}, {datVersion}, {datDate}, and
        {category}. Unknown is used for a token without a value. A game with several regions, languages, or categories
        gets a copy for each combination of those in the template. dir_mirror adds the folder that the first file of the
        game has in source, or dir_dat_mirror the one that its DAT has in the directory given in dats; they cannot be used
        together. dir_dat_name adds the name of the DAT or platform, which is the default unless dir_template is given,
        and dir_dat_description the description of the DAT. dir_letter adds the first letter of the name, or the number of
        letters given as dir_letter_count, with # for other characters. dir_game_subdir adds the name of the game never,
        for games with multiple files, or always; multi-aux is like multiple, but counts auxiliary files as well, also for
        archives. MAME disks and whole sets found without a DAT always get this folder.
        dir_dat_mirror and dir_dat_description need a DAT.

        container writes each game to one archive named after the game instead of loose files. It is zip, 7z, or the ID of
        another archive format that FRIT can write several files to. torrentzip and rvzstd stand for ZIP archives of these
        types. container_flags sets creation flags, as listed by container_format_info. An archive in source that holds
        exactly the files of a game is copied unchanged as selected by copy_containers: none, always for all in the right
        format, or valid (the default) for those that also have the right type, such as TorrentZip. Games with a file
        whose name matches a glob in container_exclude, ignoring case, or a regular expression in container_exclude_regex
        are written as loose files. MAME disks are always written beside the archive, in the folder of the game. These
        arguments need container.

        convert maps IDs of ROM formats to those of the formats to convert ROMs in them to, as listed by rom_format_info.
        A ROM is converted for each game that uses all of its files, and otherwise copied, which not_converted counts in
        the summary. The result has the preferred extension of the new format, and is named after the game if the game has
        no other files. It usually does not match the DAT any more.

        auxiliary_files selects the auxiliary files to copy beside the ROM they belong to, such as the DOSC overlay of a
        DOSBox Pure package. They are renamed with the ROM if they have its name. The default is all that are not patches.
        A list replaces it: only none, all, patch for all patches, autopatch for those that can be applied automatically,
        including numbered ones, or extensions. Items that start with + or - change the default, or the items before them.
        Patches that were applied, and files that match a DAT or, without DATs, have a format of their own, are never
        auxiliary files. One is left out with a warning if another file needs its path, or if its ROM is converted.

        reflink selects whether files that are copied without any change, including archives, share their storage with
        those in source until one of them is changed. auto does this if both are on the same filesystem and it supports
        reflinks, and copies the data otherwise. always reports an error for each file for which it is not possible, and
        never always copies the data. Unless it is never, further copies of a game for dir_template share their storage
        with the first one where possible, even if its files are extracted, packed, or converted.

        Patches found beside a ROM are applied to it, unless autopatch is false. raw_fallback also copies unrecognized
        files. If omitted, the raw-fallback configuration key is used with DATs, and it is off without DATs. If several
        formats match a file equally well and the choice matters, the format ID that sorts first is used.

        filters selects the games to copy, with the ROM filtering options of igir (https://igir.io/roms/filtering/) as
        keys. filter_category_regex, no_device, and only_device need a DAT. Regular expressions in filters use Python
        syntax (https://docs.python.org/3/library/re.html), not the JavaScript syntax of igir.
        '''
        def options() -> ManageOptions:
            snapshot = state.snapshot
            root, destination = context.inputs.local_path(source), context.inputs.local_path(target)

            if not root.is_dir():
                raise ToolError(f'Not a directory: {root}')
            if destination.exists() and not destination.is_dir():
                raise ToolError(f'Not a directory: {destination}')

            selected = entry_filter(filters)
            given: DatFilters = filters or {}
            return ManageOptions(
                source=root,
                target=destination,
                dats=dat_sources(dats, db_ids),
                match_hashes=select_match_hashes(match_hashes),
                overwrite=Overwrite(overwrite),
                dir_mirror=dir_mirror,
                dir_dat_mirror=dir_dat_mirror,
                dir_template=dir_template,
                dir_dat_name=dir_dat_name,
                dir_dat_description=dir_dat_description,
                dir_letter=dir_letter,
                dir_letter_count=dir_letter_count,
                dir_game_subdir=GameSubdir(dir_game_subdir),
                container=container,
                container_flags=container_flags or {},
                copy_containers=None if copy_containers is None else CopyContainers(copy_containers),
                container_exclude=tuple(container_exclude or ()),
                container_exclude_regex=tuple(container_exclude_regex or ()),
                convert=convert or {},
                auxiliary_files=None if auxiliary_files is None else tuple(auxiliary_files),
                raw_fallback=raw_fallback,
                autopatch=autopatch,
                portable_names=portable_names,
                reflink=Reflink(reflink),
                space_check=space_check,
                entry_filter=selected,
                dat_only_filters=dat_only_filters(
                    filter_category_regex=given.get('filter_category_regex', ()),
                    no=('device',) if given.get('no_device') else (),
                    only=('device',) if given.get('only_device') else (),
                ),
                exclude_rom_formats=excluded(FORMAT_REGISTRY, exclude_rom_formats, snapshot.default_exclude_rom),
                exclude_patch_formats=context.inputs.patch_exclusions(exclude_patch_formats),
                exclude_container_formats=context.inputs.container_exclusions(exclude_container_formats),
                exclude_dat_formats=excluded(DATABASE_REGISTRY, exclude_dat_formats, snapshot.default_exclude_dat),
            )

        job = await anyio.to_thread.run_sync(start, options)

        if not wait:
            return {'result': job.status.data}

        reported = 0

        while True:
            # The thread is left behind if the client gives up, and ends by itself.
            status = await anyio.to_thread.run_sync(partial(job.wait, _PROGRESS_INTERVAL), abandon_on_cancel=True)

            if status.ended:
                return {'result': status.data}

            progress, total = status.overall

            # MCP requires that the progress increases with each notification.
            if progress > reported:
                reported = progress
                await ctx.report_progress(progress, total, _progress_message(status))

    def find(job_id: str) -> Job:
        try:
            return state.jobs.get(job_id)
        except FRITException as error:
            raise ToolError(str(error)) from error

    async def job_status(job_id: str) -> dict[str, Any]:
        '''Return the state of a job started with manage, and its summary once it has ended.

        state is running, cancelling, cancelled, failed, or done. done means that the job ended by itself, also if some
        files could not be read or written, so check errors and stopped in summary. reason says why the job was cancelled
        or failed: job-cancel, reload when the server reloaded its configuration, shutdown, or an error message. phase is
        scan or write, and completed and total count files in it. total is null during the scan. To complete a job that
        did not finish, call manage again with the same arguments.

        In summary, skipped counts the files of source that were not used by reason, incomplete lists the games with
        missing files, clashes lists the paths that several games needed for different data, and stopped is disk-full,
        cancelled, or worker-lost if the job ended early. Auxiliary files are only counted by auxiliary_written,
        auxiliary_replaced, auxiliary_present, auxiliary_not_attempted, and auxiliary_skipped, and auxiliary_warnings says
        why those in the last one were left out. Only the last job is kept, and jobs are lost when the server
        stops.
        '''
        check_local_files('job_status')
        return {'result': find(job_id).status.data}

    async def job_cancel(job_id: str) -> dict[str, Any]:
        '''Stop a job started with manage, returning at once. Its state is cancelling until it has stopped.

        Nothing has been written if the job is stopped during the scan. Otherwise, the files that are finished are kept,
        the file being written is deleted, and the old files of a game that was being replaced are put back. An archive
        that is being created or a ROM that is being converted is finished first. Call job_status to see when the job has
        stopped, and for the summary. A job that has ended is not changed.
        '''
        check_local_files('job_cancel')
        job = find(job_id)
        job.cancel('job-cancel')
        return {'result': job.status.data}

    return {'manage': manage, 'job_status': job_status, 'job_cancel': job_cancel}


__all__: Final = ('job_tools',)
