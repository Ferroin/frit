# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''File fixtures for patch command regression tests.'''

from __future__ import annotations

__lazy_modules__: Final = ('pytest', 'typing')

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final


@pytest.fixture
def source_file(tmp_path: Path) -> Path:
    '''Create a source with preserved bytes on both sides of the replacement.'''
    path = tmp_path / 'source.bin'
    path.write_bytes(b'abcdef')
    return path


@pytest.fixture
def ips_file(tmp_path: Path) -> Path:
    '''Replace offsets 2–3 per https://zerosoft.zophar.net/ips.php.'''
    path = tmp_path / 'source.ips'
    path.write_bytes(b'PATCH\x00\x00\x02\x00\x02XYEOF')
    return path
