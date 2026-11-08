# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Helpers shared between test modules.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'io',
    'typing',
)

from io import BytesIO
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Buffer
    from typing import Final, Self


class ShortStream(BytesIO):
    __slots__ = ()

    def read(self: Self, size: int | None = -1, /) -> bytes:
        return super().read(1 if size is None or size < 0 else min(size, 1))

    def write(self: Self, data: Buffer, /) -> int:
        return super().write(bytes(data)[:1])
