# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Command of frit CLI that copies ROMs into an organized directory.'''

import logging

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
lazy import sys

import rich_click as click

lazy from rich.progress import MofNCompleteColumn

from frit.frontend._common.archive_output import CopyContainers, archive_aliases
from frit.frontend._common.manage import MAX_LETTER_COUNT, ManageFrontend
from frit.frontend._common.output_path import GameSubdir
from frit.frontend._common.selection import HeaderStripMode
from frit.frontend._common.write import Overwrite, Reflink, WriteObserver
lazy from frit.core.file.container import REGISTRY
lazy from frit.core.file.node import WritableArchive
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.types.format import CompoundFormat
lazy from frit.frontend._common.archive_output import archive_class
lazy from frit.frontend._common.manage import ManageDatError, ManageOptions, ManageUsageError, run_manage
lazy from frit.frontend._common.manage_cache import CachePreload
lazy from frit.frontend._common.rom_cache import close_rom_caches

from .container.util import EXCLUDE_CONTAINER_FORMATS
from .dat.util import DATABASE_OPTION, EXCLUDE_DAT_FORMATS, DatPathType, dat_filter_options
from .format_id import FormatIDType
from .patch.util import EXCLUDE_PATCH_FORMATS
from .rom.util import EXCLUDE_ROM_FORMATS, ROM_ID_TYPE
from .util import (
    ExitStatus,
    autopatch_option,
    emit_output,
    get_config,
    get_executor,
    make_progress,
    match_hashes_option,
    parse_flags,
    processing_status,
    progress_option,
    raw_fallback_option,
    show_progress,
)
lazy from ._databases import database_collection, get_database
lazy from ._report import scan_display
lazy from .dat.util import dat_load_progress

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from contextlib import AbstractContextManager
    from typing import Any, Final, Self

    from click.shell_completion import CompletionItem

    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.filter import EntryFilter
    from frit.core.file.node import CreateFlagValue
    from frit.core.rom.convert import ConversionOptionValue
    from frit.frontend._common.dat_source import DatabaseID, DatSource
    from frit.frontend._common.scan import ChooseFormat, ScanObserver

_LOGGER: Final = logging.getLogger(__name__)


class _ArchiveFormatType(FormatIDType):
    '''Accepts the formats of archives that several files can be written to, and the names that stand for one with some flags.'''
    __slots__ = ()

    def __init__(self: Self) -> None:
        super().__init__(lambda: REGISTRY, 'container')

    @property
    def choices(self: Self) -> tuple[str, ...]:
        writable = (choice for choice in super().choices if issubclass(REGISTRY[choice], WritableArchive))
        return tuple(sorted((*writable, *archive_aliases())))


class _ConversionType(click.ParamType):
    '''Accepts the ID or alias of a ROM format and that of the format to convert it to, separated by `=`.'''
    __slots__ = ()

    name = 'conversion'

    def convert(self: Self, value: Any, param: click.Parameter | None, ctx: click.Context | None) -> tuple[str, str]:
        source, separator, target = str(value).partition('=')

        if not separator:
            self.fail(f'{value!r} is not of the form FROM=TO', param, ctx)

        return ROM_ID_TYPE.convert(source, param, ctx), ROM_ID_TYPE.convert(target, param, ctx)

    def shell_complete(self: Self, ctx: click.Context, param: click.Parameter, incomplete: str) -> list[CompletionItem]:
        source, separator, target = incomplete.partition('=')
        prefix = f'{source}=' if separator else ''
        suffix = '' if separator else '='
        choices = (choice for choice in ROM_ID_TYPE.choices if choice.lower().startswith((target if separator else source).lower()))
        return click.Choice(tuple(f'{prefix}{choice}{suffix}' for choice in choices)).shell_complete(ctx, param, '')


def _conversions(ctx: click.Context, param: click.Parameter, values: tuple[tuple[str, str], ...]) -> Mapping[str, str]:
    '''Collect the formats to convert, each of which can only be converted to one format.'''
    conversions: dict[str, str] = {}

    for source, target in ((FORMAT_REGISTRY.resolve(name) for name in pair) for pair in values):
        if conversions.setdefault(source, target) != target:
            raise click.BadParameter(f'{source} is given with more than one format to convert it to', ctx, param)

    return conversions


