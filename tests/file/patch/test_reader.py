# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Adversarial tests for bounded patch snapshots and ownership-aware cleanup.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses', 'frit.file', 'frit.file.patch.bsdiff', 'frit.file.patch.exceptions',
    'frit.file.patch.reader', 'frit.file.patch.rup', 'io', 'pathlib', 'pytest',
    'tests.file.patch.test_bsdiff', 'tests.file.patch.test_rup', 'tests.file.patch.test_util', 'typing',
)

from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from frit.file import open_file
from frit.file.patch.bsdiff import BSDiffPatch
from frit.file.patch.exceptions import ApplyFailed, InvalidPatch, InvalidSource
from frit.file.patch.reader import DEFAULT_LIMITS, PatchLimits, Reader
from frit.file.patch.rup import RUPPatch

from .test_bsdiff import encode
from .test_rup import entry, header
from .test_util import ShortStream

if TYPE_CHECKING:
    from typing import BinaryIO, Final, Self

    from frit.types.file import RWBinaryFile


class GuardedStream(BytesIO):
    __slots__ = ('total', 'fail')

    def __init__(self: Self, data: bytes, *, fail: bool = False) -> None:
        super().__init__(data)
        self.total = 0
        self.fail = fail

    def read(self: Self, size: int | None = -1, /) -> bytes:
        assert size is not None and 0 <= size <= 65536
        if self.fail:
            return b''
        data = super().read(size)
        self.total += len(data)
        return data


def test_reader_boundaries() -> None:
    reader = Reader(ShortStream(b'\x01\x03abc'), 0, 5)
    assert reader.number() == 3
    payload = reader.payload(3)
    assert bytes(payload) == b'abc'
    assert tuple(payload.chunks()) == (b'abc',)
    assert payload == Reader(BytesIO(b'abc'), 0, 3).payload(3)
    assert hash(payload) == hash(Reader(BytesIO(b'abc'), 0, 3).payload(3))
    for size in (-1, 1, 1 << 200):
        with pytest.raises(InvalidPatch):
            reader.skip(size)
    with pytest.raises(InvalidPatch, match='Truncated'):
        Reader(BytesIO(b'a'), 0, 2).read(2)


@pytest.mark.parametrize('kind', ('bsdiff', 'rup'))
@pytest.mark.parametrize('limit', ('patch', 'decoded', 'output', 'records'))
def test_resource_limits(kind: str, limit: str, tmp_path: Path) -> None:
    path = tmp_path / f'budget.{kind}'
    path.write_bytes(encode(((3, 0, 0),), b'\0' * 3, b'', 3) if kind == 'bsdiff' else header() + entry(b'abc', b'ABC') + b'\0')
    limits = replace(DEFAULT_LIMITS, **{f'max_{limit}_size' if limit != 'records' else 'max_records': 0})
    cls = BSDiffPatch if kind == 'bsdiff' else RUPPatch
    with pytest.raises(InvalidPatch, match='budget'):
        cls(path, limits=limits)
    unlimited = PatchLimits(max_patch_size=None, max_decoded_size=None, max_output_size=None, max_records=None)
    with cls(path, BytesIO(b'abc'), limits=unlimited) as patch:
        assert patch.read() == (b'abc' if kind == 'bsdiff' else b'ABC')


def test_metadata_limits(tmp_path: Path) -> None:
    path = tmp_path / 'metadata.rup'
    path.write_bytes(header() + entry(b'a', b'b', b'x' * 1075) + b'\0')
    with pytest.raises(InvalidPatch, match='filename'):
        RUPPatch(path, limits=replace(DEFAULT_LIMITS, max_metadata_size=1074))
    with pytest.raises(InvalidPatch, match='metadata'):
        RUPPatch(path, limits=replace(DEFAULT_LIMITS, max_metadata_size=0))
    with pytest.raises(ValueError):
        PatchLimits(max_output_size=-1)


def test_normalization_budget(tmp_path: Path) -> None:
    path = tmp_path / 'normalization.rup'
    original = b'\x80\x37\x12\x40abcd'
    path.write_bytes(header() + entry(original, b'new data', kind=4) + b'\0')
    swapped = b'\x37\x80\x40\x12badc'
    limits = replace(DEFAULT_LIMITS, max_normalization_size=0)
    with pytest.raises(InvalidSource, match='budget'):
        RUPPatch(path, BytesIO(swapped), limits=limits)
    with RUPPatch(path, BytesIO(original), limits=limits) as patch:
        assert patch.read() == b'new data'
    with RUPPatch(path, BytesIO(swapped), limits=replace(limits, max_normalization_size=None)) as patch:
        assert patch.read() == b'new data'


