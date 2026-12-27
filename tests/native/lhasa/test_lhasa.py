# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Test the public lhasa binding with synthetic level 0 LHA headers.'''

from __future__ import annotations

from typing import TYPE_CHECKING
lazy import io
lazy import pickle
lazy import struct
lazy import subprocess
lazy import sys
lazy import sysconfig

lazy from concurrent.futures import ThreadPoolExecutor
lazy from io import BytesIO
lazy from threading import Barrier

import pytest

lazy from frit.native.lhasa import ArchiveError, extract, is_archive, members

if TYPE_CHECKING:
    from pathlib import Path


pytest.importorskip('frit.native.lhasa')


@pytest.mark.parametrize('method', (b'-lh0-', b'-lz4-', b'-pm0-'))
def test_read_archive(tmp_path: Path, method: bytes) -> None:
    path = tmp_path / 'archive.bin'
    payload = b'123456789'
    # CRC-16/ARC's standard check value for these nine bytes is 0xBB3D.
    body = struct.pack('<5sIIIBBBcH', method, 9, 9, 0, 0x20, 0, 1, b'a', 0xBB3D)
    header = bytes((len(body), sum(body) % 256)) + body
    path.write_bytes(header + payload + b'\0')
    assert is_archive(path)
    assert members(path) == ('a',)
    with BytesIO() as output:
        extract(path, 0, output)
        assert output.getvalue() == payload
        with pytest.raises(IndexError):
            extract(path, 1, output)

    path.write_bytes(header + b'012345678' + b'\0')
    with BytesIO() as output, pytest.raises(ArchiveError, match='integrity'):
        extract(path, 0, output)


def test_read_uses_bytes_buffer_length(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class ReadResult(bytes):
        __slots__ = ()

        def __len__(self: ReadResult) -> int:
            raise AssertionError('Use the underlying bytes buffer length')

    class Source(BytesIO):
        __slots__ = ()

        def read(self: Source, size: int | None = -1, /) -> bytes:
            return ReadResult(super().read(size))

    body = struct.pack('<5sIIIBBBcH', b'-lh0-', 9, 9, 0, 0x20, 0, 1, b'a', 0xBB3D)
    source = Source(bytes((len(body), sum(body) % 256)) + body + b'123456789\0')
    monkeypatch.setattr(io, 'open', lambda *_args: source)
    assert members(tmp_path / 'archive.bin') == ('a',)


@pytest.mark.parametrize('result', (bytearray(), memoryview(b'')))
def test_read_rejects_non_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, result: bytearray | memoryview) -> None:
    class Source:
        __slots__ = ()

        def __enter__(self: Source) -> Source:
            return self

        def __exit__(self: Source, *_exc: object) -> None:
            pass

        def seek(self: Source, _offset: int, _whence: int = 0, /) -> int:
            return 0

        def read(self: Source, _size: int, /) -> bytearray | memoryview:
            return result

    monkeypatch.setattr(io, 'open', lambda *_args: Source())
    with pytest.raises(TypeError, match='bytes'):
        members(tmp_path / 'archive.bin')


def test_unrecognized(tmp_path: Path) -> None:
    path = tmp_path / 'file.bin'
    assert not is_archive(path)
    path.write_bytes(b'Some text')
    assert not is_archive(path)
    with pytest.raises(ArchiveError, match='header'):
        members(path)


def test_concurrent_extraction(tmp_path: Path) -> None:
    '''Archives MUST be readable from several threads at once.'''
    path = tmp_path / 'archive.bin'
    payload = b'123456789'
    body = struct.pack('<5sIIIBBBcH', b'-lh0-', 9, 9, 0, 0x20, 0, 1, b'a', 0xBB3D)
    path.write_bytes(bytes((len(body), sum(body) % 256)) + body + payload + b'\0')
    workers = 8
    barrier = Barrier(workers)

    def run() -> bytes:
        barrier.wait(timeout=10)
        with BytesIO() as output:
            for _ in range(50):
                assert members(path) == ('a',)
                extract(path, 0, output)
            return output.getvalue()

    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = [future.result() for future in [executor.submit(run) for _ in range(workers)]]
    assert results == [payload * 50] * workers


def test_import_preserves_free_threading() -> None:
    '''Importing the package on a free-threaded build MUST NOT enable the GIL.'''
    if sysconfig.get_config_var('Py_GIL_DISABLED'):
        result = subprocess.run(
            (sys.executable, '-I', '-W', 'error', '-c',
             'import sys; assert not sys._is_gil_enabled(); import frit.native.lhasa; assert not sys._is_gil_enabled()'),
            capture_output=True, text=True, check=False, timeout=15,
        )
        assert result.returncode == 0, result.stderr


def test_error_pickling() -> None:
    '''ArchiveError MUST survive pickling, so that it can cross process boundaries.'''
    error = ArchiveError('broken data')
    restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is ArchiveError
    assert restored.args == error.args
