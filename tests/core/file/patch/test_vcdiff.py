# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''VCDIFF vectors based on RFC 3284 sections 4, 5, and 6.

https://www.rfc-editor.org/rfc/rfc3284
xdelta3 fixtures additionally exercise its application header, checksum,
and persistent LZMA secondary streams. Fixtures were produced by xdelta3 3.2.2.
'''

from hashlib import shake_256
from typing import TYPE_CHECKING, cast
lazy import json
lazy import zlib

lazy from io import BytesIO

import pytest

from frit.core.file.patch.base import PatchLimits
lazy from frit.core.file import open_file
lazy from frit.core.file.patch.exceptions import ApplyFailed, InvalidPatch, InvalidSource
lazy from frit.core.file.patch.vcdiff import VCDIFFPatch
lazy from frit.core.types.format import FormatMatch

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final, Self

    from frit.core.types.file import RWBinaryFile

_MAGIC: Final = b'\xd6\xc3\xc4\x00\x00'


def number(value: int) -> bytes:
    '''Encode RFC 3284 section 2 base-128 integers independently.'''
    groups = [value & 127]
    while value > 127:
        value >>= 7
        groups.append((value & 127) | 128)
    return bytes(reversed(groups))


def window(
    size: int, data: bytes, instructions: bytes, addresses: bytes = b'',
    indicator: int = 0, source_size: int = 0, source_offset: int = 0, checksum: int | None = None,
) -> bytes:
    '''Assemble the window layout from RFC 3284 sections 4.2 and 4.3.'''
    delta = number(size) + b'\x00' + number(len(data)) + number(len(instructions)) + number(len(addresses))
    if checksum is not None:
        indicator |= 4
        delta += checksum.to_bytes(4, 'big')
    delta += data + instructions + addresses
    header = bytes((indicator,))
    if indicator & 3:
        header += number(source_size) + number(source_offset)
    return header + number(len(delta)) + delta


def test_rfc_example_and_target_segment(tmp_path: Path) -> None:
    '''Exercise ADD, RUN, source copies and overlapping target copies.'''
    first = window(17, b'!x', b'\x13\x04\x02\x13\x08\x00\x04', b'\x00\x00', 1, 4)
    second = window(8, b'', b'\x13\x08', b'\x00', 2, 8, 5)
    path = tmp_path / 'rfc.vcdiff'
    path.write_bytes(_MAGIC + first + second)
    expected = b'abcd!abcdabcdxxxx' + b'abcdabcd'
    with VCDIFFPatch(path, BytesIO(b'abcd')) as patch:
        assert patch.size == len(expected)
        assert patch.read() == expected
        patch.seek(3)
        assert patch.read(9) == expected[3:12]
        assert patch.read(0) == b''
        assert patch.application_header == b''
        with (tmp_path / 'inplace').open('w+b') as output:
            output.write(b'abcd')
            patch.apply(cast('RWBinaryFile', output))
            output.seek(0)
            assert output.read() == expected


@pytest.mark.parametrize('mode', range(9))
def test_address_modes(mode: int, tmp_path: Path) -> None:
    '''All nine default modes use initially zeroed caches (RFC 3284 section 5.3).'''
    path = tmp_path / 'mode.vcdiff'
    # A SELF copy populates every cache at address 3. The second copy uses
    # HERE, NEAR, or SAME, including untouched zero entries.
    address = 3 if mode == 0 else 9 if mode == 1 else 0
    if mode in (6,):
        address = 3
    addresses = b'\x03' + bytes((address,))
    start = 3 if mode in (0, 1, 2, 6) else 0
    source = b'abcdefgh'
    instructions = b'\x14' + bytes((20 + 16 * mode,))
    path.write_bytes(_MAGIC + window(8, b'', instructions, addresses, 1, len(source)))
    with VCDIFFPatch(path, BytesIO(source)) as patch:
        assert patch.read() == source[3:7] + source[start:start + 4]


@pytest.mark.parametrize('opcode, expected', ((163, b'!abcd'), (247, b'abcd!'), (255, b'abcd!')))
def test_paired_opcodes(opcode: int, expected: bytes, tmp_path: Path) -> None:
    '''Combined ADD/COPY and COPY/ADD entries follow the default RFC table.'''
    path = tmp_path / 'pair.vcdiff'
    path.write_bytes(_MAGIC + window(5, b'!', bytes((opcode,)), b'\x00', 1, 4))
    with VCDIFFPatch(path, BytesIO(b'abcd')) as patch:
        assert patch.read() == expected


@pytest.mark.parametrize('source, target', (
    (b'', b''), (b'old', b''), (b'', b'new'), (b'abc', b'abc'),
    (bytes(range(256)) * 50, bytes(range(256)) * 70),
    (b'', b'a' * 1_048_600),
    (shake_256(b'source').digest(2000), shake_256(b'target').digest(3000)),
))
@pytest.mark.parametrize('extensions', (False, True))
def test_generation(source: bytes, target: bytes, extensions: bool, tmp_path: Path) -> None:
    '''Round trip empty, literal, source/target copy and multiwindow patches.'''
    left, right = BytesIO(source), BytesIO(target)
    left.seek(min(1, len(source)))
    right.seek(min(2, len(target)))
    positions = left.tell(), right.tell()
    encoded = VCDIFFPatch.generate(left, right, {'xdelta3': extensions})
    assert (left.tell(), right.tell()) == positions
    if len(target) > 10000:
        assert len(encoded) < len(target) // 2
    path = tmp_path / 'generated.vcdiff'
    path.write_bytes(encoded)
    with VCDIFFPatch(path, left) as patch:
        assert patch.read() == target
    assert left.tell() == positions[0]


@pytest.mark.parametrize('payload', (
    _MAGIC[:4], _MAGIC[:4] + b'\x80', _MAGIC[:4] + b'\x01\x03',
    _MAGIC[:4] + b'\x02', _MAGIC[:4] + b'\x04\x7f', _MAGIC + b'\x08', _MAGIC + b'\x03',
    _MAGIC + b'\x00\x80', _MAGIC + b'\x00' + b'\x80' * 11,
    _MAGIC + b'\x00\x01\x00\x00\x00\x00\x00',
    _MAGIC + window(4, b'', b'\x14', b'\x00'),
    _MAGIC + window(3, b'abcd', b'\x05'),
    _MAGIC + window(4, b'abc', b'\x04'),
    _MAGIC + window(4, b'abcde', b'\x05'),
    _MAGIC + window(4, b'abcd', b'\x05', b'\x00'),
    _MAGIC + window(4, b'', b'\x14', b'\x00', 2, 4),
))
def test_malformed(payload: bytes, tmp_path: Path) -> None:
    '''Reject truncated, reserved, out-of-bounds and inconsistent encodings.'''
    path = tmp_path / 'bad.vcdiff'
    path.write_bytes(payload)
    with pytest.raises(InvalidPatch):
        with VCDIFFPatch(path, BytesIO()) as patch:
            patch.read()


def test_checksum_and_source_validation(tmp_path: Path) -> None:
    '''Source bounds are checked eagerly and Adler-32 validates decoded bytes.'''
    path = tmp_path / 'checksum.vcdiff'
    path.write_bytes(_MAGIC + window(4, b'', b'\x14', b'\x00', 1, 4, checksum=zlib.adler32(b'abcd')))
    with VCDIFFPatch(path) as patch:
        assert not patch.verify()
        assert not patch.verify(BytesIO(b'abc'))
        assert patch.verify(BytesIO(b'abcd'))
        with (tmp_path / 'out').open('w+b') as output:
            with pytest.raises(InvalidSource):
                patch.apply(BytesIO(), cast('RWBinaryFile', output))
    with pytest.raises(InvalidSource):
        VCDIFFPatch(path, BytesIO())
    with VCDIFFPatch(path, BytesIO(b'xxxx')) as patch:
        with pytest.raises(ApplyFailed):
            patch.read()


def test_detection_equality_and_conversion(tmp_path: Path) -> None:
    '''Registration, file-object detection, value equality and conversion work.'''
    path = tmp_path / 'patch.vcdiff'
    path.write_bytes(_MAGIC + window(3, b'abc', b'\x04'))
    info = open_file(path)
    assert VCDIFFPatch.file_match(path) == FormatMatch.FULL_MATCH
    assert VCDIFFPatch.file_match(info) == FormatMatch.FULL_MATCH
    info.file.seek(2)
    assert VCDIFFPatch._match_format(info) == FormatMatch.FULL_MATCH
    assert info.file.tell() == 2
    other = tmp_path / 'patch.bin'
    other.write_bytes(path.read_bytes())
    assert VCDIFFPatch.file_match(other) == FormatMatch.STRUCTURE_MATCH
    with VCDIFFPatch(path, BytesIO()) as first, VCDIFFPatch(other) as second:
        assert first == second
        assert hash(first) == hash(second)
        assert first != object()
        encoded = VCDIFFPatch.convert(first, {'xdelta3': True})
    other.write_bytes(encoded)
    with VCDIFFPatch(other, BytesIO()) as patch:
        assert patch.read() == b'abc'
    info.file.close()


def test_xdelta3_fixtures(tmp_path: Path) -> None:
    '''Read externally generated application headers and persistent LZMA streams.'''
    from pathlib import Path

    fixtures = json.loads(Path(__file__).with_name('vcdiff_vectors.json').read_text())
    source = bytes(range(32)) * 10
    target = b''.join(bytes((i % 251,)) * 37 + b'abcdefghijklmnopqrstuvwxyz0123456789' for i in range(500))
    for vector in fixtures:
        path = tmp_path / 'external.vcdiff'
        path.write_bytes(bytes.fromhex(''.join(vector)))
        with VCDIFFPatch(path, BytesIO(source)) as patch:
            assert patch.read() == target
            assert patch.application_header


@pytest.mark.parametrize('expected, encoded, message', (
    (3, b'not lzma', 'Invalid LZMA'),
    (2, b'', 'Truncated'),
    (2, b'compressed', 'exceeds'),
    (4, b'compressed', 'Truncated'),
    (3, b'compressed trailing', 'Trailing'),
))
def test_secondary_corruption(expected: int, encoded: bytes, message: str) -> None:
    '''Reject corrupt LZMA payloads and incorrect secondary size declarations.'''
    import lzma

    from frit.core.file.patch.vcdiff import _decompress, _Section

    if encoded.startswith(b'compressed'):
        encoded = lzma.compress(b'abc') + (b'trailing' if encoded.endswith(b'trailing') else b'')
    with pytest.raises(InvalidPatch, match=message):
        _decompress(_Section(BytesIO(encoded), 0, len(encoded)), lzma.LZMADecompressor(), expected, cast('RWBinaryFile', BytesIO()))


def test_complete_secondary_stream() -> None:
    '''A complete XZ stream can terminate exactly at the section boundary.'''
    import lzma

    from frit.core.file.patch.vcdiff import _decompress, _Section

    data = shake_256(b'secondary').digest(100000)
    payload = lzma.compress(data)
    output = BytesIO()
    _decompress(_Section(BytesIO(payload), 0, len(payload)), lzma.LZMADecompressor(), len(data), cast('RWBinaryFile', output))
    assert output.getvalue() == data


def test_section_boundaries() -> None:
    '''Sections reject physical truncation and use bounded reads for large transfers.'''
    from frit.core.file.patch.vcdiff import _Section

    section = _Section(BytesIO(b'abc'), 0, 4)
    with pytest.raises(InvalidPatch, match='Truncated'):
        section.read(4)
    data = b'x' * 10000
    section = _Section(BytesIO(data), 0, len(data))
    assert section.read(len(data)) == data
    with pytest.raises(InvalidPatch, match='boundary'):
        section.read(-1)


def test_generation_reads_each_target_window_once() -> None:
    '''Seeds, literals, and the checksum MUST share the same target window read.'''
    class CountReads(BytesIO):
        __slots__ = ('reads',)

        def __init__(self: Self, data: bytes) -> None:
            super().__init__(data)
            self.reads: list[int | None] = []

        def read(self: Self, size: int | None = -1, /) -> bytes:
            self.reads.append(size)
            return super().read(size)

    target = CountReads(b'a' * 1_048_600)
    VCDIFFPatch.generate(BytesIO(), target, {'xdelta3': True})
    assert target.reads == [1_048_576, 24]


def test_generation_failure_restores_positions() -> None:
    '''IO failures restore both caller-owned input positions.'''
    class FailingReader(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1, /) -> bytes:
            raise OSError('Read failure')

    source, target = BytesIO(b'123456789'), FailingReader(b'abcdefghi')
    source.seek(2)
    target.seek(3)
    with pytest.raises(OSError, match='Read failure'):
        VCDIFFPatch.generate(source, target)
    assert (source.tell(), target.tell()) == (2, 3)


def test_bad_detection_and_compressed_indicator(tmp_path: Path) -> None:
    '''Bad magic is not detected; compression requires a declared compressor.'''
    path = tmp_path / 'bad.vcdiff'
    path.write_bytes(b'not a patch')
    assert VCDIFFPatch.file_match(path) == FormatMatch.NO_MATCH
    with pytest.raises(InvalidPatch):
        VCDIFFPatch(path)
    payload = bytearray(_MAGIC + window(0, b'', b''))
    payload[8] = 1
    path.write_bytes(payload)
    with pytest.raises(InvalidPatch, match='compression indicator'):
        VCDIFFPatch(path)


def test_literal_transfers_and_eof(tmp_path: Path) -> None:
    '''Large literal transfers do not use the section's small-read buffer.'''
    data = shake_256(b'literals').digest(150000)
    path = tmp_path / 'literal.vcdiff'
    path.write_bytes(_MAGIC + window(len(data), data, b'\x01' + number(len(data))))
    with VCDIFFPatch(path, BytesIO()) as patch:
        assert patch.read() == data
        assert patch.read() == b''


