# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''DAT generation command for frit.'''

import logging

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
lazy import sys

import rich_click as click

lazy from rich.progress import MofNCompleteColumn

from frit.frontend._common.dat_filter import KINDS
from frit.frontend._common.generate import ArchiveMode, GenerateFrontend, GenerateObserver, ROMForm
lazy from frit.core.dat.types import DatabaseMetadata
lazy from frit.core.dat.write import DATWriteLossError
lazy from frit.frontend._common.generate import GenerateOptions, GenerateUsageError, run_generate
lazy from frit.frontend._common.rom_cache import close_rom_caches

from .util import DAT_ID_TYPE, STRICT_OPTION, WRITE_FLAGS_OPTION, dat_filter_options
from .._paths import ArchivePath
from ..container.util import EXCLUDE_CONTAINER_FORMATS
from ..patch.util import EXCLUDE_PATCH_FORMATS
from ..rom.util import EXCLUDE_ROM_FORMATS
from ..util import autopatch_option, hash_selection_option, progress_option, raw_fallback_option
lazy from .util import log_losses, write_options
lazy from .._report import scan_display
lazy from ..util import CLIError, ExitStatus, emit_output, get_config, get_executor, make_progress, processing_status, show_progress

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from contextlib import AbstractContextManager
    from typing import Final, Self

    from frit.core.dat.filter import EntryFilter
    from frit.frontend._common.scan import ChooseFormat, ScanObserver

_LOGGER: Final = logging.getLogger(__name__)


class _Display(GenerateObserver):
    '''Logs the errors of a phase, and calls `advance` for each item that is finished.'''
    __slots__ = ('__advance',)

    def __init__(self: Self, advance: Callable[[], None] = lambda: None) -> None:
        self.__advance = advance

    def advance(self: Self) -> None:
        self.__advance()

    def error(self: Self, path: Path, error: str, /) -> None:
        _LOGGER.error(f'Failed to process {path}: {error}')


@contextmanager
def _phase(description: str, total: int, /) -> Iterator[GenerateObserver]:
    '''Show the progress of a phase on stderr.'''
    stderr = sys.stderr

    if not show_progress(stderr):
        with processing_status(description):
            yield _Display()
        return

    with make_progress(stderr, MofNCompleteColumn()) as display:
        task = display.add_task(description, total=total)
        display.refresh()
        yield _Display(lambda: display.update(task, advance=1, refresh=True))


class _Frontend(GenerateFrontend):
    '''Shows the progress of a run on stderr, logs its warnings, and prompts for formats.'''
    __slots__ = ()

    def scanning(self: Self) -> AbstractContextManager[tuple[ChooseFormat, ScanObserver | None]]:
        return scan_display('Scanning paths', 'Scanning paths')

    def hashing(self: Self, total: int, /) -> AbstractContextManager[GenerateObserver]:
        return _phase('Hashing ROMs', total)

    def writing(self: Self, total: int, /) -> AbstractContextManager[GenerateObserver]:
        return _phase('Writing DATs', total)


