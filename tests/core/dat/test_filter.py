# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the filtering of the entries of ROM databases with regular expressions.'''

import copy
import re

import pytest

from frit.core.dat.types import DatabaseEntry
lazy from frit.core.dat.filter import (
    AllOf,
    AnyOf,
    EntryFilter,
    FieldPattern,
    Not,
    category_pattern,
    entry_matches,
    name_pattern,
    parse_regex,
    parse_regexes,
)


def _field(pattern: str, field: str = 'name') -> FieldPattern:
    return FieldPattern(pattern=re.compile(pattern), field=field)


@pytest.mark.parametrize('text, pattern, flags', (
    ('Mario|Zelda', 'Mario|Zelda', re.NOFLAG),
    ('/mario|zelda/i', 'mario|zelda', re.IGNORECASE),
    ('/a/b/ms', 'a/b', re.MULTILINE | re.DOTALL),
    ('/a b/x', 'a b', re.VERBOSE),
    ('/a/gu', 'a', re.NOFLAG),
    ('/a/', 'a', re.NOFLAG),
    ('//', '//', re.NOFLAG),
    ('/a', '/a', re.NOFLAG),
))
def test_parse_regex(text: str, pattern: str, flags: re.RegexFlag) -> None:
    '''Patterns MUST be parsed as igir parses them: `/pattern/flags`, or else the pattern itself.'''
    compiled = parse_regex(text)
    assert compiled.pattern == pattern
    assert compiled.flags & ~re.UNICODE == flags


def test_parse_regex_ignore_case() -> None:
    '''`ignore_case` MUST make the pattern case-insensitive whether or not it is delimited.'''
    assert parse_regex('mario', ignore_case=True).search('MARIO')
    assert parse_regex('/mario/', ignore_case=True).search('MARIO')
    assert not parse_regex('mario').search('MARIO')


@pytest.mark.parametrize('text, message', (
    ('/a/y', 'Unknown regular expression flag'),
    ('(', 'Invalid regular expression'),
    ('/(/i', 'Invalid regular expression'),
))
def test_parse_regex_errors(text: str, message: str) -> None:
    '''Unknown flags and invalid patterns MUST raise ValueError.'''
    with pytest.raises(ValueError, match=message):
        parse_regex(text)


def test_parse_regexes() -> None:
    '''Each line MUST be one pattern, skipping empty lines, as in the example of the igir documentation.'''
    patterns = parse_regexes('^Mario\n\n/kirby|zelda/i\r\n')
    assert [p.pattern for p in patterns] == ['^Mario', 'kirby|zelda']
    names = ("Mario's Picross (USA, Europe) (SGB Enhanced)", "Kirby's Dream Land (USA, Europe)", 'Dr. Mario (World)', 'Super Mario Land (World)')
    assert [entry_matches(name_pattern(patterns), DatabaseEntry(name=name)) for name in names] == [True, True, False, False]


def test_parse_regexes_ignore_case() -> None:
    assert all(p.flags & re.IGNORECASE for p in parse_regexes('a\nb', ignore_case=True))


@pytest.mark.parametrize('field, entry, expected', (
    ('name', DatabaseEntry(name='x'), ('x',)),
    ('description', DatabaseEntry(name='x', description='d'), ('d',)),
    ('description', DatabaseEntry(name='x'), ()),
    ('parent', DatabaseEntry(name='x', parent='p'), ('p',)),
    ('category', DatabaseEntry(name='x', category='c', extra=frozendict({'category': ('d', ['e'], 1)})), ('c', 'd', 'e')),
    ('category', DatabaseEntry(name='x'), ()),
    ('extra.isbios', DatabaseEntry(name='x', extra=frozendict({'isbios': 'yes'})), ('yes',)),
    ('extra.isbios', DatabaseEntry(name='x', extra=frozendict({'isbios': True})), ()),
    ('extra.missing', DatabaseEntry(name='x'), ()),
    ('extra.release.region', DatabaseEntry(name='x', extra=frozendict({'release': frozendict({'region': 'USA'})})), ('USA',)),
    (
        'extra.release.region',
        DatabaseEntry(name='x', extra=frozendict({'release': (frozendict({'region': 'USA'}), frozendict({'name': 'y'}), 'z')})),
        ('USA',),
    ),
    ('extra.release.region', DatabaseEntry(name='x', extra=frozendict({'release': 'USA'})), ()),
    ('extra.a.b.c', DatabaseEntry(name='x', extra=frozendict({'a': [frozendict({'b': frozendict({'c': ('1', '2')})})]})), ('1', '2')),
))
def test_field_values(field: str, entry: DatabaseEntry, expected: tuple[str, ...]) -> None:
    '''Every string value of the field MUST be found, looking into mappings, lists, and tuples, and ignoring other values.'''
    assert tuple(FieldPattern(pattern=re.compile(''), field=field).values(entry)) == expected