def test_truncated_copy_data(tmp_path: Path) -> None:
    '''Changing a source after validation cannot silently truncate a COPY.'''
    class ShortReader(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1, /) -> bytes:
            return b''

    path = tmp_path / 'truncated.vcdiff'
    path.write_bytes(_MAGIC + window(4, b'', b'\x14', b'\x00', 1, 4))
    with VCDIFFPatch(path, ShortReader(b'abcd')) as patch:
        with pytest.raises(InvalidPatch, match='Unavailable copy data'):
            patch.read()
        assert patch.requires_application


def table_bytes(entries: tuple[tuple[tuple[int, int, int], tuple[int, int, int]], ...]) -> bytes:
    '''Serialize the six 256-byte arrays in RFC 3284 section 7 order.'''
    padded = entries + (((0, 0, 0), (0, 0, 0)),) * (256 - len(entries))
    return bytes(pair[half][field] for field in range(3) for half in range(2) for pair in padded)


@pytest.mark.parametrize('layout', ('rfc', 'open-vcdiff'))
@pytest.mark.parametrize('cache', (False, True))
def test_custom_tables(layout: str, cache: bool, tmp_path: Path) -> None:
    '''Decode RFC section-7 tables and open-vcdiff's documented alternate header.'''
    if cache:
        raw = table_bytes((((3, 4, 0), (0, 0, 0)), ((3, 4, 2), (3, 4, 3))))
        instructions, data, addresses, expected = b'\x00\x01', b'', b'\x00\x00\x00', b'abcd' * 3
        near = same = 1
    else:
        # NOOP precedes a variable-sized ADD in opcode 1, and opcode 0
        # combines a constant ADD with a source COPY. Both caches are empty.
        raw = table_bytes((((1, 1, 0), (3, 4, 0)), ((0, 0, 0), (1, 0, 0))))
        instructions, data, addresses, expected = b'\x00\x01\x01', b'!?', b'\x00', b'!abcd?'
        near = same = 0
    delta = window(1536, raw, b'\x01' + number(1536))
    if layout == 'rfc':
        encoded = bytes((near, same)) + delta[1:]
        header = number(len(encoded)) + encoded
    else:
        header = number(near) + number(same) + _MAGIC + delta
    path = tmp_path / 'custom.vcdiff'
    path.write_bytes(_MAGIC[:4] + b'\x02' + header + window(len(expected), data, instructions, addresses, 1, 4))
    with VCDIFFPatch(path, BytesIO(b'abcd')) as patch:
        assert patch.read() == expected


