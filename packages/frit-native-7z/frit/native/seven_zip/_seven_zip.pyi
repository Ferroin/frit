# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: LGPL-2.1-or-later

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from typing import Literal, Protocol, Self

    from _typeshed import SupportsRead, SupportsWrite

    from ._metadata import Member, WriteMember

    class _Source(SupportsRead[bytes], Protocol):
        __slots__ = ()

        def seek(self: Self, offset: int, whence: int = 0, /) -> int: ...

    class _Target(Protocol):
        __slots__ = ()

        def write(self: Self, data: bytes, /) -> int: ...
        def seek(self: Self, offset: int, whence: int = 0, /) -> int: ...
        def truncate(self: Self, size: int | None = None, /) -> int: ...

    type _ArchiveType = Literal['7z', 'arj', 'cab', 'xar']

class ArchiveError(OSError): ...
class ChecksumError(ArchiveError): ...

def members(
    source: _Source, /, *, password: str | None = ..., archive_type: _ArchiveType = ...,
    volume_name: str = ..., open_volume: Callable[[str], _Source] | None = ...,
) -> tuple[Member, ...]: ...
def extract(
    source: _Source, targets: Mapping[int, SupportsWrite[bytes]], /, *, password: str | None = ..., archive_type: _ArchiveType = ...,
    volume_name: str = ..., open_volume: Callable[[str], _Source] | None = ...,
    check_size: Callable[[int], None] | None = ...,
) -> None: ...
def write(
    target: _Target, entries: Iterable[WriteMember], /, *, properties: Mapping[str, str | int | bool | None] | None = ...,
    password: str | None = ..., sfx_stub: bytes = ...,
) -> None: ...
