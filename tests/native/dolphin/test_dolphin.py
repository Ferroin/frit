# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

from hashlib import sha256, shake_256
from struct import pack

import pytest

from frit.native.dolphin import DecodeError, reconstruct_wii_sectors, unpack_rvz


def test_unpack_mixed_records() -> None:
    seed = bytes(range(68))
    whole = unpack_rvz(pack('>I', 0x80008000) + seed, 0, 0x8000)
    assert whole[:12].hex() == '1d757e0b64346456b7f95f37'

    record = pack('>I', 9) + b'123456789' + pack('>I', 0x80000009) + seed
    assert unpack_rvz(record, 2083 - 9, 18) == b'123456789' + whole[2083:2092]
    assert unpack_rvz(record, -9, 18) == b'123456789' + whole[:9]
    assert unpack_rvz(b'', 0, 0) == b''
    assert unpack_rvz(pack('>I', 0x80000000) + seed, 0, 0) == b''


@pytest.mark.parametrize(('packed', 'size', 'message'), [
    (b'', -1, 'Invalid RVZ decoded size'),
    (b'\0', 1, 'Truncated RVZ packed chunk header'),
    (pack('>I', 0x80000003), 3, 'Truncated RVZ LFG seed'),
    (pack('>I', 3) + b'a', 3, 'Truncated RVZ literal chunk'),
    (pack('>I', 0xffffffff) + bytes(68), 1, 'expected decoded size'),
    (pack('>I', 1) + b'a', 2, 'expected decoded size'),
])
def test_unpack_rejects_malformed_records(packed: bytes, size: int, message: str) -> None:
    with pytest.raises(DecodeError, match=message):
        unpack_rvz(packed, 0, size)


def test_wii_full_and_partial_groups() -> None:
    key = bytes(range(16))
    payload = shake_256(b'Wii RVZ benchmark 0').digest(64 * 0x7c00)
    full = reconstruct_wii_sectors(key, payload, b'', 64)
    assert len(full) == 64 * 0x8000
    assert sha256(full).hexdigest() == '4c5434ebec62f8aeff22b22cb2b2aec97230aa5bef76c01236ccae28b7331686'

    exceptions = pack('>H20sH20s', 2, bytes(20), 12, bytes(range(20)))
    partial = reconstruct_wii_sectors(key, b'short', exceptions, 2)
    assert len(partial) == 2 * 0x8000
    assert sha256(partial).hexdigest() == '706bb1d828952f9f54c8b9777f1f48a51d585336cc381c9872696b30ff7e1610'
    assert reconstruct_wii_sectors(key, b'', b'', 0) == b''


@pytest.mark.parametrize(('key', 'exceptions', 'sectors', 'message'), [
    (b'', b'', 1, 'key length'),
    (bytes(16), b'', 65, 'sector count'),
    (bytes(16), b'\x00', 1, 'Truncated Wii hash exception'),
    (bytes(16), pack('>H20s', 0x03ff, bytes(20)), 1, 'outside a sector header'),
    (bytes(16), pack('>H20s', 0x0400, bytes(20)), 1, 'outside a sector header'),
])
def test_wii_rejects_invalid_arguments(key: bytes, exceptions: bytes, sectors: int, message: str) -> None:
    with pytest.raises(DecodeError, match=message):
        reconstruct_wii_sectors(key, b'', exceptions, sectors)
