# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: LGPL-2.1-or-later

'''Metadata of items in an archive read by the 7-Zip engine.'''

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from _typeshed import SupportsRead


@dataclass(kw_only=True, frozen=True, slots=True)
class Member:
    '''An item of an archive read by the 7-Zip engine. Timestamps are Windows FILETIME values.'''

    name: str
    size: int = 0
    directory: bool = False
    anti: bool = False
    crc32: int | None = None
    attributes: int | None = None
    ctime: int | None = None
    atime: int | None = None
    mtime: int | None = None


@dataclass(kw_only=True, frozen=True, slots=True)
class WriteMember:
    '''An item to write. A file source supplies exactly the declared length.'''

    member: Member
    source: SupportsRead[bytes] | None = None
