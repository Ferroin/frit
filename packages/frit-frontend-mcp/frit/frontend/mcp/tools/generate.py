# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''The tool that generates DATs from ROMs, as a job that outlives the call that starts it.'''

from contextlib import nullcontext
from typing import TYPE_CHECKING, Any, Literal, TypedDict
lazy from functools import partial

from pydantic import ConfigDict, with_config

from frit.frontend._common.generate import GenerateFrontend, GenerateObserver
lazy from frit.core.dat.types import DatabaseMetadata
lazy from frit.core.file.node import ArchiveMemberBase, get_node
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.frontend._common.generate import ArchiveMode, GenerateOptions, ROMForm, check_options, run_generate
lazy from frit.frontend._common.manage import first_format
lazy from frit.frontend._common.match_hashes import select_match_hashes
lazy from mcp.server.mcpserver import Context
lazy from mcp.server.mcpserver.exceptions import ToolError

from ._job import StepProgress
lazy from ._filter import LibretroFilters, entry_filter
lazy from ._job import ScanProgress, job_result, start_job
lazy from .._io import excluded
lazy from .._jobs import JobError, JobPhase

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from concurrent.futures import Executor
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from frit.frontend._common.generate import GenerateSummary
    from frit.frontend._common.scan import ChooseFormat, ScanObserver

    from ._context import ToolContext
    from .._jobs import Job


@with_config(ConfigDict(extra='forbid'))
class DatHeader(TypedDict, total=False):
    '''Values for the header of a DAT.'''

    name: str
    description: str
    version: str
    date: str
    author: str
    homepage: str
    url: str
    comment: str
    category: str


class _Progress(StepProgress, GenerateObserver):
    '''Counts the ROMs hashed, or the DATs written, as the progress of a job, and logs errors.'''
    __slots__ = ()


class _Frontend(GenerateFrontend):
    '''Reports the progress of a run to its job.'''
    __slots__ = ('__job',)

    def __init__(self: Self, job: Job) -> None:
        self.__job = job

    def scanning(self: Self) -> AbstractContextManager[tuple[ChooseFormat, ScanObserver | None]]:
        return nullcontext((first_format, ScanProgress(self.__job)))

    def hashing(self: Self, total: int, /) -> AbstractContextManager[GenerateObserver | None]:
        self.__job.begin(JobPhase.HASH, total)
        return nullcontext(_Progress(self.__job, 'process'))

    def writing(self: Self, total: int, /) -> AbstractContextManager[GenerateObserver | None]:
        self.__job.begin(JobPhase.WRITE, total)
        return nullcontext(_Progress(self.__job, 'write'))


