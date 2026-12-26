# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Filtering of the entries of ROM databases by the regions and languages of the releases they describe.

   Regions and languages are determined much as igir (https://igir.io/)
   does, using the tables of regions and languages it supports, which
   REGIONS and LANGUAGES list in the same order. region_pattern() and
   language_pattern() return the patterns, as described for
   frit.core.dat.filter, matching the entries of the given regions and
   languages, and entry_regions() and entry_languages() return the codes
   of the regions and languages of an entry.

   Regions are determined from the first group of region names in
   parentheses in the name of an entry, such as `(USA, Europe)`. If it has
   none, the first group that holds other names as well is used, such as
   `(USA, Poland)`, but only for the names that are in the table. If there
   is no such group either, the region is the first one in REGIONS whose
   tag, such as `(U)`, is found in the name. If none is found, the regions
   of the `release` elements recorded for the entry are used.

   This differs from igir in three ways: igir ignores groups that hold any
   other name, has no code for Scandinavia, and does not know `UK` as a
   name in a group.

   Languages are determined from the first group of two-letter language
   codes in parentheses in the name of an entry, such as `(En,Fr)`, or if
   it holds no known language, from the first group of three-letter
   language codes, such as `(Eng-Fre)`. If neither yields a language, the
   languages of the `release` elements recorded for the entry are used,
   and if there are none, the primary languages of its regions.

   The languages of `release` elements are used in this way even if none of
   them is in the table, or if they are empty, as in igir.

   An entry for which no region or language in the table is found has none,
   and so it never matches. How regions and languages are found does not depend on
   the case of the letters A to Z, as in igir. The regions and languages found are compared with
   those given without regard to case unless `case_sensitive` is True.'''

import re

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .filter import EXTRA_PREFIX, FieldPattern
lazy from .filter import AllOf, AnyOf, Not

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Final, Self

    from .types import DatabaseEntry


@dataclass(kw_only=True, frozen=True, slots=True)
class Region:
    '''A region that igir supports.

       `code` is the code used to filter on it, `name` is its name in the
       names of entries, such as `(USA, Europe)`, and `aliases` holds other
       names for it. `language` is the code of its primary language, which
       is empty if it has none. `tag` is the regular expression matching
       its tag in the names of entries, such as `(U)`, if it has one.'''
    code: str
    name: str
    language: str
    tag: str | None = None
    aliases: tuple[str, ...] = ()

    @property
    def names(self: Self) -> tuple[str, ...]:
        '''Every name of the region in the names of entries.'''
        return self.name, *self.aliases


@dataclass(kw_only=True, frozen=True, slots=True)
class Language:
    '''A language that igir supports, with its two-letter `code` and its three-letter code `long`, if it has one.'''
    code: str
    long: str | None = None


REGIONS: Final = (
    # Specific countries
    Region(code='ARG', name='Argentina', language='ES', tag=r'\(AR\)'),
    Region(code='AUS', name='Australia', language='EN', tag=r'\((A|AU)\)'),
    Region(code='BEL', name='Belgium', language='FR', tag=r'\(BE\)'),
    Region(code='BRA', name='Brazil', language='PT', tag=r'\((B|BR)\)'),
    Region(code='CAN', name='Canada', language='EN', tag=r'\((C|CA)\)'),
    Region(code='CHN', name='China', language='ZH', tag=r'\((C|CH|CHI|CN)\)'),
    Region(code='DAN', name='Denmark', language='DA', tag=r'\(DK\)'),
    Region(code='FRA', name='France', language='FR', tag=r'\((F|FR)\)'),
    Region(code='FYN', name='Finland', language='FI', tag=r'\((FI|FN)\)'),
    Region(code='GER', name='Germany', language='DE', tag=r'\((DE|G|GE)\)'),
    Region(code='GRE', name='Greece', language='EL', tag=r'\(GR\)'),
    Region(code='HK', name='Hong Kong', language='ZH', tag=r'\(HK\)'),
    Region(code='HOL', name='Netherlands', language='NL', tag=r'\((D|H|NL)\)'),
    Region(code='ITA', name='Italy', language='IT', tag=r'\((I|IT)\)'),
    Region(code='JPN', name='Japan', language='JA', tag=r'\((1|J|JP)\)'),
    Region(code='KOR', name='Korea', language='KO', tag=r'\((K|KR)\)'),
    Region(code='MEX', name='Mexico', language='ES', tag=r'\(MX\)'),
    Region(code='NOR', name='Norway', language='NO', tag=r'\(No\)'),
    Region(code='NZ', name='New Zealand', language='EN'),
    Region(code='POR', name='Portugal', language='PT', tag=r'\((P|PT)\)'),
    Region(code='RUS', name='Russia', language='RU', tag=r'\((R|RU)\)'),
    Region(code='SPA', name='Spain', language='ES', tag=r'\((ES|S)\)'),
    Region(code='SWE', name='Sweden', language='SV', tag=r'\((SE|SW)\)'),
    Region(code='TAI', name='Taiwan', language='ZH', tag=r'\(TW\)'),
    Region(code='UK', name='United Kingdom', language='EN', tag=r'\((GB|UK)\)', aliases=('UK',)),
    Region(code='UNK', name='Unknown', language='EN', tag=r'\(Unk\)'),
    Region(code='USA', name='USA', language='EN', tag=r'\((4|5|U|US)\)'),
    # Regions
    Region(code='ASI', name='Asia', language='ZH', tag=r'\(As\)'),
    Region(code='EUR', name='Europe', language='EN', tag=r'\((8|E|EU|PAL)\)'),
    # This code is not from igir, which has none.
    Region(code='SCA', name='Scandinavia', language=''),
    Region(code='WORLD', name='World', language='EN', tag=r'\((F|W|WO)\)'),
)
'''The regions that igir supports, in the order it checks their tags.'''

LANGUAGES: Final = (
    Language(code='DA', long='Dan'),
    Language(code='DE', long='Ger'),
    Language(code='EL'),
    Language(code='EN', long='Eng'),
    Language(code='ES', long='Spa'),
    Language(code='FI'),
    Language(code='FR', long='Fre'),
    Language(code='IT', long='Ita'),
    Language(code='JA'),
    Language(code='KO'),
    Language(code='NL', long='Dut'),
    Language(code='NO', long='Nor'),
    Language(code='PT'),
    Language(code='RU'),
    Language(code='SV', long='Swe'),
    Language(code='ZH', long='Chi'),
)
'''The languages that igir supports.'''

REGION_CODES: Final = tuple(sorted(region.code for region in REGIONS))
'''The codes of the regions that can be filtered on, sorted.'''

LANGUAGE_CODES: Final = tuple(sorted(language.code for language in LANGUAGES))
'''The codes of the languages that can be filtered on, sorted.'''

_RELEASE_REGION: Final = f'{EXTRA_PREFIX}release.region'
_RELEASE_LANGUAGE: Final = f'{EXTRA_PREFIX}release.language'

#: The patterns that give the regions and languages of the `release` elements of an entry.
_RELEASE_REGIONS: Final = FieldPattern(pattern=re.compile(''), field=_RELEASE_REGION)
_RELEASE_LANGUAGES: Final = FieldPattern(pattern=re.compile(''), field=_RELEASE_LANGUAGE)

# The groups of region names, two-letter language codes, and three-letter language codes in the names of entries, which are
# found without regard to case.
_NAME: Final = '(?i:' + '|'.join(re.escape(name) for region in REGIONS for name in region.names) + ')'
_NAMES: Final = rf'\({_NAME}(?:, {_NAME})*\)'
# A group in which at least one name is that of a region. Every match of _NAMES is one as well.
_OTHER: Final = r'(?:(?!, )[^()])+'
_MIXED: Final = rf'\((?:{_OTHER}, )*{_NAME}(?:, {_OTHER})*\)'
_TWO: Final = '[a-zA-Z]{2}'
_TWOS: Final = rf'\({_TWO}(?:[,+-]{_TWO})*\)'
_THREE: Final = '[a-zA-Z]{3}'
_THREES: Final = rf'\({_THREE}(?:-{_THREE})*\)'
# A token of a group of two-letter language codes, which igir splits at `,` and `+`.
_TOKEN: Final = rf'{_TWO}(?:-{_TWO})*'
# Without re.ASCII, some other letters are the same as those from A to Z if case is ignored, such as the dotless `i`.
_FLAGS: Final = re.ASCII | re.DOTALL


def _alternatives(values: Iterable[str], /) -> str:
    '''Return a regular expression matching any of the given strings.'''
    return '|'.join(map(re.escape, values))


def _first(group: str, pattern: str, /) -> str:
    '''Return a regular expression matching names whose first match of `group` also matches `pattern`.

       `pattern` MUST only match text that `group` matches when started at
       the same position.'''
    return rf'(?:(?!{group}).)*{pattern}'


def _codes(codes: Iterable[str], valid: tuple[str, ...], kind: str, /) -> tuple[str, ...]:
    '''Check that there are codes and every code is one of the valid codes, compared without regard to case, and return them.'''
    codes = tuple(codes)
    invalid = [code for code in codes if not code.isascii() or code.upper() not in valid]

    if not codes:
        raise ValueError(f'No {kind} codes given')

    if invalid:
        raise ValueError(f'Unknown {kind} code{"s" if len(invalid) > 1 else ""} {", ".join(invalid)}; supported: {", ".join(valid)}')

    return codes


def region_pattern(codes: Iterable[str], /, *, case_sensitive: bool = False) -> AnyOf:
    '''Return a pattern matching the entries of any of the given regions, as determined as described for the module.

       This is the pattern of the `--filter-region` option of igir, with the
       differences described for the module. `codes` are codes from REGION_CODES. When `case_sensitive` is True, they are
       compared with the regions of `release` elements in the case given,
       and the names and tags of the regions given only match in the case
       written in REGIONS. Raises ValueError if no codes or unknown codes are given.'''
    codes = _codes(codes, REGION_CODES, 'region')
    wanted = {code.upper() for code in codes}
    flags = _FLAGS if case_sensitive else _FLAGS | re.IGNORECASE
    names = _alternatives(name for region in REGIONS if region.code in wanted for name in region.names)
    group = rf'\((?:{_NAME}, )*(?:{names})(?:, {_NAME})*\)'
    mixed = rf'\((?:{_OTHER}, )*(?:{names})(?:, {_OTHER})*\)'
    items: list[FieldPattern | AllOf] = [
        FieldPattern(pattern=re.compile(rf'\A{_first(_NAMES, group)}', flags)),
        FieldPattern(pattern=re.compile(rf'\A(?!.*{_NAMES}){_first(_MIXED, mixed)}', flags)),
    ]

    # Without a group with region names, the region is that of the first region in REGIONS whose tag is in the name.
    tagged = []
    earlier: list[str] = []

    for region in REGIONS:
        if region.tag is None:
            continue

        if region.code in wanted:
            tagged.append(f'(?!.*(?i:{"|".join(earlier)}))(?=.*{region.tag})' if earlier else f'(?=.*{region.tag})')

        earlier.append(region.tag)

    if tagged:
        items.append(FieldPattern(pattern=re.compile(rf'\A(?!.*{_MIXED})(?:{"|".join(tagged)})', flags)))

    untagged = FieldPattern(pattern=re.compile(rf'\A(?!.*{_MIXED})(?!.*(?i:{"|".join(earlier)}))', flags))
    released = FieldPattern(pattern=re.compile(rf'\A(?:{_alternatives(codes)})\Z', flags), field=_RELEASE_REGION)
    items.append(AllOf(items=(untagged, released)))
    return AnyOf(items=tuple(items))


def _two_letter_group(codes: str, /) -> str:
    '''Return a regular expression matching a group of two-letter language codes that includes one of `codes`.

       igir removes a final `-XX` from the group, which is a country, and
       then splits it into codes at `,` and `+`, so a code followed by a
       country only counts at the end of the group.'''
    return rf'\((?:{_TOKEN}[,+])*(?:(?:{codes})(?:[,+]{_TOKEN})*|(?:{codes})-{_TWO})\)'


def language_pattern(codes: Iterable[str], /, *, case_sensitive: bool = False) -> AnyOf:
    '''Return a pattern matching the entries of any of the given languages, as determined as described for the module.

       This is the pattern of the `--filter-language` option of igir.
       `codes` are codes from LANGUAGE_CODES. When `case_sensitive` is
       True, they are compared with the codes in the names of entries and
       the languages of `release` elements in the case given, the
       three-letter codes of the languages given only match in the case
       written in LANGUAGES, and regions are matched as described for
       region_pattern(). Raises ValueError if no codes or unknown codes are given.'''
    codes = _codes(codes, LANGUAGE_CODES, 'language')
    wanted = {code.upper() for code in codes}
    flags = _FLAGS if case_sensitive else _FLAGS | re.IGNORECASE
    given = _alternatives(codes)
    longs = [language.long for language in LANGUAGES if language.code in wanted and language.long is not None]
    known = f'(?i:{_alternatives(language.code for language in LANGUAGES)})'
    known_longs = f'(?i:{_alternatives(language.long for language in LANGUAGES if language.long is not None)})'
    # Whether the name has languages from a group of two-letter codes, or else from a group of three-letter codes.
    two = _first(_TWOS, _two_letter_group(known))
    three = _first(_THREES, rf'\((?:{_THREE}-)*(?:{known_longs})(?:-{_THREE})*\)')
    items: list[FieldPattern | AllOf] = [FieldPattern(pattern=re.compile(rf'\A{_first(_TWOS, _two_letter_group(given))}', flags))]

    if longs:
        group = rf'\((?:{_THREE}-)*(?:{_alternatives(longs)})(?:-{_THREE})*\)'
        items.append(FieldPattern(pattern=re.compile(rf'\A(?!{two}){_first(_THREES, group)}', flags)))

    unnamed = FieldPattern(pattern=re.compile(rf'\A(?!{two})(?!{three})', flags))
    released = FieldPattern(pattern=re.compile(rf'\A(?:{given})\Z', flags), field=_RELEASE_LANGUAGE)
    items.append(AllOf(items=(unnamed, released)))
    # Every language is the primary language of a region, so there are always regions to check.
    regions = [region.code for region in REGIONS if region.language in wanted]
    # As in igir, an empty `language` attribute is a language, so it keeps the languages of the regions from being used.
    unreleased = Not(item=_RELEASE_LANGUAGES)
    items.append(AllOf(items=(unnamed, unreleased, region_pattern(regions, case_sensitive=case_sensitive))))

    return AnyOf(items=tuple(items))


def _known(codes: Iterable[str], valid: tuple[str, ...], /) -> tuple[str, ...]:
    '''Return the codes that are one of the valid codes, compared without regard to case, in upper case and once each.'''
    # Some letters other than A to Z become one of these in upper case, but the patterns do not match them.
    return tuple(dict.fromkeys(code.upper() for code in codes if code.isascii() and code.upper() in valid))


def entry_regions(entry: DatabaseEntry, /) -> tuple[str, ...]:
    '''Return the codes of the regions of an entry, determined as described for the module, in the order in which they are found.

       These are the codes for which region_pattern() matches the entry.'''
    if (group := re.search(_NAMES, entry.name, _FLAGS) or re.search(_MIXED, entry.name, _FLAGS)) is not None:
        codes = {name.casefold(): region.code for region in REGIONS for name in region.names}
        names = (name.casefold() for name in group[0][1:-1].split(', ') if name.isascii())
        return tuple(dict.fromkeys(codes[name] for name in names if name in codes))

    for region in REGIONS:
        if region.tag is not None and re.search(region.tag, entry.name, _FLAGS | re.IGNORECASE) is not None:
            return (region.code,)

    return _known(_RELEASE_REGIONS.values(entry), REGION_CODES)


def _named_languages(name: str, /) -> tuple[str, ...]:
    '''Return the codes of the languages in the name of an entry.'''
    if (group := re.search(_TWOS, name)) is not None:
        # The country at the end of the group is not a language.
        found = re.split('[,+]', re.sub(r'-[A-Z]{2}\Z', '', group[0][1:-1].upper()))

        if codes := _known(found, LANGUAGE_CODES):
            return codes

    if (group := re.search(_THREES, name)) is None:
        return ()

    longs = {language.long.upper(): language.code for language in LANGUAGES if language.long is not None}
    return tuple(dict.fromkeys(longs[long] for long in group[0][1:-1].upper().split('-') if long in longs))


def entry_languages(entry: DatabaseEntry, /) -> tuple[str, ...]:
    '''Return the codes of the languages of an entry, determined as described for the module, in the order in which they are found.

       These are the codes for which language_pattern() matches the entry.'''
    if codes := _named_languages(entry.name):
        return codes
    if released := tuple(_RELEASE_LANGUAGES.values(entry)):
        return _known(released, LANGUAGE_CODES)

    languages = {region.code: region.language for region in REGIONS}
    return tuple(dict.fromkeys(languages[code] for code in entry_regions(entry) if languages[code]))


__all__: Final = (
    'LANGUAGES',
    'LANGUAGE_CODES',
    'REGIONS',
    'REGION_CODES',
    'Language',
    'Region',
    'entry_languages',
    'entry_regions',
    'language_pattern',
    'region_pattern',
)
