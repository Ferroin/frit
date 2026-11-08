# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Helpers shared between test modules.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'io',
    'typing',
    'zipfile',
)

from io import BytesIO
from typing import TYPE_CHECKING
from zipfile import ZipFile

if TYPE_CHECKING:
    from collections.abc import Buffer, Callable
    from pathlib import Path
    from typing import Final, Self


class ShortStream(BytesIO):
    __slots__ = ()

    def read(self: Self, size: int | None = -1, /) -> bytes:
        return super().read(1 if size is None or size < 0 else min(size, 1))

    def write(self: Self, data: Buffer, /) -> int:
        return super().write(bytes(data)[:1])


def ambiguous_archive(get_test_data: Callable[[str], Path], directory: Path) -> Path:
    '''Create a ZIP archive holding two homebrew ROMs, so that it has no default member.'''
    path = directory / 'roms.zip'

    with ZipFile(path, 'w') as archive:
        for name in ('240pee.nes', 'clk.gb'):
            archive.write(get_test_data(name), name)

    return path