@pytest.mark.parametrize('layout', ('rfc', 'open-vcdiff'))
def test_custom_table_uses_default_dictionary(layout: str, tmp_path: Path) -> None:
    '''An encoded table can copy from the serialized default table (RFC section 7).'''
    # Table index 2 is ADD(size=1), so an unchanged default table emits 'x'.
    delta = window(1536, b'', b'\x13' + number(1536), b'\x00', 1, 1536)
    if layout == 'rfc':
        # The implicit RFC source segment has the whole default dictionary.
        encoded = b'\x04\x03' + delta[4:]
        header = number(len(encoded)) + encoded
    else:
        header = b'\x04\x03' + _MAGIC + delta
    path = tmp_path / 'dictionary.vcdiff'
    path.write_bytes(_MAGIC[:4] + b'\x02' + header + window(1, b'x', b'\x02'))
    with VCDIFFPatch(path, BytesIO()) as patch:
        assert patch.read() == b'x'


def test_legacy_secondary_fixtures(tmp_path: Path) -> None:
    '''Decode offline patches from a pinned upstream encoder with FGK enabled.'''
    from pathlib import Path

    fixtures = json.loads(Path(__file__).with_name('vcdiff_secondary_vectors.json').read_text())
    source = bytes(range(32)) * 10
    targets = {
        'mixed': b''.join(bytes((i % 251,)) * 37 + b'abcdefghijklmnopqrstuvwxyz0123456789' for i in range(500)),
        'alphabet': bytes(range(256)) + bytes(x % 16 if x % 3 else x for x in shake_256(b'alphabet').digest(20000)),
        'groups': b''.join(bytes(x % 16 + 16 * (i % 16) for x in shake_256(bytes((i,))).digest(1024)) for i in range(64)),
    }
    for vector in fixtures['vectors']:
        path = tmp_path / 'legacy.vcdiff'
        path.write_bytes(bytes.fromhex(''.join(vector['patch'])))
        with VCDIFFPatch(path, BytesIO(source)) as patch:
            assert patch.read() == targets[vector['recipe']], (vector['codec'], vector['recipe'])


