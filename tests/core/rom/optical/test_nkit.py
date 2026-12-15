# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Unit tests for NKit edge-case validation and layout decoding.'''

from io import BytesIO
from struct import pack

import pytest

lazy from frit.core.rom.optical.gcwii import DiscImageError
lazy from frit.core.rom.optical.nkit import _Decoder, _files, _filesystem, _Layout, _read


def test_nkit_read_and_layout_errors() -> None:
    '''Cover negative offsets/sizes, truncated copies, and mismatched restored sizes.'''
    with pytest.raises(DiscImageError, match='outside the image'):
        _read(BytesIO(b'abcd'), -1, 4)
    with pytest.raises(DiscImageError, match='outside the image'):
        _read(BytesIO(b'abcd'), 0, -1)

    layout = _Layout(16)
    with pytest.raises(DiscImageError, match='Truncated NKit file data'):
        layout.copy(BytesIO(b'1234'), 0, 8)
    with pytest.raises(DiscImageError, match='Restored NKit size differs'):
        layout.open()


def test_nkit_decoder_errors_and_gap_modes() -> None:
    '''Cover _Decoder.junk, scrub, and gap error paths and zero-length file null_end.'''
    layout = _Layout(64)
    decoder = _Decoder(
        BytesIO(b''), layout, pos=0, game_id=b'GALE', disc_number=0,
        junk_enabled=True, scrub_patterns=(bytes(16), bytes(16)),
    )
    with pytest.raises(DiscImageError, match='Invalid NKit junk padding'):
        decoder.junk(4, 8)
    with pytest.raises(DiscImageError, match='Unsupported Wii NKit partition scrub byte'):
        decoder.scrub(4, 1)
    with pytest.raises(DiscImageError, match='Truncated NKit data'):
        decoder.gap(2, 0, edge=True)

    # file_length == 0 with kind == 0 sets null_end = layout.size + 28.
    d_zero = _Decoder(BytesIO(pack('>I', 4)), _Layout(4), pos=0, game_id=b'GALE', disc_number=0)
    assert d_zero.gap(4, 0, edge=False, file_length=0) == 0

    # kind == 3 followed by another kind == 3 raises 'Invalid NKit gap type'.
    d_bad_kind = _Decoder(
        BytesIO(pack('>III', 3, 4, 3)), _Layout(16), pos=0, game_id=b'GALE', disc_number=0,
    )
    with pytest.raises(DiscImageError, match='Invalid NKit gap type'):
        d_bad_kind.gap(12, 0, edge=True, file_length=0)

    # size == 0xffff_fffc reads an extra word, exceeding available bytes -> overlap error.
    d_overlap = _Decoder(
        BytesIO(pack('>II', 0xffff_fffd, 4)), _Layout(0x1_0000_0000), pos=0, game_id=b'GALE', disc_number=0,
    )
    with pytest.raises(DiscImageError, match='overlaps the next file'):
        d_overlap.gap(4, 0, edge=True)


def test_nkit_files_and_filesystem_errors() -> None:
    '''Cover _files bounds checks and _filesystem truncation/no-entry paths.'''
    # count == 0 -> []
    assert _files(bytearray(b'\x01' + bytes(11)), 0, 100, 1) == []

    # Entry offset before start -> []
    fst_bad_off = bytearray(pack('>III', 0x0100_0000, 0, 2) + pack('>III', 0, 0, 4))
    assert _files(fst_bad_off, 16, 100, 1) == []

    # _filesystem with flag_size pushing pos past source_end -> Truncated NKit filesystem.
    header = bytearray(0x440)
    header[0x424:0x428] = pack('>I', 0x440)
    header[0x428:0x42c] = pack('>I', 12)
    fst_empty = bytearray(pack('>III', 0x0100_0000, 0, 1))
    data = bytes(header) + bytes(fst_empty) + bytes(8)
    dec_trunc = _Decoder(BytesIO(data), _Layout(len(data)), pos=0, game_id=b'GALE', disc_number=0)
    with pytest.raises(DiscImageError, match='Truncated NKit filesystem'):
        _filesystem(dec_trunc, bytearray(header), 0x440 + 12, 0x440 + 12, unit=1, flag_size=4)

    # _filesystem with no entries and layout.size == output_size returns flags without calling gap.
    dec_exact = _Decoder(BytesIO(data), _Layout(0x440 + 12), pos=0, game_id=b'GALE', disc_number=0)
    assert _filesystem(dec_exact, bytearray(header), 0x440 + 12, 0x440 + 12, unit=1) == b''

    # _filesystem with an entry larger than remaining output_size -> Truncated NKit filesystem file.
    fst_one = bytearray(pack('>III', 0x0100_0000, 0, 2) + pack('>III', 0, 0x440 + 24, 16))
    header[0x428:0x42c] = pack('>I', len(fst_one))
    data_one = bytes(header) + bytes(fst_one) + bytes(16)
    dec_short = _Decoder(BytesIO(data_one), _Layout(0x440 + len(fst_one) + 8), pos=0, game_id=b'GALE', disc_number=0)
    with pytest.raises(DiscImageError, match='Truncated NKit filesystem file'):
        _filesystem(dec_short, bytearray(header), len(data_one), 0x440 + len(fst_one) + 8, unit=1)