def job_tools(context: ToolContext, /) -> dict[str, Callable[..., Awaitable[dict[str, Any]]]]:
    '''Return the tool that starts jobs, using the state and helpers of `context`.'''
    state = context.state

    def start(options: Callable[[], GenerateOptions]) -> Job:
        '''Check the options, and start a job with the current configuration.'''
        config = state.snapshot.config
        checked = options()
        check_options(checked)

        def run(job: Job, executor: Executor | None, cancelled: Callable[[], bool]) -> GenerateSummary:
            try:
                return run_generate(checked, config=config, frontend=_Frontend(job), executor=executor, cancelled=cancelled, shared=True)
            except OSError as error:
                raise JobError(f'Could not generate the DAT: {error}') from error

        return state.start_job(run)

    async def dat_generate(
        ctx: Context[Any, Any], source: str, output_path: str, dat_format: str = 'fdat', *, wait: bool = False,
        hashes: list[str] | None = None, archives: Literal['contents', 'files'] = 'contents',
        form: Literal['stored', 'canonical'] = 'stored',
        split_by_platform: bool = False, header: DatHeader | None = None,
        include_extensions: list[str] | None = None, exclude_extensions: list[str] | None = None,
        flags: dict[str, str | int | bool] | None = None, strict: bool = False, autopatch: bool = True, raw_fallback: bool = False,
        filters: LibretroFilters | None = None, exclude_rom_formats: list[str] | None = None,
        exclude_patch_formats: list[str] | None = None, exclude_container_formats: list[str] | None = None,
    ) -> dict[str, Any]:
        '''Write a DAT that lists the ROMs in the local directory or archive source.

        This starts a job and returns its job_id at once. Call job_status with it to follow the job and to get the
        summary, and job_cancel to stop it. With wait, the call returns when the job ends, and sends progress
        notifications until then. The job continues if a waiting client gives up. Only one job runs at a time, which
        includes those of manage and dat_fixdat.

        The DAT shows what was in source when it was made, so dat_report and manage can use it to find missing, damaged,
        or renamed files later. It does not show that a ROM is a good dump. Every ROM becomes a game named after its file,
        also in archives. The files of a disc image are listed together, and an arcade set is named after its directory or
        archive. Files are listed as they are stored, including copier headers, but compressed files as the file in them.

        output_path is a new file, or an existing directory in which the file is named after the DAT. An existing file is
        never replaced. With split_by_platform, one DAT is written for each platform, and output_path is a directory, which
        is created if it does not exist. dat_format is fdat, logiqx-xml, which other ROM managers read as well, or
        clrmamepro-txt. flags sets its write flags, as listed by dat_format_info. With strict, the job fails without
        writing anything if the format cannot hold all of the data.

        With files as archives, every archive or compressed file that holds a ROM is listed as the file that it is on disk,
        instead of the ROMs in it. The filters still apply to the ROMs in it. Such a DAT only matches with the arguments that
        match_options in summary gives. source cannot be in an archive then.

        With canonical as form, ROMs are listed without copier and emulator headers, compressed 3DS files as the
        uncompressed ones, and disc images such as CHD, CSO, and RVZ as BIN or ISO files. ROMs without an exact canonical
        form are still listed as stored; stored_instead in summary lists them. The CUE or GDI sheet of a CHD is not known, so
        it is listed without a size and hashes; without_data in summary lists these games. dat_report matches ROMs with a
        header to such a DAT, but manage does not write them. This cannot be combined with files as archives.

        hashes selects the hashes to record, like match_hashes of dat_report. With only crc32, different ROMs with the same
        name, size, and hash are listed as one. header sets values of the header of the DAT. Its name defaults to
        frit-dat-generate- and the time the job was started, and its description to the name. manage uses the name as a
        folder by default, so give the same name each time a DAT is generated again. oxyromon needs a version.

        include_extensions and exclude_extensions select ROMs by the extension of their primary file, such as cue for a disc
        with a CUE sheet. filters selects ROMs by their names before any renaming, with the ROM filtering options of igir
        (https://igir.io/roms/filtering/) as keys. Regular expressions in it use Python syntax. Patches found beside a ROM
        are applied to it, unless autopatch is false; dat_match never does this, and so does not match such games.
        raw_fallback also lists files that no format recognizes, including DATs that were generated in source before. If
        several formats match a file equally well and the choice matters, the format ID that sorts first is used.

        In summary, errors lists files that could not be read, and left_out the games that are not in the DAT, because a
        file of theirs is missing, damaged, or changed. files in it are other files that are not listed for that reason,
        such as the tracks of a disc whose CUE sheet names a missing file. No DAT was written if reports is empty. skipped
        counts the files that are not listed by reason. duplicates lists identical ROMs with the same name, which are only
        listed once, and renamed the games whose name was changed because others with different data have it. patched lists
        games with applied patches, decoded_names files with the name of a compressed file but the hashes of its unpacked
        data, and refused_names games that manage may skip because of the name of a file. match_options gives the
        arguments that dat_report and manage need to match the DAT.
        '''
        def options() -> GenerateOptions:
            snapshot = state.snapshot
            root = context.inputs.local_path(source)

            # The source may also be a directory in an archive, for which get_node() raises an error if there is none.
            if not root.exists() and not isinstance(get_node(root), ArchiveMemberBase):
                raise ToolError(f'No such file or directory: {root}')

            return GenerateOptions(
                source=root,
                output=context.inputs.local_path(output_path),
                dat_format=dat_format,
                flags=flags or {},
                strict=strict,
                hashes=select_match_hashes(hashes),
                archives=ArchiveMode(archives),
                form=ROMForm(form),
                split_by_platform=split_by_platform,
                header=DatabaseMetadata(**(header or {})),
                include_extensions=tuple(include_extensions or ()),
                exclude_extensions=tuple(exclude_extensions or ()),
                entry_filter=entry_filter(filters, LibretroFilters),
                autopatch=autopatch,
                raw_fallback=raw_fallback,
                exclude_rom_formats=excluded(FORMAT_REGISTRY, exclude_rom_formats, snapshot.default_exclude_rom),
                exclude_patch_formats=context.inputs.patch_exclusions(exclude_patch_formats),
                exclude_container_formats=context.inputs.container_exclusions(exclude_container_formats),
            )

        return await job_result(ctx, await start_job(state, 'dat_generate', partial(start, options)), wait=wait)

    return {'dat_generate': dat_generate}


__all__: Final = ('DatHeader', 'job_tools')
