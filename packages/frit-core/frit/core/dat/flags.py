# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Classification of the entries of ROM databases by the kind of release they describe.

The classification follows the one used by the `report` command of igir
(https://github.com/emmercm/igir), which is based on the naming conventions
used by No-Intro, Redump, and the GoodTools, along with the `isbios`
attribute, categories, and manufacturer recorded for an entry.'''

import re

from enum import StrEnum, unique
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final

    from frit.core.types.info import InfoProp

    from .types import DatabaseEntry


@unique
class EntryFlag(StrEnum):
    '''A kind of release that an entry of a ROM database may describe, in the order igir reports them.

       `BIOS` is a BIOS or other system firmware. `RETAIL` is a release
       that is none of `DEBUG`, `DEMO`, `BETA`, `SAMPLE`, `PROTOTYPE`,
       `PROGRAM`, `AFTERMARKET`, `HOMEBREW`, or `BAD`, nor an alpha,
       bootleg, cracked, fixed, missing, overdumped, pending, pirated,
       translated, hacked, or trained release, nor an enhancement chip, nor
       one with a fix for a copier device. Unlicensed releases and BIOSes
       may still be retail releases. `BAD` is a dump known to be bad.'''
    BIOS = 'bios'
    RETAIL = 'retail'
    UNLICENSED = 'unlicensed'
    DEBUG = 'debug'
    DEMO = 'demo'
    BETA = 'beta'
    SAMPLE = 'sample'
    PROTOTYPE = 'prototype'
    PROGRAM = 'program'
    AFTERMARKET = 'aftermarket'
    HOMEBREW = 'homebrew'
    BAD = 'bad'


_NAME_PATTERNS: Final = frozendict({
    EntryFlag.BIOS: re.compile(r'\[BIOS\]', re.IGNORECASE),
    EntryFlag.UNLICENSED: re.compile(r'\(Unl[a-z0-9. ]*\)', re.IGNORECASE),
    EntryFlag.DEBUG: re.compile(r'\(Debug[a-z0-9. ]*\)', re.IGNORECASE),
    EntryFlag.DEMO: re.compile(
        r'\(Demo[a-z0-9. -]*\)|@barai|\(Kiosk[a-z0-9. -]*\)|\(Preview\)|GameCube Preview|Kiosk Demo Disc|PS2 Kiosk|PSP System Kiosk'
        r'|Taikenban|Trial Edition',
        re.IGNORECASE,
    ),
    EntryFlag.BETA: re.compile(r'\(Beta[a-z0-9. ]*\)', re.IGNORECASE),
    EntryFlag.SAMPLE: re.compile(r'\([^)]*Sample[a-z0-9. ]*\)', re.IGNORECASE),
    EntryFlag.PROTOTYPE: re.compile(r'\([^)]*Proto[a-z0-9. ]*\)', re.IGNORECASE),
    EntryFlag.PROGRAM: re.compile(r'\([a-z0-9. ]*Program\)|(Check|Sample) Program', re.IGNORECASE),
    EntryFlag.AFTERMARKET: re.compile(r'\(Aftermarket[a-z0-9. ]*\)', re.IGNORECASE),
    EntryFlag.HOMEBREW: re.compile(r'\(Homebrew[a-z0-9. ]*\)', re.IGNORECASE),
    EntryFlag.BAD: re.compile(r'\[b[0-9]*\]'),
})

#: Categories, in lowercase, that mark an entry with a flag.
_CATEGORIES: Final = frozendict({
    EntryFlag.DEMO: 'demos',
    EntryFlag.PROTOTYPE: 'preproduction',
    EntryFlag.PROGRAM: 'applications',
})

#: Name patterns of the kinds of releases that are not retail releases but have no flag of their own: alphas, cracked,
#: enhancement chips, fixed, missing, overdumped, pirated, translated, copier fixes, hacks, and trainers.
_NOT_RETAIL: Final = re.compile(
    r'(?i:\(Alpha[a-z0-9. ]*\)|\(Enhancement Chip\)|\[MIA\]|\(Pirate[a-z0-9. ]*\)|\(Bung\)|\[bf\]|\(Hack\))'
    r'|\[cr([0-9]+| [^\]]+)?\]|\[f[0-9]*\]|\[o[0-9]*\]|\[p[0-9]*\]|\[T[+-][^\]]+\]|\[h[a-zA-Z90-9+]*\]|\[t[0-9]*\]',
)

#: Flags that keep an entry from being a retail release.
_NOT_RETAIL_FLAGS: Final = frozenset(EntryFlag) - {EntryFlag.BIOS, EntryFlag.RETAIL, EntryFlag.UNLICENSED}


def _strings(value: InfoProp | None) -> Iterator[str]:
    '''Yield the strings in a value of the extra data of an entry, which is a string or a tuple of values.'''
    if isinstance(value, str):
        yield value
    elif isinstance(value, tuple):
        for item in value:
            yield from _strings(item)


def entry_flags(entry: DatabaseEntry) -> frozenset[EntryFlag]:
    '''Return the flags describing the kind of release an entry of a ROM database describes.

       Flags are determined from the name of the entry, the `isbios`
       attribute and `category` and `manufacturer` elements recorded in
       its `extra` data by the Logiqx and ClrMamePro formats, and its
       category, as described for EntryFlag.

       A name marked as verified with `[!]` is not a bad dump unless it
       is marked with `[b]`, and is otherwise one if it is marked with
       `[c]` or `[x]`. An entry made by a manufacturer whose name holds
       `bootleg` or `hack` is not a retail release.'''
    name = entry.name
    categories = {c.lower() for c in (entry.category, *_strings(entry.extra.get('category'))) if c is not None}
    manufacturer = ' '.join(_strings(entry.extra.get('manufacturer'))).lower()
    flags = {flag for flag, pattern in _NAME_PATTERNS.items() if pattern.search(name)}
    flags.update(flag for flag, category in _CATEGORIES.items() if category in categories)

    if entry.extra.get('isbios') == 'yes':
        flags.add(EntryFlag.BIOS)

    if '[!]' not in name and ('[c]' in name or '[x]' in name):
        flags.add(EntryFlag.BAD)

    not_retail = _NOT_RETAIL.search(name) or '[!p]' in name or 'bootleg' in manufacturer or 'hack' in manufacturer

    if not not_retail and not flags & _NOT_RETAIL_FLAGS:
        flags.add(EntryFlag.RETAIL)

    return frozenset(flags)


__all__: Final = (
    'EntryFlag',
    'entry_flags',
)
