# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ECM v1 record tests based on Neill Corlett's format.txt and reference tools.'''

from typing import TYPE_CHECKING, Final
lazy import hashlib
lazy import sys

lazy from io import BytesIO

import pytest

lazy from frit.core.rom.optical.ecm import read_ecm

if TYPE_CHECKING:
    from collections.abc import Callable

_END: Final = bytes.fromhex('fcffffff3f')
_MAX_SIZE: Final = 847_000_000


@pytest.fixture(params=(True, False), ids=('native', 'python'), autouse=True)
def ecm_backend(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if not request.param:
        monkeypatch.setitem(sys.modules, 'frit.native.ecm', None)


@pytest.mark.parametrize(('kind', 'message'), (
    (-1, 'Invalid ECM record kind'),
    (4, 'Invalid ECM record kind'),
    (1, 'Incomplete ECM sector'),
    (2, 'Incomplete ECM sector'),
    (3, 'Incomplete ECM sector'),
))
def test_invalid_batch(kind: int, message: str) -> None:
    decode: Callable[[int, bytes], tuple[bytes, int]]
    try:
        from frit.native.ecm import decode_batch
    except ImportError:
        from frit.core.rom.optical.ecm import _decode_batch

        decode = _decode_batch
    else:
        decode = decode_batch

    with pytest.raises(ValueError, match=message):
        decode(kind, b'x')


def test_all_record_types() -> None:
    # The checksum and decoded SHA-256 were generated with the reference ECM and UNECM v1 tools.
    data = bytes(range(256))
    encoded = (
        b'ECM\0\x0cECM!'
        + b'\x01\x00\x02\x00' + data * 8
        + b'\x02\x01\x02\x08\x04' + data * 8
        + b'\x03\x05\x06\x20\x08' + data * 9 + data[:20]
        + _END + bytes.fromhex('704ed0ac')
    )

    with read_ecm(BytesIO(encoded), max_size=_MAX_SIZE) as decoded:
        assert decoded.tell() == 0
        assert decoded.read(4) == b'ECM!'
        assert decoded.seek(4 + 2352) == 2356
        assert decoded.read(8) == b'\x01\x02\x08\x04' * 2
        decoded.seek(0)
        expected = bytes.fromhex('734a1b82 6b966318 9551f199 ff744ec9 da22d233 a808fe38 f76d574c 661b5db1')
        assert hashlib.sha256(decoded.read()).digest() == expected


def test_sector_run_spans_multiple_batches() -> None:
    # 129 Mode 2 Form 1 sectors. Zero payloads reconstruct to zero bytes, including their EDC and parity.
    encoded = b'ECM\0\x82\x04' + bytes(129 * 2052) + _END + bytes(4)
    with read_ecm(BytesIO(encoded), max_size=129 * 2336) as decoded:
        assert decoded.read() == bytes(129 * 2336)


@pytest.mark.parametrize(('data', 'message'), (
    (b'', 'not an ECM image'),
    (b'ECM1', 'not an ECM image'),
    (b'ECM\0', 'Truncated'),
    (b'ECM\0\x80', 'Truncated'),
    (b'ECM\0\x0cXX', 'Truncated'),
    (b'ECM\0\x01', 'Truncated'),
    (b'ECM\0' + _END, 'Truncated'),
    (b'ECM\0\xfd\xff\xff\xff\x3f', 'Invalid ECM record count'),
    (b'ECM\0\xfc\xff\xff\xff\x1f', 'Invalid ECM record count'),
    (b'ECM\0\xfc\xff\xff\xff\xff', 'Invalid ECM record count'),
    (b'ECM\0\xfc\xff\xff\xff\x7f', 'Invalid ECM record count'),
    (b'ECM\0\x00A' + _END + bytes(4), 'checksum does not match'),
    (b'ECM\0' + _END + bytes(5), 'Trailing data'),
))
def test_invalid_ecm(data: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        read_ecm(BytesIO(data), max_size=_MAX_SIZE)


def test_decoded_size_limit() -> None:
    with pytest.raises(ValueError, match='exceeds the maximum CD size'):
        read_ecm(BytesIO(b'ECM\0\x02'), max_size=2335)


def test_close_after_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from frit.core.rom.optical import ecm

    output = BytesIO()
    monkeypatch.setattr(ecm, 'SpooledCompressedTempFile', lambda **kwargs: output)
    with pytest.raises(ValueError, match='checksum does not match'):
        read_ecm(BytesIO(b'ECM\0\x00A' + _END + bytes(4)), max_size=_MAX_SIZE)
    assert output.closed
