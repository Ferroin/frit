# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''XAR header tests based on https://github.com/mackyle/xar/wiki/xarformat.'''

from io import BytesIO
from struct import pack
from zlib import compress

import pytest

lazy from frit.core.file.container.xar import XAR


@pytest.mark.parametrize(('magic', 'size', 'version', 'toc_length', 'uncompressed', 'truncate', 'expected'), (
    (b'xar!', 28, 1, None, None, False, True),
    (b'zip!', 28, 1, None, None, False, False),
    (b'xar!', 27, 1, None, None, False, False),
    (b'xar!', 28, 2, None, None, False, False),
    (b'xar!', 28, 1, 0, None, False, False),
    (b'xar!', 28, 1, None, 0, False, False),
    (b'xar!', 28, 1, None, None, True, False),
))
def test_xar_header(
    magic: bytes, size: int, version: int, toc_length: int | None, uncompressed: int | None,
    truncate: bool, expected: bool,
) -> None:
    '''Detection validates the fixed fields and checks that the compressed TOC fits.'''
    toc = b'<xar><toc/></xar>'
    encoded = compress(toc)
    header = pack('>4sHHQQI', magic, size, version, len(encoded) if toc_length is None else toc_length,
                  len(toc) if uncompressed is None else uncompressed, 0)
    assert XAR._header_match(BytesIO(header + (encoded[:-1] if truncate else encoded))) is expected


def test_xar_short_header() -> None:
    assert not XAR._header_match(BytesIO(b'xar!'))
