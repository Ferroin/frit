# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Recognition of the placeholders that the Logiqx XML and ClrMamePro DAT formats use for files whose data is not recorded.'''

from typing import TYPE_CHECKING

from frit.core.dat.types import DumpStatus, ItemKind

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from typing import Final, Self

    from frit.core.dat.types import DatabaseEntry, EntryItem

PLACEHOLDER_LENGTHS: Final = frozendict({'crc32': 8, 'md5': 32, 'sha1': 40, 'sha256': 64})
'''The number of characters in the values of the hashes that these formats record.'''
_SHEETS: Final = ('.cue', '.gdi')


def is_placeholder(size: str | None, hashes: Mapping[str, str]) -> bool:
    '''Return whether the size and hashes given for a file only state that its data is not recorded.

       `size` is the text of the size, and `hashes` holds normalized values.
       Every hash that is given has to be made of the letter `x`, repeated
       to the length of that hash. The size is either `-`, or `0` with at
       least one such hash, as `0` on its own is the size of an empty file.'''
    if size != '-' and (size != '0' or not hashes):
        return False

    return all(value == 'x' * PLACEHOLDER_LENGTHS[name] for name, value in hashes.items())


class PlaceholderWriter:
    '''Gives the placeholders for the files of one DAT that is written.

       `entries` are the entries of the DAT, which are only read again if
       there is a file that needs a placeholder.'''
    __slots__ = ('__entries', '__hashes')

    def __init__(self: Self, entries: Iterable[DatabaseEntry]) -> None:
        self.__entries = entries
        self.__hashes: frozendict[str, str] | None = None

    def hashes(self: Self, item: EntryItem) -> frozendict[str, str] | None:
        '''Return the hashes to write next to a size of `-`, or None if a file is written as it is.

           Only CUE and GDI sheets that are listed as good files, without a
           size and hashes, are written as placeholders. They have a value
           for each hash that the DAT records for any file.'''
        if (
            item.size is not None or item.hashes or item.kind is not ItemKind.ROM or item.dump_status is not DumpStatus.GOOD
            or not item.name.lower().endswith(_SHEETS)
        ):
            return None

        if self.__hashes is None:
            recorded = {name for entry in self.__entries for item in entry.items for name in item.hashes}
            self.__hashes = frozendict({name: 'x' * length for name, length in PLACEHOLDER_LENGTHS.items() if name in recorded})

        return self.__hashes


__all__: Final = (
    'PLACEHOLDER_LENGTHS',
    'PlaceholderWriter',
    'is_placeholder',
)
