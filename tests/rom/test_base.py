# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for ROM byte-size constraints, including copier-header alignment offsets.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.rom.base',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.rom.base import FileSizeConstraint

if TYPE_CHECKING:
    from typing import Final


@pytest.mark.parametrize('value, expected', (
    (0x200, True),
    (0x2200, True),
    (0x4200, True),
    (0x2000, False),
    (0x201, False),
    (0, False),
    (-1, False),
    (0x6200, False),
    ('0x2200', False),
    (None, False),
))
def test_file_size_alignment_offset(value: int | str | None, expected: bool) -> None:
    '''Constraints MUST apply alignment to payload size while checking bounds on total file size.'''
    constraint = FileSizeConstraint(minimum=0x200, maximum=0x4200, alignment=0x2000, alignment_offset=0x200)
    assert (value in constraint) is expected


@pytest.mark.parametrize('value, expected', ((0, True), (0x2000, True), (0x4000, True), (0x200, False)))
def test_file_size_without_offset(value: int, expected: bool) -> None:
    '''An omitted alignment offset MUST preserve ordinary size alignment.'''
    constraint = FileSizeConstraint(minimum=0, maximum=0x4000, alignment=0x2000)
    assert (value in constraint) is expected