@pytest.mark.parametrize('layout', ('rfc', 'open-vcdiff', 'rfc-embedded'))
@pytest.mark.parametrize('corruption', ('length', 'cache', 'action', 'mode', 'nested', 'size', 'appheader', 'trailing'))
def test_invalid_custom_tables(layout: str, corruption: str, tmp_path: Path) -> None:
    '''Reject malformed custom dictionaries before decoding the outer target.'''
    raw = table_bytes((((1, 1, 0), (0, 0, 0)),))
    near = same = 0
    if corruption == 'action':
        raw = b'\x04' + raw[1:]
    elif corruption == 'mode':
        raw = raw[:0x0400] + b'\x01' + raw[0x0401:]
    elif corruption == 'cache':
        near, same = 255, 1
    elif corruption == 'size':
        raw += b'\x00'
    delta = window(len(raw), raw, b'\x01' + number(len(raw)))
    embedded = _MAGIC + delta
    if corruption == 'nested':
        embedded = _MAGIC[:4] + b'\x02' + embedded[5:]
    elif corruption == 'appheader':
        embedded = _MAGIC[:4] + b'\x04' + number(10000) + embedded[5:]
    if layout == 'open-vcdiff':
        header = number(near) + number(same) + embedded
        if corruption == 'length':
            header = header[:5]
        elif corruption == 'trailing':
            header += b'\xff'
    else:
        encoded = bytes((near, same)) + (embedded if layout == 'rfc-embedded' else delta[1:])
        if corruption == 'nested' and layout == 'rfc':
            encoded = bytes((near, same)) + b'\x80' * 11
        elif corruption == 'appheader' and layout == 'rfc':
            encoded = bytes((near, same)) + delta[1:-10]
        elif corruption == 'trailing':
            encoded += b'\xff'
        header = number(len(encoded) + (10000 if corruption == 'length' else 0)) + encoded
    path = tmp_path / 'bad-table.vcdiff'
    path.write_bytes(_MAGIC[:4] + b'\x02' + header + window(1, b'x', b'\x00'))
    with pytest.raises(InvalidPatch):
        with VCDIFFPatch(path, BytesIO()) as patch:
            patch.read()