def _conversion_options(
    convert: Mapping[str, str], values: tuple[str, ...],
) -> tuple[Mapping[str, Mapping[str, ConversionOptionValue]], Mapping[tuple[str, str], Mapping[str, ConversionOptionValue]]]:
    '''Parse conversion options, and return those given for a format to convert to, and those for a pair of formats.'''
    hint = '--convert-option'
    grouped: dict[tuple[str | None, str], list[str]] = {}

    for value in values:
        scope, separator, item = value.partition(':')

        if not separator:
            raise click.BadParameter(f'{value!r} is not of the form TARGET:NAME[=VALUE]', param_hint=hint)

        source, pair, target = scope.rpartition('=')

        try:
            source_id = FORMAT_REGISTRY.resolve(ROM_ID_TYPE.convert(source, None, None)) if pair else None
            target_id = FORMAT_REGISTRY.resolve(ROM_ID_TYPE.convert(target, None, None))
        except click.BadParameter as error:
            raise click.BadParameter(error.message, param_hint=hint) from error

        if target_id not in convert.values() if source_id is None else convert.get(source_id) != target_id:
            raise click.BadParameter(f'{scope} does not match any conversion given with --convert', param_hint=hint)

        grouped.setdefault((source_id, target_id), []).append(item)

    by_target: dict[str, Mapping[str, ConversionOptionValue]] = {}
    by_rule: dict[tuple[str, str], Mapping[str, ConversionOptionValue]] = {}

    for (source_id, target_id), items in grouped.items():
        fmt = FORMAT_REGISTRY[target_id]
        converter = None if isinstance(fmt, CompoundFormat) else fmt.META.converter

        if converter is None or (source_id is not None and source_id not in converter.formats):
            origin = '' if source_id is None else f'from {source_id} '
            raise click.BadParameter(f'Conversion {origin}to {target_id} is not supported', param_hint=hint)

        options = parse_flags(converter.options, items, f'conversion to {target_id}', option=hint)

        if source_id is None:
            by_target[target_id] = options
        else:
            by_rule[source_id, target_id] = options

    return by_target, by_rule


def _auxiliary_files(ctx: click.Context, param: click.Parameter, value: str | None) -> tuple[str, ...] | None:
    '''Split a list of auxiliary files, keeping empty items, which are errors that are reported later.'''
    return None if value is None else tuple(item.strip() for item in value.split(','))


def _container_flags(container: str | None, values: tuple[str, ...]) -> Mapping[str, CreateFlagValue]:
    '''Parse the creation flags of archives. Without a format, which is an error reported later, they are only named.'''
    if container is None:
        return dict.fromkeys(values, True)

    return parse_flags(archive_class(container).META.create_flags, values, f'{container} containers', option='--container-flag')


class _WriteDisplay(WriteObserver):
    '''Logs the errors of writing files, and calls `advance` for each file that is finished.'''
    __slots__ = ('__advance',)

    def __init__(self: Self, advance: Callable[[], None] = lambda: None) -> None:
        self.__advance = advance

    def advance(self: Self) -> None:
        self.__advance()

    def error(self: Self, path: Path, error: str, /) -> None:
        _LOGGER.error(f'Failed to write {path}: {error}')


class _Frontend(ManageFrontend):
    '''Shows the progress of a run on stderr, logs its warnings, and prompts for formats.'''
    __slots__ = ()

    def load_database(self: Self, db_id: str, /) -> DatabaseCollection:
        return database_collection(get_database(db_id), label=f'Parsing {db_id} database')

    def loading(self: Self) -> AbstractContextManager[Callable[[int, int], None] | None]:
        return dat_load_progress()

    def scanning(self: Self) -> AbstractContextManager[tuple[ChooseFormat, ScanObserver | None]]:
        return scan_display('Scanning paths', 'Scanning paths')

    @contextmanager
    def writing(self: Self, total: int, /) -> Iterator[WriteObserver | None]:
        stderr = sys.stderr

        if not show_progress(stderr):
            with processing_status('Writing files'):
                yield _WriteDisplay()
            return

        with make_progress(stderr, MofNCompleteColumn()) as display:
            task = display.add_task('Writing files', total=total)
            display.refresh()
            yield _WriteDisplay(lambda: display.update(task, advance=1, refresh=True))

    @contextmanager
    def preloading(self: Self, total: int, /) -> Iterator[Callable[[], None] | None]:
        stderr = sys.stderr
        if not show_progress(stderr):
            with processing_status('Pre-loading ROM cache'):
                yield None
            return

        with make_progress(stderr, MofNCompleteColumn()) as display:
            task = display.add_task('Pre-loading ROM cache', total=total)
            display.refresh()
            yield lambda: display.update(task, advance=1, refresh=True)


