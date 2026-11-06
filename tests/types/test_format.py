# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for compound format selection.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.types.format',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.types.format import CompoundFormat, FormatBase, FormatMatch, InvalidFormat, _FormatMeta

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
