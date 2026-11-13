# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for runtime availability of declared public exports.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats',
    'frit.core.registry',
    'typing',
)

from typing import TYPE_CHECKING

import frit.core.formats as export_module

from frit.core.registry import FORMAT_REGISTRY

if TYPE_CHECKING:
    from typing import Final


def test_declared_exports() -> None:
    '''Every declared public export MUST be available at runtime.'''
    for name in export_module.__all__:
        assert hasattr(export_module, name), name


def test_multi_file_formats() -> None:
    '''BIN/CUE and GDI formats MUST be marked as multi-file formats.'''
    for fmt in FORMAT_REGISTRY.formats.values():
        if fmt.META.file_extensions & {'.cue', '.gdi'}:
            assert fmt.META.multi_file is True, fmt.META.id
