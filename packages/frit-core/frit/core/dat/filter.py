# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Filtering of the entries of ROM databases with regular expressions.

   An EntryFilter holds a list of patterns that an entry MUST match to be
   kept, and a list of patterns that it MUST NOT match. Each pattern is a
   compiled regular expression, checked against the name of the entry, or
   one of the following, all of which are checked against the entry with
   entry_matches():

   - FieldPattern, which checks a regular expression against another field
     of the entry, such as its category or an attribute recorded in its
     extra data.
   - AnyOf and AllOf, which match when any or all of a group of patterns
     match.
   - Not, which matches when a pattern does not match.

   All regular expressions use the syntax of the Python `re` module, and
   are matched with re.Pattern.search(), so they match anywhere in a value
   unless they are anchored.

   Helpers in this module and in frit.core.dat.flags and frit.core.dat.intl
   build the patterns for the ROM filtering options of igir
   (https://igir.io/roms/filtering/): parse_regex() and parse_regexes()
   parse patterns written as igir accepts them, name_pattern() and
   category_pattern() build the patterns for its game name and category
   filters, frit.core.dat.flags.flag_pattern() and the other helpers there
   those for the kinds of releases, and frit.core.dat.intl.region_pattern()
   and frit.core.dat.intl.language_pattern() those for regions and
   languages.'''

import re

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy from collections.abc import Mapping

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from typing import Final, Self

    from frit.core.types.info import InfoProp

    from .types import DatabaseEntry

#: Fields of an entry, other than those in its extra data, that a FieldPattern can check.
ENTRY_FIELDS: Final = ('name', 'description', 'category', 'parent')

#: Prefix of the field of a FieldPattern that checks a value in the extra data of an entry.
EXTRA_PREFIX: Final = 'extra.'

#: Flags of patterns written as `/pattern/flags` that parse_regex() accepts, with the flags of the `re` module they set.
#:
#: `g` and `u` are accepted for compatibility with JavaScript, and have no effect.
REGEX_FLAGS: Final = frozendict({
    'i': re.IGNORECASE,
    'm': re.MULTILINE,
    's': re.DOTALL,
    'x': re.VERBOSE,
    'g': re.NOFLAG,
    'u': re.NOFLAG,
})

_DELIMITED: Final = re.compile(r'/(.+)/([a-z]*)', re.DOTALL)


@dataclass(kw_only=True, frozen=True, slots=True)
class FieldPattern:
    '''A regular expression checked against the values of one field of an entry of a ROM database.

       `field` is one of ENTRY_FIELDS, or EXTRA_PREFIX followed by a key of
       the extra data of the entry, such as `extra.isbios`. Further keys
       may follow, separated by dots, to look up values in mappings, such
       as `extra.release.region` for the `region` attributes of the
       `release` elements recorded for the entry. Lists and tuples of
       values are searched at every step, so every value is checked.

       `category` covers both the category of the entry and any categories
       recorded in its extra data, as some DAT formats list several.

       The pattern matches if it matches any of the string values found.
       Values that are not strings are ignored, so a pattern never matches
       a field that the entry does not have.'''
    pattern: re.Pattern[str]
    field: str = 'name'

    def __post_init__(self: Self) -> None:
        if self.field not in ENTRY_FIELDS and not (self.field.startswith(EXTRA_PREFIX) and all(self.field.split('.'))):
            raise ValueError(f'{self.field!r} is not a field of DAT entries that can be filtered on')

    def values(self: Self, entry: DatabaseEntry, /) -> Iterator[str]:
        '''Yield the string values of the field of an entry.'''
        match self.field:
            case 'name':
                yield entry.name
            case 'description' | 'parent' as field:
                value = getattr(entry, field)

                if value is not None:
                    yield value
            case 'category':
                if entry.category is not None:
                    yield entry.category

                yield from _strings(entry.extra.get('category'))
            case _:
                keys = self.field.split('.')[1:]
                yield from _strings(_lookup(entry.extra.get(keys[0]), keys[1:]))

    def matches(self: Self, entry: DatabaseEntry, /) -> bool:
        '''Return whether the pattern matches any value of the field of an entry.'''
        return any(self.pattern.search(value) for value in self.values(entry))


@dataclass(kw_only=True, frozen=True, slots=True)
class AnyOf:
    '''A group of patterns that matches when any of them matches, and never when it is empty.'''
    items: tuple[EntryPattern, ...]

    def matches(self: Self, entry: DatabaseEntry, /) -> bool:
        '''Return whether any of the patterns matches an entry.'''
        return any(entry_matches(item, entry) for item in self.items)


@dataclass(kw_only=True, frozen=True, slots=True)
class AllOf:
    '''A group of patterns that matches when all of them match, and always when it is empty.'''
    items: tuple[EntryPattern, ...]

    def matches(self: Self, entry: DatabaseEntry, /) -> bool:
        '''Return whether all of the patterns match an entry.'''
        return all(entry_matches(item, entry) for item in self.items)


@dataclass(kw_only=True, frozen=True, slots=True)
class Not:
    '''A pattern that matches when another pattern does not.'''
    item: EntryPattern

    def matches(self: Self, entry: DatabaseEntry, /) -> bool:
        '''Return whether the pattern does not match an entry.'''
        return not entry_matches(self.item, entry)


type EntryPattern = re.Pattern[str] | FieldPattern | AnyOf | AllOf | Not
'''A pattern matched against an entry of a ROM database. A bare regular expression is checked against its name.'''


def entry_matches(pattern: EntryPattern, entry: DatabaseEntry, /) -> bool:
    '''Return whether a pattern matches an entry of a ROM database.'''
    if isinstance(pattern, re.Pattern):
        return pattern.search(entry.name) is not None

    return pattern.matches(entry)


@dataclass(kw_only=True, frozen=True, slots=True)
class EntryFilter:
    '''A filter selecting entries of ROM databases.

       An entry passes the filter if it matches every pattern in
       `include` and none of the patterns in `exclude`, so an empty filter
       passes every entry. Filters are immutable, hashable, and can be
       pickled, so that they can be sent to worker processes.'''
    include: tuple[EntryPattern, ...] = ()
    exclude: tuple[EntryPattern, ...] = ()

    def __call__(self: Self, entry: DatabaseEntry, /) -> bool:
        '''Return whether an entry passes the filter.'''
        return (
            all(entry_matches(pattern, entry) for pattern in self.include)
            and not any(entry_matches(pattern, entry) for pattern in self.exclude)
        )

    def __bool__(self: Self) -> bool:
        '''Whether the filter has any patterns, and so may reject entries.'''
        return bool(self.include or self.exclude)

    def __and__(self: Self, other: object) -> EntryFilter:
        '''Return a filter that passes the entries that pass both filters.'''
        if not isinstance(other, EntryFilter):
            return NotImplemented

        return EntryFilter(include=(*self.include, *other.include), exclude=(*self.exclude, *other.exclude))


def parse_regex(text: str, /, *, ignore_case: bool = False) -> re.Pattern[str]:
    '''Compile a regular expression written as igir accepts them for its filters.

       A pattern written as `/pattern/flags` is compiled with the flags
       listed in REGEX_FLAGS, and anything else is compiled as the pattern
       itself. Patterns use the syntax of the Python `re` module, not the
       JavaScript syntax used by igir. The pattern is matched
       case-insensitively if `ignore_case` is True or it has the `i` flag.
       Raises ValueError for unknown flags and invalid patterns.'''
    flags = re.IGNORECASE if ignore_case else re.NOFLAG
    delimited = _DELIMITED.fullmatch(text)

    if delimited is not None:
        text = delimited.group(1)

        for flag in delimited.group(2):
            if flag not in REGEX_FLAGS:
                raise ValueError(f'Unknown regular expression flag {flag!r} in {delimited.group(0)!r}')

            flags |= REGEX_FLAGS[flag]

    try:
        return re.compile(text, flags)
    except re.error as exc:
        raise ValueError(f'Invalid regular expression {text!r}: {exc}') from exc


def parse_regexes(text: str, /, *, ignore_case: bool = False) -> tuple[re.Pattern[str], ...]:
    '''Compile one regular expression from each line of a text with parse_regex(), as igir reads files of patterns.

       Empty lines are skipped.'''
    return tuple(parse_regex(line, ignore_case=ignore_case) for line in text.splitlines() if line)


def _compiled(pattern: re.Pattern[str] | str, /) -> re.Pattern[str]:
    '''Return a compiled pattern, compiling strings with parse_regex().'''
    return pattern if isinstance(pattern, re.Pattern) else parse_regex(pattern)


def name_pattern(patterns: Iterable[re.Pattern[str] | str], /) -> AnyOf:
    '''Return a pattern matching entries whose name matches any of the given regular expressions.

       This is the pattern of the `--filter-regex` and
       `--filter-regex-exclude` options of igir. Strings are compiled with
       parse_regex().'''
    return AnyOf(items=tuple(FieldPattern(pattern=_compiled(pattern)) for pattern in patterns))


def category_pattern(patterns: Iterable[re.Pattern[str] | str], /) -> AnyOf:
    '''Return a pattern matching entries with a category that matches any of the given regular expressions.

       This is the pattern of the `--filter-category-regex` option of
       igir. Entries without a category never match. Strings are compiled
       with parse_regex().'''
    return AnyOf(items=tuple(FieldPattern(pattern=_compiled(pattern), field='category') for pattern in patterns))


def _lookup(value: InfoProp | None, keys: list[str], /) -> InfoProp | None:
    '''Look up a path of keys in a value of the extra data of an entry, searching every item of lists and tuples.'''
    if not keys:
        return value

    match value:
        case Mapping():
            return _lookup(value.get(keys[0]), keys[1:])
        case list() | tuple():
            return tuple(_lookup(item, keys) for item in value)
        case _:
            return None


def _strings(value: InfoProp | None, /) -> Iterator[str]:
    '''Yield the strings in a value of the extra data of an entry, which is a string or a list or tuple of values.'''
    match value:
        case str():
            yield value
        case list() | tuple():
            for item in value:
                yield from _strings(item)


__all__: Final = (
    'ENTRY_FIELDS',
    'EXTRA_PREFIX',
    'REGEX_FLAGS',
    'AllOf',
    'AnyOf',
    'EntryFilter',
    'EntryPattern',
    'FieldPattern',
    'Not',
    'category_pattern',
    'entry_matches',
    'name_pattern',
    'parse_regex',
    'parse_regexes',
)
