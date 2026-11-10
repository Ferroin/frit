# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the base parsed filename information classes.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.file.naming',
    'pytest',
    'typing',
)

from typing import TYPE_CHECKING

import pytest

from frit.core.file.naming import REGISTRY

if TYPE_CHECKING:
    from typing import Final


@pytest.mark.parametrize('name, fmt', (
    ('Legend of No-Intro, The (USA)', 'no-intro'),
    ('Legend of Redump, The (USA) (Disc 1)', 'redump'),
    ('Legend of TOSEC, The (1986)(Publisher)', 'tosec'),
))
def test_info_filename_format(name: str, fmt: str) -> None:
    '''NameInfo.info MUST include the matched name format ID under `filename_format` without adding it to the mapping itself.'''
    info = REGISTRY.parse_name(name, fmt)

    assert info is not None
    assert info.info['filename_format'] == fmt
    assert 'filename_format' not in info
    assert {k: v for k, v in info.info.items() if k != 'filename_format'} == dict(info)
