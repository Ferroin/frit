# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Regression tests for shared patch stream behavior.'''

from __future__ import annotations

__lazy_modules__: Final = ('frit.file.patch.bps', 'frit.file.patch.exceptions', 'io', 'os', 'pytest', 'typing')

import os

from io import BytesIO
from typing import TYPE_CHECKING, cast

import pytest

from frit.file.patch.bps import BPSPatch
from frit.file.patch.exceptions import InvalidSource

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from frit.types.file import RWBinaryFile


def make_patch(tmp_path: Path) -> BPSPatch:
    path = tmp_path / 'base.bps'
    path.write_bytes(BPSPatch.generate(BytesIO(b'old source'), BytesIO(b'new')))
    return BPSPatch(path, BytesIO(b'old source'))


def test_seek_bounds(tmp_path: Path) -> None:
    with make_patch(tmp_path) as patch:
        assert patch.seek(-1, os.SEEK_END) == 2
        assert patch.seek(-1, os.SEEK_CUR) == 1
        assert patch.seek(2, os.SEEK_CUR) == 3
        for offset, whence in ((1, os.SEEK_CUR), (-4, os.SEEK_END), (4, os.SEEK_SET), (-1, os.SEEK_SET)):
            with pytest.raises(OSError):
                patch.seek(offset, whence)
            assert patch.tell() == 3
        patch.seek(0)
        assert patch.read(-2) == b'new'


@pytest.mark.parametrize('populated', (False, True))
def test_closed_operations(populated: bool, tmp_path: Path) -> None:
    patch = make_patch(tmp_path)
    if populated:
        assert patch.read() == b'new'
    patch.close()
    patch.close()
    assert patch.closed
    for operation in (lambda: patch.read(), lambda: patch.seek(0), patch.tell, patch.readable,
                      patch.seekable, patch.writable, patch.__enter__, lambda: patch.with_source(BytesIO()),
                      lambda: patch.apply(cast('RWBinaryFile', BytesIO()))):
        with pytest.raises(ValueError, match='closed'):
            operation()
    assert patch._temp is None or patch._temp.closed


def test_in_place_shrink(tmp_path: Path) -> None:
    with make_patch(tmp_path) as patch:
        source = BytesIO(b'old source')
        patch.apply(cast('RWBinaryFile', source))
        assert source.read() == b'new'


def test_rebinding_uses_an_independent_handle(tmp_path: Path) -> None:
    path = tmp_path / 'borrowed.bps'
    path.write_bytes(BPSPatch.generate(BytesIO(b'old source'), BytesIO(b'new')))
    with BPSPatch(path, BytesIO(b'old source')) as patch:
        with patch.with_source(BytesIO(b'old source')) as rebound:
            assert rebound.read() == b'new'
        assert not patch.closed
        assert patch.read() == b'new'


def count_verify(monkeypatch: pytest.MonkeyPatch, result: bool | None = None) -> list[int]:
    '''Count calls to BPSPatch.verify(), optionally overriding the result.'''
    calls = [0]
    original = BPSPatch.verify

    def verify(self: BPSPatch, file: object = None) -> bool:
        calls[0] += 1
        return original(self, cast('BytesIO', file)) if result is None else result

    monkeypatch.setattr(BPSPatch, 'verify', verify)
    return calls


def test_read_verifies_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Reads after the first MUST NOT verify the attached source again.'''
    with make_patch(tmp_path) as patch:
        calls = count_verify(monkeypatch)
        assert patch.read(1) == b'n'
        first = calls[0]
        assert b''.join(patch.read(1) for _ in range(2)) == b'ew'
        patch.seek(0)
        assert patch.read() == b'new'
        assert calls[0] == first


def test_read_failed_verification_not_cached(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Failed verification MUST be repeated on every read.'''
    with make_patch(tmp_path) as patch:
        calls = count_verify(monkeypatch, False)
        for _ in range(2):
            with pytest.raises(InvalidSource):
                patch.read(1)
        assert calls[0] == 2


def test_read_without_source(tmp_path: Path) -> None:
    '''Reads without an attached source MUST fail.'''
    make_patch(tmp_path).close()
    with BPSPatch(tmp_path / 'base.bps') as patch:
        with pytest.raises(OSError, match='No source'):
            patch.read()
        with pytest.raises(OSError, match='No source'):
            BPSPatch.convert(patch)


def test_convert_verifies_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Conversion MUST NOT verify the source once per read.'''
    with make_patch(tmp_path) as patch:
        calls = count_verify(monkeypatch)
        BPSPatch.convert(patch)
        converted = calls[0]
        assert patch.read(1) == b'n'
        assert calls[0] == converted <= 2
