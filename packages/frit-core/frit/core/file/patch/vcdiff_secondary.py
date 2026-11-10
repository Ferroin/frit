# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Bounded DJW and adaptive FGK Huffman decoding for xdelta3 sections.

The wire formats are defined by xdelta3-djw.h and xdelta3-fgk.h in
https://github.com/jmacd/xdelta/tree/main/xdelta3. DJW uses canonical
Huffman tables, move-to-front lengths, and bijective binary repetition.
FGK maintains the sibling property with ordered frequency blocks.
'''

from __future__ import annotations

__lazy_modules__: Final = ('dataclasses', 'frit.core.file.patch.exceptions', 'frit.core.file.tempfile', 'typing')

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .exceptions import InvalidPatch
from ..tempfile import SpooledCompressedTempFile

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from typing import Final, Self

    from .vcdiff import _Section
    from ...types.file import RWBinaryFile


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
