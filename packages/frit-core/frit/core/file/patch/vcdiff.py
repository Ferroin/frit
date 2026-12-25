# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''VCDIFF (RFC 3284) patches and xdelta3 application headers and checksums.

Sections are read from the stored copy of the patch data. Application uses
bounded transfers and random access to the output for target copies,
including overlapping copies.
'''

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self
lazy import hashlib
lazy import lzma
lazy import zlib

lazy from contextlib import ExitStack
lazy from io import BytesIO
lazy from pathlib import Path

from .base import CreatablePatch, GenerateFlag, _Snapshot, check_limit, generation_observer
lazy from .exceptions import ApplyFailed, InvalidPatch, InvalidSource
lazy from .util import PatchReadBuffer, match_length, read_at_most
lazy from ..tempfile import SpooledCompressedTempFile
lazy from ...types.format import FormatMatch
lazy from ...util import file_size, open_shared

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from typing import Self

    from .base import PatchLimits
    from .. import FileObjectInfo
    from ...types.file import ROBinary, RWBinaryFile


# Bounded DJW and adaptive FGK Huffman decoding for xdelta3 sections.
#
# The wire formats are defined by xdelta3-djw.h and xdelta3-fgk.h in
# https://github.com/jmacd/xdelta/tree/main/xdelta3. DJW uses canonical
# Huffman tables, move-to-front lengths, and bijective binary repetition.
# FGK maintains the sibling property with ordered frequency blocks.

class _Bits:
    '''Read bits least significant first within bytes, integers most significant first.'''
    __slots__ = ('section', 'value', 'remaining')

    def __init__(self: Self, section: _Section) -> None:
        self.section = section
        self.value = self.remaining = 0

    def read(self: Self, count: int) -> int:
        result = 0
        for _ in range(count):
            if not self.remaining:
                self.value = self.section.read(1)[0]
                self.remaining = 8
            result = (result << 1) | (self.value & 1)
            self.value >>= 1
            self.remaining -= 1
        return result

    def finish(self: Self) -> None:
        # xdelta3 discards unused bits in the final byte of each section.
        if self.section.offset != self.section.end:
            raise InvalidPatch('Trailing Huffman section data')


class _Huffman:
    '''A canonical prefix decoder using bounded tables indexed by code length.'''
    __slots__ = ('counts', 'first', 'offsets', 'symbols', 'minimum', 'maximum')

    def __init__(self: Self, lengths: Sequence[int], maximum: int) -> None:
        counts = [0] * (maximum + 1)
        for length in lengths:
            if not 0 <= length <= maximum:
                raise InvalidPatch('Invalid Huffman code length')
            counts[length] += 1
        counts[0] = 0
        first, offsets = [0] * (maximum + 1), [0] * (maximum + 1)
        for length in range(1, maximum + 1):
            first[length] = (first[length - 1] + counts[length - 1]) << 1
            offsets[length] = offsets[length - 1] + counts[length - 1]
            if first[length] + counts[length] > 1 << length:
                raise InvalidPatch('Oversubscribed Huffman table')
        used = tuple(filter(lambda length: counts[length] != 0, range(1, maximum + 1)))
        if not used:
            raise InvalidPatch('Empty Huffman table')
        self.minimum, self.maximum = used[0], used[-1]
        self.counts, self.first, self.offsets = tuple(counts), tuple(first), tuple(offsets)
        self.symbols = tuple(sorted(filter(lambda symbol: lengths[symbol] != 0, range(len(lengths))),
                                    key=lambda symbol: (lengths[symbol], symbol)))

    def read(self: Self, bits: _Bits) -> int:
        code = bits.read(self.minimum)
        for length in range(self.minimum, self.maximum + 1):
            offset = code - self.first[length]
            if 0 <= offset < self.counts[length]:
                return self.symbols[self.offsets[length] + offset]
            if length < self.maximum:
                code = (code << 1) | bits.read(1)
        raise InvalidPatch('Invalid Huffman code')


def _mtf_values(bits: _Bits, table: _Huffman, values: list[int], count: int, skip: int = 0) -> Iterator[int]:
    '''Decode MTF symbols and RUN_0/RUN_1 repetitions without retaining selectors.'''
    history: list[int] = []
    remaining = shift = pending = 0
    for index in range(count):
        if skip and index >= skip and history[index - skip] == 0:
            value = 0
        else:
            while not remaining and not pending:
                symbol = table.read(bits)
                if symbol < 2:
                    remaining = (symbol + 1) << shift
                    shift += 1
                    if remaining > count - index:
                        raise InvalidPatch('Huffman repetition exceeds section')
                else:
                    pending = symbol - 1
                    shift = 0
            if remaining:
                value = values[0]
                remaining -= 1
            else:
                if pending >= len(values):
                    raise InvalidPatch('Invalid move-to-front index')
                value = values.pop(pending)
                values.insert(0, value)
                pending = 0
        if skip:
            history.append(value)
        yield value
    if remaining:
        raise InvalidPatch('Huffman repetition exceeds section')


def decompress_djw(section: _Section, expected: int, output: RWBinaryFile) -> None:
    '''Decode DJW groups, spooling group selectors before decoding the payload.'''
    if not expected:
        raise InvalidPatch('Empty secondary output')
    bits = _Bits(section)
    groups = bits.read(3) + 1
    sector_size = (bits.read(5) + 1) * 5 if groups > 1 else expected
    extra = bits.read(4) + 7
    lengths = tuple(bits.read(4) for _ in range(extra)) + (0,) * (22 - extra)
    prefix = _Huffman(lengths, 15)
    initial = [0, 4, 5, 6, 7, 8, 9, 10, 3, 11, 2, 12, 13, 1, 14, 15, 16, 17, 18, 19, 20]
    codes = tuple(_mtf_values(bits, prefix, initial, groups * 256, 256))
    tables = tuple(_Huffman(codes[index * 256:(index + 1) * 256], 20) for index in range(groups))
    sectors = (expected + sector_size - 1) // sector_size
    with SpooledCompressedTempFile() as selectors:
        if groups > 1:
            selection = _Huffman(tuple(bits.read(3) for _ in range(groups + 1)), 7)
            buffer = bytearray()
            for group in _mtf_values(bits, selection, list(range(groups)), sectors):
                buffer.append(group)
                if len(buffer) == 65536:
                    selectors.write(bytes(buffer))
                    buffer.clear()
            selectors.write(bytes(buffer))
            selectors.seek(0)
        remaining = expected
        buffer = bytearray()
        for _ in range(sectors):
            group = selectors.read(1)[0] if groups > 1 else 0
            for _ in range(min(sector_size, remaining)):
                buffer.append(tables[group].read(bits))
                if len(buffer) == 65536:
                    output.write(bytes(buffer))
                    buffer.clear()
            remaining -= min(sector_size, remaining)
        output.write(bytes(buffer))
    bits.finish()


@dataclass(slots=True, kw_only=True)
class _Node:
    '''Mutable FGK tree state; ranks change when equal-frequency nodes swap.'''
    rank: int
    symbol: int = -1
    weight: int = 0
    parent: _Node | None = None
    left: _Node | None = None
    right: _Node | None = None


class FGKDecoder:
    '''An adaptive sibling-ordered tree, retained across compressed windows.'''
    __slots__ = ('root', 'zero', 'unseen', 'nodes', 'blocks')

    def __init__(self: Self) -> None:
        self.root = self.zero = _Node(rank=510)
        self.unseen = list(range(256))
        self.nodes = {510: self.root}
        self.blocks = {0: {510}}

    def _increment(self: Self, node: _Node) -> None:
        block = self.blocks[node.weight]
        block.remove(node.rank)
        if not block:
            del self.blocks[node.weight]
        node.weight += 1
        self.blocks.setdefault(node.weight, set()).add(node.rank)

    def _update(self: Self, node: _Node) -> None:
        while node.parent is not None:
            leader = self.nodes[max(self.blocks[node.weight])]
            if leader is not node and leader is not node.parent:
                left_parent, right_parent = node.parent, leader.parent
                assert right_parent is not None
                node_left = left_parent.left is node
                leader_left = right_parent.left is leader
                if node_left:
                    left_parent.left = leader
                else:
                    left_parent.right = leader
                if leader_left:
                    right_parent.left = node
                else:
                    right_parent.right = node
                node.parent, leader.parent = right_parent, left_parent
                node.rank, leader.rank = leader.rank, node.rank
                self.nodes[node.rank], self.nodes[leader.rank] = node, leader
            self._increment(node)
            assert node.parent is not None
            node = node.parent
        self._increment(node)

    def read(self: Self, bits: _Bits) -> int:
        node = self.root
        while node.left is not None:
            child = node.right if bits.read(1) else node.left
            assert child is not None
            node = child
        if node.symbol < 0:
            index = bits.read((len(self.unseen) - 1).bit_length())
            if index >= len(self.unseen):
                raise InvalidPatch('Invalid FGK unseen symbol')
            symbol = self.unseen.pop(index)
            if self.unseen:
                leaf = _Node(rank=node.rank - 1, symbol=symbol, parent=node)
                self.zero = _Node(rank=node.rank - 2, parent=node)
                node.left, node.right = self.zero, leaf
                self.nodes[leaf.rank], self.nodes[self.zero.rank] = leaf, self.zero
                self.blocks[0].update((leaf.rank, self.zero.rank))
                node = leaf
            else:
                node.symbol = symbol
        symbol = node.symbol
        self._update(node)
        return symbol

    def decompress(self: Self, section: _Section, expected: int, output: RWBinaryFile) -> None:
        '''Decode exactly the declared output size with bounded transfer buffers.'''
        if not expected:
            raise InvalidPatch('Empty secondary output')
        bits = _Bits(section)
        for offset in range(0, expected, 65536):
            output.write(bytes(self.read(bits) for _ in range(min(65536, expected - offset))))
        bits.finish()


def _integer(value: int) -> bytes:
    '''Encode a nonnegative base-128 integer, most significant group first.'''
    result = bytearray((value & 0x7f,))
    while value := value >> 7:
        result.insert(0, (value & 0x7f) | 0x80)
    return bytes(result)


class _Section:
    '''An independently positioned, bounded view into a seekable file.'''
    __slots__ = ('file', 'offset', 'end', '_buffer', '_buffer_offset')

    def __init__(self: Self, file: ROBinary, offset: int, size: int) -> None:
        self.file = file
        self.offset = offset
        self.end = offset + size
        self._buffer = b''
        self._buffer_offset = offset

    def read(self: Self, size: int) -> bytes:
        if size < 0 or self.offset + size > self.end:
            raise InvalidPatch('Section boundary exceeded')
        if size <= 4096:
            start = self.offset - self._buffer_offset
            if start < 0 or start + size > len(self._buffer):
                self._buffer_offset = self.offset
                self._buffer = read_at_most(self.file, self.offset, min(4096, self.end - self.offset))
                start = 0
            data = self._buffer[start:start + size]
        else:
            data = read_at_most(self.file, self.offset, size)
        if len(data) != size:
            raise InvalidPatch('Truncated patch')
        self.offset += size
        return data

    def number(self: Self) -> int:
        value = 0
        for _ in range(10):
            byte = self.read(1)[0]
            value = (value << 7) | (byte & 0x7f)
            if not byte & 0x80:
                return value
        raise InvalidPatch('Integer exceeds 70 bits')


def _code_table() -> tuple[tuple[tuple[int, int, int], ...], ...]:
    '''Construct the default table specified by RFC 3284 section 5.6.'''
    table: list[tuple[tuple[int, int, int], ...]] = [((2, 0, 0),)]
    table.extend(((1, size, 0),) for size in range(18))
    for mode in range(9):
        table.append(((3, 0, mode),))
        table.extend(((3, size, mode),) for size in range(4, 19))
    for mode in range(9):
        for add in range(1, 5):
            for copy in range(4, 7 if mode < 6 else 5):
                table.append(((1, add, 0), (3, copy, mode)))
    table.extend(((3, 4, mode), (1, 1, 0)) for mode in range(9))
    return tuple(table)


_TABLE: Final = _code_table()


@dataclass(frozen=True, slots=True, kw_only=True)
class _Window:
    indicator: int
    source_size: int
    source_offset: int
    output_offset: int
    size: int
    sections: tuple[tuple[int, int], ...]
    compression: int
    checksum: int | None


class VCDIFFPatch(
    CreatablePatch, name='VCDIFF Patch', id='vcdiff', aliases=frozenset({'xdelta3'}),
    file_extensions=frozenset({'.vcdiff', '.vcd', '.xdelta', '.xdelta3'}),
    preferred_extension='.vcdiff',
    generate_flags=frozendict({
        'xdelta3': GenerateFlag(type=bool, default=False, doc='Write per-window Adler-32 checksums, as xdelta3 does.'),
    }),
):
    '''Seek-based VCDIFF reader and bounded greedy patch generator.

    Generation accepts the boolean flag ``xdelta3`` (default False), which
    enables per-window Adler-32 checksums. Standard patches cannot identify
    the source beyond source-segment bounds; checksums validate the output.
    LZMA, DJW, and FGK secondary compression and application-defined code
    tables are supported, including open-vcdiff custom-table headers.

    PatchLimits bound the patch size, total output, window count, and
    secondary decompressed data.
    '''
    __slots__ = (
        '_windows', '_digest', '_application_header', '_compressor', '_table', '_near_size', '_same_size',
    )

    def _parse(self: Self) -> None:
        limits = self._limits
        reader = _Section(self.storage, 0, self._patch_size)
        reader.read(4)  # The format match has already validated the magic and version.
        flags = reader.read(1)[0]
        if flags & ~7:
            raise InvalidPatch('Invalid header indicator')
        compressor = reader.read(1)[0] if flags & 1 else 0
        self._compressor = compressor
        if compressor not in (0, 1, 2, 16):
            raise InvalidPatch('Unsupported secondary compressor')
        self._table, self._near_size, self._same_size = _TABLE, 4, 3
        if flags & 2:
            self._table, self._near_size, self._same_size = _read_table(reader, compressor, limits)
        header_size = reader.number() if flags & 4 else 0
        self._application_header = (reader.offset, header_size)
        reader.offset += header_size
        if reader.offset > reader.end:
            raise InvalidPatch('Truncated application header')
        windows: list[_Window] = []
        total = 0
        while reader.offset < reader.end:
            check_limit(len(windows) + 1, limits.max_records, 'VCDIFF window count')
            window = _read_window(reader, total, compressor)
            windows.append(window)
            total += window.size
            # Instructions cannot write past their window, so window sizes bound the output.
            check_limit(total, limits.max_output_size, 'VCDIFF output')
        self._windows = tuple(windows)
        self._size = total
        digest = hashlib.sha256(bytes((compressor, self._near_size, self._same_size)))
        digest.update(repr(self._table).encode('ascii'))
        for window in self._windows:
            digest.update(repr((window.indicator, window.source_size, window.source_offset,
                                window.size, window.compression, window.checksum)).encode('ascii'))
            for offset, size in window.sections:
                digest.update(_integer(size))
                for consumed in range(0, size, 65536):
                    digest.update(read_at_most(self.storage, offset + consumed, min(65536, size - consumed)))
        self._digest = digest.digest()

    def _attach(self: Self) -> None:
        if self._source is not None and not self.verify(self._source):
            raise InvalidSource('Source segment exceeds source file')

    def __eq__(self: Self, other: object) -> bool:
        return isinstance(other, VCDIFFPatch) and self._digest == other._digest

    def __hash__(self: Self) -> int:
        return hash(self._digest)

    @property
    def application_header(self: Self) -> bytes:
        '''Return the optional xdelta3 application header.'''
        return read_at_most(self.storage, *self._application_header)

    @classmethod
    def _match_format(
        cls: type[VCDIFFPatch],
        file: Path | FileObjectInfo,
        *,
        ignore_extensions: bool = False,
    ) -> FormatMatch:
        if isinstance(file, Path):
            with open_shared(file) as stream:
                magic = stream.read(4)
        else:
            position = file.file.tell()
            try:
                magic = read_at_most(file.file, 0, 4)
            finally:
                file.file.seek(position)
        if magic != b'\xd6\xc3\xc4\x00':
            return FormatMatch.NO_MATCH
        ext_match = super()._match_format(file, ignore_extensions=ignore_extensions)
        return FormatMatch.FULL_MATCH if ext_match > FormatMatch.NO_MATCH else FormatMatch.STRUCTURE_MATCH

    def verify(self: Self, file: ROBinary | None = None) -> bool:
        file = self._source if file is None else file
        if file is None:
            return False
        size = file_size(file)
        return all(window.source_offset + window.source_size <= size for window in self._windows if window.indicator & 1)

    def _apply(self: Self, source: ROBinary, target: RWBinaryFile) -> None:
        if not self.verify(source):
            raise InvalidSource
        position = source.tell()
        try:
            target.seek(0)
            target.truncate()
            decoders = (lzma.LZMADecompressor(), lzma.LZMADecompressor(), lzma.LZMADecompressor())
            adaptive = (FGKDecoder(), FGKDecoder(), FGKDecoder())
            decoded = 0
            for window in self._windows:
                with ExitStack() as stack:
                    sections = []
                    for index, (offset, size) in enumerate(window.sections):
                        section = _Section(self.storage, offset, size)
                        if window.compression & (1 << index):
                            output = stack.enter_context(SpooledCompressedTempFile())
                            expected = section.number()
                            decoded += expected
                            check_limit(decoded, self._limits.max_decoded_size, 'VCDIFF secondary data')
                            if self._compressor == 1:
                                decompress_djw(section, expected, output)
                            elif self._compressor == 16:
                                adaptive[index].decompress(section, expected, output)
                            else:
                                _decompress(section, decoders[index], expected, output)
                            section = _Section(output, 0, output.tell())
                        sections.append(section)
                    self._decode(window, source, target, tuple(sections))
            target.seek(0)
        finally:
            source.seek(position)

    def _decode(
        self: Self, window: _Window, source: ROBinary, target: RWBinaryFile, sections: tuple[_Section, ...],
    ) -> None:
        data, instructions, addresses = sections
        near = [0] * self._near_size
        same = [0] * (self._same_size * 256)
        next_near = produced = 0
        checksum = 1
        while instructions.offset < instructions.end:
            for action, size, mode in self._table[instructions.read(1)[0]]:
                if action == 0:
                    continue
                size = size or instructions.number()
                if size > window.size - produced:
                    raise InvalidPatch('Instruction exceeds target window')
                address = 0
                if action == 3:
                    here = window.source_size + produced
                    if mode >= 2 + len(near):
                        address = same[(mode - 2 - len(near)) * 256 + addresses.read(1)[0]]
                    else:
                        address = addresses.number()
                        if mode == 1:
                            address = here - address
                        elif mode >= 2:
                            address += near[mode - 2]
                    if not 0 <= address < here:
                        raise InvalidPatch('Invalid copy address')
                    if near:
                        near[next_near] = address
                        next_near = (next_near + 1) % len(near)
                    if same:
                        same[address % len(same)] = address
                run = data.read(1) if action == 2 else b''
                remaining = size
                while remaining:
                    count = min(65536, remaining)
                    if action == 1:
                        chunk = data.read(count)
                    elif action == 2:
                        chunk = run * count
                    elif address < window.source_size:
                        count = min(count, window.source_size - address)
                        file = source if window.indicator & 1 else target
                        chunk = read_at_most(file, window.source_offset + address, count)
                    else:
                        start = window.output_offset + address - window.source_size
                        count = min(count, window.output_offset + produced - start)
                        chunk = read_at_most(target, start, count)
                        # Repeat the available period to avoid one-byte IO for runs.
                        if count < min(65536, remaining) and chunk:
                            count = min(65536, remaining)
                            chunk = (chunk * ((count + len(chunk) - 1) // len(chunk)))[:count]
                    if len(chunk) != count:
                        raise InvalidPatch('Unavailable copy data')
                    target.seek(window.output_offset + produced)
                    target.write(chunk)
                    checksum = zlib.adler32(chunk, checksum)
                    remaining -= count
                    produced += count
                    address += count
        if produced != window.size or data.offset != data.end or addresses.offset != addresses.end:
            raise InvalidPatch('Window sections do not match output')
        if window.checksum is not None and checksum != window.checksum:
            raise ApplyFailed('Target window checksum mismatch')

    @staticmethod
    def generate(source: ROBinary, target: ROBinary, flags: Mapping[str, bool | int] = frozendict()) -> bytes:
        '''Generate bounded one-MiB windows using sampled greedy match searches.

        ``xdelta3=True`` enables Adler-32 output checksums. Input positions
        are restored on success and failure. Hash collisions lose compression
        opportunities but cannot produce invalid matches.
        '''
        scur, tcur = source.tell(), target.tell()
        try:
            return _generate(source, target, bool(flags.get('xdelta3', False)))
        finally:
            source.seek(scur)
            target.seek(tcur)


def _generate(source: ROBinary, target: ROBinary, extensions: bool) -> bytes:
    '''Generate COPY and ADD sections with bounded source and target indexes.'''
    buckets = 65536
    index = [-1] * buckets
    source_size, target_size = file_size(source), file_size(target)
    source_read = PatchReadBuffer(source, source_size).read

    def source_copy(start: int, size: int) -> bytes:
        return source_read(start, size, read_ahead=False)

    stride = max(1, (source_size + buckets - 1) // buckets)
    sample = source_read if stride <= 64 else source_copy
    for offset in range(0, source_size - 7, stride):
        index[zlib.crc32(sample(offset, 8)) % buckets] = offset
    result = bytearray(b'\xd6\xc3\xc4\x00\x00')
    observer = generation_observer()
    for base in range(0, target_size, 1048576):
        end = min(target_size, base + 1048576)
        window = read_at_most(target, base, end - base)

        def target_read(start: int, size: int) -> bytes:
            return window[start - base:start - base + size]

        previous = [-1] * buckets
        data, instructions, addresses = bytearray(), bytearray(), bytearray()
        offset = literal = base
        while offset < end:
            seed = target_read(offset, min(8, end - offset))
            bucket = zlib.crc32(seed) % buckets
            best_length = best_address = 0
            for read, start, limit in (
                (source_read, offset, source_size), (source_copy, index[bucket], source_size), (target_read, previous[bucket], end),
            ):
                if len(seed) < 8 or start < 0 or start + 8 > limit or read(start, 8) != seed:
                    continue
                length = match_length(read, target_read, start, offset, min(limit - start, end - offset))
                if length > best_length:
                    best_length = length
                    best_address = source_size + start - base if read is target_read else start
            previous[bucket] = offset
            if best_length < 8:
                offset += 1
                continue
            if literal < offset:
                instructions += b'\x01' + _integer(offset - literal)
                data += target_read(literal, offset - literal)
            instructions += b'\x13' + _integer(best_length)
            addresses += _integer(best_address)
            offset += best_length
            literal = offset
        if literal < end:
            instructions += b'\x01' + _integer(end - literal)
            data += window[literal - base:]
        delta = bytearray(_integer(end - base) + b'\x00')
        delta += _integer(len(data)) + _integer(len(instructions)) + _integer(len(addresses))
        if extensions:
            delta += zlib.adler32(window).to_bytes(4, 'big')
        delta += data + instructions + addresses
        result.append(1 | (4 if extensions else 0))
        result += _integer(source_size) + b'\x00' + _integer(len(delta)) + delta

        if observer is not None:
            observer(end)
    return bytes(result)


def _decompress(section: _Section, decoder: lzma.LZMADecompressor, expected: int, output: RWBinaryFile) -> None:
    '''Spool an xdelta3 LZMA section, retaining decoder state across windows.'''
    produced = 0
    try:
        while section.offset < section.end or not decoder.needs_input:
            compressed = section.read(min(65536, section.end - section.offset)) if decoder.needs_input else b''
            chunk = decoder.decompress(compressed, max_length=min(65536, expected - produced + 1))
            produced += len(chunk)
            if produced > expected:
                raise InvalidPatch('Secondary output exceeds declared size')
            output.write(chunk)
            if decoder.eof:
                if decoder.unused_data or section.offset != section.end:
                    raise InvalidPatch('Trailing compressed data')
                break
    except lzma.LZMAError as error:
        raise InvalidPatch('Invalid LZMA section') from error
    if produced != expected:
        raise InvalidPatch('Truncated secondary output')


def _read_window(reader: _Section, total: int, compressor: int) -> _Window:
    '''Parse a window header and retain only bounded section views.'''
    indicator = reader.read(1)[0]
    if indicator & ~7 or indicator & 3 == 3:
        raise InvalidPatch('Invalid window indicator')
    length = reader.number() if indicator & 3 else 0
    offset = reader.number() if indicator & 3 else 0
    if indicator & 2 and offset + length > total:
        raise InvalidPatch('Target source segment is not available')
    delta_size = reader.number()
    end = reader.offset + delta_size
    size = reader.number()
    compression = reader.read(1)[0]
    if compression & ~7 or (compression and not compressor):
        raise InvalidPatch('Invalid section compression indicator')
    sizes = (reader.number(), reader.number(), reader.number())
    checksum = int.from_bytes(reader.read(4), 'big') if indicator & 4 else None
    sections = []
    for section_size in sizes:
        sections.append((reader.offset, section_size))
        reader.offset += section_size
    if reader.offset != end or end > reader.end:
        raise InvalidPatch('Invalid delta encoding length')
    return _Window(indicator=indicator, source_size=length, source_offset=offset,
                   output_offset=total, size=size, sections=tuple(sections), compression=compression, checksum=checksum)


def _default_table_bytes() -> bytes:
    '''Serialize the default table in the six-column order from RFC 3284 section 7.'''
    pairs = tuple(entry if len(entry) == 2 else (*entry, (0, 0, 0)) for entry in _TABLE)
    return bytes(entry[half][field] for field in range(3) for half in range(2) for entry in pairs)


def _read_table(
    reader: _Section, secondary: int, limits: PatchLimits,
) -> tuple[tuple[tuple[tuple[int, int, int], ...], ...], int, int]:
    '''Decode RFC tables and open-vcdiff's lengthless, embedded-file variant.'''
    start = reader.offset
    probe = _Section(reader.file, start, reader.end - start)
    near, same = probe.number(), probe.number()
    embedded = probe.end - probe.offset >= 4 and probe.read(4) == b'\xd6\xc3\xc4\x00'
    if embedded:
        reader.offset = probe.offset - 4
        start = reader.offset
        _embedded_table_end(reader)
        prefix = b''
    else:
        reader.offset = start
        size = reader.number()
        if size <= 2 or size > reader.end - reader.offset:
            raise InvalidPatch('Invalid custom code table length')
        near, same = reader.read(1)[0], reader.read(1)[0]
        start = reader.offset
        reader.offset += size - 2
        header = b'\xd6\xc3\xc4\x00' + (bytes((1, secondary)) if secondary else b'\x00')
        prefix = header + b'\x01' + _integer(1536) + b'\x00'
        if reader.offset - start >= 4 and read_at_most(reader.file, start, 4) == b'\xd6\xc3\xc4\x00':
            embedded_reader = _Section(reader.file, start, reader.offset - start)
            _embedded_table_end(embedded_reader)
            if embedded_reader.offset != reader.offset:
                raise InvalidPatch('Trailing custom code table data')
            prefix = b''
    if near + same > 254:
        raise InvalidPatch('Invalid custom address cache sizes')
    with SpooledCompressedTempFile() as encoded:
        encoded.write(prefix)
        for offset in range(start, reader.offset, 65536):
            encoded.write(read_at_most(reader.file, offset, min(65536, reader.offset - offset)))
        name = Path('<VCDIFF custom code table>')
        snapshot = _Snapshot(stream=encoded, size=encoded.tell(), name=name, path=name)
        with VCDIFFPatch(snapshot, BytesIO(_default_table_bytes()), limits=limits) as patch:
            if patch.size != 1536:
                raise InvalidPatch('Invalid custom code table size')
            raw = patch.read()
    table = []
    for index in range(256):
        pair = []
        for half in range(2):
            action, size, mode = (raw[index + half * 256 + field * 512] for field in range(3))
            if action > 3 or (action != 3 and mode) or mode >= 2 + near + same:
                raise InvalidPatch('Invalid custom code table instruction')
            pair.append((action, size, mode))
        table.append(tuple(pair))
    return tuple(table), near, same


def _embedded_table_end(reader: _Section) -> None:
    '''Find the end of a bounded embedded VCDIFF file with a 1536-byte target.'''
    reader.read(4)
    flags = reader.read(1)[0]
    if flags & ~5:
        raise InvalidPatch('Embedded code table must use the default table')
    compressor = reader.read(1)[0] if flags & 1 else 0
    if flags & 4:
        header_size = reader.number()
        reader.offset += header_size
        if reader.offset > reader.end:
            raise InvalidPatch('Truncated embedded application header')
    total = 0
    while total < 1536:
        window = _read_window(reader, total, compressor)
        total += window.size
    if total != 1536:
        raise InvalidPatch('Invalid custom code table size')


#: The formats provided by this module.
FORMATS: Final = (
    VCDIFFPatch,
)
