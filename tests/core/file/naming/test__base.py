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


def test_registry_mapping_and_duplicates() -> None:
    from frit.core.file.naming._base import NameInfoRegistry
    registry = NameInfoRegistry()
    fmt = REGISTRY['no-intro']
    assert len(registry) == 0
    registry.register(fmt)
    assert len(registry) == 1
    assert tuple(registry) == ('no-intro',)
    with pytest.warns(RuntimeWarning, match='Duplicate format ID no-intro'):
        registry.register(fmt)
    assert registry['no-intro'] is fmt
    assert len(registry) == 1


def test_explicit_format_parse_failure() -> None:
    assert REGISTRY.parse_name('example', 'missing-format') is None
    assert REGISTRY.parse_name('', 'no-intro') is None
    info = REGISTRY.parse_name('Example (USA)', 'no-intro')
    assert info is not None
    assert info.name == 'Example (USA)'
