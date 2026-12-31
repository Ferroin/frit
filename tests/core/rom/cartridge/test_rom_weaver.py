# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.cartridge.rom_weaver'''

from typing import TYPE_CHECKING, Final, Self, override
lazy from io import BytesIO
lazy from zlib import crc32

import pytest

from frit.core.rom.cartridge.rom_weaver import FOOTER_SIZE, MAX_REMOVED, OLD_FOOTER_SIZE
lazy from frit.core.file.expansion import get_max_expanded_size, set_max_expanded_size
lazy from frit.core.rom.base import ROMFile
lazy from frit.core.rom.cartridge.rom_weaver import (
    Footer,
    TrimmedPart,
    full_part,
    read_footer,
    trimmed_format,
    trimmed_with_footer,
    untrimmed_format,
)
lazy from frit.core.rom.trim import Padding
lazy from frit.core.types.format import InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Iterator

DATA: Final = b'The used data of a cartridge'


def footer(byte: int, removed: int, *, old: bool = False) -> bytes:
    '''Return a footer as described by the documentation of Rom Weaver.'''
    data = (b'RWT\x01' if old else b'RW') + bytes((byte,)) + removed.to_bytes(5, 'little')
    return data + crc32(data).to_bytes(4, 'little')


@pytest.fixture(autouse=True)
def expansion_limit() -> Iterator[None]:
    '''Restore the limit for expanded data, which is that of the whole process.'''
    limit = get_max_expanded_size()
    yield
    set_max_expanded_size(limit)


@pytest.mark.parametrize('byte', (0x00, 0x5a, 0xff))
@pytest.mark.parametrize('removed', (0, 1, 0x1234, MAX_REMOVED))
@pytest.mark.parametrize('old', (False, True))
def test_read_footer(old: bool, removed: int, byte: int) -> None:
    '''Both layouts MUST be read with any padding byte and size, without moving the position in the file.'''
    set_max_expanded_size(None)
    file = BytesIO(DATA + footer(byte, removed, old=old))
    file.seek(3)
    assert read_footer(file, 1 << 41) == Footer(padding_byte=byte, removed=removed, footer_size=OLD_FOOTER_SIZE if old else FOOTER_SIZE)
    assert file.tell() == 3


def test_to_bytes() -> None:
    '''Footers MUST be written in the current layout, whichever one they were read from.'''
    for size in (FOOTER_SIZE, OLD_FOOTER_SIZE):
        assert Footer(padding_byte=0xff, removed=0x1234, footer_size=size).to_bytes() == footer(0xff, 0x1234)


@pytest.mark.parametrize('old', (False, True))
def test_damaged_footer(old: bool) -> None:
    '''A footer with any bit changed, cut off, or followed by other data MUST NOT be accepted.'''
    valid = footer(0xff, 100, old=old)
    for bit in range(len(valid) * 8):
        damaged = (int.from_bytes(valid) ^ 1 << bit).to_bytes(len(valid))
        assert read_footer(BytesIO(DATA + damaged), 1024) is None, bit
    assert read_footer(BytesIO(DATA + valid[:-1]), 1024) is None
    assert read_footer(BytesIO(DATA + valid + b'\0'), 1024) is None


def test_short_files() -> None:
    '''Files shorter than a footer MUST NOT have one, and a file that consists of nothing else MUST have one.'''
    valid = footer(0xff, 100)
    assert [read_footer(BytesIO(valid[start:]), 1024) is not None for start in range(FOOTER_SIZE + 1)] == [True] + [False] * FOOTER_SIZE


@pytest.mark.parametrize('old', (False, True))
def test_largest_size(old: bool) -> None:
    '''The full size, which does not include the footer, MUST NOT exceed the limit of the format or the one for expanded data.'''
    file = BytesIO(DATA + footer(0xff, 100, old=old))
    size = len(DATA) + 100
    assert read_footer(file, size) is not None
    assert read_footer(file, size - 1) is None

    set_max_expanded_size(size)
    assert read_footer(file, 1024) is not None
    set_max_expanded_size(size - 1)
    assert read_footer(file, 1024) is None
    set_max_expanded_size(None)
    assert read_footer(file, size) is not None
    assert read_footer(file, size - 1) is None


@pytest.mark.parametrize(('byte', 'removed', 'size'), ((-1, 0, 12), (256, 0, 12), (0, -1, 12), (0, MAX_REMOVED + 1, 12), (0, 0, 13)))
def test_invalid_values(byte: int, removed: int, size: int) -> None:
    '''Values that no footer can state MUST be rejected.'''
    with pytest.raises(ValueError):
        Footer(padding_byte=byte, removed=removed, footer_size=size)


