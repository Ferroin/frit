# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Immutable container support.

   Provides a deepfreeze() function for recursively converting
   containers into immutable equivalents.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final

__all__: Final = (
    'deepfreeze',
)


def deepfreeze(value: object) -> object:
    '''Recursively convert a value into an immutable equivalent.

       This covers only the container types frit needs to freeze. Dicts
       are converted to frozendict instances, lists and tuples are
       converted to tuples, and sets and frozensets are converted to
       frozensets, with their contents converted recursively. All other
       values, including other mapping types, are returned unchanged.'''
    match value:
        case dict():
            return frozendict({k: deepfreeze(v) for k, v in value.items()})
        case list() | tuple():
            return tuple(map(deepfreeze, value))
        case set() | frozenset():
            return frozenset(map(deepfreeze, value))
        case _:
            return value
