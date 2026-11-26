# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Common file layout and Python adapters for the isolated CHD prototypes.'''

import hashlib
import os
import struct

from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Final, Protocol, cast
lazy from concurrent.futures import ThreadPoolExecutor
lazy from importlib import import_module

from frit.core.rom.optical.chd import file as layout
from frit.core.rom.optical.chd.file import CHDHeaderV3, CHDHeaderV4, CHDHeaderV5
lazy from frit.core.threads import reserve_threads

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from typing import BinaryIO, Self

    from frit.core.rom.optical.chd.file import CHDHeader, HunkEntry, MetadataEntry
    from frit.native.chd import ChdReader

BACKENDS: Final = ('c', 'cython', 'rust', 'libchdr', 'python')
CODECS: Final = ('zlib', 'zstd', 'lzma', 'huff', 'flac', 'cdzl', 'cdzs', 'cdlz', 'cdfl', 'avhu')


class HunkReader(Protocol):
    '''A reader owned by one decoder at a time.'''
    __slots__ = ()

    @property
    def hunk_bytes(self: Self) -> int: ...

    @property
    def hunk_count(self: Self) -> int: ...

    def read_hunk(self: Self, index: int) -> bytes: ...


def read_header(stream: BinaryIO) -> CHDHeader:
    '''Read an existing FRIT header, including the legacy AVHU codec designation.'''
    magic, length, version = struct.unpack('>8sII', stream.read(0x10))
    parse: Callable[[bytes], CHDHeader]
    if magic != layout.MAGIC:
        raise ValueError('invalid CHD signature')
    if version == 3 and length == CHDHeaderV3.LENGTH:
        parse = CHDHeaderV3.parse
    elif version == 4 and length == CHDHeaderV4.LENGTH:
        parse = CHDHeaderV4.parse
    elif version == 5 and length == CHDHeaderV5.LENGTH:
        parse = CHDHeaderV5.parse
    else:
        raise ValueError('invalid or unsupported CHD header')
    stream.seek(0)
    data = stream.read(length)
    if version in (3, 4) and data[0x14:0x18] == b'\0\0\0\x03':
        # FRIT's legacy layout parser rejects codec 3 before constructing the header.
        legacy = parse(data[:0x14] + bytes(4) + data[0x18:])
        return replace(legacy, codecs=('avhu',))
    return parse(data)


class NativeCodec(Protocol):
    __slots__ = ()

    def read_hunk(
        self: Self, fd: int, offset: int, length: int, hunk_bytes: int, codec: int, checksum_type: int, checksum: int,
    ) -> bytes: ...

    def compress_hunk(self: Self, data: bytes, codecs: tuple[int, ...]) -> tuple[int, bytes, int]: ...


