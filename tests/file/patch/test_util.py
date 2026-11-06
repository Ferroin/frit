# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Partial-transfer regression tests for patch stream helpers.'''

from __future__ import annotations

__lazy_modules__: Final = ('frit.file.patch.exceptions', 'frit.file.patch.util', 'io', 'pytest')

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.file.patch.exceptions import ApplyFailed
from frit.file.patch.util import read_exact, write_all

if TYPE_CHECKING:
    from collections.abc import Buffer
    from typing import Final, Self


class ShortStream(BytesIO):
    __slots__ = ()

    def read(self: Self, size: int | None = -1, /) -> bytes:
        return super().read(1 if size is None or size < 0 else min(size, 1))

    def write(self: Self, data: Buffer, /) -> int:
        return super().write(bytes(data)[:1])


class BrokenWriter:
    __slots__ = ('count',)

    def __init__(self: Self, count: int) -> None:
        self.count = count

    def write(self: Self, data: bytes) -> int:
        return self.count


def test_partial_transfers() -> None:
    assert read_exact(ShortStream(b'abc'), 3) == b'abc'
    assert read_exact(ShortStream(), 0) == b''
    with pytest.raises(ApplyFailed):
        read_exact(ShortStream(b'ab'), 3)
    output = ShortStream()
    write_all(output, b'abc')
    assert output.getvalue() == b'abc'
    write_all(output, b'')


@pytest.mark.parametrize('count', (0, -1, 4))
def test_stalled_writes(count: int) -> None:
    with pytest.raises(ApplyFailed):
        write_all(BrokenWriter(count), b'abc')
