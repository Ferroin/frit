# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Filters for the entries of ROM databases built from the values of the ROM filtering options of igir.

   The frontends offer the ROM filtering options of igir
   (https://igir.io/roms/filtering/), and build the filter for the values
   given with build_filter(). Regular expressions use Python syntax, as
   described for frit.core.dat.filter.parse_regex().'''

from typing import TYPE_CHECKING

lazy from frit.core.dat.filter import EntryFilter, category_pattern, name_pattern, parse_regex
lazy from frit.core.dat.flags import DEVICE_PATTERN, VERIFIED_PATTERN, EntryFlag, flag_pattern
lazy from frit.core.dat.intl import language_pattern, region_pattern

if TYPE_CHECKING:
    import re

    from collections.abc import Collection, Iterable
    from typing import Final

    from frit.core.dat.filter import EntryPattern

KINDS: Final = (
    'bios', 'device', 'unlicensed', 'debug', 'demo', 'beta', 'sample', 'prototype', 'program', 'aftermarket', 'homebrew',
    'unverified', 'bad',
)
'''The kinds of releases that igir filters on with its `--no-<kind>` and `--only-<kind>` options, in the order it lists them.

   `unverified` releases are those not marked as verified with `[!]`;
   the others are described for frit.core.dat.flags.'''

def _patterns(values: Iterable[str], /) -> tuple[re.Pattern[str], ...]:
    '''Compile each of values as one regular expression, which may span several lines, as with the `x` flag.'''
    return tuple(parse_regex(value) for value in values)


def _codes(values: Iterable[str], /) -> tuple[str, ...]:
    '''Split values that each hold a comma-separated list of codes into single codes, dropping empty ones.'''
    return tuple(code.strip() for value in values for code in value.split(',') if code.strip())


def _kind_pattern(kind: str, /) -> EntryPattern:
    '''Return the pattern matching the releases of a kind, which matches verified dumps for `unverified`.'''
    match kind:
        case 'device':
            return DEVICE_PATTERN
        case 'unverified':
            return VERIFIED_PATTERN
        case _:
            return flag_pattern(EntryFlag(kind))


def build_filter(
    *,
    filter_regex: Iterable[str] = (),
    filter_regex_exclude: Iterable[str] = (),
    filter_language: Iterable[str] = (),
    filter_region: Iterable[str] = (),
    filter_category_regex: Iterable[str] = (),
    no: Collection[str] = (),
    only: Collection[str] = (),
    only_retail: bool = False,
) -> EntryFilter:
    '''Build the filter for the values of the ROM filtering options of igir.

       Each value of `filter_regex`, `filter_regex_exclude`, and
       `filter_category_regex` is one regular expression, as read by
       frit.core.dat.filter.parse_regex(), and entries matching any of
       them are kept, left out, or kept by category. Frontends reading
       files of regular expressions split them into lines first, as
       frit.core.dat.filter.parse_regexes() does. Each value of `filter_language` and `filter_region` holds
       a comma-separated list of codes, which are compared without regard
       to case. `no` and `only` hold the kinds of releases, from KINDS, to
       leave out and to keep only. Raises ValueError for invalid regular
       expressions, unknown codes and kinds, and kinds given in both `no`
       and `only`. `only_retail` keeps only retail releases, as described
       for frit.core.dat.flags.EntryFlag.RETAIL, which, as in igir, does
       not leave out unverified releases.'''
    unknown = sorted({*no, *only} - set(KINDS))

    if unknown:
        raise ValueError(f'Unknown kinds of releases: {", ".join(unknown)}; supported: {", ".join(KINDS)}')

    conflicting = [kind for kind in KINDS if kind in no and kind in only]

    if conflicting:
        raise ValueError(f'Releases cannot be both excluded and required: {", ".join(conflicting)}')

    include: list[EntryPattern] = []
    exclude: list[EntryPattern] = []

    if patterns := _patterns(filter_regex):
        include.append(name_pattern(patterns))

    if patterns := _patterns(filter_regex_exclude):
        exclude.append(name_pattern(patterns))

    if codes := _codes(filter_language):
        include.append(language_pattern(codes))

    if codes := _codes(filter_region):
        include.append(region_pattern(codes))

    if patterns := _patterns(filter_category_regex):
        include.append(category_pattern(patterns))

    if only_retail:
        include.append(flag_pattern(EntryFlag.RETAIL))

    for kind in KINDS:
        # Unverified dumps are those that do not match the pattern, so the options work the other way around.
        if kind in no:
            (include if kind == 'unverified' else exclude).append(_kind_pattern(kind))

        if kind in only:
            (exclude if kind == 'unverified' else include).append(_kind_pattern(kind))

    return EntryFilter(include=tuple(include), exclude=tuple(exclude))


def dat_only_filters(*, filter_category_regex: Iterable[str] = (), no: Collection[str] = (), only: Collection[str] = ()) -> tuple[str, ...]:
    '''Return the names of the given filters that need data from a DAT, so that they cannot select ROMs by their names alone.

       The arguments are those of the same names of build_filter(), whose
       other arguments only need names. The names returned are
       `filter_category_regex`, `no_device`, and `only_device`.'''
    given = (
        ('filter_category_regex', any(True for _ in filter_category_regex)),
        ('no_device', 'device' in no),
        ('only_device', 'device' in only),
    )
    return tuple(name for name, used in given if used)


__all__: Final = (
    'KINDS',
    'build_filter',
    'dat_only_filters',
)
