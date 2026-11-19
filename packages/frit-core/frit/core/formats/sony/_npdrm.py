# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fixed-key NPUMDIMG cryptography, following PPSSPP's ext/libkirk/amctrl.c.'''

from typing import TYPE_CHECKING

lazy from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
lazy from cryptography.hazmat.primitives.cmac import CMAC

if TYPE_CHECKING:
    from typing import Self

type NPDRMKeys = tuple[bytes, bytes, bytes, bytes, bytes, bytes]


def _xor(left: bytes, right: bytes) -> bytes:
    return (int.from_bytes(left) ^ int.from_bytes(right)).to_bytes(len(left))


def _decrypt(key: bytes, data: bytes, iv: bytes = bytes(16)) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return decryptor.update(data) + decryptor.finalize()


class NPUMDCipher:
    '''Derive and retain the BBCipher state for one disc.'''

    __slots__ = ('_key', '_prefix')

    def __init__(self: Self, header: bytes, keys: NPDRMKeys) -> None:
        mac_key, header_key, stream_key, mac_mask, prefix_mask, wrap_mask = keys
        mac = CMAC(algorithms.AES(mac_key))
        mac.update(header[:0xc0])
        unwrapped = _decrypt(mac_key, _decrypt(stream_key, header[0xc0:0xd0]))
        version = _xor(_xor(mac.finalize(), mac_mask), unwrapped)
        wrapped = _xor(_xor(header[0xa0:0xb0], version), wrap_mask)
        self._prefix = _xor(_decrypt(header_key, wrapped), prefix_mask)[:12]
        self._key = stream_key

    def decrypt(self: Self, data: bytes, seed: int) -> bytes:
        blocks = len(data) // 16
        if len(data) % 16 or seed + blocks > 0xffff_ffff:
            raise ValueError('Invalid encrypted NPUMDIMG block extent')

        iv = self._prefix + seed.to_bytes(4, 'little') if seed else bytes(16)
        counters = b''.join(self._prefix + counter.to_bytes(4, 'little') for counter in range(seed + 1, seed + blocks + 1))
        return _xor(data, _decrypt(self._key, counters, iv))
