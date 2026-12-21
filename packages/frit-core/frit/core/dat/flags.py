# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Classification of the entries of ROM databases by the kind of release they describe.

   The classification follows the one used by the `report` command of igir
   (https://github.com/emmercm/igir), which is based on the naming conventions
   used by No-Intro, Redump, and the GoodTools, along with the `isbios`
   attribute, categories, and manufacturer recorded for an entry.

   The patterns used to classify entries are also used to filter them, as
   described for frit.core.dat.filter: flag_pattern() returns the pattern
   matching the entries with a flag, and DEVICE_PATTERN and
   VERIFIED_PATTERN match MAME devices and dumps verified with `[!]`,
   which igir filters on but does not report.'''

import re

from enum import StrEnum, unique
from typing import TYPE_CHECKING

from .filter import EXTRA_PREFIX, AnyOf, FieldPattern, Not
lazy from .filter import entry_matches

if TYPE_CHECKING:
    from typing import Final

    from .filter import EntryPattern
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


def _name(pattern: str, flags: re.RegexFlag = re.IGNORECASE, /) -> FieldPattern:
    '''Return a pattern checking the name of an entry.'''
    return FieldPattern(pattern=re.compile(pattern, flags))


def _category(category: str, /) -> FieldPattern:
    '''Return a pattern matching entries with a category, compared without regard to case.'''
    return FieldPattern(pattern=re.compile(rf'\A{re.escape(category)}\Z', re.IGNORECASE), field='category')


def _yes(field: str, /) -> FieldPattern:
    '''Return a pattern matching entries with an attribute in their extra data set to `yes`.'''
    return FieldPattern(pattern=re.compile(r'\Ayes\Z'), field=f'{EXTRA_PREFIX}{field}')


#: Patterns matching the entries with each flag other than RETAIL, which is set for entries matching none of _NOT_RETAIL.
_FLAG_PATTERNS: Final[frozendict[EntryFlag, EntryPattern]] = frozendict({
    EntryFlag.BIOS: AnyOf(items=(_name(r'\[BIOS\]'), _yes('isbios'))),
    EntryFlag.UNLICENSED: _name(r'\(Unl[a-z0-9. ]*\)'),
    EntryFlag.DEBUG: _name(r'\(Debug[a-z0-9. ]*\)'),
    EntryFlag.DEMO: AnyOf(items=(
        _name(
            r'\(Demo[a-z0-9. -]*\)|@barai|\(Kiosk[a-z0-9. -]*\)|\(Preview\)|GameCube Preview|Kiosk Demo Disc|PS2 Kiosk|PSP System Kiosk'
            r'|Taikenban|Trial Edition',
        ),
        _category('demos'),
    )),
    EntryFlag.BETA: _name(r'\(Beta[a-z0-9. ]*\)'),
    EntryFlag.SAMPLE: _name(r'\([^)]*Sample[a-z0-9. ]*\)'),
    EntryFlag.PROTOTYPE: AnyOf(items=(_name(r'\([^)]*Proto[a-z0-9. ]*\)'), _category('preproduction'))),
    EntryFlag.PROGRAM: AnyOf(items=(_name(r'\([a-z0-9. ]*Program\)|(Check|Sample) Program'), _category('applications'))),
    EntryFlag.AFTERMARKET: _name(r'\(Aftermarket[a-z0-9. ]*\)'),
    EntryFlag.HOMEBREW: _name(r'\(Homebrew[a-z0-9. ]*\)'),
    # A name marked as verified with `[!]` is not a bad dump unless it is marked with `[b]`.
    EntryFlag.BAD: _name(r'\[b[0-9]*\]|\A(?!.*\[!\])(?=.*\[[cx]\])', re.DOTALL),
})

#: Flags that keep an entry from being a retail release.
_NOT_RETAIL_FLAGS: Final = frozenset(EntryFlag) - {EntryFlag.BIOS, EntryFlag.RETAIL, EntryFlag.UNLICENSED}

#: Patterns of the kinds of releases that are not retail releases but have no flag of their own: alphas, cracked,
#: enhancement chips, fixed, missing, overdumped, pending, pirated, translated, copier fixes, hacks, trainers, and
#: releases made by a manufacturer whose name holds `bootleg` or `hack`.
_NOT_RETAIL: Final = AnyOf(items=(
    _name(
        r'(?i:\(Alpha[a-z0-9. ]*\)|\(Enhancement Chip\)|\[MIA\]|\(Pirate[a-z0-9. ]*\)|\(Bung\)|\[bf\]|\(Hack\))'
        r'|\[cr([0-9]+| [^\]]+)?\]|\[f[0-9]*\]|\[o[0-9]*\]|\[p[0-9]*\]|\[T[+-][^\]]+\]|\[h[a-zA-Z90-9+]*\]|\[t[0-9]*\]|\[!p\]',
        re.NOFLAG,
    ),
    FieldPattern(pattern=re.compile('bootleg|hack', re.IGNORECASE), field=f'{EXTRA_PREFIX}manufacturer'),
))

_RETAIL: Final = Not(item=AnyOf(items=(*(_FLAG_PATTERNS[flag] for flag in EntryFlag if flag in _NOT_RETAIL_FLAGS), _NOT_RETAIL)))

DEVICE_PATTERN: Final = _yes('isdevice')
'''The pattern matching MAME devices, which have the `isdevice` attribute set to `yes`.'''

VERIFIED_PATTERN: Final = re.compile(r'\[!\]')
'''The pattern matching dumps marked as verified with `[!]` in their name, as the GoodTools do.'''


def flag_pattern(flag: EntryFlag, /) -> EntryPattern:
    '''Return the pattern matching the entries that entry_flags() gives a flag.'''
    return _RETAIL if flag is EntryFlag.RETAIL else _FLAG_PATTERNS[flag]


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
    flags = {flag for flag, pattern in _FLAG_PATTERNS.items() if entry_matches(pattern, entry)}

    if not flags & _NOT_RETAIL_FLAGS and not _NOT_RETAIL.matches(entry):
        flags.add(EntryFlag.RETAIL)

    return frozenset(flags)


__all__: Final = (
    'DEVICE_PATTERN',
    'VERIFIED_PATTERN',
    'EntryFlag',
    'entry_flags',
    'flag_pattern',
)