class NativeReader:
    '''Share a normalized CHD map with a positional native hunk reader.'''
    __slots__ = ('header', '_map', '_stream', '_parent', '_backend')

    def __init__(self: Self, stream: BinaryIO, parent: NativeReader | None, backend: NativeCodec) -> None:
        self.header = read_header(stream)
        if self.header.has_parent and (parent is None or not self.header.matches_parent(parent.header)):
            raise ValueError('missing or mismatched CHD parent')
        self._map = self.header.read_map(stream)
        self._stream = stream
        self._parent = parent if self.header.has_parent else None
        self._backend = backend

    @property
    def hunk_bytes(self: Self) -> int:
        return self.header.hunk_bytes

    @property
    def hunk_count(self: Self) -> int:
        return len(self._map)

    def read_hunk(self: Self, index: int) -> bytes:
        seen = set()
        while 0 <= index < self.hunk_count:
            entry = self._map[index]
            if entry.storage != layout.HunkStorage.SELF:
                return self._read_entry(entry)
            if index in seen:
                raise ValueError('cyclic reference in CHD hunk map')
            seen.add(index)
            index = entry.offset
        raise IndexError('CHD hunk index out of range')

    def _read_entry(self: Self, entry: HunkEntry) -> bytes:
        match entry.storage:
            case layout.HunkStorage.COMPRESSED | layout.HunkStorage.UNCOMPRESSED:
                compressed = entry.storage == layout.HunkStorage.COMPRESSED
                codec = CODECS.index(self.header.codecs[entry.codec]) if compressed else -1
                length = entry.length if compressed else self.hunk_bytes
                return self._backend.read_hunk(
                    self._stream.fileno(), entry.offset, length, self.hunk_bytes, codec, entry.checksum_type, entry.checksum,
                )
            case layout.HunkStorage.MINI:
                data = (entry.offset.to_bytes(8, 'big') * -(-self.hunk_bytes // 8))[:self.hunk_bytes]
                if not layout.CHDFile._valid(entry, data):
                    raise ValueError('CHD mini hunk checksum mismatch')
                return data
            case layout.HunkStorage.PARENT:
                if self._parent is None:
                    raise ValueError('CHD parent is required')
                return self._parent._read_range(entry.offset, self.hunk_bytes)
            case layout.HunkStorage.UNALLOCATED:
                return bytes(self.hunk_bytes)
        raise ValueError('invalid CHD map entry')

    def _read_range(self: Self, offset: int, length: int) -> bytes:
        end = offset + length
        if end > self.hunk_count * self.hunk_bytes:
            raise ValueError('CHD parent reference out of range')
        hunks = range(offset // self.hunk_bytes, -(-end // self.hunk_bytes))
        data = b''.join(map(self.read_hunk, hunks))
        start = offset % self.hunk_bytes
        return data[start:start + length]


class PythonReader:
    __slots__ = ('image',)

    def __init__(self: Self, image: layout.CHDFile) -> None:
        self.image = image

    @property
    def hunk_bytes(self: Self) -> int:
        return self.image.header.hunk_bytes

    @property
    def hunk_count(self: Self) -> int:
        return len(self.image.hunk_map)

    def read_hunk(self: Self, index: int) -> bytes:
        return self.image.read_hunk(index)


@contextmanager
def python_baseline() -> Iterator[None]:
    '''Disable optional FRIT native CHD helpers in the isolated Python baseline process.'''
    from frit.core.rom.optical.chd import _flac_backend, _native

    # The worker configures its baseline before starting any decoder threads.
    overrides = (
        (_native, '_load', lambda: None),
        (_flac_backend, 'select', lambda: ('Python', _flac_backend._python())),
        (_flac_backend, 'select_encoder', lambda: ('Python', _flac_backend._python_encode())),
    )
    with ExitStack() as stack:
        for module, name, replacement in overrides:
            namespace = vars(module)
            stack.callback(namespace.__setitem__, name, namespace[name])
            namespace[name] = replacement
        yield


@contextmanager
def open_libchdr(path: Path, parents: Sequence[Path]) -> Iterator[ChdReader]:
    from frit.native.chd import ChdReader

    with ExitStack() as stack:
        parent = None
        for item in (*reversed(parents), path):
            stream = stack.enter_context(item.open('rb'))
            parent = stack.enter_context(ChdReader(stream, parent=parent))
        if parent is None:
            raise RuntimeError('failed to open CHD')
        yield parent


@contextmanager
def open_reader(backend: str, path: Path, parents: Sequence[Path] = ()) -> Iterator[HunkReader]:
    '''Open an image and its nearest-first parent chain for one decoder.'''
    with ExitStack() as stack:
        if backend == 'rust':
            rust = import_module('_chd_rust')
            reader = rust.Reader(path, list(parents))
            try:
                yield reader
            finally:
                reader.close()
            return
        if backend == 'libchdr':
            yield stack.enter_context(open_libchdr(path, parents))
            return
        if backend == 'python':
            pure_parent = None
            for item in (*reversed(parents), path):
                stream = stack.enter_context(item.open('rb'))
                pure_parent = layout.CHDFile(stream, parent=pure_parent, cache_hunks=1)
            if pure_parent is None:
                raise RuntimeError('failed to open CHD')
            yield PythonReader(pure_parent)
            return
        if backend not in ('c', 'cython'):
            raise ValueError(f'unknown CHD backend {backend!r}')
        module = cast(NativeCodec, import_module(f'_chd_{backend}'))
        parent = None
        for item in (*reversed(parents), path):
            stream = stack.enter_context(item.open('rb'))
            parent = NativeReader(stream, parent, module)
        if parent is None:
            raise RuntimeError('failed to open CHD')
        yield parent


def read_hunks(
    backend: str, path: Path, indices: Iterable[int], *, parents: Sequence[Path] = (), workers: int = 1,
) -> Iterator[bytes]:
    '''Yield hunks in input order using up to four independent decoders.'''
    from itertools import islice

    if not 1 <= workers <= 4:
        raise ValueError('expected one to four workers')
    reservation = reserve_threads(workers - 1)
    with ExitStack() as stack:
        stack.enter_context(reservation)
        if backend == 'libchdr':
            reader = stack.enter_context(open_libchdr(path, parents))
            remaining = iter(indices)
            while batch := tuple(islice(remaining, 64)):
                for data in reader.read_hunks(batch, threads=1 + reservation.count):
                    if data is None:
                        raise ValueError('libchdr failed to decode a hunk')
                    yield data
            return
        decoders = tuple(stack.enter_context(open_reader(backend, path, parents)) for _ in range(1 + reservation.count))
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=reservation.count)) if reservation.count else None
        if pool is None:
            yield from map(decoders[0].read_hunk, indices)
            return
        remaining = iter(indices)

        def decode(reader: HunkReader, batch: tuple[int, ...]) -> tuple[bytes, ...]:
            return tuple(map(reader.read_hunk, batch))

        while batch := tuple(islice(remaining, 64)):
            size = -(-len(batch) // len(decoders))
            groups = tuple(batch[start:start + size] for start in range(0, len(batch), size))
            futures = [pool.submit(decode, reader, group) for reader, group in zip(decoders[1:], groups[1:], strict=False)]
            yield from decode(decoders[0], groups[0])
            for future in futures:
                yield from future.result()


def _write_compressed(
    output: BinaryIO, source: BinaryIO, backend: NativeCodec, *, logical_bytes: int,
    hunk_bytes: int, unit_bytes: int, codecs: Sequence[str], metadata: Sequence[MetadataEntry], workers: int,
) -> None:
    '''Stream padded hunks to the V5 layout shared by the C and Cython prototypes.'''
    count = -(-logical_bytes // hunk_bytes)
    codec_ids = tuple(map(CODECS.index, codecs))

    def compress(data: bytes) -> tuple[int, bytes, int]:
        return backend.compress_hunk(data, codec_ids)

    start = layout.CHDHeaderV5.LENGTH
    metadata_bytes = layout._serialize_metadata(metadata, start)
    first_offset = start + len(metadata_bytes)
    output.seek(start)
    output.write(metadata_bytes)
    raw_hash = hashlib.sha1(usedforsecurity=False)
    seen: dict[bytes, int] = {}
    entries: list[tuple[int, int, int, int]] = []
    remaining = logical_bytes
    reservation = reserve_threads(min(workers, count) - 1)
    with reservation, (ThreadPoolExecutor(max_workers=reservation.count) if reservation.count else nullcontext()) as pool:
        while remaining:
            batch = []
            to_encode = []
            for hunk_index in range(len(entries), min(count, len(entries) + 1 + reservation.count)):
                length = min(remaining, hunk_bytes)
                hunk = layout.read_exact(source, length)
                raw_hash.update(hunk)
                remaining -= length
                hunk = hunk.ljust(hunk_bytes, b'\0')
                digest = hashlib.sha1(hunk, usedforsecurity=False).digest()
                target = seen.get(digest)
                batch.append(target)
                if target is None:
                    seen[digest] = hunk_index
                    to_encode.append(hunk)
            futures = [pool.submit(compress, hunk) for hunk in to_encode[1:]] if pool else []
            results = iter([compress(to_encode[0]), *(job.result() for job in futures)]) if to_encode else iter(())
            for reference in batch:
                if reference is None:
                    code, data, checksum = next(results)
                    entries.append((code, len(data), output.tell(), checksum))
                    output.write(data)
                else:
                    entries.append((layout._V5Code.SELF, 0, reference, 0))
    map_offset = output.tell()
    output.write(layout._encode_map_v5(entries, first_offset))
    digest = raw_hash.digest()
    tags = [tag.encode('ascii') for tag in codecs] + [bytes(4)] * (4 - len(codecs))
    output.seek(0)
    output.write(struct.pack(
        '>8sII4s4s4s4sQQQII20s20s20s', layout.MAGIC, start, 5, *tags, logical_bytes, map_offset,
        start if metadata else 0, hunk_bytes, unit_bytes, digest, layout._overall_sha1(digest, metadata), bytes(20),
    ))


def write_chd(
    backend: str, source: Path, target: Path, *, hunk_bytes: int, unit_bytes: int,
    codecs: Sequence[str] = (), metadata: Sequence[MetadataEntry] = (), workers: int = 1,
) -> None:
    '''Write a V5 image and publish it only after writing succeeds.'''
    if backend == 'libchdr':
        raise NotImplementedError('libchdr has no writer')
    if not 1 <= workers <= 4 or len(codecs) > 4 or any(tag not in CODECS for tag in codecs):
        raise ValueError('expected one to four workers and up to four known codecs')
    if unit_bytes <= 0 or not 0 < hunk_bytes <= 0xffffff or hunk_bytes % unit_bytes:
        raise ValueError('invalid CHD geometry')
    with TemporaryDirectory(dir=target.parent) as directory:
        staging = Path(directory) / 'output.chd'
        if backend == 'rust':
            rust = import_module('_chd_rust')
            native_metadata = [(int.from_bytes(item.tag, 'big'), item.data, bool(item.flags & 1)) for item in metadata]
            reservation = reserve_threads(workers - 1)
            with reservation:
                rust.write_chd(source, staging, (hunk_bytes, unit_bytes), list(codecs), native_metadata, reservation.count + 1)
        else:
            with source.open('rb') as data, staging.open('wb') as output:
                logical_bytes = os.fstat(data.fileno()).st_size
                if not logical_bytes:
                    raise ValueError('empty CHD source')
                if backend == 'python' or (backend in ('c', 'cython') and not codecs):
                    layout.write_chd(
                        output, data, logical_bytes=logical_bytes, hunk_bytes=hunk_bytes, unit_bytes=unit_bytes,
                        codecs=codecs, metadata=metadata,
                    )
                elif backend in ('c', 'cython'):
                    module = cast(NativeCodec, import_module(f'_chd_{backend}'))
                    _write_compressed(
                        output, data, module, logical_bytes=logical_bytes, hunk_bytes=hunk_bytes, unit_bytes=unit_bytes,
                        codecs=codecs, metadata=metadata, workers=workers,
                    )
                else:
                    raise ValueError(f'unknown CHD backend {backend!r}')
        os.replace(staging, target)
