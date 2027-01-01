# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Selection of the games to copy from a directory of ROMs, shared by the frontends.

   select_with_dats() selects the entries of DATs that the ROMs under a
   directory complete, and select_by_detection() selects every ROM that
   FRIT recognizes. Both return a SelectionResult, which says where the
   data of each file of each game comes from without holding any of the
   data, so that the later steps do not depend on how a game was found.

   detect_roms() does the part of select_by_detection() that finds the
   ROMs, for callers that need the ROMs themselves. collect_records()
   matches all data against DATs without selecting any games, to find out
   what is missing.'''

import logging

from dataclasses import dataclass, field, replace
from enum import StrEnum, unique
from typing import TYPE_CHECKING, Protocol, cast
lazy import os
lazy import re

lazy from collections import defaultdict
lazy from functools import cache, partial
lazy from pathlib import Path, PurePath, PurePosixPath
lazy from stat import S_ISREG

from frit.core.dat.types import FILE_HASHES
from frit.core.rom.base import ViewDerivation
from frit.core.types.exceptions import FRITException, InvalidPath
lazy from frit.core.dat.assembly import SHEET_EXTENSIONS, GameAssembler, match_records, record_refusal
lazy from frit.core.dat.base import SourceChanged
lazy from frit.core.dat.filter import FieldPattern
lazy from frit.core.dat.flags import entry_type
lazy from frit.core.dat.intl import entry_languages, entry_regions
lazy from frit.core.dat.match import MatchKind, MatchSubject
lazy from frit.core.dat.types import DatabaseEntry, ItemKind
lazy from frit.core.file.node import (
    Archive,
    ArchiveMemberBase,
    ArchiveMemberFile,
    CompressedFile,
    DirectoryBase,
    get_node,
    join_archive_member,
    join_sibling,
)
lazy from frit.core.file.patch import autopatch_candidates
lazy from frit.core.registry import CONTAINER_REGISTRY, FORMAT_REGISTRY
lazy from frit.core.rom.base import AuxiliaryRole, ROMViewRole
lazy from frit.core.rom.cartridge.rom_weaver import RomWeaverROM, untrimmed_format
lazy from frit.core.rom.hash import verify_recorded_hashes
lazy from frit.core.rom.helpers.playlist import PlaylistROM
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from frit.core.util import file_size, path_fingerprint, record_path_dependency, track_path_dependencies

from .auxiliary import AuxiliaryFilter
lazy from .dat_load import DatLoadError, worker_collection
lazy from .output_path import path_key
lazy from .path_template import PathToken
lazy from .scan import SCAN_BATCH_SIZE, ScanFailure, ScanResult, cached_scan, describe_error, directory_contains, load_rom, run_scan, scan_path

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
    from concurrent.futures import Executor
    from typing import Final, Self

    from frit.core.dat.assembly import AssembledGame, MatchRecord
    from frit.core.dat.base import FileDatabase
    from frit.core.dat.collection import DatabaseCollection, FilteredMatches
    from frit.core.dat.filter import EntryFilter
    from frit.core.dat.types import DatabaseMetadata, EntryItem
    from frit.core.rom.base import ROM, AuxiliaryFile, ROMView
    from frit.core.util import PathDependency

    from .dat_load import DatSources
    from .rom_cache import CachedROM
    from .scan import ChooseFormat, ScanObserver, ScanOptions, ScanReport, ScanRequest

_LOGGER: Final = logging.getLogger(__name__)

ACCEPTED_DERIVATIONS: Final = frozenset({
    ViewDerivation.PATCHED, ViewDerivation.EXTRACTED, ViewDerivation.DECOMPRESSED, ViewDerivation.PADDING_RESTORED,
    ViewDerivation.HEADER_REMOVED,
})
'''The ways in which data may differ from the stored files and still supply a file of a DAT, as described for GameAssembler.'''

#: Extensions of the sheets that may hold the names of the other files of the disc. The files of a CCD sheet are found by its name.
_NAMING_SHEETS: Final = frozenset({'.cue', '.gdi', '.mds', '.toc'})

#: The ID of the format of files that no other format recognizes.
RAW_FORMAT: Final = 'unknown-raw'

#: What each raw sector of a data track of a CD starts with, according to ECMA-130.
_SECTOR_SYNC: Final = b'\0' + b'\xff' * 10 + b'\0'


class DatChanged(FRITException):
    '''Raised when a DAT changed while ROMs were matched against it, so that the matches may no longer agree.

       `path` is the path of the DAT, or of another file it is read from.'''
    __slots__ = ('path',)

    def __init__(self: Self, path: Path, /) -> None:
        super().__init__(path)
        self.path = path

    def __str__(self: Self) -> str:
        return f'{self.path} changed during the scan'


@unique
class SkipReason(StrEnum):
    '''Why a file is not used for any game, in the order in which they apply if there are several.

       `CLASH` and `FIXED_NAME` are only found when the paths of the
       selected games are planned, so a SelectionResult never holds them.'''
    CLASH = 'clash'
    FIXED_NAME = 'fixed-name'
    DUPLICATE = 'duplicate'
    FILTERED = 'filtered'
    INCOMPLETE = 'incomplete'
    UNSUPPORTED = 'unsupported'
    PATCHED = 'patched'
    UNMATCHED = 'unmatched'
    PLAYLIST = 'playlist'
    UNRECOGNIZED = 'unrecognized'


@unique
class HeaderStripMode(StrEnum):
    '''When to strip a header from a source matched by its headerless data.'''
    ALWAYS = 'always'
    NEVER = 'never'
    SAFE = 'safe'


@unique
class HeaderResult(StrEnum):
    '''How a source matched by its headerless data was written.'''
    STRIPPED = 'stripped'
    KEPT = 'kept'


@unique
class TrimResult(StrEnum):
    '''What is done with a trimmed ROM: it is written as a full dump, or kept as it is.

       The full dump is `UNVERIFIED` if it was made from the footer of the
       ROM, and no DAT confirmed it.'''
    UNTRIMMED = 'untrimmed'
    UNVERIFIED = 'unverified'
    KEPT = 'kept'


@unique
class GameKind(StrEnum):
    '''What a SelectedGame is made of.

       An `ITEMS` game is put together from the files a DAT lists, and an
       `IMAGE` game is a disc image or other ROM that is copied whole for an
       entry of a DAT. `ROM` and `SET` games are ROMs detected without a
       DAT, where a `SET` consists of all files of a directory or archive.'''
    ITEMS = 'items'
    IMAGE = 'image'
    ROM = 'rom'
    SET = 'set'


@dataclass(frozen=True, slots=True, kw_only=True)
class SourceRef:
    '''How to read the data of one file again.

       If `part` is None, the data is that of the file at `path`, which may
       be a member of an archive, without any change. Otherwise, it is the
       part of that name of the ROM loaded from `path` in the format with
       the ID `format`, with `patches` applied in order. `contained` is True
       if the data has to be read from an archive or a compressed file, so
       it is False for a separate file on disk of a ROM loaded from one.

       `fingerprints` holds the files that were read to load the ROM, with
       their state at that time, as for
       frit.core.util.path_dependencies_unchanged(). `rom_path` is the path
       that the ROM was loaded from, which the ROM cache knows its hashes
       by, or None if there is no ROM.'''
    path: Path
    format: str
    patches: tuple[Path, ...] = ()
    part: str | None = None
    contained: bool = False
    fingerprints: tuple[PathDependency, ...] = ()
    rom_path: Path | None = field(default=None, compare=False)
    match_level: int | None = field(default=None, compare=False)
    patch_formats: tuple[str, ...] = field(default=(), compare=False)
    rom_paths: tuple[Path, ...] = field(default=(), compare=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class SelectedFile:
    '''A file of a SelectedGame.

       `name` is the name that the DAT or the source gives the file, which
       may include folders separated by `/`. `sources` lists the sources
       that all hold its data, with the one to use first. `matched` holds
       the names of the hashes that matched, and is empty without a DAT.
       `digests` maps the names of the hashes that are known for the data
       of the file itself to their values, so it is empty for MAME disks
       and the files of an `IMAGE` game.

       For the files of an `IMAGE` game, `ending` is what follows the name
       of the game if the file is named after it, and None if the file has
       to keep its own name because another file may refer to it. `fixed`
       is True for the files of any game that would no longer be found if
       their names were changed, and `unmovable` for those that no copy
       is found of, as another file, such as a sheet, gives them by a path
       that is absolute or goes through a folder that is not copied. `disk`
       is True for MAME disks, and `header_only` if only the SHA-1 in the
       header of the disk was compared.

       A file with the ID of a format in `convert` stands for a whole ROM
       that is converted to that format, which may give several files.
       `name` is then that of its primary file, `originals` holds the files
       that it is written instead of, and the only item of `sources` refers
       to the file that the ROM is loaded from. `size` is 0 and `digests` is
       empty, as neither is known before the conversion, and `disk` is
       False, as a converted disk is handled like any other file.

       `trim_result` is only set if the file comes from a trimmed ROM. If it
       is `UNTRIMMED` or `UNVERIFIED`, the part of the source holds the full
       dump, also for a ROM that is converted, whose format in `convert` is
       then its own if it only has to be compressed again. The source of a
       conversion has no part if the converter takes the full dump from the
       ROM by itself. If it is `KEPT`, `size` is that of the trimmed ROM,
       and `digests` is empty, as the hashes that matched are those of the
       full dump.'''
    name: str
    size: int
    sources: tuple[SourceRef, ...]
    matched: frozenset[str] = frozenset()
    digests: frozendict[str, str] = frozendict()
    ending: str | None = None
    fixed: bool = False
    unmovable: bool = False
    disk: bool = False
    header_only: bool = False
    convert: str | None = None
    originals: tuple[SelectedFile, ...] = ()
    trim_result: TrimResult | None = None
    header_result: HeaderResult | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SelectedAuxiliary:
    '''An auxiliary file to copy beside the files of a SelectedGame.

       `rel_dir` is the folder it is in, relative to that of the ROM it
       belongs to. `source_name` is its name there. If `matches_rom_stem` is
       True, this is the name of the ROM followed by `extension`, so it has
       to be renamed with the ROM. `owner_file_index` is the position of the
       first file of an `ITEMS` game that the ROM supplies, and None for any
       other game, which consists of a single ROM.'''
    source: SourceRef
    size: int
    rel_dir: PurePosixPath
    source_name: str
    matches_rom_stem: bool
    extension: str
    owner_file_index: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SelectedGame:
    '''A game to copy.

       `group` is the name of its DAT, or its platform without a DAT.
       `paths` lists the files that the preferred sources of its files are
       read from, including patches, which are not skipped if the game is
       copied.

       `description` is that of the DAT, if it has one. `dat_folder` is the
       folder of the DAT, relative to the directory it was found in, and
       `source_folder` that of the preferred source of its first file, or
       of its directory or archive if it is a `SET`, relative to the
       directory that was scanned. Both are separated by `/`, do not
       include archives, and are empty for the directory itself.

       `token_values` holds the values of the tokens of a PathTemplate that
       come from the DAT or the name of the game, if they were asked for.
       Those without a value are left out.

       `not_converted` lists the primary files of the ROMs that are in a
       format to convert, but that are copied because the game does not use
       all of their files. A game that consists of a single converted ROM
       is an `IMAGE`, however it was found.

       `auxiliary_files` lists the auxiliary files to copy with the game,
       and `auxiliary_skipped_paths` those that were selected, but cannot be
       copied, for the reasons in `auxiliary_warnings`. None of them are in
       `paths`, as they are only used if the game is copied.'''
    group: str
    name: str
    kind: GameKind
    files: tuple[SelectedFile, ...]
    paths: tuple[Path, ...] = ()
    description: str | None = None
    dat_folder: str = ''
    source_folder: str = ''
    token_values: frozendict[PathToken, tuple[str, ...]] = frozendict()
    not_converted: tuple[Path, ...] = ()
    auxiliary_files: tuple[SelectedAuxiliary, ...] = ()
    auxiliary_skipped_paths: tuple[Path, ...] = ()
    auxiliary_warnings: tuple[str, ...] = ()


type FindArchive = Callable[[SelectedGame], tuple[Path | None, ...] | None]
'''A function that finds an archive to copy for a game, as described for select_with_dats().'''


@dataclass(frozen=True, slots=True, kw_only=True)
class UnselectedGame:
    '''An entry of a DAT that some files match, but that is not complete.

       `missing` names the required files that nothing matches. It is empty
       if they all match, but some only in disc images that lack others.'''
    group: str
    name: str
    missing: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class SelectionResult:
    '''The games found in a directory, in order, and everything in it that is not used.

       `skipped` maps the reasons that apply, in the order of SkipReason, to
       the sorted paths of the files skipped for them. Each file is listed
       once. The auxiliary files of the games are included, as they are only
       used once it is known that their game can be copied. `errors` holds
       the paths that could not be scanned.'''
    games: tuple[SelectedGame, ...]
    skipped: frozendict[SkipReason, tuple[Path, ...]]
    incomplete: tuple[UnselectedGame, ...] = ()
    errors: tuple[ScanFailure, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class _FoundAuxiliary:
    '''An auxiliary file of a ROM that may be copied.

       `contained` is True for the member of an archive, whose state is then
       the only item of `fingerprints`. `anchor_dir` is the directory that
       the file has to be in, which is that of the ROM, or that of its
       archive if only the ROM is in one. The other fields are those of
       SelectedAuxiliary.'''
    path: Path
    role: AuxiliaryRole
    size: int
    contained: bool
    fingerprints: tuple[PathDependency, ...]
    anchor_dir: Path
    source_name: str
    matches_rom_stem: bool
    extension: str


type _AuxiliarySkip = tuple[Path | None, str]
'''The path of an auxiliary file that cannot be copied, or None if it is not known, and a message with the reason.'''


@dataclass(frozen=True, slots=True, kw_only=True)
class _LoadedROM:
    '''A ROM loaded by a scan, with the paths of its files and the state of the files that were read.

       `auxiliaries` and `auxiliary_skips` hold the auxiliary files that the
       filter selects.'''
    rom: ROM
    paths: tuple[Path, ...]
    fingerprints: tuple[PathDependency, ...]
    match_level: int | None = None
    auxiliaries: tuple[_FoundAuxiliary, ...] = ()
    auxiliary_skips: tuple[_AuxiliarySkip, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class FoundView:
    '''One of the ROM.match_views of a ROM, without its data.

       `path` is the path of the file that the view presents, which may be
       that of a compressed file whose decompressed data it presents, or
       None if it does not present a file.'''
    name: str
    role: ROMViewRole
    derivations: frozenset[ViewDerivation]
    size: int
    part: str | None
    path: Path | None


@dataclass(frozen=True, slots=True, kw_only=True)
class FoundCanonicalData:
    '''The ROM.canonical_data of a ROM, without its data.

       `files` holds the position of the view that presents each file among
       the views of the ROM, and what follows the name of the ROM in the
       name of the file. `sheets` is that of the CanonicalData.'''
    files: tuple[tuple[int, str], ...]
    sheets: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class FoundROM:
    '''What a scan returns for a ROM, which can be sent between processes.

       `path` is the path the ROM was loaded from, and `source` its primary
       path, which identifies it. `location` is the path of the directory
       or archive that holds a whole set, and `source` for any other ROM.
       `paths` lists all of its files, and `files` describes them if the
       ROM may be copied whole. `archived` is True if these files are
       members of an archive. `parts` maps the parts that present the data
       of a compressed file to the path of that file. `reference` refers to
       the file at `path`. `records` and `filtered` hold the matches with
       the entries that pass the filter, and with those that do not.
       `auxiliaries` and `auxiliary_skips` are those of the _LoadedROM.

       `file_name` is the name of the primary file without the extension of
       its compression, or that of the directory or archive that holds a
       whole set. `extension` is its extension in lowercase, which is empty
       for a directory. `views` describes the ROM.match_views, `canonical`
       the ROM.canonical_data, and
       `raw_sectors` is True if the only file of the ROM is a track of a CD
       with the headers of its sectors.

       `container` is the archive or compressed file on disk that holds all
       files of the ROM, or None if there is no such file, and `volumes`
       lists the other files of a split archive. `container_formats` holds
       the IDs of all container formats that accept any of the files on disk
       that the ROM was loaded from. `full_size` is the size of the full dump
       of a ROM that ends with the footer of Rom Weaver, which is its `data`
       part, and None for any other ROM. `untrimmable` holds the names of the
       parts with a full dump that cannot be trimmed, which is only checked
       for ROMs that are to be converted to a format of Rom Weaver.

       The fields from `file_name` on are only set by detect_roms() with
       `tie_key`, and those about containers only with `containers`, except
       for `full_size` and `untrimmable`, which are always set.'''
    path: Path
    source: Path
    location: Path
    paths: tuple[Path, ...]
    reference: SourceRef
    group: str
    name: str
    kind: GameKind
    archived: bool = False
    files: tuple[SelectedFile, ...] = ()
    parts: frozendict[str, Path] = frozendict()
    records: tuple[MatchRecord, ...] = ()
    filtered: tuple[MatchRecord, ...] = ()
    auxiliaries: tuple[_FoundAuxiliary, ...] = ()
    auxiliary_skips: tuple[_AuxiliarySkip, ...] = ()
    file_name: str = ''
    extension: str = ''
    views: tuple[FoundView, ...] = ()
    canonical: FoundCanonicalData | None = None
    raw_sectors: bool = False
    container: Path | None = None
    volumes: tuple[Path, ...] = ()
    container_formats: frozenset[str] = frozenset()
    full_size: int | None = None
    untrimmable: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True, kw_only=True)
class _SkippedFile:
    '''What a scan returns for a file that is not a ROM to select or match.'''
    path: Path
    reason: SkipReason


type _Item = FoundROM | _SkippedFile


@dataclass(frozen=True, slots=True, kw_only=True)
class DetectedROMs:
    '''What detect_roms() finds in a directory or archive.

       `roms` is sorted by the paths of the primary files, and lists each ROM
       once. `skipped` maps the paths of the files that are no ROMs to the
       reason, and `errors` holds the paths that could not be scanned. None of
       these include the other files of the ROMs.'''
    roms: tuple[FoundROM, ...]
    skipped: frozendict[Path, SkipReason]
    errors: tuple[ScanFailure, ...] = ()


def disk_folders(root: Path, /) -> Callable[[Path], str]:
    '''Return a function that returns the folder of a path below the directory `root`, relative to it and separated by `/`.

       For the member of an archive, this is the folder of the archive. The
       result is empty for paths that are directly in `root`, or not below
       it. The function remembers which paths are directories, so it should
       not be kept for long.'''
    @cache
    def existing(folder: Path) -> Path:
        '''Return `folder`, or the closest folder above it that is on disk, relative to `root`.'''
        if folder == folder.parent:
            return folder

        parent = existing(folder.parent)
        return folder if parent == folder.parent and (root / folder).is_dir() else parent

    def relative(path: Path, /) -> str:
        if not path.is_relative_to(root):
            return ''

        folder = Path(os.path.normpath(path.relative_to(root))).parent
        found = Path() if '..' in folder.parts else existing(folder)
        return '' if found == Path() else found.as_posix()

    return relative


def _set_root(rom: ROM) -> Path:
    '''Return the path of the directory or archive that holds a whole set.

       A format may also accept a directory that only wraps the one with the
       files, which is the one returned.'''
    primary = rom.primary_path
    node = get_node(primary, skip_container_formats=rom.skip_container_formats)

    if isinstance(node, Archive):
        return primary
    if isinstance(node, DirectoryBase):
        parents = {view.path.parent for view in rom.match_views if view.path is not None}
        return Path(os.path.commonpath(parents)) if parents else primary

    return primary.parent


def _set_members(rom: ROM) -> tuple[tuple[Path, ROMView], ...]:
    '''Return the files of a whole set, with a path for each even if it cannot be opened by one.'''
    root = _set_root(rom)
    return tuple((join_archive_member(root, view.name) if view.path is None else view.path, view) for view in rom.match_views)


def _find_auxiliary(item: AuxiliaryFile, rom: ROM, name: str) -> _FoundAuxiliary:
    '''Describe an auxiliary file of a ROM with the given name. Raises OSError, FRITException, or ValueError if it cannot be copied.'''
    skip = rom.skip_container_formats
    rom_node = get_node(rom.primary_path, skip_container_formats=skip)
    archive = (
        rom_node.path if isinstance(rom_node, Archive) else rom_node.archive.path if isinstance(rom_node, ArchiveMemberBase) else None
    )
    path, state = item.path, path_fingerprint(item.path)

    if contained := state is None or state[0] != path:
        node = get_node(path, skip_container_formats=skip)

        if not isinstance(node, ArchiveMemberBase):
            # This fails with the reason why there is no file.
            path.stat()
        if not isinstance(node, ArchiveMemberFile) or node.member_path not in node.archive.file_members:
            raise ValueError('It is not a regular file')

        fingerprint = (node.archive.path, path_fingerprint(node.archive.path))
        size = _stored_size(path, skip)
    else:
        assert state is not None

        if not S_ISREG(state[3]):
            raise ValueError('It is not a regular file')

        fingerprint, size = (path, state), state[4]

    if archive is not None and not contained:
        anchor = archive.parent
    else:
        anchor = _set_root(rom) if rom.whole_set else rom.primary_path.parent

    return _FoundAuxiliary(
        path=path, role=item.role, size=size, contained=contained, fingerprints=(fingerprint,), anchor_dir=anchor, source_name=path.name,
        matches_rom_stem=path.stem.casefold() == name.casefold(), extension=path.suffix,
    )


def _find_auxiliaries(rom: ROM, aux_filter: AuxiliaryFilter) -> tuple[tuple[_FoundAuxiliary, ...], tuple[_AuxiliarySkip, ...]]:
    '''Return the auxiliary files of a ROM that a filter selects, and those of them that cannot be copied.

       Files that the filter does not select are left out, so they are
       handled like any other file that is not part of the ROM.'''
    if aux_filter.is_none:
        return (), ()

    try:
        items = tuple(filter(aux_filter.matches, rom.auxiliary_files))
        name = rom_name(rom) if items else ''
    except Exception as error:
        # Formats, including those from plugins, may raise any error, which must not affect the ROM itself.
        return (), ((None, f'The auxiliary files of {rom.primary_path} are not copied: {describe_error(rom.primary_path, error)}'),)

    found, skipped = [], []

    for item in items:
        try:
            found.append(_find_auxiliary(item, rom, name))
        except Exception as error:
            # As for scan_path(), the archive may be damaged.
            skipped.append((item.path, f'Skipping the auxiliary file {item.path}: {describe_error(item.path, error)}'))

    return tuple(found), tuple(skipped)


def _load(
    path: Path, formats: tuple[type[ROM], ...], options: ScanOptions, chosen: str | None, aux_filter: AuxiliaryFilter,
) -> _LoadedROM:
    '''Load a ROM as load_rom() does, recording the state of its files before their data is used.

       The auxiliary files that `aux_filter` selects are recorded on their
       own, so that a change to one of them does not affect the ROM, even if
       the format read it to load the ROM.'''
    with track_path_dependencies() as dependencies:
        rom = load_rom(path, formats, options, chosen=chosen)
        paths = tuple(dict.fromkeys(file for file, _ in _set_members(rom))) if rom.whole_set else (rom.primary_path, *rom.secondary_paths)

        for file in paths:
            record_path_dependency(file)

    # Directories are left out, as files that have nothing to do with the ROM may be added to them.
    states = {(state[0], state) for _, state in dependencies if state is not None and S_ISREG(state[3])}
    auxiliaries, skips = _find_auxiliaries(rom, aux_filter)
    separate = {item.path for item in auxiliaries}.difference(paths)
    return _LoadedROM(
        rom=rom, paths=paths, fingerprints=tuple(sorted(state for state in states if state[0] not in separate)), auxiliaries=auxiliaries,
        auxiliary_skips=skips,
    )


def _token_values(
    tokens: Collection[PathToken], entry: DatabaseEntry, metadata: DatabaseMetadata | None = None, file_name: str | None = None,
) -> frozendict[PathToken, tuple[str, ...]]:
    '''Return the values that an entry, and the metadata and file name of its DAT, give for `tokens`, which are only determined for these.'''
    found: dict[PathToken, Iterable[str | None]] = {}

    for token in tokens:
        match token:
            case PathToken.REGION:
                found[token] = entry_regions(entry)
            case PathToken.LANGUAGE:
                found[token] = entry_languages(entry)
            case PathToken.TYPE:
                found[token] = (entry_type(entry).value,)
            case PathToken.CATEGORY:
                found[token] = FieldPattern(field='category', pattern=re.compile('')).values(entry)
            case PathToken.DAT_FILE_NAME:
                found[token] = (file_name,)
            case PathToken.DAT_DESCRIPTION if metadata is not None:
                found[token] = (metadata.description,)
            case PathToken.DAT_VERSION if metadata is not None:
                found[token] = (metadata.version,)
            case PathToken.DAT_DATE if metadata is not None:
                found[token] = (metadata.date,)

    present = {token: tuple(value for value in values if value and value.strip()) for token, values in found.items()}
    return frozendict({token: values for token, values in present.items() if values})


def strip_extension(name: str, extensions: Iterable[str]) -> str:
    '''Remove the longest of the given extensions that a file name has, or its last one if it has none of them.'''
    found = max((extension for extension in extensions if name.lower().endswith(extension.lower())), key=len, default='')
    return name[:-len(found)] if 0 < len(found) < len(name) else PurePath(name).stem


def _has_extension(name: str, extensions: Collection[str]) -> bool:
    '''Return whether the name of a file, which may include folders, has one of the given lowercase extensions.'''
    return PurePath(name).suffix.lower() in extensions


def keep_referenced_names(files: tuple[SelectedFile, ...], /) -> tuple[SelectedFile, ...]:
    '''Mark the files of a DAT entry that have to keep their names, as a sheet among them holds these names.'''
    if not any(file.convert is None and _has_extension(file.name, _NAMING_SHEETS) for file in files):
        return files

    return tuple(
        replace(file, fixed=file.convert is None and not (file.disk or _has_extension(file.name, SHEET_EXTENSIONS))) for file in files
    )


def _stored_size(path: Path, skip_container_formats: frozenset[str]) -> int:
    '''Return the size of a file on disk, or of a member of an archive, without reading it if the archive records it.'''
    node = get_node(path, skip_container_formats=skip_container_formats)

    if not isinstance(node, ArchiveMemberFile):
        return path.stat().st_size

    size = node.recorded_size()

    if size is None:
        with node.open('r') as stream:
            size = file_size(stream)

    return size


def _set_files(rom: ROM, reference: SourceRef, archived: bool) -> tuple[SelectedFile, ...]:
    '''Describe the files of a whole set, named by their paths in the set.'''
    root = _set_root(rom)
    prefix = ''

    if root != rom.primary_path and root.is_relative_to(rom.primary_path):
        prefix = ''.join(f'{part}/' for part in root.relative_to(rom.primary_path).parts)

    return tuple(
        SelectedFile(name=view.name.removeprefix(prefix), size=view.data.size, fixed=True, sources=(SourceRef(
            path=rom.path if view.path is None else view.path, part=view.part if view.path is None else None,
            format=reference.format, contained=reference.contained if view.path is None else archived, fingerprints=reference.fingerprints,
            rom_path=rom.path, match_level=reference.match_level, rom_paths=reference.rom_paths,
        ),))
        for _, view in _set_members(rom)
    )


def _rom_files(rom: ROM, paths: tuple[Path, ...], reference: SourceRef, archived: bool) -> tuple[SelectedFile, ...]:
    '''Describe the files of a ROM that is not a whole set.

       Names are relative to the closest directory that holds all of the
       files. The data of the primary file is decompressed and has the
       patches applied. The other files are always copied unchanged, as the
       primary file may refer to them by their names.'''
    unmovable = rom.unmovable_paths
    parents = tuple(Path(os.path.abspath(path.parent)) for path in paths)
    # Files that cannot be moved may be on another drive of Windows, and are not copied anyway.
    root = Path(os.path.commonpath([parent for path, parent in zip(paths, parents, strict=True) if path not in unmovable]))
    renamable = rom.renamable_files
    files = []

    for path, parent in zip(paths, parents, strict=True):
        name = path.name
        ending = renamable.get(path)
        part = None

        if path == rom.path:
            node = get_node(path, skip_container_formats=rom.skip_container_formats)

            if isinstance(node, CompressedFile):
                name, part = node.file_name, 'raw'
                ending = None if ending is None else PurePath(name).suffix
            if reference.patches:
                part = 'patched'

        if len(paths) == 1:
            ending = name.removeprefix(strip_extension(name, rom.META.file_extensions))

        source = SourceRef(
            path=path, part=part, format=reference.format, patches=() if part is None else reference.patches,
            contained=archived if part is None else reference.contained, fingerprints=reference.fingerprints, rom_path=rom.path,
            match_level=reference.match_level, patch_formats=() if part is None else reference.patch_formats,
            rom_paths=reference.rom_paths,
        )
        files.append(SelectedFile(
            name=name if path in unmovable else '/'.join((*parent.relative_to(root).parts, name)),
            size=_stored_size(path, rom.skip_container_formats) if part is None else rom[part].size,
            sources=(source,),
            ending=ending,
            fixed=ending is None,
            unmovable=path in unmovable,
        ))

    return tuple(files)


def _set_name(rom: ROM) -> str:
    '''Return the name of the directory or archive that holds a whole set, without the extension of an archive.'''
    root = _set_root(rom)
    node = get_node(root, skip_container_formats=rom.skip_container_formats)
    name = os.path.basename(os.path.abspath(root))
    return strip_extension(name, node.META.file_extensions) if isinstance(node, Archive) else name


def _rom_name(rom: ROM) -> str:
    '''Return the name of the primary file of a ROM without its extension, which includes the number of a part of a split image.'''
    primary = rom.primary_path
    node = get_node(primary, skip_container_formats=rom.skip_container_formats)
    renamable = rom.renamable_files

    if len(renamable) > 1 and primary in renamable and not isinstance(node, CompressedFile):
        return primary.name.removesuffix(renamable[primary])

    return strip_extension(node.file_name, rom.META.file_extensions)


def rom_name(rom: ROM, /) -> str:
    '''Return the name of a ROM without its extension, as used to name files made from it.'''
    return _set_name(rom) if rom.whole_set else _rom_name(rom)


def _extensions(format_id: str, /) -> frozenset[str]:
    '''Return the extensions of a ROM format.'''
    return cast('type[ROM]', FORMAT_REGISTRY[format_id]).META.file_extensions


def _converted_file(name: str, rom: FoundROM, originals: tuple[SelectedFile, ...], target: str, part: str | None = None) -> SelectedFile:
    '''Return the file that stands for a ROM that is converted to the format `target`, given its name without the extension.

       `part` is the part with the full dump if this is converted instead of
       the trimmed ROM itself. It is not used if the converter takes the full
       dump from a ROM with the footer of Rom Weaver by itself.'''
    fmt = cast('type[ROM]', FORMAT_REGISTRY[target])
    ending = FORMAT_REGISTRY.output_extension(fmt)
    header = next((file for file in originals if file.header_result is not None), None)
    header_result = None if header is None else header.header_result
    if header is not None and header_result is HeaderResult.STRIPPED:
        part = header.sources[0].part
    trim_result = next((file.trim_result for file in originals if file.trim_result is not None), None)

    if rom.full_size is not None:
        if issubclass(fmt, RomWeaverROM):
            trim_result = TrimResult.KEPT
        else:
            trim_result = TrimResult.UNVERIFIED if trim_result in (None, TrimResult.UNVERIFIED) else TrimResult.UNTRIMMED

        converter = fmt.META.converter
        part = None if converter is not None and rom.reference.format in converter.formats else part or 'data'
    elif trim_result is not None and issubclass(fmt, RomWeaverROM):
        # The full dump is only made to trim it again, with a footer.
        trim_result = TrimResult.KEPT

    return SelectedFile(
        name=f'{name}{ending}',
        size=0,
        sources=(rom.reference if part is None else replace(rom.reference, part=part),),
        matched=frozenset(found for file in originals for found in file.matched),
        ending=ending,
        header_only=any(file.header_only for file in originals),
        convert=target,
        originals=originals,
        trim_result=trim_result,
        header_result=header_result,
    )


def _trimming_format(format_id: str | None) -> type[RomWeaverROM] | None:
    '''Return the format with an ID if it is one of those that Rom Weaver trims ROMs to, or None.'''
    fmt = None if format_id is None else FORMAT_REGISTRY[format_id]
    return fmt if isinstance(fmt, type) and issubclass(fmt, RomWeaverROM) else None


def _is_kept_format(format_id: str, convert: Mapping[str, str]) -> bool:
    '''Whether ROMs of a format are to be converted without their footer, but keep it and thus their format.'''
    return format_id not in convert and convert.get(untrimmed_format(format_id), format_id) != format_id


def _is_untrimmed(format_id: str, convert: Mapping[str, str], untrim: bool) -> bool:
    '''Whether the full dumps of trimmed ROMs of a format are written, given the value of the option.

       They are not if the ROMs already have the format that those without a
       footer are to be converted to.'''
    return untrim and (format_id == untrimmed_format(format_id) or convert.get(untrimmed_format(format_id)) != format_id)


def _with_full_dump(game: SelectedGame, rom: FoundROM, convert: Mapping[str, str], untrim: bool) -> SelectedGame:
    '''Return a game that consists of a ROM selected without a DAT, with its full dump instead if it has the footer of Rom Weaver.'''
    format_id = rom.reference.format

    if rom.untrimmable:
        return replace(game, not_converted=(rom.source,))

    if rom.full_size is None or format_id in convert:
        return _convert_game(game, rom, convert)

    if not _is_untrimmed(format_id, convert, untrim):
        not_converted = (rom.source,) if _is_kept_format(format_id, convert) else ()
        return replace(game, files=tuple(replace(file, trim_result=TrimResult.KEPT) for file in game.files), not_converted=not_converted)

    target = untrimmed_format(format_id)
    rules = cast('type[ROM]', FORMAT_REGISTRY[format_id]).META.trimming

    if rules is None or rules.part_format != target:
        # The full dump has to be compressed again.
        return _convert_game(game, rom, {format_id: target})

    source = replace(rom.reference, part='data')
    return replace(game, files=tuple(
        replace(file, size=rom.full_size, sources=(source,), trim_result=TrimResult.UNVERIFIED) for file in game.files
    ))


def _convert_game(game: SelectedGame, rom: FoundROM, convert: Mapping[str, str]) -> SelectedGame:
    '''Return a game that consists of all files of a ROM, with the ROM converted if its format is in `convert`.'''
    target = convert.get(rom.reference.format)

    if target is None:
        return game

    return replace(game, kind=GameKind.IMAGE, files=(_converted_file(game.name.rpartition('/')[2], rom, game.files, target),))


def describe_views(rom: ROM, files: Mapping[str, Path], /) -> tuple[FoundView, ...]:
    '''Describe the ROM.match_views of a ROM, in order. `files` maps parts to compressed files, as for FoundROM.parts.'''
    return tuple(
        FoundView(
            name=view.name, role=view.role, derivations=view.derivations, size=view.data.size, part=view.part,
            path=view.path if view.path is not None or view.part is None else files.get(view.part),
        )
        for view in rom.match_views
    )


def describe_canonical_data(rom: ROM, /) -> FoundCanonicalData | None:
    '''Describe the ROM.canonical_data of a ROM. Raises ValueError if it has data that is not in the ROM.match_views.'''
    if (canonical := rom.canonical_data) is None:
        return None

    views = rom.match_views
    return FoundCanonicalData(files=tuple((views.index(file.view), file.ending) for file in canonical.files), sheets=canonical.sheets)


def file_views(views: Sequence[FoundView], files: Iterable[SelectedFile], /) -> tuple[int | None, ...]:
    '''Return the position of the view that presents the data of each file of a ROM, or None for files that no view presents.

       The data of a file that another file refers to is that of the file
       itself, even if it is compressed and the view presents the
       decompressed data. If several views fit, the first one is used.'''
    def find(source: SourceRef) -> int | None:
        return next((
            position for position, view in enumerate(views)
            if (view.path == source.path if source.part is None else view.part == source.part)
        ), None)

    return tuple(find(file.sources[0]) for file in files)


def _has_raw_sectors(rom: ROM) -> bool:
    '''Return whether a ROM is a single file with the raw sectors of a data track of a CD.'''
    views = rom.match_views

    # Other formats may match a small track by its size alone, so the format is not checked.
    if len(views) != 1 or views[0].role is not ROMViewRole.STORED:
        return False

    data = views[0].data
    data.seek(0)
    return data.read(len(_SECTOR_SYNC)) == _SECTOR_SYNC


def _full_name(rom: ROM) -> tuple[str, str]:
    '''Return FoundROM.file_name and FoundROM.extension for a ROM.'''
    root = _set_root(rom) if rom.whole_set else rom.primary_path
    node = get_node(root, skip_container_formats=rom.skip_container_formats)
    name = node.file_name if isinstance(node, CompressedFile) else os.path.basename(os.path.abspath(root))
    return name, '' if isinstance(node, DirectoryBase) and not isinstance(node, Archive) else PurePath(name).suffix.lower()


def _accepting_formats(path: Path, skip_container_formats: Collection[str], /) -> frozenset[str]:
    '''Return the IDs of all container formats that get_node() would open a file with, if those before it were excluded.'''
    found: frozenset[str] = frozenset()

    while accepting := [
        fmt.META.id for fmt, match in CONTAINER_REGISTRY.detect_format(path, skip_formats={*skip_container_formats, *found})
        if match >= FormatMatch.PARTIAL_STRUCTURE_MATCH
    ]:
        found = found.union(accepting)

    return found


def _with_containers(found: FoundROM, skip_container_formats: Collection[str], /) -> FoundROM:
    '''Return a ROM with the fields that describe the archives and compressed files that hold it.'''
    skip = frozenset(skip_container_formats)
    files = tuple(dict.fromkeys(next((file for file in (path, *path.parents) if file.is_file()), path) for path in found.paths))
    container = None
    volumes: tuple[Path, ...] = ()
    formats: frozenset[str] = frozenset()

    for file in files:
        with track_path_dependencies() as dependencies:
            node = get_node(file, skip_container_formats=skip)

        if not isinstance(node, (Archive, CompressedFile)):
            continue

        formats |= _accepting_formats(file, skip)

        if len(files) == 1:
            container = file
            volumes = tuple(sorted({
                path for path, state in dependencies if state is not None and state[0] == path != file and S_ISREG(state[3])
            }))

    return replace(found, container=container, volumes=volumes, container_formats=formats)


def _untrimmable_parts(rom: ROM, records: Iterable[MatchRecord], convert: Mapping[str, str]) -> frozenset[str]:
    '''Return the names of the parts of a ROM that `convert` would trim, but that cannot be trimmed, and log the reasons.

       These are the parts with the full dumps that `records` matched, and
       the `data` part if anything else, or nothing, was matched.'''
    fmt = _trimming_format(convert.get(rom.META.id))

    if fmt is None or isinstance(rom, RomWeaverROM):
        return frozenset()

    parts = set(map(_full_dump_part, records)) or {'data'}
    failed = set()

    for part in sorted(parts):
        try:
            fmt.trim(rom, part)
        except InvalidFormat as exc:
            _LOGGER.info(f'Not trimming {rom.path}: {exc}')
            failed.add(part)

    return frozenset(failed)


def _describe(
    loaded: _LoadedROM, *, whole: bool, records: tuple[MatchRecord, ...] = (), filtered: tuple[MatchRecord, ...] = (), views: bool = False,
    convert: Mapping[str, str] = frozendict(),
) -> FoundROM:
    '''Describe a loaded ROM without keeping it open, including its files if it may be copied `whole`, and its `views` if asked for.

       `convert` holds the formats that ROMs are to be converted to.'''
    rom = loaded.rom
    node = get_node(rom.path, skip_container_formats=rom.skip_container_formats)
    archived = isinstance(node, (Archive, ArchiveMemberBase))
    reference = SourceRef(
        path=rom.path,
        format=rom.META.id,
        patches=tuple(patch.path for patch in getattr(rom, 'patches', ())),
        contained=archived or isinstance(node, CompressedFile),
        fingerprints=loaded.fingerprints,
        rom_path=rom.path,
        match_level=loaded.match_level,
        rom_paths=loaded.paths,
        patch_formats=tuple(patch.META.id for patch in getattr(rom, 'patches', ())),
    )
    parts = {}

    for view in rom.match_views:
        if view.part is not None and view.path is None and view.role is ROMViewRole.STORED:
            try:
                sibling = join_sibling(rom.path.parent, view.name, rom.skip_container_formats)
            except InvalidPath:
                # Names of members of archives can start with a slash, which no other file can refer to them by.
                continue

            path = rom.path if view.name == rom.path.name else Path(os.path.normpath(sibling))

            if path in loaded.paths:
                parts[view.part] = path

    files: tuple[SelectedFile, ...] = ()

    if whole:
        files = _set_files(rom, reference, archived) if rom.whole_set else _rom_files(rom, loaded.paths, reference, archived)

    file_name, extension = _full_name(rom) if views else ('', '')

    return FoundROM(
        path=rom.path,
        source=rom.primary_path,
        location=_set_root(rom) if rom.whole_set else rom.primary_path,
        paths=loaded.paths,
        reference=reference,
        group=rom.META.platform,
        name=rom_name(rom),
        kind=GameKind.SET if rom.whole_set else GameKind.ROM,
        archived=archived,
        files=files,
        parts=frozendict(parts),
        records=records,
        filtered=filtered,
        auxiliaries=loaded.auxiliaries,
        auxiliary_skips=loaded.auxiliary_skips,
        file_name=file_name,
        extension=extension,
        views=describe_views(rom, parts) if views else (),
        canonical=describe_canonical_data(rom) if views else None,
        raw_sectors=views and _has_raw_sectors(rom),
        full_size=rom['data'].size if isinstance(rom, RomWeaverROM) else None,
        untrimmable=_untrimmable_parts(rom, records, convert),
    )


def _rel_dir(found: _FoundAuxiliary, root: Path) -> PurePosixPath | None:
    '''Return the folder of an auxiliary file relative to that of its ROM, or None if it is outside of it, or of `root`.'''
    if found.contained:
        archive = found.fingerprints[0][0]
        inside = found.anchor_dir.is_relative_to(archive) and found.path.is_relative_to(found.anchor_dir)
        return PurePosixPath(*found.path.parent.relative_to(found.anchor_dir).parts) if inside else None

    if not (directory_contains(root, found.path) and directory_contains(found.anchor_dir, found.path)):
        return None

    # The names of folders are kept even if they are links, unless this path leaves the folder of the ROM and returns to it.
    folder, anchor = (Path(os.path.abspath(path)) for path in (found.path.parent, found.anchor_dir))

    if not folder.is_relative_to(anchor):
        folder, anchor = found.path.resolve().parent, found.anchor_dir.resolve()

    return PurePosixPath(*folder.relative_to(anchor).parts) if folder.is_relative_to(anchor) else None


class _AuxiliaryBinder:
    '''Attaches the auxiliary files of ROMs to the games they are used for.

       `root` is the directory that was scanned, `regular` holds the paths of
       the files that are handled as ROMs of their own, and `known` all
       paths that the scan found. Instances are not meant to be used from
       several threads at once.'''
    __slots__ = ('__known', '__names', '__regular', '__root')

    def __init__(self: Self, root: Path, regular: Collection[Path], known: Iterable[Path]) -> None:
        self.__root = root
        self.__regular = regular
        self.__known = frozenset(known)
        #: The known paths by the keys given by path_key(), which are only needed if a file has another name than the scan found.
        self.__names: dict[str, list[Path]] | None = None

    def __scanned(self: Self, path: Path) -> Path:
        '''Return the path that the scan found a file by, as a ROM may refer to it with other case or another Unicode form.'''
        if path in self.__known:
            return path

        if self.__names is None:
            self.__names = {}
            for each in self.__known:
                self.__names.setdefault(path_key(PurePosixPath(each.as_posix())), []).append(each)

        for candidate in self.__names.get(path_key(PurePosixPath(path.as_posix())), ()):
            try:
                if os.path.samefile(candidate, path):
                    return candidate
            except OSError:
                continue

        return path

    def bind(self: Self, game: SelectedGame, roms: Iterable[tuple[int | None, FoundROM]]) -> SelectedGame:
        '''Return a game with the auxiliary files of the given ROMs, each with the position of the first file it supplies.'''
        files: list[SelectedAuxiliary] = []
        skipped: dict[Path, str] = {}
        warnings: list[str] = []

        for index, rom in roms:
            for missing, reason in rom.auxiliary_skips:
                if missing is None:
                    warnings.append(reason)
                elif (path := self.__scanned(missing)) not in self.__regular:
                    skipped[path] = reason

            # A trimmed ROM that is only compressed again, with or without its footer, keeps its format, so the files still fit.
            format_id = rom.reference.format
            converted = game.files[index or 0].convert not in {None, format_id, untrimmed_format(format_id)}

            for found in rom.auxiliaries:
                path = self.__scanned(found.path)

                if path in self.__regular:
                    continue
                if converted:
                    skipped[path] = f'Skipping the auxiliary file {path}: It may not fit the converted ROM {rom.source}'
                    continue
                if (rel_dir := _rel_dir(found, self.__root)) is None:
                    skipped[path] = f'Skipping the auxiliary file {path}: It is not in {self.__root} and in the folder of the ROM {rom.source}'
                    continue

                source = SourceRef(path=path, format=rom.reference.format, contained=found.contained, fingerprints=found.fingerprints)
                files.append(SelectedAuxiliary(
                    source=source, size=found.size, rel_dir=rel_dir, source_name=found.source_name, matches_rom_stem=found.matches_rom_stem,
                    extension=found.extension, owner_file_index=index,
                ))

        return replace(
            game, auxiliary_files=tuple(files), auxiliary_skipped_paths=tuple(skipped),
            auxiliary_warnings=(*warnings, *skipped.values()),
        )


def _scan(
    path: Path, options: ScanOptions, chosen: str | None, cached: CachedROM, aux_filter: AuxiliaryFilter,
) -> ScanResult[_LoadedROM]:
    '''Scan a path, loading the ROM at it if there is one.'''
    def describe(path: Path, level: FormatMatch, formats: tuple[type[ROM], ...], /, *, chosen: str | None) -> tuple[_LoadedROM, ...]:
        return (replace(_load(path, formats, options, chosen, aux_filter), match_level=int(level)),)

    return scan_path(path, options, FormatMatch.POSSIBLE_MATCH, describe, chosen=chosen, cached=cached)


def _convert(path: Path, result: ScanResult[_LoadedROM], items: tuple[_Item, ...] = ()) -> ScanResult[_Item]:
    '''Return the result of a scan with `items` in place of the loaded ROM, and an item for the path if it was ignored.'''
    if result.ignored:
        items = (_SkippedFile(path=path, reason=SkipReason.UNRECOGNIZED),)

    return ScanResult(
        items=items, error=result.error, tied=result.tied, children=result.children, directory=result.directory, claims=result.claims,
    )


def group_skipped(reasons: Mapping[Path, SkipReason]) -> frozendict[SkipReason, tuple[Path, ...]]:
    '''Group skipped files by reason.'''
    grouped: defaultdict[SkipReason, list[Path]] = defaultdict(list)

    for path in sorted(reasons):
        grouped[reasons[path]].append(path)

    return frozendict((reason, tuple(grouped[reason])) for reason in SkipReason if reason in grouped)


def _unique_roms(items: Iterable[_Item]) -> tuple[FoundROM, ...]:
    '''Return the ROMs found, sorted by primary path, listing a ROM that was loaded from several of its files once.'''
    roms: dict[Path, FoundROM] = {}

    for rom in sorted((item for item in items if isinstance(item, FoundROM)), key=lambda x: (x.source, x.path != x.source, x.path)):
        roms.setdefault(rom.source, rom)

    return tuple(roms.values())


def _detect_batch(
    requests: tuple[ScanRequest, ...], /, *, options: ScanOptions, aux_filter: AuxiliaryFilter, tie_key: Callable[[FoundROM], object] | None,
    containers: bool, convert: Mapping[str, str],
) -> tuple[ScanResult[_Item], ...]:
    '''Scan paths for detect_roms().'''
    with cached_scan(options) as cache:
        def detect(path: Path, chosen: str | None, cached: CachedROM) -> ScanResult[_Item]:
            result = _detect_path(path, options, chosen, cached, aux_filter, views=tie_key is not None, containers=containers, convert=convert)

            if tie_key is None or not result.tied:
                return result

            alternatives = tuple((fmt, detect(path, fmt, cache.chosen(path))) for fmt in result.tied)
            return _resolve_tie(alternatives, partial(_detected_equivalence, tie_key))

        return tuple(detect(path, chosen, cached) for (path, chosen), cached in zip(requests, cache.look_up(requests), strict=True))


def _detect_path(
    path: Path, options: ScanOptions, chosen: str | None, cached: CachedROM, aux_filter: AuxiliaryFilter, *, views: bool, containers: bool,
    convert: Mapping[str, str],
) -> ScanResult[_Item]:
    '''Scan a path for detect_roms().'''
    result = _scan(path, options, chosen, cached, aux_filter)

    if not result.items:
        return _convert(path, result)

    loaded = result.items[0]

    if isinstance(loaded.rom, PlaylistROM):
        return _convert(path, result, (_SkippedFile(path=loaded.rom.path, reason=SkipReason.PLAYLIST),))

    try:
        found = _describe(loaded, whole=True, views=views, convert=convert)
        return _convert(path, result, (_with_containers(found, options.skip_container_formats) if containers else found,))
    except Exception as exc:
        # As for scan_path(), the data may be damaged.
        return ScanResult(error=describe_error(path, exc), claims=result.claims)


def detect_roms(
    *,
    options: ScanOptions,
    choose_format: ChooseFormat,
    executor: Executor | None = None,
    observer: ScanObserver | None = None,
    max_pending: int = 16,
    cancelled: Callable[[], bool] | None = None,
    aux_filter: AuxiliaryFilter = AuxiliaryFilter(),
    tie_key: Callable[[FoundROM], object] | None = None,
    containers: bool = False,
    convert: Mapping[str, str] = frozendict(),
) -> DetectedROMs:
    '''Find every ROM under `options.root` that FRIT recognizes, without hashing any data.

       `convert` maps the IDs of the formats whose ROMs are to be converted
       to those of the formats to convert them to, and is only used for
       FoundROM.untrimmable.

       If `tie_key` is given, a path that several formats match equally well
       is loaded in each of them, and `choose_format` is only called if the
       values that it returns for the ROMs, or the files that these claim,
       differ. Otherwise, the format whose ID sorts first is used. The
       function MUST be picklable if `executor` is a process pool. The ROMs
       then have the fields that FoundROM says are only set by this function,
       which include those about containers if `containers` is True.

       The other arguments are those of select_by_detection() and
       run_scan().'''
    report = run_scan(
        options.root, None, executor, choose_format=choose_format, observer=observer, max_pending=max_pending, cancelled=cancelled,
        scan_batch=partial(
            _detect_batch, options=options, aux_filter=aux_filter, tie_key=tie_key, containers=containers, convert=frozendict(convert),
        ),
        batch_size=SCAN_BATCH_SIZE,
    )
    return DetectedROMs(
        roms=_unique_roms(report.items),
        skipped=frozendict((item.path, item.reason) for item in report.items if isinstance(item, _SkippedFile)),
        errors=report.errors,
    )


def select_by_detection(
    *,
    options: ScanOptions,
    choose_format: ChooseFormat,
    entry_filter: EntryFilter | None = None,
    executor: Executor | None = None,
    observer: ScanObserver | None = None,
    max_pending: int = 16,
    cancelled: Callable[[], bool] | None = None,
    convert: Mapping[str, str] = frozendict(),
    tokens: Collection[PathToken] = (),
    aux_filter: AuxiliaryFilter = AuxiliaryFilter(),
    untrim: bool = True,
) -> SelectionResult:
    '''Select every ROM found under `options.root` that FRIT recognizes, ordered by the paths of their primary files.

       The ROMs are only loaded, and none of their data is hashed. Each
       game is grouped by its platform, and named after its primary file, or
       after the directory or archive that holds it if it is a whole set.
       Files keep the names they have in the source, but the data of a
       compressed file is named without the extension of its compression.

       Playlists are skipped, and the files they name are only selected if
       the scan finds them by itself. Files that no format recognizes are
       skipped unless `options.last_resort` is True. `entry_filter` is
       applied to an entry that only has the name of the game, so it should
       not use the filters named by dat_only_filters(). `convert` maps the
       IDs of the formats whose ROMs are converted to those of the formats
       to convert them to, which MUST be supported. `tokens` selects the
       tokens to determine SelectedGame.token_values for, from the name of
       the game.

       The auxiliary files of a ROM that `aux_filter` selects are copied
       with it, except for those that a format other than `unknown-raw`
       recognizes, as they are ROMs of their own.

       If `untrim` is True, the full dump of a ROM that ends with the footer
       of Rom Weaver is written instead of the ROM. No other trimmed ROMs are
       recognized without a DAT.

       The other arguments are those of run_scan().'''
    detected = detect_roms(
        options=options, choose_format=choose_format, executor=executor, observer=observer, max_pending=max_pending, cancelled=cancelled,
        aux_filter=aux_filter, convert=convert,
    )
    reasons = dict(detected.skipped)
    folder = disk_folders(options.root)
    roms = detected.roms
    regular = {path for rom in roms if rom.reference.format != RAW_FORMAT for path in rom.paths}
    regular.update(path for path, reason in reasons.items() if reason is SkipReason.PLAYLIST)
    binder = _AuxiliaryBinder(options.root, regular, (*reasons, *(path for rom in roms for path in rom.paths)))
    games = []
    used: set[Path] = set()

    for rom in roms:
        entry = DatabaseEntry(name=rom.name)

        if entry_filter is None or entry_filter(entry):
            files = tuple(replace(file, ending=None) for file in rom.files)
            paths = (*rom.paths, *rom.reference.patches)
            game = SelectedGame(
                group=rom.group, name=rom.name, kind=rom.kind, files=files, paths=paths, source_folder=folder(rom.location),
                token_values=_token_values(tokens, entry),
            )
            games.append(binder.bind(_with_full_dump(game, rom, convert, untrim), ((None, rom),)))
            used.update(paths)
        else:
            reasons.update(dict.fromkeys(rom.paths, SkipReason.FILTERED))

    return SelectionResult(
        games=tuple(games),
        skipped=group_skipped({path: reason for path, reason in reasons.items() if path not in used}),
        errors=detected.errors,
    )


class _MatchBatch[T](Protocol):
    '''Function that scans a batch of paths and matches the ROMs at them against DATs, whose files and their states are `dats`.'''

    def __call__(self: Self, requests: tuple[ScanRequest, ...], /, *, dats: tuple[PathDependency, ...]) -> tuple[ScanResult[T], ...]: ...


def check_dats(dats: Iterable[PathDependency]) -> None:
    '''Raise DatChanged if any of the files that the DATs were read from is no longer in its recorded state.'''
    for path, state in dats:
        if path_fingerprint(path) != state:
            raise DatChanged(path)


def _scan_with_dats[T](
    collection: DatabaseCollection,
    scan_batch: _MatchBatch[T],
    /,
    *,
    root: Path,
    choose_format: ChooseFormat,
    executor: Executor | None,
    observer: ScanObserver | None,
    max_pending: int,
    cancelled: Callable[[], bool] | None,
) -> tuple[ScanReport[T], tuple[PathDependency, ...]]:
    '''Scan the paths under `root` with a function that matches them against DATs, which are given to it as `dats` with their states.

       Returns the results with these states, for check_dats(). Raises
       DatChanged if a file that a DAT was read from changed until the end
       of the scan.'''
    dats = tuple(dict.fromkeys(
        dependency for database in cast('Sequence[FileDatabase]', collection)
        for dependency in ((database.path, database.source_fingerprint), *database.dependencies)
    ))
    report = run_scan(
        root, None, executor, choose_format=choose_format, observer=observer, max_pending=max_pending, batch_size=SCAN_BATCH_SIZE,
        cancelled=cancelled, scan_batch=partial(scan_batch, dats=dats),
    )
    check_dats(dats)
    return report, dats


@dataclass(frozen=True, slots=True, kw_only=True)
class _PathRecords:
    '''What was found at a path, whatever form of the ROM at it was loaded.

       `records` holds the matches of its data, `files` the files whose data
       matched any entry, also if the filter leaves it out, and `errors` the
       files that could not be read.'''
    records: tuple[MatchRecord, ...] = ()
    files: frozenset[Path] = frozenset()
    errors: tuple[ScanFailure, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class CollectedRecords:
    '''The matches of all ROMs that a scan found, as returned by collect_records().

       `records` holds one record for each file of an entry and the data
       that matched it. `matched` is the number of files whose data matched
       any entry. `errors` holds the files that could not be read. `states`
       holds the states of the files of the DATs, for check_dats().'''
    records: tuple[MatchRecord, ...]
    matched: int
    errors: tuple[ScanFailure, ...]
    states: tuple[PathDependency, ...]


def _collect_matches(found: _LoadedROM, subject: MatchSubject, together: FilteredMatches | None, collection: DatabaseCollection) -> _PathRecords:
    '''Return the matches of a ROM, or of those of its files that can be read. `together` holds the matches if they are known.'''
    path = found.rom.primary_path
    errors: dict[Path, str] = {}

    try:
        matches = collection.match_subject_filtered(subject, minimum=MatchKind.PARTIAL) if together is None else together
    except Exception as failure:
        try:
            subject, unreadable = subject.readable()

            for view, error in unreadable:
                errors.setdefault(view.path or path, describe_error(view.path or path, error))

            matches = collection.match_subject_filtered(subject, minimum=MatchKind.PARTIAL)
        except Exception as error:
            return _PathRecords(errors=(ScanFailure(path=path, error=describe_error(path, error)),))

        if not errors:
            # Only the identifiers of the ROM cannot be determined, which do not count as matches of its data.
            _LOGGER.info(f'Matching only the data of {path}: {describe_error(path, failure)}')

    records, filtered = (match_records(subject, group, collection, path) for group in (matches.matches, matches.filtered))
    return _PathRecords(
        records=records, files=frozenset(record.path or path for record in (*records, *filtered)),
        errors=tuple(ScanFailure(path=file, error=error) for file, error in errors.items()),
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class _Form:
    '''The result of scanning a path in one of the ways that a ROM at it can be loaded, and the matches if there is one.'''
    result: ScanResult[_LoadedROM]
    found: _PathRecords = _PathRecords()


def _scan_forms(
    paths: tuple[Path, ...], options: ScanOptions, hashes: tuple[str, ...], load_collection: Callable[[], DatabaseCollection],
    match_headered: bool,
) -> tuple[tuple[_Form, ...], ...]:
    '''Scan paths in one pass, matching the ROMs at them together. Paths with tied formats have a form for each of these.'''
    scanned: list[tuple[ScanResult[_LoadedROM], ...]] = []
    found: Iterator[_PathRecords] = iter(())
    aux_filter = AuxiliaryFilter(include_non_patch=False)

    with cached_scan(options) as cache:
        for path, cached in zip(paths, cache.look_up(tuple((path, None) for path in paths)), strict=True):
            result = _scan(path, options, None, cached, aux_filter)
            scanned.append(tuple(_scan(path, options, fmt, cache.chosen(path), aux_filter) for fmt in result.tied) or (result,))

        if loaded := tuple(result.items[0] for group in scanned for result in group if result.items):
            collection = load_collection()
            subjects = tuple(MatchSubject(item.rom, hashes, match_headered=match_headered) for item in loaded)
            together: tuple[FilteredMatches | None, ...]

            try:
                together = collection.match_subjects_filtered(subjects, minimum=MatchKind.PARTIAL)
            except Exception:
                # The data of one of the ROMs may be damaged, so they are matched one by one.
                together = (None,) * len(loaded)

            found = iter(tuple(
                _collect_matches(item, subject, matches, collection)
                for item, subject, matches in zip(loaded, subjects, together, strict=True)
            ))

        return tuple(
            tuple(_Form(result=result, found=next(found)) if result.items else _Form(result=result) for result in group) for group in scanned
        )


def _has_patches(path: Path, forms: tuple[_Form, ...], options: ScanOptions) -> bool:
    '''Return whether patches may have changed the result for a path, or kept a ROM at it from being loaded.'''
    if any(form.result.error is not None or any(getattr(item.rom, 'patches', ()) for item in form.result.items) for form in forms):
        return True

    try:
        return bool(autopatch_candidates(path, options.skip_patch_formats, skip_container_formats=options.skip_container_formats))
    except (FRITException, OSError, ValueError) as error:
        _LOGGER.info(f'Not looking for patches for {path}: {describe_error(path, error)}')
        return False


def _merge_forms(path: Path, forms: tuple[_Form, ...]) -> ScanResult[_PathRecords]:
    '''Combine all that was found at a path, using only the first error for each file.

       Only paths that all forms of the ROM claim are left out of the scan.
       If the path is not a ROM in one form, what is in it is scanned too.'''
    loaded = tuple(form for form in forms if form.result.items)
    errors: dict[Path, str] = {}

    for form in forms:
        if form.result.error is not None:
            errors.setdefault(path, form.result.error)
        for failure in form.found.errors:
            errors.setdefault(failure.path, failure.error)

    failures = tuple(ScanFailure(path=file, error=error) for file, error in errors.items())
    container = next((
        form.result for form in forms
        if form.result.error is None and not (form.result.items or form.result.ignored or form.result.filtered)
    ), None)
    children = () if container is None else container.children
    directory = None if container is None else container.directory

    if loaded:
        first, *others = (form.result.claims for form in loaded)
        item = _PathRecords(
            records=tuple(dict.fromkeys(record for form in loaded for record in form.found.records)),
            files=frozenset().union(*(form.found.files for form in loaded)),
            errors=failures,
        )
        return ScanResult(
            items=(item,), claims=tuple(claim for claim in first if all(claim in other for other in others)), children=children,
            directory=directory,
        )

    if container is not None:
        return ScanResult(items=(_PathRecords(errors=failures),) if failures else (), children=children, directory=directory)

    return ScanResult(error=errors[path]) if errors else ScanResult(ignored=True)


def _collect_batch(
    requests: tuple[ScanRequest, ...],
    /,
    *,
    options: ScanOptions,
    sources: DatSources,
    dats: tuple[PathDependency, ...],
    hashes: tuple[str, ...],
    match_headered: bool,
    collection: DatabaseCollection | None,
) -> tuple[ScanResult[_PathRecords], ...]:
    '''Scan paths for collect_records(), once as `options` say, and those that patches may belong to again without them.'''
    def load_collection() -> DatabaseCollection:
        # The positions of entries are only the same as in the main process if the DATs are.
        check_dats(dats)

        try:
            return worker_collection(sources, dats) if collection is None else collection
        except (FRITException, OSError, ValueError) as error:
            raise DatLoadError(f'Failed to load the DATs in a worker process: {error}') from error

    paths = tuple(path for path, _ in requests)

    # The cache is looked up with this setting, so it has to enclose everything.
    with verify_recorded_hashes():
        forms = dict(zip(paths, _scan_forms(paths, options, hashes, load_collection, match_headered), strict=True))

        if options.autopatch and (patched := tuple(path for path in paths if _has_patches(path, forms[path], options))):
            unpatched = _scan_forms(patched, replace(options, autopatch=False), hashes, load_collection, match_headered)

            for path, others in zip(patched, unpatched, strict=True):
                # The errors without patches come first, as they say what is wrong with the file itself.
                forms[path] = (*others, *forms[path])

    check_dats(dats)
    return tuple(_merge_forms(path, forms[path]) for path in paths)


def collect_records(
    collection: DatabaseCollection,
    /,
    *,
    options: ScanOptions,
    sources: DatSources,
    hashes: Iterable[str] = FILE_HASHES,
    match_headered: bool = True,
    executor: Executor | None = None,
    observer: ScanObserver | None = None,
    max_pending: int = 16,
    cancelled: Callable[[], bool] | None = None,
) -> CollectedRecords:
    '''Match all data that is found under `options.root` against DATs, for GameAssembler.coverage().

       The arguments are those of select_with_dats(). Unlike with that, all
       data counts, whether or not it can be written:

       - Files with patches are matched with and without them.
       - Files that several formats match equally well are matched in each of
         them, so that no format ever has to be chosen.
       - If a file of a ROM cannot be read, its other files are matched.
       - Checksums that archives record are never trusted.

       The errors of all of these are returned, also for ROMs of which other
       data matched. If a file cannot be read with and without patches, only
       the error without them is given.

       Raises DatChanged if a file that a DAT was read from changes during
       the scan, and DatLoadError if a worker process cannot load them.'''
    def choose_format(path: Path, _formats: tuple[str, ...], /) -> str:
        raise AssertionError(f'No format has to be chosen for {path}')

    report, states = _scan_with_dats(
        collection,
        partial(
            _collect_batch, options=options, sources=sources, hashes=tuple(hashes), match_headered=match_headered,
            collection=None if executor is not None else collection,
        ),
        root=options.root, choose_format=choose_format, executor=executor, observer=observer, max_pending=max_pending, cancelled=cancelled,
    )
    items = report.items
    errors = {failure.path: failure for failure in report.errors}

    for failure in (failure for item in items for failure in item.errors):
        if failure.path not in errors:
            errors[failure.path] = failure

            if observer is not None:
                observer.error(failure.path, failure.error)

    return CollectedRecords(
        records=tuple(record for item in items for record in item.records),
        matched=len(frozenset().union(*(item.files for item in items))),
        errors=tuple(errors[path] for path in sorted(errors)),
        states=states,
    )


def _is_padded(record: MatchRecord) -> bool:
    '''Whether a record is that of the full dump of a trimmed ROM.'''
    return ViewDerivation.PADDING_RESTORED in record.derivations


def _full_dump_part(record: MatchRecord) -> str:
    '''Return the name of the part with the full dump that a record is about, which is `data` if the ROM is not trimmed.'''
    return record.part if _is_padded(record) and record.part is not None else 'data'


def _is_usable(record: MatchRecord) -> bool:
    '''Whether the data of a record can be read again, by its path, as a part of its ROM, or by copying its ROM whole.'''
    return record.path is not None or record.part is not None or record.image


def _match(
    loaded: tuple[_LoadedROM, ...], hashes: tuple[str, ...], collection: DatabaseCollection, convert: Mapping[str, str],
    match_headered: bool,
) -> Iterator[FoundROM | Exception]:
    '''Match ROMs together, or one by one if that fails, so that one bad ROM does not affect the others.'''
    subjects = tuple(MatchSubject(found.rom, hashes, match_headered=match_headered) for found in loaded)
    together: tuple[FilteredMatches, ...] | None

    try:
        together = collection.match_subjects_filtered(subjects, minimum=MatchKind.PARTIAL)
    except Exception:
        # The error is raised again below for the ROM that caused it. As for scan_path(), its data may be damaged.
        together = None

    for index, (found, subject) in enumerate(zip(loaded, subjects, strict=True)):
        try:
            matches = collection.match_subject_filtered(subject, minimum=MatchKind.PARTIAL) if together is None else together[index]
            records, filtered = (
                tuple(filter(_is_usable, match_records(subject, group, collection, found.rom.primary_path)))
                for group in (matches.matches, matches.filtered)
            )
            whole = any(
                record.image or record.sheet is not None or _is_padded(record) or ViewDerivation.HEADER_REMOVED in record.derivations
                for record in records
            )
            # A ROM that nothing matched is not used, so it does not matter whether it can be trimmed.
            yield _describe(found, whole=whole, records=records, filtered=filtered, convert=convert if records else frozendict())
        except Exception as exc:
            yield exc


def _equivalence(result: ScanResult[_Item]) -> tuple[frozenset[MatchRecord], frozenset[Path], tuple[tuple[Path, AuxiliaryRole], ...]]:
    '''Return what must be equal for two formats of a file to be equivalent.

       These are the records that are accepted, the files claimed, and the
       auxiliary files, which only matter if there are any such records.'''
    roms = tuple(item for item in result.items if isinstance(item, FoundROM))
    records = frozenset(record for rom in roms for record in rom.records if record_refusal(record, ACCEPTED_DERIVATIONS) is None)
    auxiliaries = tuple(sorted((found.path, found.role) for rom in roms for found in rom.auxiliaries)) if records else ()
    return records, frozenset(result.claims), auxiliaries


def _detected_equivalence(tie_key: Callable[[FoundROM], object], result: ScanResult[_Item], /) -> object:
    '''Return what must be equal for two formats of a file to be equivalent for detect_roms().'''
    return tuple(tie_key(item) if isinstance(item, FoundROM) else item for item in result.items), frozenset(result.claims)


def _resolve_tie(
    alternatives: tuple[tuple[str, ScanResult[_Item]], ...], equivalence: Callable[[ScanResult[_Item]], object],
    convert: frozenset[str] = frozenset(),
) -> ScanResult[_Item]:
    '''Combine the results of a path in each of several formats that match it equally well, sorted by ID.

       Formats that the file cannot be loaded or matched in are left out.
       If only one is left, or if `equivalence` returns equal values for the
       others and none of them is in `convert`, the first of them is used.
       Otherwise, one of them has to be chosen.'''
    usable = tuple((fmt, result) for fmt, result in alternatives if result.error is None)

    if not usable:
        return alternatives[0][1]
    if len(usable) == 1:
        return usable[0][1]
    first, *others = (equivalence(result) for _, result in usable)
    if convert.isdisjoint(fmt for fmt, _ in usable) and all(other == first for other in others):
        return usable[0][1]
    return ScanResult(tied=tuple(fmt for fmt, _ in usable), alternatives=usable)


def _match_batch(
    requests: tuple[ScanRequest, ...],
    /,
    *,
    options: ScanOptions,
    sources: DatSources,
    dats: tuple[PathDependency, ...],
    hashes: tuple[str, ...],
    match_headered: bool,
    collection: DatabaseCollection | None,
    convert: Mapping[str, str],
    aux_filter: AuxiliaryFilter,
) -> tuple[ScanResult[_Item], ...]:
    '''Scan paths for select_with_dats(), matching the ROMs at them together. Paths with tied formats are loaded in all of them.'''
    scanned: list[tuple[tuple[str, ScanResult[_LoadedROM]], ...]] = []
    found: tuple[FoundROM | Exception, ...] = ()

    with cached_scan(options) as cache:
        for (path, chosen), cached in zip(requests, cache.look_up(requests), strict=True):
            result = _scan(path, options, chosen, cached, aux_filter)
            scanned.append(
                tuple((fmt, _scan(path, options, fmt, cache.chosen(path), aux_filter)) for fmt in result.tied) if result.tied
                else (('', result),),
            )

        loaded = tuple(result.items[0] for group in scanned for _, result in group if result.items)

        if loaded:
            # The positions of entries are only the same as in the main process if the DATs are.
            check_dats(dats)

            try:
                databases = worker_collection(sources, dats) if collection is None else collection
            except (FRITException, OSError, ValueError) as exc:
                found = (exc,) * len(loaded)
            else:
                found = tuple(_match(loaded, hashes, databases, convert, match_headered))

            check_dats(dats)

    remaining = iter(found)

    def finish(path: Path, result: ScanResult[_LoadedROM]) -> ScanResult[_Item]:
        if not result.items:
            return _convert(path, result)

        item = next(remaining)
        return ScanResult(error=describe_error(path, item), claims=result.claims) if isinstance(item, Exception) else _convert(path, result, (item,))

    results = []

    for (path, _), group in zip(requests, scanned, strict=True):
        finished = tuple((fmt, finish(path, result)) for fmt, result in group)
        results.append(finished[0][1] if len(finished) == 1 else _resolve_tie(finished, _equivalence, frozenset(convert)))

    return tuple(results)


def _preference(source: SourceRef, member: Path | None = None) -> tuple[bool, bool, Path, str]:
    '''Return the key that sorts sources of the same data by preference.

       The unchanged data of the file at `member` comes first, then files
       on disk, and then the lowest path.'''
    return source.part is not None or source.path != member, source.contained, source.path, source.part or ''


def _record_source(rom: FoundROM, record: MatchRecord) -> SourceRef:
    '''Return how to read the data of a record that supplies a file on its own.'''
    reference = rom.reference

    if record.path is not None:
        return SourceRef(
            path=record.path, format=reference.format, contained=rom.archived, fingerprints=reference.fingerprints, rom_path=rom.path,
            match_level=reference.match_level, rom_paths=reference.rom_paths,
        )

    return SourceRef(
        path=reference.path, format=reference.format, patches=reference.patches, part=record.part,
        # Stored data only lacks a path if it is in a compressed file, such as a track of an image that is not compressed itself.
        contained=reference.contained or record.role is ROMViewRole.STORED, fingerprints=reference.fingerprints, rom_path=rom.path,
        match_level=reference.match_level, patch_formats=reference.patch_formats, rom_paths=reference.rom_paths,
    )


def _record_paths(rom: FoundROM, record: MatchRecord) -> tuple[Path, ...]:
    '''Return the files of a ROM that the data of a record comes from, which are all of them for data inside a disc image.'''
    if record.path in rom.paths:
        return (record.path,)
    if record.part in rom.parts:
        return (rom.parts[record.part],)
    return rom.paths


def _stored_file(rom: FoundROM) -> SelectedFile:
    '''Return the description of the primary stored or patched file of the ROM.'''
    return next(file for file in rom.files if file.sources[0].path == rom.path)


def _preferred_copies(game: AssembledGame, untrim: bool) -> AssembledGame:
    '''Return a game without the sources that are not used because of trimmed ROMs.

       Sources that do not need padding are preferred if `untrim` is True,
       and those that do otherwise. For each file, the others are left out if
       there is a preferred one. Ways to put the game together that still
       need any of the others, from separate files or as a whole ROM, are
       then left out if there is one that does not.'''
    # Drop header-derived alternatives before archive and conversion preferences apply.
    items = frozendict(
        (position, frozenset(record for record in records if ViewDerivation.HEADER_REMOVED not in record.derivations) or records)
        for position, records in game.items.items()
    )
    game = replace(game, items=items)
    if not any(_is_padded(record) for records in (*game.items.values(), *game.images.values()) for record in records):
        return game

    items = frozendict(
        (position, frozenset(record for record in records if _is_padded(record) is not untrim) or records)
        for position, records in game.items.items()
    )
    direct = game.direct and all(_is_padded(record) is not untrim for records in items.values() for record in records)
    images = frozendict((source, records) for source, records in game.images.items() if any(map(_is_padded, records)) is not untrim)

    if direct:
        return replace(game, items=items, images=images)

    return replace(game, items=frozendict(), images=images) if images else replace(game, items=items)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Chosen:
    '''A file of a game with the ROM that its preferred source belongs to, and the paths that its data comes from.'''
    file: SelectedFile
    rom: FoundROM
    paths: tuple[Path, ...]


class _Selector:
    '''Turns complete entries into games by choosing between their sources.'''
    __slots__ = (
        '__binder',
        '__collection',
        '__convert',
        '__dat_file_names',
        '__dat_folders',
        '__folder',
        '__roms',
        '__tokens',
        '__untrim',
        '__strip_headers',
    )

    def __init__(
        self: Self, collection: DatabaseCollection, dat_folders: Sequence[str], roms: Mapping[Path, FoundROM], root: Path,
        convert: Mapping[str, str], tokens: Collection[PathToken], dat_file_names: Sequence[str | None], binder: _AuxiliaryBinder,
        untrim: bool, strip_headers: HeaderStripMode,
    ) -> None:
        self.__binder = binder
        self.__collection = collection
        self.__convert = convert
        self.__dat_file_names = dat_file_names
        self.__dat_folders = dat_folders
        self.__folder = disk_folders(root)
        self.__roms = roms
        self.__tokens = tokens
        self.__untrim = untrim
        self.__strip_headers = strip_headers

    def __rom(self: Self, source: object) -> FoundROM:
        return self.__roms[cast('Path', source)]

    def __is_untrimmed(self: Self, rom: FoundROM) -> bool:
        return _is_untrimmed(rom.reference.format, self.__convert, self.__untrim)

    def __is_converted(self: Self, rom: FoundROM, record: MatchRecord) -> bool:
        '''Whether a ROM is to be converted for a match, which it is not if it cannot be trimmed.'''
        return rom.reference.format in self.__convert and _full_dump_part(record) not in rom.untrimmable

    def __uses_full_dump(self: Self, rom: FoundROM) -> bool:
        '''Whether a trimmed ROM that is converted is converted from its full dump, as opposed to the data it holds.'''
        return self.__untrim or (rom.full_size is None and _trimming_format(self.__convert.get(rom.reference.format)) is not None)

    def forms(self: Self, game: AssembledGame) -> tuple[SelectedGame, ...]:
        '''Return each form that a game can have, by preference.

           Files that match every file of the game are preferred to a ROM
           that is copied whole. Sources that are alike in this are sorted
           by _preference().'''
        roms = sorted(map(self.__rom, game.images), key=lambda x: _preference(x.files[0].sources[0]))
        images = (self.__image_game(game, rom) for rom in roms)
        return (self.__items_game(game), *images) if game.direct else tuple(images)

    def select(self: Self, game: AssembledGame, forms: tuple[SelectedGame, ...], find_archive: FindArchive | None) -> SelectedGame:
        '''Choose one of the forms of a game, which is the first one for which an archive can be copied, if there is any.'''
        if find_archive is not None:
            for form in forms:
                members = find_archive(form)

                if members is not None:
                    return self.__items_game(game, members) if form.kind is GameKind.ITEMS else form

        return forms[0]

    def __conversions(self: Self, game: AssembledGame) -> dict[int, tuple[FoundROM, tuple[int, ...]]]:
        '''Return the ROMs to convert for a game that is put together from files.

           A ROM is only converted if each of its files supplies a file of
           the game. Each value holds a ROM and the positions of the files
           of the entry that it is written instead of, and the key is the
           first of them. If several files of the entry need the only file
           of a ROM, it is converted for each of them.'''
        supplied: defaultdict[Path, defaultdict[int, set[Path]]] = defaultdict(lambda: defaultdict(set))

        for position, records in game.items.items():
            for record in records:
                rom = self.__rom(record.source)

                if self.__is_converted(rom, record):
                    supplied[rom.source][position].update(_record_paths(rom, record))

        conversions: dict[int, tuple[FoundROM, tuple[int, ...]]] = {}
        taken: set[int] = set()

        for rom in sorted(map(self.__rom, supplied), key=lambda x: _preference(x.reference)):
            free = {position: paths for position, paths in sorted(supplied[rom.source].items()) if position not in taken}

            if free and {path for paths in free.values() for path in paths}.issuperset(rom.paths):
                groups = (tuple(free),) if len(rom.paths) > 1 else tuple((position,) for position in free)
                conversions.update((group[0], (rom, group)) for group in groups)
                taken.update(free)

        return conversions

    def __converted_item(self: Self, game: AssembledGame, rom: FoundROM, positions: tuple[int, ...]) -> _Chosen:
        '''Return the file for a ROM that is converted instead of copying the files at the given positions of the entry.

           It is named after the file that its primary file matches, or
           after the first file for a set that has no primary file.'''
        items = self.__collection[game.database][game.entry].items
        primary = (
            position for position in positions for record in game.items[position]
            if record.source == rom.source and rom.source in _record_paths(rom, record)
        )
        item = items[next(primary, positions[0])]
        folder, separator, name = item.name.rpartition('/')

        # The names of MAME disks have no extension.
        if item.kind is not ItemKind.DISK:
            name = strip_extension(name, _extensions(rom.reference.format))

        originals = tuple(self.__item(items[position], game.items[position], preferred=rom).file for position in positions)
        part = None

        if self.__uses_full_dump(rom):
            records = (record for position in positions for record in game.items[position] if record.source == rom.source)
            part = next((record.part for record in records if _is_padded(record)), None)

        file = _converted_file(f'{folder}{separator}{name}', rom, originals, self.__convert[rom.reference.format], part)
        return _Chosen(file=file, rom=rom, paths=(*rom.paths, *rom.reference.patches))

    def __items_game(self: Self, game: AssembledGame, members: tuple[Path | None, ...] | None = None) -> SelectedGame:
        '''Return a game that is put together from files, preferring the path in `members` for each of them, if there is one.'''
        entry = self.__collection[game.database][game.entry]
        preferred = (None,) * len(game.items) if members is None else members
        conversions = self.__conversions(game) if self.__convert else {}
        converted = {position for _, positions in conversions.values() for position in positions}
        chosen = tuple(
            self.__converted_item(game, *conversions[position]) if position in conversions
            else self.__item(entry.items[position], records, member)
            for (position, records), member in zip(game.items.items(), preferred, strict=True)
            if position in conversions or position not in converted
        )
        files = tuple(each.file for each in chosen)
        alone = len(files) == 1 and files[0].convert is not None

        if alone:
            # It is named after the game, like a disc image that is copied whole, so the folders of the item do not apply.
            files = (replace(files[0], name=files[0].name.rpartition('/')[2]),)

        # The names of the files that a sheet lists are part of the sheet, so they are the ones in the DAT.
        files = keep_referenced_names(files)

        selected = replace(
            self.__game(game, GameKind.ITEMS, files, tuple(dict.fromkeys(path for each in chosen for path in each.paths))),
            kind=GameKind.IMAGE if alone else GameKind.ITEMS,
            not_converted=tuple(dict.fromkeys(
                each.rom.source for each in chosen if each.file.convert is None
                and (each.rom.reference.format in self.__convert or _is_kept_format(each.rom.reference.format, self.__convert))
            )),
        )
        # Only the ROMs that the data is taken from count, each with the first file it supplies.
        owners: dict[Path, tuple[int | None, FoundROM]] = {}

        for index, each in enumerate(chosen):
            owners.setdefault(each.rom.source, (None if alone else index, each.rom))

        return self.__binder.bind(selected, owners.values())

    def __image_game(self: Self, game: AssembledGame, rom: FoundROM) -> SelectedGame:
        '''Return a game that is a copy of a whole ROM.

           The full dump of a trimmed ROM is not in a file of its own here,
           so it is always converted, if only to the same format.'''
        matched = frozenset(name for record in game.images[rom.source] for name in record.matched)
        padded = next(filter(_is_padded, game.images[rom.source]), None)
        kept = None if padded is None else TrimResult.KEPT
        files = tuple(replace(file, matched=matched, trim_result=kept) for file in rom.files)
        converted = self.__is_converted(rom, padded or next(iter(game.images[rom.source])))
        convert = self.__convert
        not_converted: tuple[Path, ...] = ()

        if not converted and rom.reference.format in convert:
            not_converted = (rom.source,)
            convert = frozendict((source, target) for source, target in convert.items() if source != rom.reference.format)
        elif _is_kept_format(rom.reference.format, convert) and not self.__is_untrimmed(rom):
            not_converted = (rom.source,)

        if padded is not None and (self.__uses_full_dump(rom) if converted else self.__is_untrimmed(rom)):
            hashes = self.__collection[game.database][game.entry].items[padded.item].hashes
            full = replace(
                _stored_file(rom), size=padded.size, sources=(_record_source(rom, padded),), matched=padded.matched,
                digests=frozendict((name, hashes[name]) for name in sorted(padded.matched)), trim_result=TrimResult.UNTRIMMED,
            )
            selected = self.__game(game, GameKind.IMAGE, (full,), rom.paths)
            target = convert.get(rom.reference.format, untrimmed_format(rom.reference.format))
            files = (_converted_file(selected.name.rpartition('/')[2], rom, selected.files, target, padded.part),)
            return self.__binder.bind(replace(selected, files=files, not_converted=not_converted), ((None, rom),))

        selected = _convert_game(self.__game(game, GameKind.IMAGE, files, (*rom.paths, *rom.reference.patches)), rom, convert)
        return self.__binder.bind(replace(selected, not_converted=not_converted), ((None, rom),))

    def __game(self: Self, game: AssembledGame, kind: GameKind, files: tuple[SelectedFile, ...], paths: tuple[Path, ...]) -> SelectedGame:
        database = self.__collection[game.database]
        entry = database[game.entry]
        file_name = self.__dat_file_names[game.database] if self.__dat_file_names else None
        return SelectedGame(
            group=database.name, name=entry.name, kind=kind, files=files, paths=paths, description=database.metadata.description,
            dat_folder=self.__dat_folders[game.database] if self.__dat_folders else '', source_folder=self.__folder(files[0].sources[0].path),
            token_values=_token_values(self.__tokens, entry, database.metadata, file_name),
        )

    def __item(
        self: Self, item: EntryItem, records: Iterable[MatchRecord], member: Path | None = None, *, preferred: FoundROM | None = None,
    ) -> _Chosen:
        '''Choose the source of a file listed by a DAT. The files of the ROM `preferred` come first, if it is given.

           If trimmed ROMs are kept, only the sources with as much data as the
           chosen one are listed, as others hold more or less of the padding.'''
        def describe(record: MatchRecord) -> tuple[SourceRef, int, MatchRecord, HeaderResult | None]:
            rom = self.__rom(record.source)

            if ViewDerivation.HEADER_REMOVED in record.derivations:
                if self.__strip_headers == HeaderStripMode.ALWAYS or (
                    self.__strip_headers == HeaderStripMode.SAFE and not record.header_required
                ):
                    return _record_source(rom, record), record.size, record, HeaderResult.STRIPPED
                stored = _stored_file(rom)
                return stored.sources[0], stored.size, record, HeaderResult.KEPT
            if _is_padded(record) and not self.__is_untrimmed(rom):
                stored = _stored_file(rom)
                return stored.sources[0], stored.size, record, None

            return _record_source(rom, record), record.size, record, None

        found = sorted(
            map(describe, records),
            key=lambda x: (preferred is not None and x[2].source != preferred.source, *_preference(x[0], member)),
        )
        source, size, record, header_result = found[0]
        rom = self.__rom(record.source)
        trim_result = None if not _is_padded(record) else TrimResult.UNTRIMMED if self.__is_untrimmed(rom) else TrimResult.KEPT
        known = not record.disk and trim_result is not TrimResult.KEPT and header_result is not HeaderResult.KEPT
        return _Chosen(rom=rom, paths=(*_record_paths(rom, record), *source.patches), file=SelectedFile(
            name=item.name,
            size=size,
            sources=tuple(dict.fromkeys(other for other, count, _, header in found if count == size and header is header_result)),
            matched=record.matched,
            digests=frozendict((name, item.hashes[name]) for name in sorted(record.matched)) if known else frozendict(),
            disk=item.kind is ItemKind.DISK,
            header_only=record.disk,
            trim_result=trim_result,
            header_result=header_result,
        ))


def _skip_reasons(rom: FoundROM, games: Mapping[tuple[int, int], AssembledGame]) -> Iterator[tuple[Path, SkipReason]]:
    '''Return the reasons that apply to each file of a ROM if it is not used, given the complete games by position.'''
    matched: set[Path] = set()

    for record, passed in (*((record, True) for record in rom.records), *((record, False) for record in rom.filtered)):
        paths = _record_paths(rom, record)
        refusal = record_refusal(record, ACCEPTED_DERIVATIONS)
        game = games.get((record.database, record.entry)) if passed else None

        if refusal is not None:
            reason = SkipReason.UNSUPPORTED
        elif not passed:
            reason = SkipReason.FILTERED
        elif game is not None and rom.source in game.images:
            # The ROM could have been copied whole, including the files that did not match, such as its sheet.
            paths, reason = rom.paths, SkipReason.DUPLICATE
        elif game is not None and game.direct and record in game.items.get(record.item, ()):
            reason = SkipReason.DUPLICATE
        else:
            reason = SkipReason.INCOMPLETE

        matched.update(paths)
        yield from ((path, reason) for path in paths)

    rest = SkipReason.PATCHED if rom.reference.patches else SkipReason.UNMATCHED
    yield from ((path, rest) for path in rom.paths if path not in matched)


def select_with_dats(
    collection: DatabaseCollection,
    /,
    *,
    options: ScanOptions,
    sources: DatSources,
    choose_format: ChooseFormat,
    dat_folders: Sequence[str] = (),
    hashes: Iterable[str] = FILE_HASHES,
    match_headered: bool = True,
    executor: Executor | None = None,
    observer: ScanObserver | None = None,
    max_pending: int = 16,
    cancelled: Callable[[], bool] | None = None,
    archive_finder: Callable[[Sequence[SelectedGame]], FindArchive] | None = None,
    convert: Mapping[str, str] = frozendict(),
    tokens: Collection[PathToken] = (),
    dat_file_names: Sequence[str | None] = (),
    aux_filter: AuxiliaryFilter = AuxiliaryFilter(),
    untrim: bool = True,
    strip_headers: HeaderStripMode = HeaderStripMode.SAFE,
) -> SelectionResult:
    '''Select the entries of DATs that the ROMs found under `options.root` complete, in the order of the DATs and their entries.

       `collection` holds the DATs, which MUST be FileDatabase objects, and
       only entries that pass its filter are selected. `sources` describes
       the same DATs, in the same order and with the same filter, for the
       worker processes, which load them again if `executor` is given.
       `dat_folders` holds the folder of each of them for
       SelectedGame.dat_folder, or nothing if these are all empty.
       `hashes` selects the hashes that files are matched by, as for
       MatchSubject.

       When several formats match a file equally well, the file is loaded in
       each of them. `choose_format` is only called if their accepted
       matches or the other files they claim differ, or if one of them is in
       `convert`, and otherwise the format whose ID sorts first is used. The
       other arguments are those of run_scan().

       `convert` maps the IDs of the formats whose ROMs are converted to
       those of the formats to convert them to, which MUST be supported. A
       ROM is only converted for the games that use all of its files, for
       which it is then preferred to other sources of the same data.

       `tokens` selects the tokens to determine SelectedGame.token_values
       for. `dat_file_names` holds the name of the file of each DAT without
       its extension, or None if it is not known, and is only needed for
       PathToken.DAT_FILE_NAME.

       The auxiliary files that `aux_filter` selects are copied with the
       ROMs that they belong to, if data of these is used. This does not
       apply to files that match an entry of a DAT themselves, even if it is
       not selected.

       A trimmed ROM can supply a file by its full dump. If `untrim` is
       True, the file is then that dump, and ROMs that are not trimmed are
       preferred. Otherwise, it is the trimmed ROM as it is, and trimmed
       ones are preferred. This takes precedence over all other preferences.

       `archive_finder` is called once after the scan with each form that
       the games can have, with all sources of their files. It returns a
       function that is then called with these forms, and that returns the
       paths of the files of a game in an archive that can be copied for
       the game as a whole, or None. There is a path for each file, in
       order, or None for a file that is not packed. These paths are then
       preferred to any others.

       Raises DatChanged if a file that a DAT was read from changes before
       the games are selected.'''
    report, dats = _scan_with_dats(
        collection, partial(
            _match_batch, options=options, sources=sources, hashes=tuple(hashes), match_headered=match_headered,
            collection=None if executor is not None else collection,
            convert=frozendict(convert), aux_filter=aux_filter,
        ), root=options.root, choose_format=choose_format, executor=executor, observer=observer, max_pending=max_pending, cancelled=cancelled,
    )
    roms = {rom.source: rom for rom in _unique_roms(report.items)}
    assembler = GameAssembler(collection, ACCEPTED_DERIVATIONS)

    for rom in roms.values():
        assembler.add(rom.records)

    reasons = {item.path: item.reason for item in report.items if isinstance(item, _SkippedFile)}
    regular = {path for rom in roms.values() if rom.records or rom.filtered for path in rom.paths}
    binder = _AuxiliaryBinder(options.root, regular, (*reasons, *(path for rom in roms.values() for path in rom.paths)))
    selector = _Selector(collection, dat_folders, roms, options.root, convert, tokens, dat_file_names, binder, untrim, strip_headers)

    try:
        complete = {(game.database, game.entry): game for game in assembler.games()}
        preferred = tuple(_preferred_copies(game, untrim) for game in complete.values())
        forms = tuple(map(selector.forms, preferred))
        find_archive = None if archive_finder is None else archive_finder(tuple(form for found in forms for form in found))
        games = tuple(selector.select(game, found, find_archive) for game, found in zip(preferred, forms, strict=True))
        incomplete = tuple(
            UnselectedGame(group=collection[game.database].name, name=entry.name, missing=tuple(entry.items[item].name for item in game.missing))
            for game in assembler.incomplete() for entry in (collection[game.database][game.entry],)
        )
    except SourceChanged:
        check_dats(dats)
        raise

    used = {path for game in games for path in game.paths}
    order = tuple(SkipReason).index

    for rom in roms.values():
        for path, reason in _skip_reasons(rom, complete):
            reasons[path] = min(reason, reasons.get(path, reason), key=order)

    return SelectionResult(
        games=games,
        skipped=group_skipped({path: reason for path, reason in reasons.items() if path not in used}),
        incomplete=incomplete,
        errors=report.errors,
    )


__all__: Final = (
    'ACCEPTED_DERIVATIONS',
    'RAW_FORMAT',
    'CollectedRecords',
    'DatChanged',
    'DetectedROMs',
    'FindArchive',
    'FoundROM',
    'FoundView',
    'GameKind',
    'SelectedAuxiliary',
    'SelectedFile',
    'SelectedGame',
    'SelectionResult',
    'SkipReason',
    'SourceRef',
    'TrimResult',
    'HeaderResult',
    'HeaderStripMode',
    'UnselectedGame',
    'check_dats',
    'collect_records',
    'describe_canonical_data',
    'describe_views',
    'detect_roms',
    'disk_folders',
    'file_views',
    'group_skipped',
    'keep_referenced_names',
    'rom_name',
    'select_by_detection',
    'select_with_dats',
    'strip_extension',
)
