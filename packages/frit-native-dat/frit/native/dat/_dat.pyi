# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

from collections.abc import Callable
from typing import Literal

type _Declarations = dict[str, list[tuple[str, bool, str | None]]]

class DatXMLError(ValueError):
    '''The document or a value requires the caller's XML fallback.'''

def parse_xml[Entry, Item](
    read: Callable[[int], bytes],
    root: Literal['datafile', 'mame'],
    prolog: Callable[[bytes, str], _Declarations],
    entry_type: Callable[..., Entry],
    item_type: Callable[..., Item],
    kind_type: Callable[[str], object],
    status_type: Callable[[str], object],
    /,
) -> tuple[Entry, ...]:
    '''Parse entries using caller-supplied constructors and a prolog validator.'''
