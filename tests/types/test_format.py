# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for format selection and autodetection.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.types.format',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.types.format import AutodetectionRegistry, CompoundFormat, FormatBase, FormatMatch, InvalidFormat, LiteAutodetectionRegistry, _FormatMeta

if TYPE_CHECKING:
    from pathlib import Path
    from typing import ClassVar, Final, Self

    from frit.file import FileObjectInfo


class _FirstFormat(
    FormatBase, meta=_FormatMeta, name='First', id='compound-test-first', file_extensions=frozenset({'.test'}),
):
    __slots__ = ('path', 'marker')
    MATCH: ClassVar[FormatMatch] = FormatMatch.NO_MATCH

    def __init__(self: Self, path: Path, marker: str = 'default') -> None:
        self.path = path
        self.marker = marker

    @classmethod
    def _match_format(cls: type[_FirstFormat], file: Path | FileObjectInfo) -> FormatMatch:
        return cls.MATCH


class _SecondFormat(
    _FirstFormat, meta=_FormatMeta, name='Second', id='compound-test-second', file_extensions=frozenset({'.test'}),
):
    __slots__ = ()


@pytest.mark.parametrize('first, second, expected', (
    (FormatMatch.FULL_MATCH, FormatMatch.NO_MATCH, _FirstFormat),
    (FormatMatch.NO_MATCH, FormatMatch.FULL_MATCH, _SecondFormat),
    (FormatMatch.FULL_MATCH, FormatMatch.FULL_MATCH, _FirstFormat),
))
def test_compound_selection(
    first: FormatMatch, second: FormatMatch, expected: type[_FirstFormat], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''Compound formats MUST select the best match, retaining the first on ties.'''
    monkeypatch.setattr(_FirstFormat, 'MATCH', first)
    monkeypatch.setattr(_SecondFormat, 'MATCH', second)
    compound = CompoundFormat(
        meta=_FormatMeta, name='Compound', id='compound-test', formats=(_FirstFormat, _SecondFormat),
    )
    path = tmp_path / 'source.test'

    result = compound(path, marker='forwarded')

    assert type(result) is expected
    assert result.path == path
    assert result.marker == 'forwarded'


def test_compound_no_match(tmp_path: Path) -> None:
    '''Compound formats MUST reject a file when no candidate matches.'''
    compound = CompoundFormat(
        meta=_FormatMeta, name='Compound', id='compound-test', formats=(_FirstFormat, _SecondFormat),
    )

    with pytest.raises(InvalidFormat):
        compound(tmp_path / 'source.test')


@pytest.mark.parametrize('first, second, return_all, expected', (
    (
        FormatMatch.UNDETECTABLE, FormatMatch.UNDETECTABLE, False,
        ((_FirstFormat, FormatMatch.UNDETECTABLE), (_SecondFormat, FormatMatch.UNDETECTABLE)),
    ),
    (FormatMatch.UNDETECTABLE, FormatMatch.NO_MATCH, False, ((_FirstFormat, FormatMatch.UNDETECTABLE),)),
    (FormatMatch.UNDETECTABLE, FormatMatch.POSSIBLE_MATCH, False, ((_SecondFormat, FormatMatch.POSSIBLE_MATCH),)),
    (FormatMatch.NO_MATCH, FormatMatch.NO_MATCH, False, ()),
    (FormatMatch.UNDETECTABLE, FormatMatch.FULL_MATCH, True, ((_FirstFormat, FormatMatch.UNDETECTABLE), (_SecondFormat, FormatMatch.FULL_MATCH))),
))
def test_detect_format_undetectable(
    first: FormatMatch, second: FormatMatch, return_all: bool, expected: tuple[tuple[type[_FirstFormat], FormatMatch], ...],
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    '''UNDETECTABLE results MUST be returned only when no format matches at least as well as POSSIBLE_MATCH.'''
    monkeypatch.setattr(_FirstFormat, 'MATCH', first)
    monkeypatch.setattr(_SecondFormat, 'MATCH', second)
    registry: AutodetectionRegistry[_FirstFormat, _FormatMeta] = AutodetectionRegistry()
    registry.register(_FirstFormat)
    registry.register(_SecondFormat)

    assert tuple(registry.detect_format(tmp_path / 'source.test', return_all=return_all)) == expected


def test_undetectable_is_worst_match() -> None:
    '''UNDETECTABLE MUST order below every other match status.'''
    assert min(FormatMatch) is FormatMatch.UNDETECTABLE


class _DuplicateFormat(
    _FirstFormat, meta=_FormatMeta, name='Duplicate', id='compound-test-first', file_extensions=frozenset({'.test'}),
):
    __slots__ = ()


@pytest.mark.parametrize('lite', (False, True))
def test_duplicate_format_warning(lite: bool) -> None:
    '''Duplicate format IDs MUST be reported with the names of both formats, and the new format MUST win.'''
    registry = LiteAutodetectionRegistry[_FirstFormat]() if lite else AutodetectionRegistry[_FirstFormat, _FormatMeta]()
    registry.register(_FirstFormat)
    registry.register(_FirstFormat)

    with pytest.warns(RuntimeWarning) as caught:
        registry.register(_DuplicateFormat)

    assert str(caught[0].message) == (
        f'Duplicate format ID compound-test-first: {__name__}._DuplicateFormat and {__name__}._FirstFormat'
    )
    assert registry['compound-test-first'] is _DuplicateFormat


def test_duplicate_compound_format_warning() -> None:
    '''Replacing a compound format with a format class MUST warn rather than raise KeyError.'''
    registry: AutodetectionRegistry[_FirstFormat, _FormatMeta] = AutodetectionRegistry()
    compound: CompoundFormat[_FirstFormat, _FormatMeta] = CompoundFormat(
        meta=_FormatMeta, name='Compound', id='compound-test-first', formats=(_SecondFormat,),
    )
    registry.register(compound)

    with pytest.warns(RuntimeWarning) as caught:
        registry.register(_FirstFormat)

    assert str(caught[0].message) == f"Duplicate format ID compound-test-first: {__name__}._FirstFormat and compound format 'Compound'"
    assert registry['compound-test-first'] is _FirstFormat