def _split_list(ctx: click.Context, param: click.Parameter, value: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(item.strip() for text in value for item in text.split(',') if item.strip())


@click.command()
@progress_option()
@click.option(
    '--dat-format', 'dat_format', type=DAT_ID_TYPE, default='fdat', show_default=True, metavar='FORMAT',
    help='DAT format to write. Use `logiqx-xml` for a DAT that other ROM managers read as well. The format is never guessed from OUTPUT.',
)
@hash_selection_option(
    'hashes', 'record for each file',
    'With only `crc32`, different ROMs with the same name, size and hash are listed as one.',
)
@click.option(
    '--archives', type=click.Choice(tuple(mode.value for mode in ArchiveMode), case_sensitive=False), default=ArchiveMode.CONTENTS.value,
    show_default=True,
    help='List the ROMs in archives and compressed files (`contents`), or each archive and compressed file that holds a ROM as the file that '
         'it is on disk (`files`). Such a DAT only matches with the options that the summary gives under `match_options`.',
)
@click.option(
    '--form', type=click.Choice(tuple(form.value for form in ROMForm), case_sensitive=False), default=ROMForm.STORED.value, show_default=True,
    help='List ROMs as they are stored (`stored`), or without copier and emulator headers, with 3DS files uncompressed, and with disc '
         'images as BIN or ISO files (`canonical`). ROMs without an exact canonical form are still listed as stored. `frit manage` does not write '
         'ROMs with a header for such a DAT.',
)
@click.option(
    '--split-by-platform', is_flag=True, default=False,
    help='Write one DAT for each platform, to the directory OUTPUT, with the platform added to its name and description.',
)
@click.option(
    '--name', metavar='TEXT',
    help='Name of the DAT, which defaults to `frit-dat-generate-` and the time the command was started. `frit manage` uses it as the name of a '
         'folder by default, so give the same name each time a DAT is generated again.',
)
@click.option('--description', metavar='TEXT', help='Description of the DAT. Defaults to its name.')
@click.option('--version', metavar='TEXT', help='Version of the DAT.')
@click.option('--date', metavar='TEXT', help='Date of the DAT.')
@click.option('--author', metavar='TEXT', help='Author of the DAT.')
@click.option('--homepage', metavar='TEXT', help='Homepage of the DAT.')
@click.option('--url', metavar='TEXT', help='URL of the DAT.')
@click.option('--comment', metavar='TEXT', help='Comment on the DAT.')
@click.option('--category', metavar='TEXT', help='Category of the DAT.')
@click.option(
    '--include-extensions', multiple=True, metavar='EXT[,...]', callback=_split_list,
    help='Only list ROMs whose primary file has one of these extensions, such as `cue` for a disc in CUE/BIN format. The extension of a '
         'compressed file is that of the file in it. Case and the leading dot do not matter. May be given more than once.',
)
@click.option(
    '--exclude-extensions', multiple=True, metavar='EXT[,...]', callback=_split_list,
    help='Leave out ROMs whose primary file has one of these extensions, with all of their files. May be given more than once.',
)
@WRITE_FLAGS_OPTION
@STRICT_OPTION
@autopatch_option()
@raw_fallback_option('This is off by default. With it, every file is listed, including DATs that were generated in SOURCE before.')
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@dat_filter_options(category=False, kinds=tuple(kind for kind in KINDS if kind != 'device'), subject='ROMs')
@click.argument('SOURCE', type=ArchivePath(exists=True, readable=True, allow_dash=False, path_type=Path))
@click.argument('OUTPUT', type=click.Path(allow_dash=False, path_type=Path), required=False)
@click.pass_context
def generate(
    ctx: click.Context,
    source: Path,
    output: Path | None,
    dat_format: str,
    hashes: tuple[str, ...],
    archives: str,
    form: str,
    split_by_platform: bool,
    name: str | None,
    description: str | None,
    version: str | None,
    date: str | None,
    author: str | None,
    homepage: str | None,
    url: str | None,
    comment: str | None,
    category: str | None,
    include_extensions: tuple[str, ...],
    exclude_extensions: tuple[str, ...],
    flags: tuple[str, ...],
    strict: bool,
    autopatch: bool,
    raw_fallback: bool | None,
    exclude_rom_formats: tuple[str, ...],
    exclude_patch_formats: tuple[str, ...],
    exclude_container_formats: tuple[str, ...],
    entry_filter: EntryFilter | None,
) -> None:
    '''Write a DAT that lists the ROMs in SOURCE, a directory or an archive.

       Every ROM becomes a game of its own, named after its file, or after
       its folder or archive if it is a set such as an arcade game. ROMs in
       archives are listed one by one, unless `--archives files` is given.
       Each file is listed as it is stored, including any copier header, but
       a compressed file such as `game.nes.gz` is listed as the file in it. Files that no format
       recognizes are counted, but not listed.

       The DAT is written to OUTPUT, or to a file named after the DAT if
       OUTPUT is an existing directory or not given. An existing file is
       never replaced.

       The DAT shows what was in SOURCE when it was made, so it can find
       later damage, missing files, and changes. It does not show that a ROM
       was good to begin with. For that, use a DAT from a group that
       verifies dumps. `frit dat match` and `frit manage` accept the DAT
       with the options listed under `match_options` in the output.

       Identical ROMs with the same name are listed once. Different ROMs
       with the same name are all renamed: those in the same folder to their
       full file name, and others by adding the name of their folder, as in
       `game - folder`. If a game has only one file, that file gets the same
       addition.

       Checksums recorded by archives are verified. If any file of a game
       cannot be read, is damaged, or changes during the run, the whole
       game is left out. So are the tracks of a disc whose CUE sheet or
       other descriptor cannot be loaded.

       Large solid 7z archives take long, as each file in them is unpacked
       from the start of the archive.

       When several formats match a ROM equally well and the choice matters,
       the command asks which one to use, as `frit manage` does. The ROM
       filtering options apply to the name of a ROM before it is renamed.

       The command prints a summary that starts with what is missing. It
       exits with status 15 if a DAT was written, but games were left out or
       files could not be read, and with status 3 if there was nothing to
       list.

       For a list of supported DAT formats, run `frit dat format list`.'''
    options = GenerateOptions(
        source=source,
        output=output,
        dat_format=dat_format,
        flags=write_options(dat_format, flags, param_hint='--dat-format')[1],
        strict=strict,
        hashes=hashes,
        archives=ArchiveMode(archives.lower()),
        form=ROMForm(form.lower()),
        split_by_platform=split_by_platform,
        header=DatabaseMetadata(
            name=name or None, description=description or None, version=version, date=date, author=author, homepage=homepage, url=url,
            comment=comment, category=category,
        ),
        include_extensions=include_extensions,
        exclude_extensions=exclude_extensions,
        entry_filter=entry_filter,
        autopatch=autopatch,
        raw_fallback=bool(raw_fallback),
        exclude_rom_formats=exclude_rom_formats,
        exclude_patch_formats=exclude_patch_formats,
        exclude_container_formats=exclude_container_formats,
        option_name=lambda field: f'--{field.replace("_", "-")}',
    )

    try:
        summary = run_generate(options, config=get_config(), frontend=_Frontend(), executor=get_executor())
    except GenerateUsageError as error:
        _LOGGER.error(str(error))
        ctx.exit(ExitStatus.BAD_ARGUMENTS)
    except DATWriteLossError as error:
        log_losses((error.report,))
        _LOGGER.error(f'{error}; no DAT was written')
        ctx.exit(ExitStatus.NOT_SUPPORTED)
    except FileExistsError as error:
        raise CLIError(f'Output already exists: {error.filename}') from error
    except OSError as error:
        raise CLIError(f'Could not generate the DAT: {error}') from error
    finally:
        close_rom_caches()

    for game in summary.left_out:
        _LOGGER.error(f'Left out {game.name} ({game.path}): {game.reason}')

    log_losses(summary.reports)
    emit_output(summary.data)

    if summary.stopped is not None:
        ctx.exit(ExitStatus.BAD_ARGUMENTS)
    if not summary.reports:
        _LOGGER.error('There was nothing to list, so no DAT was written')
        ctx.exit(ExitStatus.AUTODETECTION_FAILED)
    if summary.incomplete:
        ctx.exit(ExitStatus.PARTIAL_FAILURE)
