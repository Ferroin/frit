# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Decoder for TeleDisk 2.x advanced compression (LZHUF).'''

from bisect import bisect_right
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final, Self

_WINDOW: Final = 4096
_LOOKAHEAD: Final = 60
_SYMBOLS: Final = 256 + _LOOKAHEAD - 2
_NODES: Final = _SYMBOLS * 2 - 1
_ROOT: Final = _NODES - 1
_FREQUENCY_LIMIT: Final = 0x8000


def _position_codes() -> frozendict[tuple[int, int], int]:
    codes = {}
    code = 0
    symbol = 0
    for width, count in enumerate((1, 3, 8, 12, 24, 16), start=3):
        for _ in range(count):
            codes[width, code] = symbol
            code += 1
            symbol += 1
        code <<= 1
    return frozendict(codes)


_POSITION_CODES: Final = _position_codes()


class _HuffmanTree:
    '''Frequency-ordered nodes, with siblings stored in adjacent slots.'''

    def __init__(self: Self) -> None:
        self.frequencies = [1] * _SYMBOLS + [0] * (_SYMBOLS - 1) + [0xffff]
        self.children = list(range(_NODES, _NODES + _SYMBOLS)) + list(range(0, _ROOT, 2))
        self.parents = [0] * (_NODES + _SYMBOLS)
        for node in range(_SYMBOLS, _NODES):
            left = self.children[node]
            self.frequencies[node] = self.frequencies[left] + self.frequencies[left + 1]
        for node in range(_NODES):
            self._link_children(node)

    def _link_children(self: Self, node: int) -> None:
        left = self.children[node]
        self.parents[left] = node
        if left < _NODES:
            self.parents[left + 1] = node

    def _rescale(self: Self) -> None:
        frequencies = self.frequencies
        children = self.children
        leaves = [((frequencies[node] + 1) // 2, child) for node, child in enumerate(children) if child >= _NODES]
        frequencies[:_SYMBOLS] = [frequency for frequency, _ in leaves]
        children[:_SYMBOLS] = [child for _, child in leaves]
        for node, left in enumerate(range(0, _ROOT, 2), start=_SYMBOLS):
            frequency = frequencies[left] + frequencies[left + 1]
            position = bisect_right(frequencies, frequency, left + 2, node)
            frequencies[position + 1:node + 1] = frequencies[position:node]
            children[position + 1:node + 1] = children[position:node]
            frequencies[position] = frequency
            children[position] = left
        for node in range(_NODES):
            self._link_children(node)

    def read_symbol(self: Self, bits: Iterator[int]) -> int:
        node = self.children[_ROOT]
        while node < _NODES:
            node = self.children[node + next(bits)]
        symbol = node - _NODES

        if self.frequencies[_ROOT] == _FREQUENCY_LIMIT:
            self._rescale()
        node = self.parents[node]
        while True:
            frequency = self.frequencies[node] + 1
            self.frequencies[node] = frequency
            if frequency > self.frequencies[node + 1]:
                end = bisect_right(self.frequencies, frequency - 1, node + 1) - 1
                self.frequencies[node], self.frequencies[end] = self.frequencies[end], frequency
                self.children[node], self.children[end] = self.children[end], self.children[node]
                self._link_children(node)
                self._link_children(end)
                node = end
            node = self.parents[node]
            if not node:
                return symbol


def _read_position(bits: Iterator[int]) -> int:
    code = 0
    for width in range(1, 9):
        code = (code << 1) | next(bits)
        prefix = _POSITION_CODES.get((width, code))
        if prefix is not None:
            for _ in range(6):
                prefix = (prefix << 1) | next(bits)
            return prefix
    raise ValueError('Invalid TeleDisk LZHUF position')


def decompress(data: bytes) -> Iterator[int]:
    '''Yield bytes until the caller finds the end marker or the bitstream runs out.'''
    bits = (value >> shift & 1 for value in data for shift in range(7, -1, -1))
    tree = _HuffmanTree()
    window = bytearray(b' ' * (_WINDOW - _LOOKAHEAD) + bytes(_LOOKAHEAD))
    position = _WINDOW - _LOOKAHEAD
    try:
        while True:
            symbol = tree.read_symbol(bits)
            if symbol < 256:
                window[position] = symbol
                position = (position + 1) % _WINDOW
                yield symbol
            else:
                start = position - _read_position(bits) - 1
                for offset in range(symbol - 253):
                    value = window[(start + offset) % _WINDOW]
                    window[position] = value
                    position = (position + 1) % _WINDOW
                    yield value
    except StopIteration:
        return
