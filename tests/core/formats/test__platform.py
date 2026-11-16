# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.formats._platform.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats',
    'frit.core.formats._platform',
    'typing',
)

from typing import TYPE_CHECKING

from frit.core.formats import REGISTRY
from frit.core.formats._platform import Platform

if TYPE_CHECKING:
    from typing import Final


def test_formats_use_platform_enum() -> None:
    '''Every registered ROM format and compound format MUST report its platform as a Platform member.'''
    for fmt in REGISTRY.formats.values():
        assert type(fmt.META.platform) is Platform, fmt.META.id

    for compound in REGISTRY.compound.values():
        assert type(compound.META.platform) is Platform, compound.META.id


def test_every_platform_used() -> None:
    '''Every Platform member MUST be the platform of at least one registered format.'''
    used = {fmt.META.platform for fmt in REGISTRY.formats.values()} | {fmt.META.platform for fmt in REGISTRY.compound.values()}

    assert set(Platform) == used