@pytest.mark.parametrize('removed', (0, 100))
def test_parts(removed: int) -> None:
    '''The trimmed part MUST leave out the footer, and the full one MUST have the padding instead.'''
    file = BytesIO(DATA + footer(0x5a, removed))
    found = read_footer(file, 1024)
    assert found is not None
    trimmed = TrimmedPart(ROMFile(file=file, name='game.bin'), found)

    assert (trimmed.name, trimmed.size, trimmed.read()) == ('game.bin', len(DATA), DATA)
    assert trimmed.footer == found
    assert trimmed.padding == Padding(size=len(DATA) + removed, byte=0x5a)
    assert full_part(trimmed).read() == DATA + b'\x5a' * removed


def test_format_ids() -> None:
    '''The IDs of the formats of trimmed and untrimmed ROMs MUST follow from each other.'''
    assert trimmed_format('nintendo-gameboy-advance') == 'nintendo-gameboy-advance-rom-weaver-trimmed'
    assert trimmed_format('nintendo-gameboy-advance-rom-weaver-trimmed') is None
    assert trimmed_format('nintendo-gameboy') is None
    assert untrimmed_format('nintendo-gameboy-advance-rom-weaver-trimmed') == 'nintendo-gameboy-advance'
    assert untrimmed_format('nintendo-gameboy') == 'nintendo-gameboy'


@pytest.mark.parametrize('byte', (0x00, 0xff, 0x41))
@pytest.mark.parametrize('removed', (1, 0x10_0000 + 5))
def test_trimmed_with_footer(removed: int, byte: int) -> None:
    '''The result MUST be the used data with a footer that restores the full dump, whose position MUST NOT change.'''
    full = ROMFile(file=BytesIO(DATA + bytes((byte,)) * removed), name='rom')
    full.seek(3)
    part = trimmed_with_footer(full, len(DATA))

    assert (full.tell(), part.name, part.size) == (3, 'rom', len(DATA) + FOOTER_SIZE)
    assert part.read() == DATA + footer(byte, removed)


@pytest.mark.parametrize(('data', 'cut', 'message'), (
    (DATA, len(DATA), 'no padding'),
    (DATA, len(DATA) + 1, 'is not possible'),
    (DATA, 0, 'is not possible'),
    (DATA + b'\xff' * 5 + b'\x00', len(DATA), f'is at {len(DATA) + 5:#x}'),
    (DATA + b'\xff' * 0x10_0003 + b'\x00\xff', len(DATA), f'is at {len(DATA) + 0x10_0003:#x}'),
))
def test_untrimmable(data: bytes, cut: int, message: str) -> None:
    '''Data that a footer could not restore MUST be rejected, with the position of the first byte that differs.'''
    with pytest.raises(InvalidFormat, match=message):
        trimmed_with_footer(ROMFile(file=BytesIO(data), name='rom'), cut)


@pytest.mark.parametrize('old', (False, True))
@pytest.mark.parametrize(('data', 'removed', 'valid'), ((b'', 0, False), (b'', 1, True), (b'x', 0, True)))
def test_empty_dump(data: bytes, removed: int, valid: bool, old: bool) -> None:
    '''A footer that describes an empty dump MUST NOT be valid.'''
    assert (read_footer(BytesIO(data + footer(0xff, removed, old=old)), 1024) is not None) is valid


@pytest.mark.parametrize('size', range(OLD_FOOTER_SIZE + 1))
@pytest.mark.parametrize('footer_size', (FOOTER_SIZE, OLD_FOOTER_SIZE))
def test_part_smaller_than_footer(footer_size: int, size: int) -> None:
    '''A ROM that is smaller than the footer MUST be rejected, instead of using all of its data.'''
    data = ROMFile(file=BytesIO(bytes(size)), name='rom', allow_empty=True)
    found = Footer(padding_byte=0, removed=1, footer_size=footer_size)

    if size < footer_size:
        with pytest.raises(ValueError, match='smaller than its footer'):
            TrimmedPart(data, found)
    else:
        assert TrimmedPart(data, found).size == size - footer_size


@pytest.mark.parametrize('present', (0, 1, 5))
def test_truncated_padding(present: int) -> None:
    '''Data that ends early MUST be rejected, as a footer would state bytes that were not checked.'''
    class Short(ROMFile):
        '''A part that has fewer bytes than its size.'''
        __slots__ = ()

        @property
        @override
        def size(self: Self) -> int:
            return len(DATA) + 10

    part = Short(file=BytesIO(DATA + b'\xff' * present), name='short')
    with pytest.raises(ValueError, match='Truncated'):
        trimmed_with_footer(part, len(DATA))
