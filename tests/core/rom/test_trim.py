# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.trim, and for the parts and views of ROMs that hold the full data.'''

from typing import TYPE_CHECKING, Self, cast, override
lazy from concurrent.futures import ThreadPoolExecutor
lazy from io import BytesIO
lazy from random import Random
lazy from zlib import crc32, crc32_combine

import pytest

from frit.core.rom.base import FileSizeConstraint, ROMMedia, ViewDerivation
from frit.core.rom.flat import FlatROM
from frit.core.rom.hash import LibRetroCRC, RAFullMD5
from frit.core.rom.trim import TrimRules
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.rom import trim
lazy from frit.core.rom.base import ROMFile, ROMViewRole
lazy from frit.core.rom.trim import PaddedPart, Padding, padded_crc32
lazy from frit.core.util import stream_lock

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.rom.base import ROM


class _Plain(
    FlatROM,
    name='Format without trimming rules',
    id='test-plain',
    file_extensions=frozenset({'.bin'}),
    platform='Test',
    media_types=(ROMMedia.CARTRIDGE,),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    __slots__ = ()


class _Trimmed(
    FlatROM,
    name='Format with trimming rules',
    id='test-trimmed',
    file_extensions=frozenset({'.bin'}),
    platform='Test',
    media_types=(ROMMedia.CARTRIDGE,),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    file_size=FileSizeConstraint(maximum=64),
    trimming=TrimRules(sizes=(16, 32, 64, 128), derivations=frozenset({ViewDerivation.DECOMPRESSED})),
):
    __slots__ = ()


class _Subclass(
    _Trimmed,
    name='Format based on one with trimming rules',
    id='test-subclass',
    file_extensions=frozenset({'.bin'}),
    platform='Test',
    media_types=(ROMMedia.CARTRIDGE,),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    __slots__ = ()


def _write(tmp_path: Path, data: bytes) -> Path:
    path = tmp_path / 'game.bin'
    path.write_bytes(data)
    return path


def _part(data: bytes) -> ROMFile:
    return ROMFile(file=BytesIO(data), name='game.bin', allow_empty=True)


@pytest.mark.parametrize('size, byte, name', (
    (8388608, 0xff, 'untrimmed-8388608-ff'),
    (1, 0, 'untrimmed-1-00'),
    (10 ** 18 - 1, 0x0a, 'untrimmed-999999999999999999-0a'),
))
def test_part_names(size: int, byte: int, name: str) -> None:
    '''The name of a part MUST state the size and the padding byte, and be read back as the same padding.'''
    padding = Padding(size=size, byte=byte)
    assert padding.part == name
    assert Padding.from_part(name) == padding


@pytest.mark.parametrize('name', (
    '',
    'raw',
    'untrimmed',
    'untrimmed-16',
    'untrimmed-0-ff',
    'untrimmed-016-ff',
    'untrimmed--16-ff',
    'untrimmed-16-FF',
    'untrimmed-16-f',
    'untrimmed-16-fff',
    'untrimmed-16-ff\n',
    'untrimmed-\u0661\u0666-ff',
    f'untrimmed-{10 ** 18}-ff',
    f'untrimmed-{"9" * 5000}-ff',
))
def test_other_part_names(name: str) -> None:
    '''Names that no padding has MUST NOT be accepted.'''
    assert Padding.from_part(name) is None


@pytest.mark.parametrize('size, byte', ((0, 0), (-1, 0), (1, -1), (1, 0x100)))
def test_invalid_padding(size: int, byte: int) -> None:
    '''Sizes that are not positive, and values that are not bytes, MUST be rejected.'''
    with pytest.raises(ValueError):
        Padding(size=size, byte=byte)


def test_invalid_rules() -> None:
    '''Rules without a positive size or a padding byte MUST be rejected.'''
    with pytest.raises(ValueError, match='at least one known size'):
        TrimRules(sizes=())
    for size in (0, -1):
        with pytest.raises(ValueError, match='must be positive'):
            TrimRules(sizes=(16, size))
    with pytest.raises(ValueError, match='at least one padding byte'):
        TrimRules(sizes=(16,), padding_bytes=b'')


@pytest.mark.parametrize('present, max_size, sizes', (
    (0, None, (16, 32, 64)),
    (15, None, (16, 32, 64)),
    (16, None, (32, 64)),
    (17, None, (32, 64)),
    (17, 32, (32,)),
    (17, 31, ()),
    (64, None, ()),
    (65, None, ()),
))
def test_known_sizes(present: int, max_size: int | None, sizes: tuple[int, ...]) -> None:
    '''Every known size that is larger than the data MUST be tried with each padding byte, from the smallest size to the largest.'''
    rules = TrimRules(sizes=[64, 16, 32, 16], padding_bytes=b'\xff\x00\xff')
    expected = tuple(Padding(size=size, byte=byte) for size in sizes for byte in (0xff, 0x00))
    assert rules.candidates(cast('ROM', {'raw': _part(bytes(present))}), max_size=max_size) == expected


@pytest.mark.parametrize('declared, max_size, accepted', (
    (None, None, False),
    (0, None, False),
    (15, None, False),
    (16, None, True),
    (50, None, True),
    (64, None, True),
    (128, None, True),
    (129, None, False),
    (128, 127, False),
    (127, 127, True),
))
def test_declared_size(declared: int | None, max_size: int | None, accepted: bool) -> None:
    '''Exactly the size that the ROM declares MUST be tried, unless it is outside the limits.'''
    rules = TrimRules(sizes=(16, 32, 64), declared_size=lambda _rom: declared, part='data')
    candidates = rules.candidates(cast('ROM', {'data': _part(bytes(8))}), max_size=max_size)
    assert candidates == tuple(Padding(size=declared or 0, byte=byte) for byte in (0x00, 0xff) if accepted)


def test_declared_size_of_full_dump() -> None:
    '''A ROM that has the size it declares MUST NOT have candidates.'''
    rules = TrimRules(sizes=(16, 32, 64), declared_size=lambda _rom: 32)
    for size in (32, 33):
        assert rules.candidates(cast('ROM', {'raw': _part(bytes(size))})) == ()


def test_padded_part_reads() -> None:
    '''Reading and seeking MUST behave as for a file with the full data, also across the end of the stored data.'''
    data = bytes(range(1, 11))
    full = data + b'\xff' * 6
    part = PaddedPart(_part(data), Padding(size=16, byte=0xff))
    assert (part.size, part.name, part.padding) == (16, 'game.bin', Padding(size=16, byte=0xff))
    assert part.read() == full
    assert (part.tell(), part.read(), part.read(1)) == (16, b'', b'')

    for start in range(18):
        for size in range(-1, 18):
            assert part.seek(start) == start
            expected = full[start:] if size < 0 else full[start:start + size]
            assert part.read(size) == expected
            assert part.tell() == start + len(expected)

    assert part.seek(-7, 2) == 9
    assert part.read(2) == b'\x0a\xff'
    assert part.seek(-2, 1) == 9
    for args in ((-1,), (-17, 2), (-10, 1)):
        with pytest.raises(ValueError, match='Negative'):
            part.seek(*args)
    with pytest.raises(ValueError, match='origin'):
        part.seek(0, 3)
    assert part.tell() == 9


def test_padded_part_of_changed_data() -> None:
    '''Data larger than the full dump, or that ends early, MUST be rejected instead of giving wrong data.'''
    with pytest.raises(ValueError, match='larger than the full dump'):
        PaddedPart(_part(bytes(17)), Padding(size=16, byte=0))

    class Short(ROMFile):
        '''A part that has fewer bytes than its size.'''
        __slots__ = ()

        @property
        @override
        def size(self: Self) -> int:
            return 12

    part = PaddedPart(Short(file=BytesIO(bytes(10)), name='short'), Padding(size=16, byte=0))
    with pytest.raises(ValueError, match='Truncated'):
        part.read()


def test_padded_parts_share_data() -> None:
    '''Several parts made from the same data MUST be readable from different threads at once.'''
    data = Random(0).randbytes(4096)
    stored = _part(data)
    parts = tuple(PaddedPart(stored, Padding(size=size, byte=byte)) for size in (4097, 8192) for byte in (0x00, 0xff))

    def read(part: PaddedPart) -> bytes:
        '''Read a part in small pieces.'''
        with stream_lock(part):
            part.seek(0)
            return b''.join(iter(lambda: part.read(61), b''))

    with ThreadPoolExecutor(4) as pool:
        for part, result in zip(parts * 8, pool.map(read, parts * 8), strict=True):
            assert result == data.ljust(part.size, bytes((part.padding.byte,)))


@pytest.mark.parametrize('byte', (0x00, 0x5a, 0xff))
@pytest.mark.parametrize('size', (0, 1, 2048, 3000, 4095, 4096))
def test_padded_crc32(size: int, byte: int) -> None:
    '''The calculated CRC32 MUST be that of the data with its padding.'''
    data = Random(size).randbytes(size)
    assert padded_crc32(crc32(data), size, Padding(size=4096, byte=byte)) == crc32(data.ljust(4096, bytes((byte,))))


def test_large_padded_crc32(monkeypatch: pytest.MonkeyPatch) -> None:
    '''The calculated CRC32 MUST also be right for more than 4 GiB of padding, with only lengths that zlib accepts on Windows.'''
    lengths = []

    def combine(first: int, second: int, length: int) -> int:
        lengths.append(length)
        return crc32_combine(first, second, length)

    monkeypatch.setattr(trim, 'crc32_combine', combine)
    block = b'\xff' * 0x100_0000
    expected = crc32(b'data')
    for _ in range(257):
        expected = crc32(block, expected)
    assert padded_crc32(crc32(b'data'), 4, Padding(size=4 + 257 * len(block), byte=0xff)) == expected
    assert max(lengths) < 1 << 31


def test_padded_crc32_of_negative_size() -> None:
    '''A negative size of the data MUST be rejected.'''
    with pytest.raises(ValueError, match='must not be negative'):
        padded_crc32(0, -1, Padding(size=16, byte=0))


def test_padded_crc32_of_larger_data() -> None:
    '''Data that is larger than the full dump MUST be rejected.'''
    with pytest.raises(ValueError, match='larger than the full dump'):
        padded_crc32(0, 17, Padding(size=16, byte=0))


def test_untrimmed_parts(tmp_path: Path) -> None:
    '''The full data for each candidate MUST be a part that can be asked for by name, but is not listed.'''
    rom = _Trimmed(_write(tmp_path, bytes(range(1, 21))))
    # 16 bytes are fewer than the ROM has, and 128 are more than the format accepts.
    candidates = tuple(Padding(size=size, byte=byte) for size in (32, 64) for byte in (0x00, 0xff))
    assert rom.padding_candidates() == candidates

    names = tuple(rom)
    for padding in candidates:
        part = rom[padding.part]
        assert part.read() == bytes(range(1, 21)).ljust(padding.size, bytes((padding.byte,)))
        assert rom[padding.part] is part
        assert padding.part not in rom
    assert (tuple(rom), len(rom)) == (names, len(names))

    for name in ('untrimmed-16-ff', 'untrimmed-32-01', 'untrimmed-33-ff', 'untrimmed-128-ff', 'missing'):
        with pytest.raises(KeyError, match=name):
            rom[name]


def test_untrimmed_view(tmp_path: Path) -> None:
    '''The view of a candidate MUST state its part and derivations, and is not one of the views for matching.'''
    rom = _Trimmed(_write(tmp_path, b'data'))
    padding = Padding(size=32, byte=0xff)
    view = rom.untrimmed_view(padding)
    assert (view.role, view.name, view.part, view.path) == (ROMViewRole.DERIVED, 'game.bin', 'untrimmed-32-ff', None)
    assert view.derivations == {ViewDerivation.DECOMPRESSED, ViewDerivation.PADDING_RESTORED}
    assert view.data is rom[padding.part]
    assert view not in rom.match_views

    with pytest.raises(ValueError, match='Not a possible padding'):
        rom.untrimmed_view(Padding(size=33, byte=0xff))


@pytest.mark.parametrize('cls', (_Plain, _Subclass))
def test_no_rules(cls: type[ROM], tmp_path: Path) -> None:
    '''ROMs of formats that do not state rules themselves MUST NOT have candidates.'''
    rom = cls(_write(tmp_path, b'data'))
    assert rom.padding_candidates() == ()
    with pytest.raises(KeyError):
        rom['untrimmed-32-ff']
    with pytest.raises(ValueError, match='Not a possible padding'):
        rom.untrimmed_view(Padding(size=32, byte=0xff))


def test_patched(tmp_path: Path) -> None:
    '''ROMs with patches applied MUST NOT have candidates.'''
    path = _write(tmp_path, b'data')
    patch = tmp_path / 'game.ips'
    patch.write_bytes(b'PATCH\x00\x00\x00\x00\x01DEOF')
    rom = _Trimmed(path, patches=(IPSPatch(patch),))
    assert rom['patched'].read() == b'Data'
    assert rom.padding_candidates() == ()


def test_part_requested_by_threads(tmp_path: Path) -> None:
    '''Threads that ask for the same part at once MUST all get the same object.'''
    rom = _Trimmed(_write(tmp_path, b'data'))
    with ThreadPoolExecutor(8) as pool:
        parts = tuple(pool.map(lambda _: rom['untrimmed-64-00'], range(64)))
    assert all(part is parts[0] for part in parts)
