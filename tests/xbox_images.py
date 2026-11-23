# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Writers for synthetic Microsoft Xbox XDVDFS filesystems, XBE executables, and CCI images, shared between test modules.

   XDVDFS filesystems are laid out as described on the Xbox Development Wiki (https://xboxdevwiki.net/XDVDFS) and as
   written by write_directory() and calculate_directory_size() in extract-xiso (https://github.com/XboxDev/extract-xiso):
   directory tables are balanced binary search trees of entries ordered as by avl_compare_key(), written in prefix
   order, aligned to 4 bytes, never crossing a sector boundary, and padded with 0xFF bytes. XBE headers and certificates
   follow the Xbox Development Wiki (https://xboxdevwiki.net/Xbe) and Caustik's .XBE File Format document
   (http://www.caustik.com/cxbx/download/xbe.htm). CCI images follow ConvertContainerToCCI() in Team Resurgent's
   XboxToolkit (XboxToolkit/ContainerUtility.cs).
'''

from typing import TYPE_CHECKING
lazy import struct

lazy from lz4.block import compress as lz4_compress

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from typing import Final

    type Tree = Mapping[bytes, Tree | bytes]

SECTOR: Final = 0x800
MAGIC: Final = b'MICROSOFT*XBOX*MEDIA'
#: The offset of the game partition in a whole-disc image, from extract-xiso's XGD1_LSEEK_OFFSET.
GAME_PARTITION: Final = 0x1830_0000
XBE_BASE: Final = 0x1_0000
CERTIFICATE_OFFSET: Final = 0x180


def _key(name: bytes) -> bytes:
    # avl_compare_key() uppercases ASCII letters and compares bytes, with a prefix sorting first.
    return name.upper()


def _sectors(size: int) -> int:
    return -(-size // SECTOR)


class _Builder:
    __slots__ = ('data', 'next_sector')

    def __init__(self: _Builder, start_sector: int) -> None:
        self.data = bytearray(start_sector * SECTOR)
        self.next_sector = start_sector

    def allocate(self: _Builder, content: bytes, *, fill: int = 0) -> int:
        sector = self.next_sector
        size = max(_sectors(len(content)), 1) * SECTOR if fill else _sectors(len(content)) * SECTOR
        self.data += content + bytes((fill,)) * (size - len(content))
        self.next_sector += size // SECTOR
        return sector

    def directory(self: _Builder, tree: Tree) -> tuple[int, int]:
        entries = []
        for name in sorted(tree, key=_key):
            child = tree[name]
            if isinstance(child, bytes):
                entries.append((name, self.allocate(child) if child else 0, len(child), 0x80))
            else:
                sector, size = self.directory(child)
                entries.append((name, sector, size, 0x10))
        if not entries:
            # extract-xiso writes empty directories as one sector of padding.
            sector = self.allocate(b'', fill=0xff)
            return sector, SECTOR
        table = directory_table(entries)
        return self.allocate(table, fill=0xff), _sectors(len(table)) * SECTOR


def directory_table(entries: Sequence[tuple[bytes, int, int, int]]) -> bytes:
    '''Build a directory table from (name, sector, size, attributes) entries sorted by name, as a balanced tree.'''
    layout: list[tuple[int, int, int]] = []

    def place(low: int, high: int) -> int:
        middle = (low + high) // 2
        slot = len(layout)
        layout.append((middle, 0, 0))
        left = place(low, middle) if low < middle else -1
        right = place(middle + 1, high) if middle + 1 < high else -1
        layout[slot] = (middle, left, right)
        return slot

    place(0, len(entries))
    offsets = []
    position = 0
    for index, _, _ in layout:
        length = 14 + len(entries[index][0])
        length += -length % 4
        if position // SECTOR != (position + length - 1) // SECTOR:
            position = _sectors(position) * SECTOR
        offsets.append(position)
        position += length
    table = bytearray(b'\xff' * position)
    for (index, left, right), offset in zip(layout, offsets, strict=True):
        name, sector, size, attributes = entries[index]
        table[offset:offset + 14 + len(name)] = struct.pack(
            '<HHIIBB', offsets[left] // 4 if left >= 0 else 0, offsets[right] // 4 if right >= 0 else 0,
            sector, size, attributes, len(name),
        ) + name
    return bytes(table)


def volume_descriptor(root_sector: int, root_size: int, timestamp: int = 0) -> bytes:
    '''Build sector 32 of an XDVDFS filesystem.'''
    sector = bytearray(SECTOR)
    sector[:0x24] = struct.pack('<20sIIQ', MAGIC, root_sector, root_size, timestamp)
    sector[0x7ec:0x800] = MAGIC
    return bytes(sector)


def build_xdvdfs(tree: Tree, *, timestamp: int = 0) -> bytes:
    '''Build an XDVDFS filesystem holding a tree of files, with the contents of each directory before its table.'''
    builder = _Builder(34)
    root_sector, root_size = builder.directory(tree)
    data = builder.data
    data[32 * SECTOR:33 * SECTOR] = volume_descriptor(root_sector, root_size, timestamp)
    data[33 * SECTOR:33 * SECTOR + 24] = b'XBOX_DVD_LAYOUT_TOOL_SIG'
    return bytes(data)


def build_xbe(
    *,
    title_id: int = 0x4d53_0004,
    title_name: str = 'Test Game',
    region: int = 0x1,
    version: int = 0x0000_0102,
    disk_number: int = 0,
    alternates: Sequence[int] = (),
    certificate_address: int = XBE_BASE + CERTIFICATE_OFFSET,
    size: int = 0x1000,
) -> bytes:
    '''Build an XBE executable with a certificate and no sections.'''
    data = bytearray(size)
    data[:4] = b'XBEH'
    data[0x104:0x11c] = struct.pack('<IIIIII', XBE_BASE, CERTIFICATE_OFFSET + 0x1d0, size, 0x178, 0x3c00_0000, certificate_address)
    certificate = struct.pack(
        '<III80s64sIIIII',
        0x1d0, 0x3c00_0000, title_id, title_name.encode('utf-16-le').ljust(80, b'\0'),
        struct.pack('<16I', *alternates, *([0] * (16 - len(alternates)))),
        0x8000_0002, region, 0xffff_ffff, disk_number, version,
    )
    end = min(size, CERTIFICATE_OFFSET + len(certificate))
    data[CERTIFICATE_OFFSET:end] = certificate[:end - CERTIFICATE_OFFSET]
    return bytes(data[:size])


def build_xiso(xbe: bytes | None = None, *, extra: Tree | None = None, timestamp: int = 0x01c2_0000_0000_0000) -> bytes:
    '''Build a game partition holding `default.xbe` and a few other files.'''
    tree: dict[bytes, Tree | bytes] = {
        b'default.xbe': build_xbe() if xbe is None else xbe,
        b'media': {b'intro.bik': bytes(range(256)) * 9, b'empty': {}},
        b'Readme.txt': b'Hello, Xbox!\n',
    }
    tree.update(extra or {})
    return build_xdvdfs(tree, timestamp=timestamp)


def cci_block(sector: bytes) -> tuple[bytes, bool]:
    '''Encode one sector as ConvertContainerToCCI() does, returning the stored block and whether it is compressed.'''
    compressed = lz4_compress(sector, mode='high_compression', compression=12, store_size=False)
    if len(compressed) >= 2040:
        return sector, False
    padding = -(len(compressed) + 1) % 4
    return bytes((padding,)) + compressed + bytes(padding), True


def build_cci(data: bytes, *, encode: Callable[[bytes], tuple[bytes, bool]] = cci_block) -> bytes:
    '''Build a single-file CCI image of the given data.'''
    body = bytearray()
    index = []
    cache: dict[bytes, tuple[bytes, bool]] = {}
    for start in range(0, len(data), SECTOR):
        sector = data[start:start + SECTOR]
        if sector not in cache:
            cache[sector] = encode(sector)
        block, compressed = cache[sector]
        index.append((0x20 + len(body)) >> 2 | (0x8000_0000 if compressed else 0))
        body += block
    index.append((0x20 + len(body)) >> 2)
    header = struct.pack('<4sIQQIBBH', b'CCIM', 0x20, len(data), 0x20 + len(body), SECTOR, 1, 2, 0)
    return header + bytes(body) + struct.pack(f'<{len(index)}I', *index)