@pytest.mark.parametrize('kind', ('bsdiff', 'rup'))
def test_constructor_cleanup(kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / f'invalid.{kind}'
    path.write_bytes(b'BSDIFF40' if kind == 'bsdiff' else b'NINJA2')
    opened: list[BinaryIO] = []
    original_open = Path.open

    def tracked_open(path: Path, mode: str) -> BinaryIO:
        file = cast('BinaryIO', original_open(path, mode))
        opened.append(file)
        return file

    cls = BSDiffPatch if kind == 'bsdiff' else RUPPatch
    with monkeypatch.context() as patcher:
        patcher.setattr(Path, 'open', tracked_open)
        with pytest.raises(InvalidPatch) as retained:
            cls(path)
        assert retained.value.__traceback__ is not None
        assert opened and all(file.closed for file in opened)
    info = open_file(path)
    with pytest.raises(InvalidPatch):
        cls(info)
    assert not info.file.closed
    info.file.close()


@pytest.mark.parametrize('kind', ('bsdiff', 'rup'))
def test_complete_io_and_closed_state(kind: str, tmp_path: Path) -> None:
    path = tmp_path / f'short.{kind}'
    path.write_bytes(encode(((3, 0, 0),), b'\0' * 3, b'', 3) if kind == 'bsdiff' else header() + entry(b'abc', b'XYZ') + b'\0')
    cls = BSDiffPatch if kind == 'bsdiff' else RUPPatch
    patch = cls(path)
    output = ShortStream()
    patch.apply(ShortStream(b'abc'), cast('RWBinaryFile', output))
    assert output.getvalue() == (b'abc' if kind == 'bsdiff' else b'XYZ')
    source = ShortStream(b'abc')
    patch.apply(cast('RWBinaryFile', source))
    assert source.getvalue() == (b'abc' if kind == 'bsdiff' else b'XYZ')
    with pytest.raises(ApplyFailed):
        patch.apply(GuardedStream(b'abc', fail=True), cast('RWBinaryFile', BytesIO()))
    patch.close()
    with pytest.raises(ValueError, match='closed'):
        patch.verify(BytesIO(b'abc'))
    with pytest.raises(ValueError, match='closed'):
        patch.with_source(BytesIO(b'abc'))


def test_rup_snapshot_reads(tmp_path: Path) -> None:
    data = b'a' * 131072
    path = tmp_path / 'snapshot.rup'
    path.write_bytes(header() + entry(data, b'b' * len(data)) + b'\0')
    source = GuardedStream(data)
    with RUPPatch(path, source) as patch:
        source.total = 0
        assert patch.read(1) == b'b'
        reads = source.total
        for _ in range(100):
            assert patch.read(1) == b'b'
        assert source.total == reads
        source.seek(0)
        source.write(b'c')
        assert patch.verify()
        assert not patch.verify(source)
        assert patch.read(1) == b'b'
        with pytest.raises(InvalidSource):
            patch.apply(source, cast('RWBinaryFile', BytesIO()))


def test_bounded_large_payloads(tmp_path: Path) -> None:
    source = b'a' * 131072
    path = tmp_path / 'large.rup'
    target = b'b' * 196608
    path.write_bytes(header() + entry(source, target) + b'\0')
    with RUPPatch(path, GuardedStream(source)) as patch:
        assert patch.read() == target
        assert patch.files[0].records[0].data == bytes((3,)) * len(source)
        assert patch.files[0].overflow == bytes((157,)) * (len(target) - len(source))
        with patch.with_source(BytesIO(target)) as reverse:
            assert reverse.read() == source
    path = tmp_path / 'large.bsdiff'
    path.write_bytes(encode(((len(source), 70000, 0),), b'\0' * len(source), b'x' * 70000, len(source) + 70000))
    with BSDiffPatch(path, GuardedStream(source)) as patch:
        assert patch.read() == source + b'x' * 70000
        with patch.with_source(BytesIO(source)) as duplicate:
            assert duplicate == patch


@pytest.mark.parametrize('kind', ('bsdiff', 'rup'))
def test_rebinding_borrowed_handle(kind: str, tmp_path: Path) -> None:
    path = tmp_path / f'borrowed.{kind}'
    path.write_bytes(encode(((3, 0, 0),), b'\0' * 3, b'', 3) if kind == 'bsdiff' else header() + entry(b'abc', b'XYZ') + b'\0')
    cls = BSDiffPatch if kind == 'bsdiff' else RUPPatch
    info = open_file(path)
    with cls(info, BytesIO(b'abc')) as patch:
        with patch.with_source(BytesIO(b'abc')) as rebound:
            assert rebound.read() == (b'abc' if kind == 'bsdiff' else b'XYZ')
        assert not patch.closed
        assert patch.read() == (b'abc' if kind == 'bsdiff' else b'XYZ')