@pytest.mark.parametrize('layout', ('open-vcdiff', 'rfc-embedded'))
def test_embedded_table_application_header(layout: str, tmp_path: Path) -> None:
    '''Embedded table streams can declare their own codec and application header.'''
    raw = table_bytes((((1, 1, 0), (0, 0, 0)),))
    embedded = _MAGIC[:4] + b'\x05\x02\x03app' + window(1536, raw, b'\x01' + number(1536))
    encoded = b'\x00\x00' + embedded
    header = number(len(encoded)) + encoded if layout == 'rfc-embedded' else encoded
    path = tmp_path / 'embedded.vcdiff'
    path.write_bytes(_MAGIC[:4] + b'\x02' + header + window(1, b'x', b'\x00'))
    with VCDIFFPatch(path, BytesIO()) as patch:
        assert patch.read() == b'x'


@pytest.mark.parametrize('layout', ('rfc', 'open-vcdiff'))
def test_large_custom_cache(layout: str, tmp_path: Path) -> None:
    '''RFC byte-sized cache counts and open-vcdiff varints differ above 127.'''
    raw = table_bytes((((3, 4, 129), (0, 0, 0)),))
    delta = window(1536, raw, b'\x01' + number(1536))
    if layout == 'rfc':
        encoded = b'\x80\x00' + delta[1:]
        header = number(len(encoded)) + encoded
    else:
        header = number(128) + b'\x00' + _MAGIC + delta
    path = tmp_path / 'large-cache.vcdiff'
    path.write_bytes(_MAGIC[:4] + b'\x02' + header + window(4, b'', b'\x00', b'\x00', 1, 4))
    with VCDIFFPatch(path, BytesIO(b'abcd')) as patch:
        assert patch.read() == b'abcd'


