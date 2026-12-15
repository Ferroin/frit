# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Edge-case tests for Sinclair tape parsers.'''

lazy from io import BytesIO
lazy from struct import pack

import pytest

lazy from frit.core.formats.sinclair._tapes import csw, pzx, tap, tzx_header, warajevo, z80em


def test_tap_invalid_and_empty() -> None:
    with pytest.raises(ValueError, match='Invalid Spectrum tape block length'):
        tap(BytesIO(b'\x01\x00\x00'), 3)
    with pytest.raises(ValueError, match='Empty Spectrum tape image'):
        tap(BytesIO(b''), 0)


def test_warajevo_edge_cases() -> None:
    with pytest.raises(ValueError, match='Invalid Warajevo signature'):
        warajevo(BytesIO(bytes(12)), 12)

    # Record with length >= 0xfffe (special 1-byte marker) followed by terminal link
    # Header: first=12, last=23, signature=0xffffffff
    # Record 1 at offset 12: prev=0xffffffff, next=23, length=0xfffe, 1 byte
    # Terminal record at offset 23: prev=12, next=0xffffffff
    data = pack('<III', 12, 23, 0xffffffff) + pack('<IIHB', 0xffffffff, 23, 0xfffe, 0) + pack('<II', 12, 0xffffffff)
    assert warajevo(BytesIO(data), len(data)) == {'blocks': 1}


def test_other_tape_signatures() -> None:
    with pytest.raises(ValueError, match='Unsupported TZX header'):
        tzx_header(BytesIO(b'NOTATZX!\x01\x00'))
    with pytest.raises(ValueError, match='Missing PZX header chunk'):
        pzx(BytesIO(b''), 0)
    with pytest.raises(ValueError, match='Missing CSW signature'):
        csw(BytesIO(b'X' * 23), 23)
    with pytest.raises(ValueError, match='Missing Z80Em raw tape signature'):
        z80em(BytesIO(b'X' * 64), 64)
