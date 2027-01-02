# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''The tool that copies ROMs into an organized directory, as a job that outlives the call that starts it.'''

from contextlib import nullcontext
from typing import TYPE_CHECKING, Any, Literal
lazy from functools import partial

from frit.frontend._common.manage import ManageFrontend
from frit.frontend._common.write import WriteObserver
lazy from frit.core.dat.registry import DATABASE_REGISTRY
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.frontend._common.archive_output import CopyContainers
lazy from frit.frontend._common.dat_filter import dat_only_filters
lazy from frit.frontend._common.manage import ManageDatError, ManageOptions, check_options, first_format, run_manage
lazy from frit.frontend._common.manage_cache import CachePreload
lazy from frit.frontend._common.match_hashes import select_match_hashes
lazy from frit.frontend._common.output_path import GameSubdir
lazy from frit.frontend._common.selection import HeaderStripMode
lazy from frit.frontend._common.write import Overwrite, Reflink
lazy from mcp.server.mcpserver import Context
lazy from mcp.server.mcpserver.exceptions import ToolError

from ._job import StepProgress
lazy from ._context import _database_collection
lazy from ._filter import DatFilters, entry_filter
lazy from ._job import ScanProgress, check_databases, dat_sources, job_result, start_job, uses_configured_dats
lazy from .._io import excluded
lazy from .._jobs import JobPhase

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from concurrent.futures import Executor
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from frit.core.dat.collection import DatabaseCollection
    from frit.frontend._common.scan import ChooseFormat, ScanObserver
    from frit.frontend._common.write import ManageSummary

    from ._context import ToolContext
    from .._jobs import Job


class _WriteProgress(StepProgress, WriteObserver):
    '''Counts the files finished as the progress of a job, and logs errors.'''
    __slots__ = ()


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
        return nullcontext((first_format, ScanProgress(self.__job)))

    def preloading(self: Self, total: int, /) -> AbstractContextManager[Callable[[], None] | None]:
        self.__job.begin(JobPhase.CACHE, total)
        return nullcontext(self.__job.advance)

    def writing(self: Self, total: int, /) -> AbstractContextManager[WriteObserver | None]:
        self.__job.begin(JobPhase.WRITE, total)
        return nullcontext(_WriteProgress(self.__job, 'write'))