def run_patch(tmp_path: Path, size: int, windows: int = 1) -> Path:
    '''Write windows that each RUN one byte for `size` bytes (RFC 3284 section 5.6).'''
    path = tmp_path / 'run.vcdiff'
    path.write_bytes(_MAGIC + window(size, b'x', b'\x00' + number(size)) * windows)
    return path


@pytest.mark.parametrize('limits, windows, message', (
    (PatchLimits(max_output_size=999), 1, 'VCDIFF output'),
    (PatchLimits(max_records=1), 2, 'VCDIFF window count'),
    (PatchLimits(max_patch_size=8), 1, 'VCDIFF patch'),
))
def test_limits(limits: PatchLimits, windows: int, message: str, tmp_path: Path) -> None:
    '''Configured budgets MUST be enforced when the patch is loaded.'''
    path = run_patch(tmp_path, 1000, windows)
    with pytest.raises(InvalidPatch, match=message):
        VCDIFFPatch(path, limits=limits)
    with VCDIFFPatch(path, BytesIO(), limits=PatchLimits(max_output_size=1000 * windows, max_records=windows)) as patch:
        assert patch.read() == b'x' * 1000 * windows


def test_default_output_limit(tmp_path: Path) -> None:
    '''A tiny patch declaring a huge output MUST be rejected without producing it.'''
    with pytest.raises(InvalidPatch, match='VCDIFF output'):
        VCDIFFPatch(run_patch(tmp_path, 1 << 40))


