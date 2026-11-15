# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Builders for synthetic MSX images and FAT volumes shared between test modules.

   Structures follow these external descriptions:

   - FAT12/FAT16 boot sector, BIOS parameter block, FAT entries, and directory entries:
     Microsoft, "FAT: General Overview of On-Disk Format", version 1.03 (fatgen103).
   - MSX-DOS media descriptors: "MSX Technical Handbook", chapter 3 (MSX-DOS), and
     the media descriptor table of the MS-DOS 3.3 Technical Reference.
   - MBR and extended boot record partition tables: the IBM PC/AT BIOS convention as
     described in fatgen103 and the Nextor 2 user manual (partitioning).
   - MSX cartridge header: "MSX Technical Handbook", chapter 5 (cartridge ROM header).
   - CAS block header and file headers: "CAS format" on the MSX Assembly Page
     (http://map.grauw.nl/) and the MSX BIOS cassette routines (TAPION/TAPIN).'''

from __future__ import annotations

__lazy_modules__: Final = (
    'typing',
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final

SECTOR: Final = 0x200
CAS_HEADER: Final = b'\x1f\xa6\xde\xba\xcc\x13\x7d\x74'


def dir_entry(name: str, ext: str = '', *, attributes: int = 0x20, cluster: int = 0, size: int = 0) -> bytes:
    '''Build a 32-byte short name directory entry.'''
    entry = bytearray(0x20)
    entry[0:0xb] = name.encode('latin-1').ljust(8) + ext.encode('latin-1').ljust(3)
    entry[0xb] = attributes
    entry[0x1a:0x1c] = cluster.to_bytes(2, 'little')
    entry[0x1c:0x20] = size.to_bytes(4, 'little')
    return bytes(entry)


class Volume:
    '''A FAT volume under construction, with clusters allocated sequentially from 2.'''
    __slots__ = ('image', 'fat_bits', 'fat_offset', 'fat_size', 'fats', 'root_offset', 'data_offset', 'cluster_size', 'next')

    def __init__(self, *, total: int = 1440, per_cluster: int = 2, per_fat: int = 3, root: int = 112, media: int = 0xf9,
                 fat_bits: int = 12, bpb: bool = True, label: str | None = None, oem: bytes = b'MSX_04  ', sector: int = SECTOR) -> None:
        self.image = bytearray(total * sector)
        self.fat_bits = fat_bits
        self.fats = 2
        self.fat_offset = sector
        self.fat_size = per_fat * sector
        self.root_offset = self.fat_offset + self.fats * self.fat_size
        self.data_offset = self.root_offset + -(-root * 0x20 // sector) * sector
        self.cluster_size = per_cluster * sector
        self.next = 2
        if bpb:
            boot = bytearray(sector)
            boot[0:3] = b'\xeb\xfe\x90'
            boot[3:0xb] = oem
            boot[0xb:0xd] = sector.to_bytes(2, 'little')
            boot[0xd] = per_cluster
            boot[0xe:0x10] = (1).to_bytes(2, 'little')
            boot[0x10] = self.fats
            boot[0x11:0x13] = root.to_bytes(2, 'little')
            if total < 0x10000:
                boot[0x13:0x15] = total.to_bytes(2, 'little')
            else:
                boot[0x20:0x24] = total.to_bytes(4, 'little')
            boot[0x15] = media
            boot[0x16:0x18] = per_fat.to_bytes(2, 'little')
            if label is not None:
                boot[0x26] = 0x29
                boot[0x2b:0x36] = label.encode('latin-1').ljust(11)
            self.image[:sector] = boot
        self.set_fat(0, 0xf00 | media if fat_bits == 12 else 0xff00 | media)
        self.set_fat(1, 0xfff if fat_bits == 12 else 0xffff)

    def set_fat(self, cluster: int, value: int) -> None:
        for copy in range(self.fats):
            base = self.fat_offset + copy * self.fat_size
            if self.fat_bits == 16:
                self.image[base + cluster * 2:base + cluster * 2 + 2] = value.to_bytes(2, 'little')
                continue
            offset = base + cluster * 3 // 2
            word = int.from_bytes(self.image[offset:offset + 2], 'little')
            word = (word & 0x000f) | (value << 4) if cluster & 1 else (word & 0xf000) | value
            self.image[offset:offset + 2] = word.to_bytes(2, 'little')

    def allocate(self, data: bytes, *, minimum: int = 1) -> int:
        '''Store data in a new chain of consecutive clusters, returning its first cluster (0 for no data).'''
        count = max(-(-len(data) // self.cluster_size), minimum if data or minimum > 1 else 0)
        if not count:
            return 0
        first = self.next
        for index in range(count):
            cluster = first + index
            self.set_fat(cluster, cluster + 1 if index + 1 < count else (0xfff if self.fat_bits == 12 else 0xffff))
        start = self.data_offset + (first - 2) * self.cluster_size
        self.image[start:start + len(data)] = data
        self.next += count
        return first

    def add_root(self, index: int, entry: bytes) -> None:
        self.image[self.root_offset + index * 0x20:self.root_offset + (index + 1) * 0x20] = entry


def floppy(files: Sequence[tuple[str, str, bytes]] = (), volume: Volume | None = None) -> bytearray:
    '''Build a FAT volume (by default a 720 KiB FAT12 disk) holding files in its root directory.'''
    volume = Volume() if volume is None else volume
    for index, (name, ext, data) in enumerate(files):
        volume.add_root(index, dir_entry(name, ext, cluster=volume.allocate(data), size=len(data)))
    return volume.image


def mbr(partitions: Sequence[tuple[int, int, int]], *, status: int = 0) -> bytes:
    '''Build an MBR sector with (type, start sector, sector count) entries.'''
    sector = bytearray(SECTOR)
    for index, (kind, start, count) in enumerate(partitions):
        offset = 0x1be + index * 0x10
        sector[offset] = status
        sector[offset + 4] = kind
        sector[offset + 8:offset + 0xc] = start.to_bytes(4, 'little')
        sector[offset + 0xc:offset + 0x10] = count.to_bytes(4, 'little')
    sector[0x1fe:] = b'\x55\xaa'
    return bytes(sector)


def cas_block(data: bytes) -> bytes:
    '''Build a block: the 8-byte header followed by data padded to a multiple of 8 bytes.'''
    return CAS_HEADER + data + bytes(-len(data) % 8)


def cas_file(marker: int, name: str, *blocks: bytes) -> bytes:
    return cas_block(bytes((marker,)) * 10 + name.encode('latin-1').ljust(6)) + b''.join(map(cas_block, blocks))


def cartridge(size: int = 0x8000, *, offset: int = 0, init: int = 0x4010, statement: int = 0, device: int = 0, text: int = 0,
              body: bytes = b'') -> bytes:
    '''Build a cartridge ROM with a header at `offset`, followed by `body`.'''
    data = bytearray(b'\xff' * size)
    header = b'AB' + b''.join(v.to_bytes(2, 'little') for v in (init, statement, device, text)) + bytes(6)
    data[offset:offset + 0x10] = header
    data[offset + 0x10:offset + 0x10 + len(body)] = body
    return bytes(data)
