# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for shared TZX tape image helpers.'''

from io import BytesIO

import pytest

from frit.core.rom.magnetic.tape.tzx import tzx_header


def test_tzx_header_rejects_other_signatures() -> None:
    with pytest.raises(ValueError, match='Unsupported TZX header'):
        tzx_header(BytesIO(b'NOTATZX!\x01\x00'))
