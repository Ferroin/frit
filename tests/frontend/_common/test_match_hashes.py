# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.frontend._common.match_hashes.'''

import pytest

lazy from frit.core.dat.types import FILE_HASHES, MATCH_HASHES
lazy from frit.core.rom.hash import available_hashes
lazy from frit.frontend._common.match_hashes import select_match_hashes


def test_select_match_hashes() -> None:
    '''Selections MUST start from the default hashes for matching, and be limited to the hashes for matching.'''
    assert select_match_hashes(None) == FILE_HASHES
    assert select_match_hashes(['default']) == ('crc32', 'md5', 'sha1', 'sha256')
    assert select_match_hashes(['-crc32', '+sha512']) == ('md5', 'sha1', 'sha256', 'sha512')
    assert set(select_match_hashes(['all'])) == set(available_hashes()).intersection(MATCH_HASHES)


@pytest.mark.parametrize('items', ((), ('md5', '-md5')))
def test_select_match_hashes_empty(items: tuple[str, ...]) -> None:
    '''Selections without any hashes MUST be rejected.'''
    with pytest.raises(ValueError, match='No hashes are selected'):
        select_match_hashes(items)


def test_select_match_hashes_unknown() -> None:
    '''Hashes that cannot be used for matching MUST be rejected.'''
    with pytest.raises(ValueError, match='Unknown hash names'):
        select_match_hashes(['ra_hash'])
