# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: ISC

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from os import PathLike

    from _typeshed import SupportsWrite

class ArchiveError(OSError): ...

def extract(path: str | PathLike[str], index: int, target: SupportsWrite[bytes], /, *, check_size: Callable[[int], None] | None = ...) -> None: ...
def is_archive(path: str | PathLike[str], /) -> bool: ...
def members(path: str | PathLike[str], /) -> tuple[str, ...]: ...
def read_prefixes(
    path: str | PathLike[str], indices: Sequence[int], size: int, /, *, check_size: Callable[[int], None] | None = ...,
) -> dict[int, bytes]: ...