@click.command()
@progress_option()
@click.option(
    '--cache-preload', type=click.Choice(('none', 'reuse', 'full'), case_sensitive=False),
    help='Skip ROM cache pre-loading, reuse known results, or scan new outputs in full. Defaults to cache.rom.preload.',
)
@click.option(
    '--dat', 'dats', multiple=True, default=(), type=DatPathType(allow_none=True), metavar='PATH|default|db:ID|db:all|none',
    help='DAT file or directory of DAT files to identify ROMs with, `default` for the configured `dats` path, `db:ID` for a database '
         'that FRIT manages, `db:all` for all available ones, or `none` to identify ROMs by their formats instead. May be given more '
         'than once, in order of precedence. Defaults to `default` if a `dats` path is configured, and to `none` otherwise.',
)
@DATABASE_OPTION
@click.option(
    '--match-headered/--no-match-headered', default=True, show_default=True,
    help='Try matching header-stripped data when no database matches the intact data.',
)
@match_hashes_option()
@click.option(
    '--overwrite', type=click.Choice(tuple(mode.value for mode in Overwrite), case_sensitive=False), default=Overwrite.NEVER.value,
    show_default=True,
    help='Which existing files in TARGET to replace: `never` replaces none, `always` replaces every file that is written, and '
         '`mismatch` replaces files with a different size or hash than the file to write. `invalid` does the same, but only replaces '
         'archives that cannot be read or do not hold the files of the game, and converted ROMs that cannot be read in their format.',
)
@click.option(
    '--dir-template', metavar='TEMPLATE',
    help='Write games to these folders in TARGET, separated by `/`, in which tokens such as `{region}` stand for data of the game. A game '
         'with several values for a token is written once for each of them.',
)
@click.option(
    '--dir-mirror', is_flag=True,
    help='Write games to the folder in TARGET that their first file has in SOURCE. Cannot be used with `--dir-dat-mirror`.',
)
@click.option(
    '--dir-dat-mirror', is_flag=True,
    help='Write games to the folder that their DAT has in the directory given with `--dat`. Games of databases get no such folder.',
)
@click.option(
    '--dir-dat-name/--no-dir-dat-name', 'dir_dat_name', default=None,
    help='Write games to a folder named after their DAT, or their platform if no DAT is used. This is the default unless '
         '`--dir-template` is given.',
)
@click.option(
    '--dir-dat-description', is_flag=True, help='Write games to a folder named after the description of their DAT, if it has one.',
)
@click.option(
    '--dir-letter', is_flag=True, help='Write games to a folder named after the first letter of their name, or `#` for other characters.',
)
@click.option(
    '--dir-letter-count', type=click.IntRange(1, MAX_LETTER_COUNT), metavar='COUNT',
    help='Number of letters in the name of the folder that `--dir-letter` adds. Defaults to 1.',
)
@click.option(
    '--dir-game-subdir', type=click.Choice(tuple(mode.value for mode in GameSubdir), case_sensitive=False),
    default=GameSubdir.MULTIPLE.value, show_default=True,
    help='Which games to write to a folder named after the game: `never` for none, `multiple` for those with several files, '
         '`multi-aux` for the same, but counting auxiliary files as well, also for archives, and `always` for all. MAME disks, and whole '
         'sets found without a DAT, always get this folder.',
)
@click.option(
    '--container', type=_ArchiveFormatType(), metavar='FORMAT',
    help='Write each game to an archive in this format, named after the game: `zip`, `7z`, or another archive format that FRIT can write. '
         '`torrentzip` and `rvzstd` stand for ZIP archives of these types. MAME disks are written beside the archive.',
)
@click.option(
    '--container-flag', '--container-flags', 'container_flags', multiple=True, metavar='NAME[=VALUE]',
    help='Set a creation flag of the format given with `--container`. May be given multiple times. '
         'Run `frit container format info FORMAT` to list supported flags.',
)
@click.option(
    '--copy-containers', type=click.Choice(tuple(mode.value for mode in CopyContainers), case_sensitive=False),
    help='Which archives in SOURCE to copy if they hold exactly the files of a game, instead of creating them again: `none`, `always` for '
         'all in the right format, or `valid`, which is the default, for those that also have the right type, such as TorrentZip.',
)
@click.option(
    '--container-exclude', multiple=True, metavar='GLOB',
    help='Write games as loose files if the name of any of their files matches this glob, ignoring case. May be given multiple times.',
)
@click.option(
    '--container-exclude-regex', multiple=True, metavar='PATTERN',
    help='Write games as loose files if the name of any of their files matches this regular expression. May be given multiple times.',
)
@click.option(
    '--convert', type=_ConversionType(), multiple=True, metavar='FROM=TO', callback=_conversions,
    help='Convert ROMs in the format FROM to the format TO, both given by ID. May be given once for each format to convert. Converted '
         'files usually do not match the DAT any more. Run `frit rom format info TO` to list the formats that can be converted. Formats '
         'whose ID ends with `-rom-weaver-trimmed`, or `-rwt` for short, such as `gba-rwt`, trim ROMs, whose files then only match '
         'the DAT in tools that detect this.',
)
@click.option(
    '--convert-option', 'convert_option', multiple=True, metavar='TARGET:NAME[=VALUE]',
    help='Set an option of the conversions given with `--convert`. TARGET is the format converted to, or FROM=TO for a single conversion, '
         'which takes precedence. Lists are separated by commas. May be given multiple times. Run `frit rom format info TO` to list '
         'supported options.',
)
@click.option(
    '--strip-headers', type=click.Choice(tuple(mode.value for mode in HeaderStripMode), case_sensitive=False),
    default=HeaderStripMode.SAFE.value, show_default=True,
    help='Strip headers of ROMs matched by headerless data. Safe strips only formats with redundant headers.',
)
@click.option(
    '--untrim/--no-untrim', 'untrim', default=True, show_default=True,
    help='Write trimmed ROMs that match a DAT by their full dump as this dump, and prefer ROMs that are not trimmed. `--no-untrim` '
         'keeps them trimmed instead, and prefers trimmed ROMs. Such files only match the DAT in tools that detect trimmed ROMs. Also '
         'applies to ROMs with the footer of Rom Weaver, for which no DAT is needed.',
)
@click.option(
    '--auxiliary-files', default=None, metavar='[+|-]EXT|GROUP[,...]', callback=_auxiliary_files,
    help='Comma-separated list of the auxiliary files to copy with their ROM, by extension or group: `none`, `all`, `patch` for all '
         'patches, or `autopatch` for those that can be applied automatically, including numbered ones. Defaults to all that are not '
         'patches. Prefix items with + to add them to the default, or with - to remove them; write `--auxiliary-files=-.ext` if the '
         'first item starts with -. Patches that were applied are never copied.',
)
@click.option(
    '--portable-names/--no-portable-names', 'portable_names', default=False, show_default=True,
    help='Replace the characters that any supported platform cannot store in names, instead of only those that TARGET cannot store.',
)
@click.option(
    '--reflink', type=click.Choice(tuple(mode.value for mode in Reflink), case_sensitive=False), default=Reflink.AUTO.value,
    show_default=True,
    help='Whether to copy unchanged files as reflinks, which share their storage with the file in SOURCE until one of them is changed: '
         '`auto` copies the data where the filesystem does not support this, `always` reports an error instead, and `never` always copies '
         'the data.',
)
@click.option(
    '--space-check/--no-space-check', 'space_check', default=True, show_default=True,
    help='Stop before writing a file that is larger than the free space. Turn this off for filesystems that report it wrongly.',
)
@autopatch_option()
@raw_fallback_option('With a DAT, this defaults to the raw-fallback configuration key, and without one, it is off.')
@EXCLUDE_ROM_FORMATS
@EXCLUDE_PATCH_FORMATS
@EXCLUDE_CONTAINER_FORMATS
@EXCLUDE_DAT_FORMATS
@dat_filter_options(report_dat_only=True)
@click.argument('SOURCE', type=click.Path(exists=True, file_okay=False, readable=True, allow_dash=False, path_type=Path))
@click.argument('TARGET', type=click.Path(file_okay=False, allow_dash=False, path_type=Path))
@click.pass_context
def manage(
    ctx: click.Context,
    source: Path,
    target: Path,
    dats: tuple[DatSource, ...],
    db_ids: tuple[DatabaseID, ...],
    match_hashes: tuple[str, ...],
    overwrite: str,
    dir_template: str | None,
    dir_mirror: bool,
    dir_dat_mirror: bool,
    dir_dat_name: bool | None,
    dir_dat_description: bool,
    dir_letter: bool,
    dir_letter_count: int | None,
    dir_game_subdir: str,
    container: str | None,
    container_flags: tuple[str, ...],
    copy_containers: str | None,
    container_exclude: tuple[str, ...],
    container_exclude_regex: tuple[str, ...],
    convert: Mapping[str, str],
    convert_option: tuple[str, ...],
    untrim: bool,
    match_headered: bool,
    strip_headers: str,
    auxiliary_files: tuple[str, ...] | None,
    portable_names: bool,
    reflink: str,
    space_check: bool,
    autopatch: bool,
    raw_fallback: bool | None,
    cache_preload: str | None,
    exclude_rom_formats: tuple[str, ...],
    exclude_patch_formats: tuple[str, ...],
    exclude_container_formats: tuple[str, ...],
    exclude_dat_formats: tuple[str, ...],
    entry_filter: EntryFilter | None,
    dat_only_filters: tuple[str, ...],
) -> None:
    '''Copy the ROMs under SOURCE into an organized collection in TARGET.

       Every game in the selected DATs whose files are all found under
       SOURCE, in any mix of loose files, archives, and disc images, is
       written to TARGET under the name of its DAT, with the names given in
       the DAT. A game with several files gets a folder of its own. Files
       that match nothing, or that belong to an incomplete game, are
       counted, but not copied. SOURCE is never changed, and must not
       overlap with TARGET, which is created if it does not exist.

       Without `--dat` and `--db`, the DATs at the configured `dats` path
       are used. If there is no such path, or with `--dat none`, each ROM
       is identified by its format instead, and written under the name of
       its platform with the name it has in SOURCE. Give `--dat` to get the
       same behavior whatever the configuration is. `--db` takes the same
       IDs as `db:ID`, and cannot be combined with `--dat`. A ROM is
       written for each entry it matches, so databases that overlap, which
       is most likely with `db:all`, can make several copies of it.

       The options that start with `--dir` select the folders between
       TARGET and the files of a game. Except for `--dir-template`, they
       have the names of the options of igir. They are combined in this
       order: the template, the mirrored folder, the name of the DAT or
       platform, the description of the DAT, the letters, and the name of
       the game. `--dir-dat-mirror` and `--dir-dat-description` need a DAT.

       The tokens for `--dir-template` are those of igir: `{datName}`,
       `{region}`, `{language}`, `{type}`, `{inputDirname}`,
       `{outputBasename}`, `{outputName}`, and `{outputExt}`, and with a
       DAT also `{datFileName}`, `{datDescription}`, `{datVersion}`,
       `{datDate}`, and `{category}`. `Unknown` is used for a token without a
       value. A game with several regions, languages, or categories gets a
       copy for each combination of those in the template. Unless
       `--reflink never` is given, the copies share their storage where the
       filesystem supports it.

       With `--container`, each game is written to a single archive
       instead, and the files in it have the names that they would
       otherwise have in the folder of the game. An archive under SOURCE
       that already holds exactly these files is copied unchanged if
       `--copy-containers` allows it. The other options that start with
       `--container`, and `--copy-containers`, need `--container`.

       With `--convert`, a ROM in the given format is converted for each
       game that uses all of its files, and written instead of them. If a
       game uses only some of them, they are copied, and the summary counts
       the ROM. The result has the preferred extension of the new format. It
       is named after the game if the game has no other files, and
       otherwise after the file in the DAT.

       A trimmed ROM, which lacks the padding at the end of the dump, is
       recognized if a DAT lists its full dump. The padding is restored
       unless `--no-untrim` is given, and the summary counts the files for
       both cases. A ROM that Rom Weaver trimmed and added its footer to is
       also restored without a DAT, and counted as `files_unverified`. To
       convert or compress a full dump, it is first written to a temporary
       file in TARGET. Converting to a format whose ID ends with
       `-rom-weaver-trimmed`, or `-rwt` for short, trims ROMs and adds the
       footer, whatever `--untrim` is. A ROM that cannot be trimmed is
       copied, and counted as not converted.

       Auxiliary files, such as the DOSC overlay of a DOSBox Pure package,
       are copied beside the ROM that they belong to, and renamed with it if
       they have its name. This does not apply to files that match a DAT or,
       without DATs, have a format of their own. Patches are only copied if
       `--auxiliary-files` selects them, and they were not applied. An
       auxiliary file is left out with a logged warning if any other file
       needs its path, or if its ROM is converted.

       Files that are copied without any change, including archives, share
       their storage with those in SOURCE if both are on the same
       filesystem and it supports reflinks, such as Btrfs, XFS, APFS, and
       ReFS. Changing or deleting one of the two never affects the other.
       `--reflink` controls this.

       The whole source is scanned before anything is written. If two
       games need the same path for different data, the first is written,
       and the other is skipped with a logged warning. Existing files
       are kept unless `--overwrite` says otherwise, so running the same
       command again only adds what is missing.

       Patches found beside a ROM are applied to it, and only the patched
       data is then matched and written. When several formats match a ROM
       equally well and the choice matters, the command asks which one to
       use, as `frit dat report` does.

       The ROM filtering options select the games to copy, as the options
       of the same names of igir do; see https://igir.io/roms/filtering/.
       `--filter-category-regex`, `--no-device`, and `--only-device` need a
       DAT.

       The command prints a summary of the games and files written, the
       files skipped by reason, the incomplete games, and all clashes and
       errors. It exits with status 15 if some files could not be read or
       written, or if the run ended early, such as when the disk is full.'''
    convert_options, convert_rule_options = _conversion_options(convert, convert_option)
    options = ManageOptions(
        source=source,
        target=target,
        dats=dats or db_ids,
        match_hashes=match_hashes,
        overwrite=Overwrite(overwrite.lower()),
        dir_mirror=dir_mirror,
        dir_dat_mirror=dir_dat_mirror,
        dir_template=dir_template,
        dir_dat_name=dir_dat_name,
        dir_dat_description=dir_dat_description,
        dir_letter=dir_letter,
        dir_letter_count=dir_letter_count,
        dir_game_subdir=GameSubdir(dir_game_subdir.lower()),
        container=container,
        container_flags=_container_flags(container, container_flags),
        copy_containers=None if copy_containers is None else CopyContainers(copy_containers.lower()),
        container_exclude=container_exclude,
        container_exclude_regex=container_exclude_regex,
        convert=convert,
        convert_options=convert_options,
        convert_rule_options=convert_rule_options,
        untrim=untrim,
        match_headered=match_headered,
        strip_headers=HeaderStripMode(strip_headers.lower()),
        auxiliary_files=auxiliary_files,
        raw_fallback=raw_fallback,
        cache_preload=None if cache_preload is None else CachePreload(cache_preload.lower()),
        autopatch=autopatch,
        portable_names=portable_names,
        reflink=Reflink(reflink.lower()),
        space_check=space_check,
        entry_filter=entry_filter,
        dat_only_filters=dat_only_filters,
        option_name=lambda name: f'--{name.replace("_", "-")}',
        exclude_rom_formats=exclude_rom_formats,
        exclude_patch_formats=exclude_patch_formats,
        exclude_container_formats=exclude_container_formats,
        exclude_dat_formats=exclude_dat_formats,
    )

    try:
        if dats and db_ids:
            raise ManageUsageError('--dat and --db cannot be used together')

        summary = run_manage(options, config=get_config(), frontend=_Frontend(), executor=get_executor())
    except ManageUsageError as error:
        _LOGGER.error(str(error))
        ctx.exit(ExitStatus.BAD_ARGUMENTS)
    except ManageDatError as error:
        _LOGGER.error(str(error))
        ctx.exit(ExitStatus.BAD_DAT)
    finally:
        close_rom_caches()

    emit_output(summary.data)

    if summary.errors or summary.stopped is not None:
        ctx.exit(ExitStatus.PARTIAL_FAILURE)
