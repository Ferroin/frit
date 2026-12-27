# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Selection of the auxiliary files that are copied with a ROM, shared by the frontends.'''

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, Self

lazy from frit.core.file.patch import autopatch_extensions, patch_extensions
lazy from frit.core.rom.base import AuxiliaryRole

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from frit.core.rom.base import AuxiliaryFile


@dataclass(frozen=True, slots=True, kw_only=True)
class AuxiliaryFilter:
    '''Which auxiliary files are copied. It can be sent to worker processes.

       `include_non_patch` selects the files that are not patches, and
       `include_all` all files. `include_extensions` and
       `exclude_extensions` hold lowercase extensions of files that are
       selected in addition to these, and that are never selected. Patches
       that were applied to a ROM are never selected either.'''
    include_non_patch: bool = True
    include_all: bool = False
    include_extensions: frozenset[str] = frozenset()
    exclude_extensions: frozenset[str] = frozenset()

    @property
    def is_none(self: Self) -> bool:
        '''Whether no file can be selected, so that auxiliary files do not have to be looked for.'''
        return not (self.include_non_patch or self.include_all or self.include_extensions)

    def matches(self: Self, item: AuxiliaryFile, /) -> bool:
        '''Return whether an auxiliary file is selected.'''
        extension = item.path.suffix.lower()

        if item.role is AuxiliaryRole.APPLIED_PATCH or extension in self.exclude_extensions:
            return False

        return self.include_all or (self.include_non_patch and item.role is AuxiliaryRole.OTHER) or extension in self.include_extensions


def _extensions(name: str, skip_patch_formats: Collection[str], /) -> frozenset[str]:
    '''Return the extensions that a lowercase name without its modifier stands for, which is one of the groups or a single extension.'''
    match name:
        case 'patch':
            return patch_extensions(skip_formats=skip_patch_formats)
        case 'autopatch':
            return autopatch_extensions(skip_formats=skip_patch_formats)

    if '/' in name or '\\' in name:
        raise ValueError(f'{name!r} is not an extension')

    return frozenset({name if name.startswith('.') else f'.{name}'})


def _apply(selected: AuxiliaryFilter, token: str, skip_patch_formats: Collection[str], /) -> AuxiliaryFilter:
    '''Return a filter changed by a single lowercase item other than `none`, which is not empty.'''
    name = token.lstrip('+-')

    if not name.strip('.') or len(token) - len(name) > 1:
        raise ValueError(f'{token!r} is not an extension or group of auxiliary files')
    if name == 'none':
        raise ValueError('none cannot be combined with + or -')

    if name == 'all':
        if token.startswith('-'):
            raise ValueError('-all is not supported, use none instead')
        return replace(selected, include_all=True, exclude_extensions=frozenset())

    extensions = _extensions(name, skip_patch_formats)

    if token.startswith('-'):
        return replace(
            selected, include_extensions=selected.include_extensions - extensions, exclude_extensions=selected.exclude_extensions | extensions,
        )

    return replace(
        selected, include_extensions=selected.include_extensions | extensions, exclude_extensions=selected.exclude_extensions - extensions,
    )


def parse_auxiliary_files(tokens: Sequence[str] | None, *, skip_patch_formats: Collection[str] = ()) -> AuxiliaryFilter:
    '''Return the filter that a list of items selects, which is for the files that are not patches if `tokens` is None.

       An item is `none`, `all`, `patch` for the extensions of all patch
       formats, `autopatch` for those that softpatches are found by,
       including numbered ones, or an extension with or without its dot.
       Case is ignored. Items without a prefix replace the default. Those
       after them, or all items, may start with `+` or `-` to add to the
       selection or remove from it, and are applied in order. Formats in
       `skip_patch_formats` are left out of both groups.

       Raises ValueError for an empty list, for items that are empty or
       contain a path separator, for `-all`, for an item without a prefix
       after one that has one, and if `none` is not the only item.'''
    if tokens is None:
        return AuxiliaryFilter()

    names = tuple(token.strip().lower() for token in tokens)

    if not names:
        raise ValueError('No auxiliary files are selected, use none to copy no auxiliary files')
    if '' in names:
        raise ValueError('Empty items are not allowed')
    if 'none' in names:
        if len(names) > 1:
            raise ValueError('none cannot be combined with other items')
        return AuxiliaryFilter(include_non_patch=False)

    modified = tuple(name.startswith(('+', '-')) for name in names)

    if any(earlier and not later for earlier, later in zip(modified, modified[1:], strict=False)):
        raise ValueError('Items without + or - have to come before those with it')

    selected = AuxiliaryFilter(include_non_patch=modified[0])

    for name in names:
        selected = _apply(selected, name, skip_patch_formats)

    return selected


__all__: Final = (
    'AuxiliaryFilter',
    'parse_auxiliary_files',
)