@pytest.mark.parametrize('field', ('items', 'extra', 'extra.', 'extra..a', 'extra.a.', ''))
def test_field_invalid(field: str) -> None:
    '''Unknown fields MUST be rejected.'''
    with pytest.raises(ValueError, match='is not a field'):
        FieldPattern(pattern=re.compile(''), field=field)


def test_field_matches() -> None:
    '''A field pattern MUST match if it is found anywhere in any value of the field.'''
    entry = DatabaseEntry(name='Game (USA)', extra=frozendict({'release': (frozendict({'region': 'USA'}), frozendict({'region': 'EUR'}))}))
    assert _field('EUR', 'extra.release.region').matches(entry)
    assert not _field('JPN', 'extra.release.region').matches(entry)
    assert _field(r'\(USA\)').matches(entry)
    assert not _field('', 'description').matches(entry)


def test_groups() -> None:
    '''AnyOf, AllOf, and Not MUST combine patterns, and bare regular expressions MUST be checked against the name.'''
    entry = DatabaseEntry(name='Game (USA)', category='Games')
    yes, no = re.compile('USA'), _field('Demos', 'category')
    assert entry_matches(yes, entry)
    assert not entry_matches(re.compile('Japan'), entry)
    assert entry_matches(AnyOf(items=(no, yes)), entry)
    assert not entry_matches(AnyOf(items=(no,)), entry)
    assert not entry_matches(AnyOf(items=()), entry)
    assert entry_matches(AllOf(items=(yes, Not(item=no))), entry)
    assert not entry_matches(AllOf(items=(yes, no)), entry)
    assert entry_matches(AllOf(items=()), entry)
    assert not entry_matches(Not(item=yes), entry)


def test_entry_filter() -> None:
    '''An entry MUST pass if it matches every included pattern and no excluded pattern.'''
    usa, beta = re.compile(r'\(USA\)'), re.compile(r'\(Beta\)')
    keep = EntryFilter(include=(usa,), exclude=(beta,))
    assert keep(DatabaseEntry(name='Game (USA)'))
    assert not keep(DatabaseEntry(name='Game (USA) (Beta)'))
    assert not keep(DatabaseEntry(name='Game (Japan)'))
    assert not EntryFilter(include=(usa, beta))(DatabaseEntry(name='Game (USA)'))
    assert EntryFilter()(DatabaseEntry(name='anything'))


def test_entry_filter_bool_and_combine() -> None:
    '''Filters MUST be true when they have patterns, and combining them MUST join their patterns.'''
    a, b = EntryFilter(include=(re.compile('a'),)), EntryFilter(exclude=(re.compile('b'),))
    assert not EntryFilter()
    assert a
    assert b
    assert a & b == EntryFilter(include=a.include, exclude=b.exclude)
    assert a.__and__(object()) is NotImplemented


def test_entry_filter_pickle_hash() -> None:
    '''Filters MUST be copyable through the reduction protocol used by pickle, hashable, and equal when their patterns are.'''
    value = EntryFilter(
        include=(name_pattern(['/mario/i']), AllOf(items=(Not(item=_field('x', 'extra.a.b')),))),
        exclude=(category_pattern([re.compile('Demos')]),),
    )
    duplicate = copy.deepcopy(value)
    assert duplicate == value
    assert hash(duplicate) == hash(value)


def test_name_and_category_patterns() -> None:
    '''name_pattern() and category_pattern() MUST match if any of their patterns matches the name or a category.'''
    names = name_pattern(['Mario', re.compile('Zelda')])
    assert entry_matches(names, DatabaseEntry(name='Zelda'))
    assert not entry_matches(names, DatabaseEntry(name='mario'))
    categories = category_pattern(['/^demos$/i'])
    assert entry_matches(categories, DatabaseEntry(name='x', extra=frozendict({'category': 'Demos'})))
    assert not entry_matches(categories, DatabaseEntry(name='Demos'))

