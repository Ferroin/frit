# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the templates of folders, shared by the frontends.'''

from typing import TYPE_CHECKING
lazy import re

import pytest

from frit.frontend._common.path_template import PathToken
lazy from frit.frontend._common.path_template import PathTemplate

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


@pytest.mark.parametrize(('text', 'parsed', 'tokens'), (
    ('roms', 'roms', ()),
    ('{region}/', '{region}', (PathToken.REGION,)),
    ('a//{type}///b/', 'a/{type}/b', (PathToken.TYPE,)),
    ('{region}-{language}/{region}', '{region}-{language}/{region}', (PathToken.REGION, PathToken.LANGUAGE)),
    # Braces that do not hold only letters are part of the name.
    ('{}{1}{a b}/{region', '{}{1}{a b}/{region', ()),
    ('...', '...', ()),
))
def test_parse(text: str, parsed: str, tokens: tuple[PathToken, ...]) -> None:
    '''Valid templates MUST be accepted without superfluous slashes, and MUST list each token once.'''
    template = PathTemplate.parse(text)
    assert (template.text, template.tokens) == (parsed, tokens)


@pytest.mark.parametrize(('text', 'message'), (
    ('', 'does not name a folder'),
    ('//', 'does not name a folder'),
    ('/a', 'relative to the target'),
    ('C:/a', 'relative to the target'),
    ('c:', 'relative to the target'),
    ('a/C:/b', 'relative to the target'),
    ('{region}/Z:', 'relative to the target'),
    ('a\0b', 'contains a NUL character'),
    ('a/../b', 'the folder . or ..'),
    ('./a', 'the folder . or ..'),
    ('a\\b', 'separated by /'),
    ('{Region}', 'unknown token {Region}, the known ones are {datFileName}, {datName}'),
    ('{genre}/{region}/{mister}/{genre}', 'unknown token {genre}, {mister}, the known ones'),
))
def test_bad_templates(text: str, message: str) -> None:
    '''Templates that are not valid MUST be refused with the reason.'''
    with pytest.raises(ValueError, match=re.escape(message)):
        PathTemplate.parse(text)


@pytest.mark.parametrize(('text', 'values', 'expected'), (
    ('a/b', {}, [('a', 'b')]),
    ('{region}', {'region': ['USA', 'EUR']}, [('USA',), ('EUR',)]),
    (
        '{region}/{language}', {'region': ['USA', 'EUR'], 'language': ['EN', 'FR']},
        [('USA', 'EN'), ('USA', 'FR'), ('EUR', 'EN'), ('EUR', 'FR')],
    ),
    # Every occurrence has the same value.
    ('{region}/x{region}', {'region': ['USA', 'EUR']}, [('USA', 'xUSA'), ('EUR', 'xEUR')]),
    # Only the values that are used count.
    ('{type}', {'type': ['Retail'], 'region': ['USA', 'EUR']}, [('Retail',)]),
    ('{category}', {'category': ['Games', 'Games']}, [('Games',)]),
    ('{region}/{type}', {'type': [' ']}, [('Unknown', 'Unknown')]),
    ('{datName}', {'datName': ['A/B']}, [('A-B',)]),
    # Values are not expanded again.
    ('{datName}/{region}', {'datName': ['{region}'], 'region': ['USA']}, [('{region}', 'USA')]),
    ('{datName}', {'datName': ['..']}, [('..',)]),
    ('{inputDirname}/x', {'inputDirname': ['a/b']}, [('a', 'b', 'x')]),
    ('{inputDirname}/x', {'inputDirname': ['']}, [('x',)]),
    ('{inputDirname}', {'inputDirname': ['']}, [()]),
    ('{inputDirname}', {}, [()]),
))
def test_expand(text: str, values: Mapping[str, Sequence[str]], expected: list[tuple[str, ...]]) -> None:
    '''The tokens MUST be replaced with each combination of their values, in order.'''
    assert list(PathTemplate.parse(text).expand({PathToken(name): value for name, value in values.items()})) == expected
