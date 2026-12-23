# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.frontend._common.match_hashes.'''

import pytest

lazy from frit.core.dat.types import FILE_HASHES, MATCH_HASHES
lazy from frit.core.rom.hash import available_hashes
lazy from frit.frontend._common.match_hashes import select_match_hashes


def test_select_match_hashes() -> None:
    '''Selections MUST start from the default hashes for matching, be limited to the hashes for matching, and keep their order.'''
    assert select_match_hashes(None) == FILE_HASHES
    assert select_match_hashes(['default']) == FILE_HASHES
    assert select_match_hashes(['-crc32', '+sha512']) == ('sha512', 'sha256', 'sha1', 'md5')
    assert select_match_hashes(['all']) == tuple(name for name in MATCH_HASHES if name in available_hashes())


@pytest.mark.parametrize('items', ((), ('md5', '-md5')))
def test_select_match_hashes_empty(items: tuple[str, ...]) -> None:
    '''Selections without any hashes MUST be rejected.'''
    with pytest.raises(ValueError, match='No hashes are selected'):
        select_match_hashes(items)


def test_select_match_hashes_unknown() -> None:
    '''Hashes that cannot be used for matching MUST be rejected.'''
    with pytest.raises(ValueError, match='Unknown hash names'):
        select_match_hashes(['ra_hash'])
