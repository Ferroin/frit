# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Paths of the files written for selected games, shared by the frontends.

   output_paths() decides every path below the target directory, or
   archive_paths() and member_paths() if a game is packed, and
   auxiliary_path() those of auxiliary files. What the
   target can store is described by TargetRules, which probe_target() finds
   out by writing files. Only probe_target() and portable_rules() access the
   filesystem, so the rules of any system can be used on every system.'''

from dataclasses import dataclass, replace
from enum import StrEnum, unique
from typing import TYPE_CHECKING
lazy import errno
lazy import os
lazy import re

lazy from pathlib import Path, PurePosixPath
lazy from tempfile import TemporaryDirectory
lazy from unicodedata import normalize

from frit.core.types.exceptions import FRITException
lazy from frit.core.dat.assembly import SHEET_EXTENSIONS
lazy from frit.core.dat.collection import safe_member
lazy from frit.core.dat.write import portable_component

lazy from .path_template import PathToken
lazy from .selection import GameKind, SkipReason

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence
    from typing import Final, Self

    from .path_template import PathTemplate
    from .selection import SelectedAuxiliary, SelectedFile, SelectedGame

#: The prefix of the names of temporary files and directories, as for frit.core.util.new_output().
TEMPORARY_PREFIX: Final = '.frit-'

#: A name as long as that of a temporary file, which is written beside each file before it gets its name.
_TEMPORARY_NAME: Final = TEMPORARY_PREFIX + '0' * 32

#: A name as long as the shorter one that frit.core.util.set_aside_outputs() gives to an old file of a game with several files.
_BACKUP_NAME: Final = f'{TEMPORARY_PREFIX}backup-{"0" * 32}'

#: The name of an archive without its extension while it is built in a temporary directory.
TEMPORARY_ARCHIVE: Final = 'new'

#: Printable ASCII characters and control characters that some system or filesystem cannot store in names, other than `/`.
_SUSPECT_CHARACTERS: Final = ('"*:<>?\\|\x7f', ''.join(map(chr, range(1, 32))))

#: How many characters are tested with a single file.
_PROBE_SIZE: Final = 32


class UnsafePath(FRITException):
    '''Raised when a file of a game cannot be written below the target with a path that is safe and works.

       `reason` is the reason to skip the game for: `CLASH`, or `FIXED_NAME`
       if the file has to keep a name that the target cannot use.'''
    __slots__ = ('reason',)

    def __init__(self: Self, message: str, reason: SkipReason) -> None:
        super().__init__(message, reason)
        self.reason = reason

    def __str__(self: Self) -> str:
        return str(self.args[0])


@unique
class GameSubdir(StrEnum):
    '''Which games get a folder of their own: none, those with several files, or all of them.

       `MULTI_AUX` is the same as `MULTIPLE`, except that the auxiliary files
       to copy with a game count as well, also if the game is packed.

       MAME disks and whole sets are always written to the folder of their
       game, as the programs that use them expect it.'''
    NEVER = 'never'
    MULTIPLE = 'multiple'
    MULTI_AUX = 'multi-aux'
    ALWAYS = 'always'


@dataclass(frozen=True, slots=True, kw_only=True)
class PathLayout:
    '''The folders that games are written to.

       The path of a file consists of these parts, in this order, of which
       those that are turned off or empty are left out:

       - the folders that `template` gives, which can be different for each
         copy of a game, as described for template_folders()
       - the folder of its source if `mirror` is True, or that of its DAT
         if `dat_mirror` is True, which cannot be combined
       - the name of its DAT or platform if `dat_name` is True
       - the description of its DAT if `dat_description` is True
       - the first `letter_count` letters of its name, unless this is 0
       - the name of the game, depending on `game_subdir`
       - its name'''
    template: PathTemplate | None = None
    mirror: bool = False
    dat_mirror: bool = False
    dat_name: bool = True
    dat_description: bool = False
    letter_count: int = 0
    game_subdir: GameSubdir = GameSubdir.MULTIPLE


@dataclass(frozen=True, slots=True, kw_only=True)
class TargetRules:
    '''What a directory can store.

       `unsafe` holds the characters that names cannot contain. If `windows`
       is True, the rules of Windows for characters, device names, and
       trailing dots and spaces apply as well. `name_limit` is the length
       of the longest name, and `path_limit` that of the longest path below
       the directory. Lengths are counted in UTF-16 code units if
       `wide_names` or `wide_paths` is True, and in bytes otherwise.'''
    unsafe: frozenset[str] = frozenset()
    windows: bool = False
    name_limit: int = 255
    wide_names: bool = False
    path_limit: int = 4095
    wide_paths: bool = False

    def portable(self: Self) -> TargetRules:
        '''Return rules for names that every platform can store. Only the limit for whole paths is kept.'''
        # No name is longer in UTF-16 code units than in bytes, so the limit in bytes covers both.
        return replace(self, unsafe=frozenset(), windows=True, name_limit=255, wide_names=False)


def _length(text: str, wide: bool, /) -> int:
    '''Return the length of a name or path in UTF-16 code units or bytes.'''
    return len(text.encode('utf-16-le', 'surrogatepass')) // 2 if wide else len(text.encode('utf-8', 'surrogatepass'))


def _path_limit(target: Path, /) -> tuple[int, bool]:
    '''Return the length of the longest path below a directory, and whether it is counted in UTF-16 code units.'''
    if os.name == 'nt':
        import ctypes

        # Windows only accepts paths of up to 259 characters unless long paths are enabled for the system.
        long_paths = getattr(ctypes, 'WinDLL')('ntdll').RtlAreLongPathsEnabled
        # The result is a BOOLEAN of one byte, and the rest of the register that ctypes reads by default is undefined.
        long_paths.restype = ctypes.c_ubyte
        limit, wide = 32_766 if long_paths() else 259, True
    else:
        try:
            limit, wide = os.pathconf(target, 'PC_PATH_MAX') - 1, False
        except (OSError, ValueError):
            limit, wide = -1, False

        # The limit is -1 if there is none, but system calls do not accept longer paths anyway.
        limit = limit if limit > 0 else 4095

    return limit - _length(str(target.absolute()), wide) - 1, wide


def portable_rules(target: Path, /) -> TargetRules:
    '''Return the rules for names that every platform can store below `target`, without writing anything to it.'''
    limit, wide = _path_limit(target)
    return TargetRules(path_limit=limit, wide_paths=wide).portable()


def _can_store(directory: Path, name: str, /) -> bool:
    '''Return whether a file can be created with the given name, and is then listed with it, leaving `directory` empty.

       Some systems create a file with another name instead of reporting an
       error, such as Windows for names with a colon or a trailing dot.'''
    try:
        with open(directory / name, 'xb'):
            pass
    except (OSError, ValueError) as error:
        if isinstance(error, OSError) and error.errno in {errno.ENOSPC, errno.EROFS, getattr(errno, 'EDQUOT', errno.ENOSPC)}:
            raise
        return False

    # Some filesystems only store decomposed characters.
    found = tuple(directory.iterdir())
    stored = normalize('NFC', name) in {normalize('NFC', path.name) for path in found}

    for path in found:
        path.unlink()

    return stored


def _unsafe_characters(directory: Path, characters: Iterable[str], /) -> frozenset[str]:
    '''Return those of the characters that names of files in `directory` cannot contain.'''
    ordered = sorted(set(characters))
    groups = (ordered[start:start + _PROBE_SIZE] for start in range(0, len(ordered), _PROBE_SIZE))
    return frozenset(
        character for group in groups if not _can_store(directory, f'a{"".join(group)}a')
        for character in group if not _can_store(directory, f'a{character}a')
    )


def _name_limit(directory: Path, /) -> tuple[int, bool]:
    '''Return the length of the longest name in `directory`, and whether it is counted in UTF-16 code units.'''
    if os.name == 'nt':
        # Every filesystem of Windows has this limit, and testing it could exceed the limit for whole paths.
        return 255, True

    low, high = 1, 255

    if not _can_store(directory, 'a' * high):
        while high - low > 1:
            middle = (low + high) // 2
            low, high = (middle, high) if _can_store(directory, 'a' * middle) else (low, middle)
    else:
        low = high

    return low, _can_store(directory, '\u00e9' * low)


def probe_target(target: Path, /, characters: Iterable[str] = ()) -> TargetRules:
    '''Find out what an existing directory can store by creating files in a temporary directory in it, which is then removed.

       `characters` are tested in addition to the characters that are known
       to cause problems on some system. Raises OSError if `target` cannot
       be written to.'''
    with TemporaryDirectory(dir=target, prefix=TEMPORARY_PREFIX) as name:
        directory = Path(name)
        suspects = {character for group in _SUSPECT_CHARACTERS for character in group}
        unsafe = _unsafe_characters(directory, suspects) | _unsafe_characters(directory, set(characters) - suspects - {'/', '\0'})
        windows = os.name == 'nt' or not _can_store(directory, 'a.')
        name_limit, wide_names = _name_limit(directory)

    path_limit, wide_paths = _path_limit(target)
    return TargetRules(
        unsafe=unsafe, windows=windows, name_limit=name_limit, wide_names=wide_names, path_limit=path_limit, wide_paths=wide_paths,
    )


def path_key(path: PurePosixPath, /) -> str:
    '''Return a key that is equal for paths that are the same file on some system, by ignoring case and normalizing Unicode.'''
    return normalize('NFD', normalize('NFD', str(path)).casefold())


def _components(name: str, rules: TargetRules, /, *, fixed: bool = False) -> tuple[str, ...]:
    '''Split a name into components that the target can store. Raises UnsafePath if that is not possible.

       If the name is `fixed`, this is also the case if it has to be changed.'''
    reason = SkipReason.FIXED_NAME if fixed else SkipReason.CLASH

    if not name or not safe_member(name):
        raise UnsafePath(f'{name!r} is not a path that stays inside the target', reason)

    parts = PurePosixPath(name).parts
    table = {ord(character): '_' for character in rules.unsafe}
    safe = tuple((portable_component(part) if rules.windows else part).translate(table) for part in parts)

    if fixed and safe != parts:
        raise UnsafePath(f'{name!r} has to be kept as it is, but the target cannot store it', reason)

    for part in safe:
        if not part:
            raise UnsafePath(f'Nothing is left of a part of {name!r} that the target can store', reason)
        if _length(part, rules.wide_names) > rules.name_limit:
            raise UnsafePath(f'{part!r} is too long for the target', reason)

    return safe


def _parent_names(game: SelectedGame, layout: PathLayout, /) -> tuple[str, ...]:
    '''Return the names of the folders of a game above the letter folder, which may include further folders separated by `/`.'''
    mirrored = game.source_folder if layout.mirror else game.dat_folder if layout.dat_mirror else ''
    names = [mirrored] if mirrored else []

    if layout.dat_name:
        names.append(game.group.replace('/', '-'))
    if layout.dat_description and game.description:
        names.append(game.description.replace('/', '-'))

    return tuple(names)


def _main_name(game: SelectedGame, extension: str | None, /) -> tuple[str, str]:
    '''Return the name of the main file of a game, without folders and extension, and its extension.

       This is the archive if its `extension` is given. Otherwise, it is the
       sheet of a game that is put together from files, if there is one, or
       else the first file, which is the primary file of a ROM.'''
    if extension is not None:
        return PurePosixPath(game.name).name, extension

    sheets = (
        file for file in game.files
        if game.kind is GameKind.ITEMS and not file.disk and PurePosixPath(file.name).suffix.lower() in SHEET_EXTENSIONS
    )
    name = PurePosixPath(file_name(game, next(sheets, game.files[0])))
    return name.stem, name.suffix


def template_folders(game: SelectedGame, layout: PathLayout, extension: str | None = None, /) -> tuple[tuple[str, ...], ...]:
    '''Return the folders that the template of a layout gives for each copy of a game, which are none for the only copy without a template.

       `extension` is that of the archive if the game is packed. The names
       are not made safe for the target yet.'''
    if layout.template is None:
        return ((),)

    name, suffix = _main_name(game, extension)
    return layout.template.expand({
        **game.token_values,
        PathToken.DAT_NAME: (game.group,),
        PathToken.INPUT_DIRNAME: (game.source_folder,),
        PathToken.OUTPUT_BASENAME: (f'{name}{suffix}',),
        PathToken.OUTPUT_NAME: (name,),
        # As in igir, so that these files are not mixed with those whose extension is not known.
        PathToken.OUTPUT_EXT: (suffix.removeprefix('.') or '-',),
    })


def _has_folder(game: SelectedGame, subdir: GameSubdir, /) -> bool:
    '''Return whether all files of a game are written to a folder of their own. Even if not, MAME disks are.'''
    if game.kind is GameKind.SET:
        return True
    if subdir in {GameSubdir.NEVER, GameSubdir.ALWAYS}:
        return subdir is GameSubdir.ALWAYS

    auxiliaries = len(game.auxiliary_files) if subdir is GameSubdir.MULTI_AUX else 0

    if game.kind is GameKind.ITEMS:
        return any(file.disk for file in game.files) or len({file.name for file in game.files}) + auxiliaries > 1
    return len(game.files) + auxiliaries > 1


def file_name(game: SelectedGame, file: SelectedFile, /) -> str:
    '''Return the name of a file in the folder of its game, or in its archive, before it is made safe for the target.'''
    if game.kind is not GameKind.IMAGE or file.ending is None:
        return f'{file.name}.chd' if file.disk else file.name

    return str(PurePosixPath(file.name).with_name(f'{PurePosixPath(game.name).name}{file.ending}'))


def _folder_of(name: str, /) -> str | None:
    '''Return the folders in a name, or None if there are none.'''
    path = PurePosixPath(name)
    return str(path.parent) if len(path.parts) > 1 else None


def _game_folder(game: SelectedGame, file: SelectedFile, has_folder: bool, /) -> str | None:
    '''Return the folder of a file of a game below the letter folder, or None if there is none.'''
    if has_folder or file.disk:
        return game.name
    # The files of an image are named after the game, so they also need the folders in its name.
    return _folder_of(game.name) if game.kind is GameKind.IMAGE else None


def _letter_name(game: SelectedGame, file: SelectedFile, /) -> str:
    '''Return the name that decides the letter folder of a file without a game folder, which is that of its folders if it has any.'''
    if game.kind is not GameKind.ITEMS:
        # The files belong together, so they are not separated even if their own names differ.
        return game.name
    if any(other.fixed for other in game.files):
        # The same goes for a sheet and the files it names, which follow the sheet.
        file = next((other for other in game.files if not other.fixed and not other.disk), file)

    return _folder_of(file.name) or PurePosixPath(file.name).stem


def _letters(name: str, count: int, /) -> str:
    '''Return the name of the letter folder for a name, which always has `count` characters.

       It is made as by igir 5.8.1, except that igir also uses the letters
       that some other characters have in upper case, such as `SS` for
       `ß`.'''
    # Changing the case first could turn other characters into letters, and one character into several.
    return re.sub('[^A-Za-z]', '#', name[:count].ljust(count, 'A')).upper()


def _member_name(game: SelectedGame, file: SelectedFile, rules: TargetRules, /) -> tuple[str, ...]:
    '''Return the components of the name of a file in the folder of its game, or in its archive. Raises UnsafePath if it cannot be used.'''
    if file.unmovable:
        raise UnsafePath(
            f'a copy of {file.name!r} would not be found, as another file refers to it by an absolute path or through a folder that is '
            'not copied', SkipReason.FIXED_NAME,
        )

    return _components(file_name(game, file), rules, fixed=file.fixed)


def _check_path_limits(path: PurePosixPath, rules: TargetRules, temporary: Iterable[str], *, fixed: bool = False) -> None:
    '''Raise UnsafePath if a path relative to the target, or one of the `temporary` paths needed beside it, is too long.'''
    beside = tuple(path.parent / item for item in temporary)
    longest_name = max(len(part) for item in beside for part in item.parts[len(path.parts) - 1:])

    if max(_length(str(item), rules.wide_paths) for item in (path, *beside)) > rules.path_limit or longest_name > rules.name_limit:
        raise UnsafePath(f'{str(path)!r} is too long for the target', SkipReason.FIXED_NAME if fixed else SkipReason.CLASH)


def _target_path(
    game: SelectedGame, rules: TargetRules, layout: PathLayout, above: Sequence[str], folder: str | None, letter_name: str,
    name: tuple[str, ...], temporary: Iterable[str], *, fixed: bool = False,
) -> PurePosixPath:
    '''Return the path of a file relative to the target.

       `above` holds the folders from the template. `folder` is its folder
       below the letter folder, or None if there is none, and `letter_name` decides the letter folder. `temporary` holds
       the longest paths needed beside the file while it is written, which
       have to fit as well. Raises UnsafePath if the path cannot be used.'''
    folders = tuple(part for name in (*above, *_parent_names(game, layout)) for part in _components(name, rules))

    if layout.letter_count:
        folders += _components(_letters(letter_name, layout.letter_count), rules)
    if folder is not None:
        folders += _components(folder, rules)

    path = PurePosixPath(*folders, *name)
    _check_path_limits(path, rules, temporary, fixed=fixed)
    return path


def _reserved_paths(file: SelectedFile, name: str, several: bool, /) -> tuple[str, ...]:
    '''Return the longest paths that are needed beside a file with the given name while it is written.

       Old files are only set aside if the game has `several` files, or if
       the file is a converted ROM, which may have several itself.'''
    if file.convert is None:
        return (_BACKUP_NAME if several else _TEMPORARY_NAME,)

    # Converters write to a temporary directory, where the files have temporary names at first.
    return f'{_TEMPORARY_NAME}/{name}', f'{_TEMPORARY_NAME}/{_TEMPORARY_NAME}', _BACKUP_NAME


def output_paths(
    game: SelectedGame, rules: TargetRules, layout: PathLayout | None = None, folders: Sequence[str] = (), /,
) -> tuple[PurePosixPath, ...]:
    '''Return the path of each file of a game, in order, relative to the target.

       `layout` selects the folders, and defaults to PathLayout(). `folders`
       is the item of template_folders() for the copy that the paths are for.
       Characters that the target cannot store are replaced with `_`.
       Raises UnsafePath if a path would leave the target, is too long, or
       changes a name that has to be kept.'''
    if layout is None:
        layout = PathLayout()

    has_folder = _has_folder(game, layout.game_subdir)
    paths = []

    for file in game.files:
        name = _member_name(game, file, rules)
        folder = _game_folder(game, file, has_folder)
        letter_name = _letter_name(game, file) if folder is None else folder
        reserved = _reserved_paths(file, name[-1], len(game.files) > 1)
        paths.append(_target_path(game, rules, layout, folders, folder, letter_name, name, reserved, fixed=file.fixed))

    return tuple(paths)


def member_paths(game: SelectedGame, rules: TargetRules, /) -> tuple[PurePosixPath | None, ...]:
    '''Return the name that each file of a game has in an archive, in order, with None for MAME disks, which are kept out of archives.

       These are the names of the files in the folder of the game, except
       that `\\` is always replaced, as some archive formats and programs
       take it for a separator. Raises UnsafePath as output_paths() does.'''
    rules = replace(rules, unsafe=rules.unsafe | {'\\'})
    return tuple(None if file.disk else PurePosixPath(*_member_name(game, file, rules)) for file in game.files)


def refused_name(game: SelectedGame, /) -> str | None:
    '''Return why a game may be skipped on some platform because of the name of one of its files, or None if it never is.

       The names are checked by the rules of all platforms. The length of
       whole paths is not checked, as it depends on the target.'''
    try:
        member_paths(game, TargetRules().portable())
    except UnsafePath as error:
        return str(error)

    return None


def archive_paths(
    game: SelectedGame, rules: TargetRules, extension: str, layout: PathLayout | None = None, folders: Sequence[str] = (), /,
) -> tuple[PurePosixPath, tuple[PurePosixPath | None, ...]]:
    '''Return the path of the archive that holds a game, and that of each of its MAME disks, relative to the target.

       The archive is named after the game with `extension`, and only gets
       a folder of its own with GameSubdir.ALWAYS, or if the game has
       auxiliary files, with GameSubdir.MULTI_AUX. The second value has an
       item for each file of the game, in order, which is None for those in
       the archive. `folders` is as for output_paths(). Raises UnsafePath as output_paths() does.'''
    if layout is None:
        layout = PathLayout()

    # The name alone has to be a valid path as well, as an extension could hide that it is not.
    _components(game.name, rules)
    several = any(file.disk for file in game.files)
    # The archive is built in a temporary directory beside its path.
    temporary = [f'{_TEMPORARY_NAME}/{TEMPORARY_ARCHIVE}{extension}', *((_BACKUP_NAME,) if several else ())]

    for file in game.files:
        if file.convert is not None:
            # ROMs are converted in numbered folders of the same directory before the archive is created.
            temporary.extend(f'{_TEMPORARY_NAME}/0000/{path}' for path in (_member_name(game, file, rules)[-1], _TEMPORARY_NAME))

    own_folder = layout.game_subdir is GameSubdir.ALWAYS or (layout.game_subdir is GameSubdir.MULTI_AUX and bool(game.auxiliary_files))
    folder = game.name if own_folder else _folder_of(game.name)
    name = _components(f'{PurePosixPath(game.name).name}{extension}', rules)
    archive = _target_path(game, rules, layout, folders, folder, folder or game.name, name, temporary)
    disks = tuple(
        _target_path(
            game, rules, layout, folders, game.name, game.name, _member_name(game, file, rules), (_BACKUP_NAME,), fixed=file.fixed,
        ) if file.disk else None
        for file in game.files
    )
    return archive, disks


def auxiliary_path(
    game: SelectedGame, aux: SelectedAuxiliary, rules: TargetRules, file_paths: Sequence[PurePosixPath], *,
    archive_path: PurePosixPath | None = None,
) -> PurePosixPath:
    '''Return the path of an auxiliary file of a game, relative to the target.

       `file_paths` holds the paths of the files of the game, in order. If
       the game is packed, `archive_path` is the path of its archive, and
       those of the files in it are the names given by member_paths().

       The file is written to the folder of the file or archive that it
       belongs to, or to a folder there if it is in one in the source. If it
       has the name of its ROM, it gets the new name of the ROM, or that of
       the archive if this only holds a single file. Raises UnsafePath as
       output_paths() does.'''
    owner = None if aux.owner_file_index is None else file_paths[aux.owner_file_index]

    if archive_path is not None:
        in_archive = aux.owner_file_index is None or not game.files[aux.owner_file_index].disk
        folder = archive_path.parent if in_archive or owner is None else owner.parent
    elif owner is not None:
        folder = owner.parent
    else:
        # The names of the files are relative to the folder that holds all of them.
        folder = file_paths[0].parents[len(PurePosixPath(file_name(game, game.files[0])).parts) - 1]

    name = aux.source_name

    if aux.matches_rom_stem:
        if archive_path is not None and len(game.files) == 1:
            stem = archive_path.stem
        else:
            stem = PurePosixPath(game.name).name if owner is None else owner.stem

        name = f'{stem}{aux.extension}'

    path = folder.joinpath(*_components(str(aux.rel_dir / name), rules))
    _check_path_limits(path, rules, (_TEMPORARY_NAME,))
    return path


def name_characters(games: Sequence[SelectedGame], layout: PathLayout | None = None, /) -> Collection[str]:
    '''Return the characters outside of ASCII in the names that the paths of `games` are made of with a layout.'''
    if layout is None:
        layout = PathLayout()

    characters: set[str] = set()

    for game in games:
        # The names of the main files only add characters that the other names have, whether they are archives or not.
        copies = {name for folders in template_folders(game, layout) for name in folders}

        auxiliaries = (name for aux in game.auxiliary_files for name in (aux.source_name, *aux.rel_dir.parts))

        for name in (*copies, *_parent_names(game, layout), game.name, *(file.name for file in game.files), *auxiliaries):
            if not name.isascii():
                characters.update(name)

    return {character for character in characters if not character.isascii()}


__all__: Final = (
    'TEMPORARY_ARCHIVE',
    'TEMPORARY_PREFIX',
    'GameSubdir',
    'PathLayout',
    'TargetRules',
    'UnsafePath',
    'archive_paths',
    'auxiliary_path',
    'file_name',
    'member_paths',
    'name_characters',
    'output_paths',
    'path_key',
    'portable_rules',
    'probe_target',
    'refused_name',
    'template_folders',
)
