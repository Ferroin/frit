# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

from collections.abc import Callable, Mapping
from typing import Literal

type _Declarations = dict[str, list[tuple[str, bool, str | None]]]

class DatXMLError(ValueError):
    '''The document or a value requires the caller's XML fallback.'''

class DatFDATError(ValueError):
    '''The document requires the caller's Python FDAT reader.'''

def parse_fdat[Entry, Item](
    data: bytes,
    version: tuple[int, int],
    hash_registry: Mapping[str, int],
    tables: Mapping[str, Mapping[str, Mapping[str, str]]],
    kinds: Mapping[str, object],
    statuses: Mapping[str, object],
    entry_type: Callable[..., Entry],
    item_type: Callable[..., Item],
    /,
) -> tuple[tuple[Entry, ...], frozenset[str], frozenset[str], frozenset[str]]:
    '''Parse the entries of an FDAT document using caller-supplied constructors.

       `version` is the newest (major, minor) version whose values are all
       known. `hash_registry` maps hash names to their numbers of
       hexadecimal digits, `tables` maps the `entry` and `item` levels to
       the reserved namespaces, each mapping its keys to `text`, `integer`,
       or `any`, and `kinds` and `statuses` map the known values to the
       objects passed for them, and must include `rom` and `good`. The
       entries are returned with the unknown hash names, and the unknown
       kinds and statuses of a newer minor version, that were read.

       DatFDATError is raised for any document that the caller's Python
       reader would reject or could read differently.'''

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