def test_secondary_limit(tmp_path: Path) -> None:
    '''Decoded secondary data MUST respect the configured budget (LZMA fixture).'''
    from pathlib import Path

    vector = json.loads(Path(__file__).with_name('vcdiff_vectors.json').read_text())[1]
    path = tmp_path / 'external.vcdiff'
    path.write_bytes(bytes.fromhex(''.join(vector)))
    source = bytes(range(32)) * 10
    with VCDIFFPatch(path, BytesIO(source), limits=PatchLimits(max_decoded_size=1)) as patch:
        with pytest.raises(InvalidPatch, match='secondary'):
            patch.read()


def test_with_source_keeps_limits(tmp_path: Path) -> None:
    '''Reattaching a source MUST keep custom limits.'''
    limits = PatchLimits(max_output_size=1000)
    with VCDIFFPatch(run_patch(tmp_path, 1000), limits=limits) as patch, patch.with_source(BytesIO()) as attached:
        assert attached._limits is limits
        assert attached.read() == b'x' * 1000


@pytest.mark.parametrize(('original', 'delta', 'expected'), (
    # COPY (default code table index 19, RFC 3284 section 5.6) of 16 bytes from VCD_SELF address 8.
    (bytes(range(64)), window(16, b'', b'\x13' + number(16), number(8), indicator=1, source_size=64), bytes(range(8, 24))),
    # COPY all 16 source bytes, then ADD (index 1) 48 literal bytes.
    (
        bytes(range(16)),
        window(64, b'\xaa' * 48, b'\x13' + number(16) + b'\x01' + number(48), number(0), indicator=1, source_size=16),
        bytes(range(16)) + b'\xaa' * 48,
    ),
))
def test_apply_in_place_resizes(original: bytes, delta: bytes, expected: bytes, tmp_path: Path) -> None:
    '''In-place application MUST leave exactly the target window contents, truncating or extending the source.'''
    patch_path = tmp_path / 'resize.vcdiff'
    patch_path.write_bytes(_MAGIC + delta)
    target = tmp_path / 'target'
    target.write_bytes(original)
    with target.open('r+b') as data, VCDIFFPatch(patch_path) as patch:
        patch.apply(cast('RWBinaryFile', data))
    assert target.read_bytes() == expected


def test_equality_ignores_source(tmp_path: Path) -> None:
    '''Attaching sources of any size does not change patch equality or hashing.'''
    path = tmp_path / 'patch.vcdiff'
    path.write_bytes(_MAGIC + window(3, b'abc', b'\x04'))
    with VCDIFFPatch(path) as detached, VCDIFFPatch(path, BytesIO()) as attached, attached.with_source(BytesIO(b'a' * 64)) as larger:
        assert detached == attached == larger
        assert hash(detached) == hash(attached) == hash(larger)
        assert len({detached, attached, larger}) == 1


def test_seek_requires_source(tmp_path: Path) -> None:
    '''Seeking fails without an attached source and succeeds once one is attached.'''
    path = tmp_path / 'patch.vcdiff'
    path.write_bytes(_MAGIC + window(3, b'abc', b'\x04'))
    with VCDIFFPatch(path) as detached:
        with pytest.raises(OSError, match='No source file attached'):
            detached.seek(0)
        with detached.with_source(BytesIO(b'')) as attached:
            assert attached.seek(1) == 1


def test_populate_uses_wrapped_output(tmp_path: Path) -> None:
    path = tmp_path / 'patch.vcdiff'
    path.write_bytes(_MAGIC + window(4, b'test', b'\x05', b''))
    wrapped = []

    def wrap(target: RWBinaryFile) -> RWBinaryFile:
        wrapped.append(target)
        return target

    def requires_application(patch: VCDIFFPatch) -> bool:
        return patch.requires_application

    with VCDIFFPatch(path, BytesIO()) as patch:
        assert requires_application(patch)
        patch.populate(wrap)
        assert not requires_application(patch)
        assert len(wrapped) == 1
        assert patch.read() == b'test'
