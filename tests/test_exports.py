# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for runtime availability of declared public exports.'''

from __future__ import annotations

from importlib import import_module

import pytest


@pytest.mark.parametrize('module_name', (
    'frit',
    'frit.cli',
    'frit.file',
    'frit.file.container',
    'frit.file.naming',
    'frit.file.patch',
    'frit.formats',
    'frit.formats.atari',
    'frit.formats.gce',
    'frit.formats.nintendo',
    'frit.formats.sega',
    'frit.registry',
    'frit.rom.header.fields',
    'frit.util',
    'frit.version',
))
def test_declared_exports(module_name: str) -> None:
    '''Every declared public export MUST be available to runtime consumers.'''
    module = import_module(module_name)

    for name in getattr(module, '__all__'):
        assert hasattr(module, name), f'{module_name}.{name}'