def job_tools(context: ToolContext, /) -> dict[str, Callable[..., Awaitable[dict[str, Any]]]]:
    '''Return the tool that starts jobs, using the state and helpers of `context`.'''
    state = context.state

    def start(options: Callable[[], ManageOptions]) -> Job:
        '''Check the options, and start a job with the current configuration.'''
        config = state.snapshot.config
        checked = options()

        check_databases(check_options(checked, config=config))
        configured = uses_configured_dats(checked.dats, config)

        def run(job: Job, executor: Executor | None, cancelled: Callable[[], bool]) -> ManageSummary:
            if configured:
                state.wait_for_dats(cancelled)

            return run_manage(checked, config=config, frontend=_Frontend(job), executor=executor, cancelled=cancelled, shared=True)

        return state.start_job(run)

    async def manage(
        ctx: Context[Any, Any], source: str, target: str, dats: list[str] | None = None, db_ids: list[str] | None = None, *,
        wait: bool = False, match_hashes: list[str] | None = None, overwrite: Literal['never', 'always', 'mismatch', 'invalid'] = 'never',
        dir_template: str | None = None, dir_mirror: bool = False, dir_dat_mirror: bool = False, dir_dat_name: bool | None = None,
        dir_dat_description: bool = False,
        dir_letter: bool = False, dir_letter_count: int | None = None,
        dir_game_subdir: Literal['never', 'multiple', 'multi-aux', 'always'] = 'multiple', container: str | None = None,
        container_flags: dict[str, str | int | bool] | None = None, copy_containers: Literal['none', 'always', 'valid'] | None = None,
        container_exclude: list[str] | None = None, container_exclude_regex: list[str] | None = None,
        match_headered: bool = True, strip_headers: Literal['always', 'never', 'safe'] = 'safe',
        convert: dict[str, str] | None = None,
        convert_options: dict[str, dict[str, bool | int | str | list[str] | None]] | None = None,
        untrim: bool = True, auxiliary_files: list[str] | None = None,
        portable_names: bool = False, reflink: Literal['auto', 'always', 'never'] = 'auto', space_check: bool = True,
        autopatch: bool = True, raw_fallback: bool | None = None,
        cache_preload: Literal['none', 'reuse', 'full'] | None = None,
        filters: DatFilters | None = None, exclude_rom_formats: list[str] | None = None,
        exclude_patch_formats: list[str] | None = None, exclude_container_formats: list[str] | None = None,
        exclude_dat_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Copy the ROMs under the local directory source into an organized collection in the local directory target.

        This starts a job and returns its job_id at once. Call job_status with it to follow the job and to get the
        summary, and job_cancel to stop it. With wait, the call returns when the job ends, and sends progress
        notifications until then. The job continues if a waiting client gives up. Only one job runs at a time, which
        includes those of dat_generate and dat_fixdat.

        Every game in the selected DATs whose files are all found under source, in any mix of loose files, archives, and
        disc images, is written to target under the name of its DAT, with the names given in the DAT. Without DATs, each
        ROM is identified by its format, and written under the name of its platform with the name it has in source.
        source is never changed, and must not overlap with target, which is created if it does not exist.

        dats lists paths of DAT files or directories of them, default for the configured DATs, db:ID for a managed
        database, db:all for all that are available, or only none to use no DATs. db_ids lists IDs of managed databases
        instead. If both are omitted, the configured DATs are used if there are any, and otherwise none. A ROM is written
        for each entry it matches, so databases that overlap, which is most likely with db:all, make several copies.
        match_hashes and match_headered work as in dat_report. For ROMs matched by headerless data, strip_headers
        controls the bytes written. With safe, only redundant headers are stripped. With always, all headers are
        stripped. With never, all headers are kept.
        The summary counts files_header_stripped and files_header_kept.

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

        convert_options sets options of these conversions, as listed in conversion_options by rom_format_info. Each key is
        the ID of a format in the values of convert, such as sega-dreamcast-chd, or FROM=TO for a single conversion, whose
        options take precedence. Each value maps names of options to values. Options that are omitted use the
        configuration of the plugin that provides the format, or else their default, and those that are null use their
        default whatever is configured.

        A trimmed ROM, which lacks the padding at the end of the dump, is recognized if a DAT lists its full dump. It is
        written as this dump, and ROMs that are not trimmed are preferred. If untrim is false, it is kept trimmed, and
        trimmed ROMs are preferred. Such files only match the DAT in tools that detect trimmed ROMs. files_untrimmed and
        files_kept_trimmed in the summary count these files. A ROM with the footer of Rom Weaver, whose format ID ends with
        -rom-weaver-trimmed, is also restored without a DAT. files_unverified counts the files that no DAT confirms.
        Converting to such a format trims ROMs and adds the footer, whatever untrim is. A ROM that cannot be trimmed, such as
        one without padding, is copied, and not_converted counts it.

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

        cache_preload controls whether to skip, reuse, or fully scan written ROMs for the cache.
        When omitted it uses cache.rom.preload.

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

            by_target: dict[str, dict[str, Any]] = {}
            by_rule: dict[tuple[str, str], dict[str, Any]] = {}

            for scope, values in (convert_options or {}).items():
                origin, pair, result = scope.rpartition('=')

                if pair:
                    by_rule[origin, result] = values
                else:
                    by_target[result] = values

            selected = entry_filter(filters)
            given: DatFilters = filters or {}
            return ManageOptions(
                source=root,
                target=destination,
                dats=dat_sources(context, dats, db_ids),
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
                convert_options=by_target,
                convert_rule_options=by_rule,
                untrim=untrim,
                match_headered=match_headered,
                strip_headers=HeaderStripMode(strip_headers),
                auxiliary_files=None if auxiliary_files is None else tuple(auxiliary_files),
                raw_fallback=raw_fallback,
                cache_preload=None if cache_preload is None else CachePreload(cache_preload),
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

        return await job_result(ctx, await start_job(state, 'manage', partial(start, options)), wait=wait)

    return {'manage': manage}


__all__: Final = ('job_tools',)
