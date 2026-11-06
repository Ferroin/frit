# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for conditional header stripping in streaming MD5 hashes.

   A toy header isolates the hashing contract without parsing a ROM format.
   Expected digests are computed independently with the standard library.
'''

__lazy_modules__: Final = (
    'frit.rom.hash',
    'hashlib',
    'pytest',
    're',
    'typing',
)

import hashlib
import re

from typing import TYPE_CHECKING

import pytest

from frit.rom.hash import RAHeaderlessMD5

if TYPE_CHECKING:
    from typing import Final


class _HeaderHash(RAHeaderlessMD5, header_size=4, header_regex=re.compile(b'HEAD')):
    __slots__ = ()


@pytest.mark.parametrize('header', (b'', b'HEAD'))
@pytest.mark.parametrize('payload', (b'', b'x', b'abc', b'abcd', b'abcdefgh', bytes(range(32))))
@pytest.mark.parametrize('chunk_size', (1, 3, 8, 64))
def test_headerless_md5(header: bytes, payload: bytes, chunk_size: int) -> None:
    '''Hashes MUST include every payload byte regardless of header presence or chunk boundaries.'''
    state = _HeaderHash()
    data = header + payload
    state.update(b'')

    for offset in range(0, len(data), chunk_size):
        state.update(data[offset:offset + chunk_size])

    state.update(b'')
    expected = hashlib.md5(payload, usedforsecurity=False).hexdigest()
    assert state.value == expected
    assert state.value == expected


@pytest.mark.parametrize('data', (b'HEADabcdefghijkl', b'abcdefghijklmnop'))
def test_digest_during_updates(data: bytes) -> None:
    '''Reading a digest MUST preserve buffered data and allow subsequent updates.'''
    state = _HeaderHash()

    for length in range(1, len(data) + 1):
        state.update(data[length - 1:length])
        prefix = data[:length]
        expected_data = prefix[4:] if prefix.startswith(b'HEAD') else prefix
        expected = hashlib.md5(expected_data, usedforsecurity=False).hexdigest()
        assert state.value == expected
        assert state.value == expected
