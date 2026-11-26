# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Test the standalone native structure codecs with known values and permutations.'''

from typing import Final
lazy import subprocess
lazy import sys

lazy from itertools import permutations
lazy from random import Random

import pytest

lazy from frit.native.struct import byte_order_transform, pack_compound, unpack_beats_integer, unpack_compound

_FIRST_USE: Final = '''if True:
    import _interpreters
    import ctypes
    import importlib.machinery
    import importlib.util
    import threading
    from concurrent.futures import ThreadPoolExecutor

    # Map the extension without executing it so GCC's ThreadSanitizer can symbolize it.
    package = importlib.util.find_spec('frit.native.struct')
    extension = importlib.machinery.PathFinder.find_spec('frit.native.struct._struct', package.submodule_search_locations)
    ctypes.CDLL(extension.origin)
    config = _interpreters.new_config('isolated', check_multi_interp_extensions=True)
    interpreters = [_interpreters.create(config) for _ in range(2)]
    barrier = threading.Barrier(len(interpreters))

    def run(interpreter):
        try:
            for code in (
                'import frit.native.struct',
                'from frit.native.struct import byte_order_transform, pack_compound, unpack_beats_integer, unpack_compound',
                'assert byte_order_transform(b"abcd" * 10000, (3, 2, 1, 0)) == b"dcba" * 10000',
                'assert unpack_beats_integer(bytes((0, 129))) == (256, 2)',
                'assert pack_compound((True, 2), bytes((0, 66))) == bytes((10,))',
                'assert unpack_compound(bytes((10,)), bytes((0, 66))) == (10, (True, 2))',
            ):
                barrier.wait()
                failure = _interpreters.exec(interpreter, code)
                if failure is not None:
                    raise RuntimeError(failure.formatted)
        except BaseException:
            barrier.abort()
            raise

    try:
        with ThreadPoolExecutor(max_workers=len(interpreters)) as executor:
            list(executor.map(run, interpreters))
    finally:
        for interpreter in interpreters:
            _interpreters.destroy(interpreter)
'''


def test_transforms() -> None:
    rng = Random(137)
    for width in (1, 2, 3, 4, 9, 17):
        data = rng.randbytes(23 * width)
        orders = tuple(permutations(range(width))) if width < 5 else (tuple(reversed(range(width))),)
        for order in orders:
            expected = bytes(data[block + position] for block in range(0, len(data), width) for position in order)
            assert byte_order_transform(data, order) == expected
    identity_data = b'x' * 32
    assert byte_order_transform(identity_data, (0, 1)) is identity_data
    assert byte_order_transform(b'', (1, 0)) == b''
    assert byte_order_transform(b'abcd' * 10000, (3, 2, 1, 0)) == b'dcba' * 10000


@pytest.mark.parametrize('data, order, error, message', (
    (b'', (), ZeroDivisionError, 'integer modulo by zero'),
    (b'abc', (1, 0), ValueError, 'Data length is invalid'),
    (b'ab', (-1, 0), ValueError, 'Invalid transform matrix'),
    (b'ab', (2, 0), ValueError, 'Invalid transform matrix'),
    (b'ab', (1, 1), ValueError, 'Invalid transform matrix'),
    (b'012345678', (0, 1, 2, 3, 4, 5, 6, 7, 7), ValueError, 'Invalid transform matrix'),
))
def test_invalid_transform(data: bytes, order: tuple[int, ...], error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=message):
        byte_order_transform(data, order)


@pytest.mark.parametrize('encoded, expected', (
    (b'\x80', 0),
    (b'\xff', 127),
    (b'\x00\x80', 128),
    (b'\x7f\xff', 16511),
    (b'\x00' * 9 + b'\x80', sum(128**i for i in range(1, 10))),
    (b'\x7f' * 9 + b'\xff', sum(128**i for i in range(1, 10)) + (1 << 70) - 1),
))
def test_beats_integer(encoded: bytes, expected: int) -> None:
    assert unpack_beats_integer(encoded) == (expected, len(encoded))
    assert unpack_beats_integer(b'prefix' + encoded + b'trailer', 6) == (expected, len(encoded))
    assert unpack_beats_integer(b'!' + encoded, True) == (expected, len(encoded))


@pytest.mark.parametrize('data, offset, error', (
    (b'', 0, 'Insufficient data'),
    (b'\x80', -1, 'Insufficient data'),
    (b'\x80', 2**100, 'Insufficient data'),
    (b'\0' * 10, 0, 'Integer terminator not found'),
    (b'\0' * 10 + b'\x80', 0, 'Integer exceeds 10 bytes'),
))
def test_invalid_beats(data: bytes, offset: int, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        unpack_beats_integer(data, offset)


def test_compound_bits() -> None:
    # 1 boolean bit, 7 integer bits, 8 BCD bits, 3 integer bits, and 64 integer bits.
    layout = bytes((0x00, 0x46, 0x87, 0x42, 0x7f))
    values = (True, 0x2b, 42, 7, 0xffff_ffff_ffff_fffe)
    packed = bytes.fromhex('055a17 ffff ffff ffff fffe')
    assert pack_compound(values, layout) == packed
    assert unpack_compound(packed + b'trailing', layout) == (int.from_bytes(packed), values)

    # A 12-bit value starts after four unused high bits.
    padded = bytes.fromhex('f913')
    assert unpack_compound(padded, b'\x8b') == (0xf913, (913,))
    assert pack_compound((913,), b'\x8b') == b'\x09\x13'
    assert pack_compound((0, False, False), b'\x83\x00\x43') == b'\0\0'
    assert unpack_compound(b'', b'') == (0, ())


@pytest.mark.parametrize('layout', (b'\xc0', b'\x01', b'\x80'))
def test_invalid_compound_layout(layout: bytes) -> None:
    with pytest.raises(ValueError, match='Invalid compound layout'):
        pack_compound((0,), layout)
    with pytest.raises(ValueError, match='Invalid compound layout'):
        unpack_compound(b'\0', layout)


@pytest.mark.parametrize('values, layout, error, message', (
    ((1,), b'', ValueError, 'Incorrect number of subfields'),
    ((), b'', ValueError, 'Size must be a positive integer'),
    ((1,), b'\x00', TypeError, 'Incorrect subfield type'),
    ((1.0,), b'\x47', TypeError, 'Incorrect subfield type'),
    ((-1,), b'\x87', ValueError, 'Integer subfield 0 must be'),
    ((256,), b'\x47', ValueError, 'too large to pack into an integer'),
    ((100,), b'\x87', ValueError, 'too large to pack into a BCD'),
))
def test_invalid_compound_values(values: tuple[bool | int, ...], layout: bytes, error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=message):
        pack_compound(values, layout)


def test_compound_invalid_data() -> None:
    with pytest.raises(ValueError, match='Insufficient data'):
        unpack_compound(b'\x01', b'\x4f')
    with pytest.raises(ValueError, match="'b'"):
        unpack_compound(b'\xab', b'\x83\x83')


def test_compound_requires_python_numeric_overrides() -> None:
    class CustomInt(int):
        __slots__ = ()

    assert pack_compound((CustomInt(5),), b'\x47') is None
    assert pack_compound((True,), b'\x83') is None


def test_first_use_in_subinterpreters() -> None:
    for _ in range(3):
        result = subprocess.run((sys.executable, '-I', '-c', _FIRST_USE), capture_output=True, text=True, check=False, timeout=15)
        assert result.returncode == 0, result.stderr
