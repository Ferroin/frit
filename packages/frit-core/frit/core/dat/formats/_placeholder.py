# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Recognition of the placeholders that the Logiqx XML and ClrMamePro DAT formats use for files whose data is not recorded.'''

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final

PLACEHOLDER_LENGTHS: Final = frozendict({'crc32': 8, 'md5': 32, 'sha1': 40, 'sha256': 64})
'''The number of characters in the values of the hashes that these formats record.'''


def is_placeholder(size: str | None, hashes: Mapping[str, str]) -> bool:
    '''Return whether the size and hashes given for a file only state that its data is not recorded.

       `size` is the text of the size, and `hashes` holds normalized values.
       Every hash that is given has to be made of the letter `x`, repeated
       to the length of that hash. The size is either `-`, or `0` with at
       least one such hash, as `0` on its own is the size of an empty file.'''
    if size != '-' and (size != '0' or not hashes):
        return False

    return all(value == 'x' * PLACEHOLDER_LENGTHS[name] for name, value in hashes.items())


__all__: Final = (
    'PLACEHOLDER_LENGTHS',
    'is_placeholder',
)
