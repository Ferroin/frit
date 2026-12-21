# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the shared SNES RetroAchievements hash.'''

import hashlib

import pytest

from frit.core.rom.systems.snes import SNESRAHash


@pytest.mark.parametrize('headered', (False, True))
@pytest.mark.parametrize('chunk_size', (1, 128, 4096))
def test_retroachievements_hash(headered: bool, chunk_size: int) -> None:
    '''Hashing MUST strip the copier header even when updates split it across chunks.'''
    payload = bytes(range(256)) * 32
    raw = b'H' * 0x200 + payload if headered else payload
    state = SNESRAHash()
    for index in range(0, len(raw), chunk_size):
        state.update(raw[index:index + chunk_size])
    assert state.value == hashlib.md5(payload, usedforsecurity=False).hexdigest()
