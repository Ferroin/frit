# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Container plugins for pyrmtk.file.container based on libarchive.'''

from __future__ import annotations

try:
    import libarchive  # noqa: F401

    SUPPORTED = True

    from . import rar, seven_zip  # noqa: F401

    __all__: tuple[str, ...] = (
        'SUPPORTED',
        'rar',
        'seven_zip',
    )
except ImportError:
    SUPPORTED = False

    __all__ = (
        'SUPPORTED',
    )
