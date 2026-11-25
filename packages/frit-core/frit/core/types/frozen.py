# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Immutable container support.

   Provides a deepfreeze() function for recursively converting
   containers into immutable equivalents.'''

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'deepfreeze',
)


def _hashable(value: tuple[object, ...] | frozenset[object]) -> bool:
    '''Check whether a tuple or frozenset can be hashed, and so holds no containers deepfreeze() would convert.'''
    try:
        hash(value)
    except TypeError:
        return False

    return True


def deepfreeze(value: object) -> object:
    '''Recursively convert a value into an immutable equivalent.

       This covers only the container types frit needs to freeze. Dicts
       are converted to frozendict instances, lists are converted to
       tuples, and sets are converted to frozensets, with their contents
       converted recursively. Tuples and frozensets are converted in the
       same way if they contain values that cannot be hashed, and are
       otherwise returned unchanged, as converting their contents would
       produce an equal value. All other values, including other mapping
       types, are returned unchanged.

       Values that are already immutable are therefore returned at the
       cost of hashing them, so freezing a value again, such as a cache
       key, is cheap.'''
    match value:
        case dict():
            return frozendict({k: deepfreeze(v) for k, v in value.items()})
        case tuple() | frozenset() if _hashable(value):
            return value
        case list() | tuple():
            return tuple(map(deepfreeze, value))
        case set() | frozenset():
            return frozenset(map(deepfreeze, value))
        case _:
            return value
