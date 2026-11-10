# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for DVD CHD views.

   The fixtures were created by `chdman createdvd`, which stores the plain
   2048-byte-sector image as the logical data and tags it with `DVD `
   metadata. Their contents are verified against the source SHA-1 digests
   documented in tests/data/chd.md.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.chd.dvd',
    'frit.core.rom.chd.file',
    'frit.core.types.file',
    'hashlib',
    'io',
    'pytest',
    'tests.core.rom.chd.builder',
    'typing',
)

import hashlib

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.rom.chd.dvd import CHDDVD
from frit.core.rom.chd.file import CHDFile
from frit.core.types.file import ROFileBase

from .builder import CHILD_SHA1, DVD_SHA1, LegacyHunk, build_legacy

pytestmark = pytest.mark.usefixtures('chd_backend')

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import BinaryIO, Final


@pytest.mark.parametrize('codec', ['zlib', 'zstd', 'lzma', 'huff', 'flac', 'none'])
def test_fixture_codecs(chd_fixture: Callable[[str], BinaryIO], codec: str) -> None:
    chd = CHDFile(chd_fixture(f'dvd-{codec}'))
    assert chd.header.codecs == (() if codec == 'none' else (codec,))
    with CHDDVD(chd, name='disc.chd') as dvd:
        assert isinstance(dvd, ROFileBase)
        assert dvd.name == 'disc.chd'
        assert hashlib.sha1(dvd.read()).hexdigest() == DVD_SHA1


def test_fixture_parent(chd_fixture: Callable[[str], BinaryIO]) -> None:
    parent = CHDFile(chd_fixture('dvd-parent'))
    dvd = CHDDVD(CHDFile(chd_fixture('dvd-child'), parent=parent))
    assert hashlib.sha1(dvd.read()).hexdigest() == CHILD_SHA1
    with pytest.raises(ValueError, match='parent'):
        CHDFile(chd_fixture('dvd-child'))


def dvd_chd(*, metadata: bool = True, hunk: int = 0x1000, logical: int = 0x1000) -> CHDFile:
    data = build_legacy(4, hunk_bytes=hunk, hunks=[LegacyHunk(kind=2, data=bytes(hunk), no_crc=True)], logical_bytes=logical,
                        metadata=[(b'DVD ', b'\0')] if metadata else [(b'NOPE', b'')], compression=0)
    return CHDFile(BytesIO(data))


def test_validation() -> None:
    assert CHDDVD(dvd_chd()).read() == bytes(0x1000)
    with pytest.raises(ValueError, match='metadata'):
        CHDDVD(dvd_chd(metadata=False))
    with pytest.raises(ValueError, match='aligned'):
        CHDDVD(dvd_chd(logical=0x0fff))
    with pytest.raises(ValueError, match='aligned'):
        CHDDVD(dvd_chd(hunk=0x1200, logical=0x1000))
