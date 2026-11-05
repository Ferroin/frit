# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Compatibility tests for public compound format names.'''

from __future__ import annotations

from importlib import import_module

import pytest


@pytest.mark.parametrize('module_name, public_name, constant_name', (
    ('frit.formats.atari.a7800', 'Atari7800', 'ATARI_7800'),
    ('frit.formats.nintendo.gameboy', 'GameBoy', 'GAME_BOY'),
    ('frit.formats.sega.md', 'TeraDrive', 'TERA_DRIVE'),
))
def test_public_format_aliases(module_name: str, public_name: str, constant_name: str) -> None:
    '''Original imports MUST resolve to the same registered format objects.'''
    module = import_module(module_name)

    assert getattr(module, public_name) is getattr(module, constant_name)

    with pytest.raises(AttributeError, match='has no attribute'):
        getattr(module, 'missing_format')
