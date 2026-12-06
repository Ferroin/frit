# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Exercise the public ECM decoder with independently verified reference data.'''

lazy import hashlib
lazy import subprocess
lazy import sys
lazy import sysconfig

lazy from concurrent.futures import ThreadPoolExecutor
lazy from threading import Barrier
lazy from typing import cast

import pytest

lazy from frit.native.ecm import decode_batch

pytest.importorskip('frit.native.ecm')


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


def test_import_preserves_free_threading() -> None:
    if sysconfig.get_config_var('Py_GIL_DISABLED'):
        result = subprocess.run(
            (sys.executable, '-I', '-W', 'error', '-c',
             'import sys; assert not sys._is_gil_enabled(); import frit.native.ecm; assert not sys._is_gil_enabled()'),
            capture_output=True, text=True, check=False, timeout=15,
        )
        assert result.returncode == 0, result.stderr



def test_concurrent_batches() -> None:
    payload = bytes(range(256)) * 8
    literal = b'ECM!'
    batches = (
        (0, literal),
        (1, (b'\0\x02\0' + payload + b'\0\x02\x01' + payload[::-1]) * 64),
        (2, (b'\x01\x02\x08\x04' + payload + b'\x02\x03\x08\x04' + payload[::-1]) * 64),
        (3, (b'\x05\x06\x20\x08' + payload + bytes(276)) * 128),
    )
    expected = tuple(decode_batch(kind, data, kind) for kind, data in batches)
    width = (0, 2051, 2052, 2328)
    barrier = Barrier(len(batches))

    def decode(batch: tuple[int, bytes]) -> tuple[bytes, int]:
        kind, data = batch
        split = width[kind] * 64
        barrier.wait(timeout=10)
        first, checksum = decode_batch(kind, data[:split], kind, threads=2)
        second, checksum = decode_batch(kind, data[split:], checksum, threads=2)
        return first + second, checksum

    with ThreadPoolExecutor(max_workers=len(batches)) as executor:
        assert tuple(executor.map(decode, batches)) == expected
    assert decode_batch(0, literal)[0] is literal


def test_numeric_argument_conversion() -> None:
    class Number:
        __slots__ = ()

        def __int__(self: 'Number') -> int:
            return 1

    assert decode_batch(cast('int', Number()), b'', cast('int', 1.5)) == (b'', 1)


def test_invalid_thread_count() -> None:
    with pytest.raises(ValueError, match='Thread count must be positive'):
        decode_batch(1, b'', threads=0)
