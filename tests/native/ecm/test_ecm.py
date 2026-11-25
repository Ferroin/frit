# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exercise the public ECM decoder with independently verified reference data.'''

from typing import Final
lazy import hashlib
lazy import subprocess
lazy import sys

import pytest

lazy from frit.native.ecm import decode_batch

_FIRST_USE: Final = '''if True:
    import _interpreters
    import ctypes
    import importlib.machinery
    import importlib.util
    import threading
    from concurrent.futures import ThreadPoolExecutor

    # Map the extension without executing it so GCC's ThreadSanitizer can symbolize it.
    package = importlib.util.find_spec('frit.native.ecm')
    extension = importlib.machinery.PathFinder.find_spec('frit.native.ecm._ecm', package.submodule_search_locations)
    ctypes.CDLL(extension.origin)
    config = _interpreters.new_config('isolated', check_multi_interp_extensions=True)
    interpreters = [_interpreters.create(config) for _ in range(2)]
    barrier = threading.Barrier(len(interpreters))

    def run(interpreter):
        try:
            for code in (
                'import frit.native.ecm._ecm',
                'from frit.native.ecm import decode_batch; assert decode_batch(2, bytes(2052)) == (bytes(2336), 0)',
            ):
                barrier.wait()
                failure = _interpreters.exec(interpreter, code)
                if failure is not None:
                    raise RuntimeError(failure.formatted)
        except BaseException:
            barrier.abort()
            raise

    try:
        with ThreadPoolExecutor(max_workers=len(interpreters)) as executor:
            list(executor.map(run, interpreters))
    finally:
        for interpreter in interpreters:
            _interpreters.destroy(interpreter)
'''


def test_decode_reference_image() -> None:
    data = bytes(range(256))
    checksum = 0
    decoded = []
    for kind, payload, size in (
        (0, b'ECM!', 4),
        (1, b'\x00\x02\x00' + data * 8, 2352),
        (2, b'\x01\x02\x08\x04' + data * 8, 2336),
        (3, b'\x05\x06\x20\x08' + data * 9 + data[:20], 2336),
    ):
        result, checksum = decode_batch(kind, payload, checksum)
        assert len(result) == size
        decoded.append(result)

    # The EDC and decoded digest come from the reference ECM and UNECM v1 tools.
    assert checksum == 0xacd0_4e70
    expected = bytes.fromhex('734a1b82 6b966318 9551f199 ff744ec9 da22d233 a808fe38 f76d574c 661b5db1')
    assert hashlib.sha256(b''.join(decoded)).digest() == expected


@pytest.mark.parametrize('kind', (0, 1, 2, 3))
def test_empty_batch(kind: int) -> None:
    assert decode_batch(kind, b'', 0xffff_ffff) == (b'', 0xffff_ffff)


@pytest.mark.parametrize('kind', (-1, 4))
def test_invalid_kind(kind: int) -> None:
    with pytest.raises(ValueError, match='Invalid ECM record kind'):
        decode_batch(kind, b'')


@pytest.mark.parametrize('kind', (1, 2, 3))
def test_incomplete_sector(kind: int) -> None:
    with pytest.raises(ValueError, match='Incomplete ECM sector'):
        decode_batch(kind, b'\0')


def test_first_use_in_subinterpreters() -> None:
    result = subprocess.run((sys.executable, '-I', '-c', _FIRST_USE), capture_output=True, text=True, check=False, timeout=15)
    assert result.returncode == 0, result.stderr
