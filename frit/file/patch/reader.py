# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Disk-backed storage and configurable resource budgets for patch readers.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'abc', 'dataclasses', 'frit.file.patch.base', 'frit.file.patch.exceptions',
    'frit.file.patch.util', 'frit.util', 'hashlib', 'tempfile', 'typing',
)

from abc import abstractmethod
from dataclasses import dataclass, field
from hashlib import sha256
from tempfile import TemporaryFile
from typing import TYPE_CHECKING, cast

from .base import Patch
from .exceptions import ApplyFailed, InvalidPatch
from .util import read_exact, write_all
from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from typing import Final, Self

    from .. import FileObjectInfo
    from ...types.file import ROBinary, RWBinaryFile


@dataclass(frozen=True, slots=True, kw_only=True)
class PatchLimits:
    '''Resource budgets; each limit MAY be disabled by setting it to None.

    Defaults permit 1 GiB of patch and decoded payload, 8 GiB of output,
    64 MiB of ROM normalization input, a million records, and 1 MiB per
    metadata field. Larger valid patches MUST opt into larger budgets.
    '''
    max_patch_size: int | None = 1 << 30
    max_decoded_size: int | None = 1 << 30
    max_output_size: int | None = 8 << 30
    max_normalization_size: int | None = 64 << 20
    max_records: int | None = 1_000_000
    max_metadata_size: int | None = 1 << 20

    def __post_init__(self: Self) -> None:
        values = (self.max_patch_size, self.max_decoded_size, self.max_output_size,
                  self.max_normalization_size, self.max_records, self.max_metadata_size)
        if any(value is not None and value < 0 for value in values):
            raise ValueError('Patch resource limits must be nonnegative or None')


DEFAULT_LIMITS: Final = PatchLimits()


def check_limit(size: int, maximum: int | None, label: str) -> None:
    if maximum is not None and size > maximum:
        raise InvalidPatch(f'{label} exceeds configured resource budget')


def read_at(file: ROBinary, offset: int, size: int) -> bytes:
    file.seek(offset)
    return read_exact(file, size)


@dataclass(frozen=True, slots=True, kw_only=True)
class Payload:
    '''An immutable snapshot region, compared by size and content digest.

    Access through chunks() stays bounded. bytes() materializes the region
    only when the caller explicitly requests it. The owner MUST stay open.
    '''
    size: int
    digest: bytes
    offset: int = field(compare=False, repr=False)
    file: ROBinary = field(compare=False, repr=False)

    def chunks(self: Self) -> Iterator[bytes]:
        for start in range(0, self.size, 65536):
            yield read_at(self.file, self.offset + start, min(65536, self.size - start))

    def __bytes__(self: Self) -> bytes:
        return b''.join(self.chunks())


class Reader:
    '''An independently positioned, bounded parser over a patch snapshot.'''
    __slots__ = ('file', 'offset', 'end')

    def __init__(self: Self, file: ROBinary, offset: int, size: int) -> None:
        self.file = file
        self.offset = offset
        self.end = offset + size

    def skip(self: Self, size: int) -> int:
        if size < 0 or size > self.end - self.offset:
            raise InvalidPatch('Patch region exceeds remaining data')
        position = self.offset
        self.offset += size
        return position

    def read(self: Self, size: int) -> bytes:
        position = self.skip(size)
        try:
            return read_at(self.file, position, size)
        except ApplyFailed as error:
            raise InvalidPatch('Truncated patch data') from error

    def number(self: Self) -> int:
        return int.from_bytes(self.read(self.read(1)[0]), 'little')

    def payload(self: Self, size: int) -> Payload:
        start = self.skip(size)
        digest = sha256()
        for offset in range(0, size, 65536):
            digest.update(read_at(self.file, start + offset, min(65536, size - offset)))
        return Payload(size=size, digest=digest.digest(), offset=start, file=self.file)


class DiskPatch(Patch, base=True):
    '''Snapshot a patch before parsing, releasing owned resources on failure.'''
    __slots__ = ('_storage', '_limits')

    def __init__(
        self: Self, patch: Path | FileObjectInfo, source: ROBinary | None = None,
        *, limits: PatchLimits = DEFAULT_LIMITS,
    ) -> None:
        # Parse before consulting the source so all constructor failures are
        # covered by the same ownership-aware cleanup path.
        super().__init__(patch)
        self._storage: RWBinaryFile | None = None
        self._limits = limits
        try:
            size = file_size(self._file)
            check_limit(size, limits.max_patch_size, 'Patch size')
            self._storage = cast('RWBinaryFile', TemporaryFile())
            position = self._file.tell()
            try:
                self._file.seek(0)
                for _ in range(0, size, 65536):
                    write_all(self.storage, read_exact(self._file, min(65536, size - self._file.tell())))
            finally:
                self._file.seek(position)
            self._parse()
            self._source = source
            self._source_size = file_size(source) if source is not None else None
            self._attach()
        except BaseException:
            try:
                if self._storage is not None:
                    self._storage.close()
            finally:
                if self._ref is None:
                    self._file.close()
            raise

    @property
    def storage(self: Self) -> RWBinaryFile:
        assert self._storage is not None
        return self._storage

    @abstractmethod
    def _parse(self: Self) -> None:
        '''Read and validate the immutable disk snapshot.'''

    def _attach(self: Self) -> None:
        '''Resolve any source-dependent state after parsing.'''

    def close(self: Self) -> None:
        try:
            self.storage.close()
        finally:
            super().close()
