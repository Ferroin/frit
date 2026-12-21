# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Parsing of the BML markup used by ares, shared by the ares BML DAT formats and the SNES formats.'''

import re

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

lazy from frit.core.types.format import InvalidFormat

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Final, Self


_TOKEN: Final = re.compile(r'(?P<name>[a-zA-Z0-9+,.\-\x80-\U0010ffff]+)(?::(?P<text>.*)|=(?:"(?P<quoted>[^"]*)"|(?P<value>[^ "\t]*)))?')


@dataclass(kw_only=True, slots=True)
class BMLNode:
    '''A BML node with a scalar value and ordered children, including inline attributes.'''

    name: str
    value: str = ''
    children: list[BMLNode] = field(default_factory=list)

    def fields(self: Self) -> dict[str, str]:
        '''Return the first value for each immediate child name.'''
        return {child.name: child.value.strip() for child in reversed(self.children)}


def _line(text: str, number: int) -> BMLNode:
    '''Read a node and its inline attributes.'''
    nodes = []
    while text and not text.startswith('//'):
        match = _TOKEN.match(text)

        if match is None or (match.end() < len(text) and text[match.end()] != ' '):
            raise InvalidFormat(f'Invalid BML node on line {number}')

        name, value, quoted, unquoted = match.groups()
        nodes.append(BMLNode(name=name, value=value or quoted or unquoted or ''))
        text = text[match.end():].lstrip(' ')

    node, *attributes = nodes
    node.children = attributes
    return node


def parse_blocks(data: bytes) -> Iterator[BMLNode]:
    '''Yield top-level BML nodes with their descendants.'''
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise InvalidFormat('ares BML must be encoded in UTF-8') from exc

    stack: list[tuple[int, BMLNode]] = []

    for number, line in enumerate(text.split('\n'), 1):
        content = line.strip(' \t\r')

        if not content or content.startswith('//'):
            continue

        depth = len(line) - len(line.lstrip(' \t'))

        while stack and stack[-1][0] >= depth:
            indent, node = stack.pop()
            if not indent:
                yield node

        if content.startswith(':') and stack:
            parent = stack[-1][1]
            parent.value = f'{parent.value}\n{content[1:].lstrip()}'
            continue

        node = _line(content, number)

        if stack:
            stack[-1][1].children.append(node)
        elif depth:
            raise InvalidFormat(f'Unexpected BML indentation on line {number}')

        stack.append((depth, node))

    if stack:
        yield stack[0][1]
