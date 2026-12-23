# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Selection of the hashes that files are matched against DATs by, shared by the frontends.'''

from typing import TYPE_CHECKING

lazy from frit.core.dat.types import FILE_HASHES, MATCH_HASHES
lazy from frit.core.rom.hash import apply_hash_selection

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable

    from frit.core.dat.collection import DatabaseCollection


def select_match_hashes(items: Iterable[str] | None) -> tuple[str, ...]:
    '''Return the names of the hashes to match files by, which are the FILE_HASHES if `items` is None.

       The items are applied to the FILE_HASHES as described for
       frit.core.rom.hash.apply_hash_selection(), using the names in
       MATCH_HASHES. The names are returned in the order of MATCH_HASHES.

       Raises ValueError for other hash names, for hashes whose optional
       dependency is not installed, and if no hashes are selected.'''
    if items is None:
        return FILE_HASHES

    if not (selected := apply_hash_selection(items, allowed=MATCH_HASHES, default=FILE_HASHES)):
        raise ValueError('No hashes are selected for matching')

    return tuple(name for name in MATCH_HASHES if name in selected)


def match_hash_warnings(collection: DatabaseCollection, hashes: Collection[str]) -> tuple[str, ...]:
    '''Return a message for each database in `collection` whose files cannot match because it records none of `hashes`.'''
    names = ', '.join(hashes)
    return tuple(
        f'{database.name} records none of the hashes selected for matching ({names}), so no file in it can match by hash'
        for database in collection.without_hashes(hashes)
    )
