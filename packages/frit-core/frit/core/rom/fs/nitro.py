# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read-only NitroROM and NitroARC (NARC) filesystems for Nintendo DS/DSi ROMs.

   NitroROMImage parses the File Name Table (FNT), File Allocation Table (FAT),
   and ARM9/ARM7 overlay tables described in the Nintendo DS cartridge header.
   Overlay files are exposed under a `.overlays` directory (`arm9` and `arm7`
   subdirectories), and FAT entries not referenced by either the FNT or the
   overlay tables are exposed under `.unreferenced`.

   NitroARCImage parses standalone NARC archives (`BTAF`, `BTNF`, and `GMIF`
   chunks). Files within either filesystem whose contents are valid NARC
   archives are exposed as `NitroARCFile` instances, which implement both
   `ROMFSFile` and `ROMFSImage`.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.rom.fs._filesystem',
    'frit.core.rom.base',
    'typing',
)

from typing import TYPE_CHECKING

from ._filesystem import _Children, _Directory, _Extent, _FilesystemFile, _Stream
from ..base import ROMFile, ROMFSDir, ROMFSFile, ROMFSImage

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from typing import ClassVar, Final, Self

    from ...types.file import ROBinary

_FNT_ROOT_ID: Final = 0xf000
_FNT_MAX_DIRS: Final = 0x1000
_OVERLAY_ENTRY_SIZE: Final = 0x20
_NARC_HEADER_SIZE: Final = 0x10
_NARC_MAGIC: Final = b'NARC'
_NARC_BOM: Final = 0xfffe
_NARC_MAGIC_BOM: Final = b'NARC\xfe\xff'


def _le16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 2], 'little')


def _le32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 4], 'little')


def _decode_name(raw: bytes) -> str:
    try:
        return raw.decode('shift_jis')
    except UnicodeDecodeError:
        return raw.decode('latin-1')


def _parse_fat(data: bytes, base_offset: int, image_size: int, fmt: str) -> tuple[tuple[int, int], ...]:
    if len(data) % 8:
        raise ValueError(f'Invalid {fmt} FAT size')

    entries: list[tuple[int, int]] = []
    for pos in range(0, len(data), 8):
        rel_start = _le32(data, pos)
        rel_end = _le32(data, pos + 4)
        start = base_offset + rel_start
        end = base_offset + rel_end
        if rel_end < rel_start or end > image_size:
            raise ValueError(f'{fmt} FAT entry outside image')
        entries.append((start, rel_end - rel_start))

    return tuple(entries)


def _parse_fnt(
    fnt: bytes,
    fat_count: int,
    fmt: str,
) -> tuple[dict[int, tuple[tuple[str, bool, int], ...]], set[int]]:
    if len(fnt) < 8:
        raise ValueError(f'Truncated {fmt} FNT')

    total_dirs = _le16(fnt, 6)
    if total_dirs < 1 or total_dirs > _FNT_MAX_DIRS or total_dirs * 8 > len(fnt):
        raise ValueError(f'Invalid {fmt} FNT directory count')

    dirs: dict[int, tuple[tuple[str, bool, int], ...]] = {}
    for index in range(total_dirs):
        dir_id = _FNT_ROOT_ID + index
        entry_off = index * 8
        sub_off = _le32(fnt, entry_off)
        file_id = _le16(fnt, entry_off + 4)

        if sub_off >= len(fnt):
            raise ValueError(f'{fmt} FNT sub-table outside FNT')

        items: list[tuple[str, bool, int]] = []
        pos = sub_off
        while True:
            if pos >= len(fnt):
                raise ValueError(f'Truncated {fmt} FNT sub-table')
            tag = fnt[pos]
            pos += 1
            if tag == 0:
                break
            if tag == 0x80:
                raise ValueError(f'Invalid {fmt} FNT entry tag')

            is_dir = bool(tag & 0x80)
            name_len = tag & 0x7f
            if pos + name_len > len(fnt):
                raise ValueError(f'Truncated {fmt} FNT entry name')
            name = _decode_name(fnt[pos:pos + name_len])
            pos += name_len

            if is_dir:
                if pos + 2 > len(fnt):
                    raise ValueError(f'Truncated {fmt} FNT subdirectory ID')
                subdir_id = _le16(fnt, pos)
                pos += 2
                if subdir_id <= _FNT_ROOT_ID or subdir_id >= _FNT_ROOT_ID + total_dirs:
                    raise ValueError(f'Invalid {fmt} FNT subdirectory ID')
                items.append((name, True, subdir_id))
            else:
                if file_id >= fat_count:
                    raise ValueError(f'{fmt} FNT file ID outside FAT')
                items.append((name, False, file_id))
                file_id += 1

        dirs[dir_id] = tuple(items)

    referenced: set[int] = set()
    _validate_fnt_tree(dirs, _FNT_ROOT_ID, frozenset({_FNT_ROOT_ID}), referenced, fmt)
    return dirs, referenced


def _validate_fnt_tree(
    dirs: Mapping[int, tuple[tuple[str, bool, int], ...]],
    dir_id: int,
    ancestors: frozenset[int],
    referenced: set[int],
    fmt: str,
) -> None:
    for _, is_dir, target_id in dirs[dir_id]:
        if is_dir:
            if target_id in ancestors:
                raise ValueError(f'Cyclic {fmt} FNT directory reference')
            _validate_fnt_tree(dirs, target_id, ancestors | {target_id}, referenced, fmt)
        else:
            referenced.add(target_id)


def _make_file[Image: _NitroImage](image: Image, source: ROBinary, start: int, size: int, name: str) -> ROMFSFile:
    if size >= _NARC_HEADER_SIZE:
        source.seek(start)
        if source.read(6) == _NARC_MAGIC_BOM:
            sub = ROMFile(file=source, name=name, start=start, size=size)
            try:
                return NitroARCFile(image, sub, name)
            except ValueError:
                pass
    return NitroFile(image, (_Extent(start=start, size=size),), name)


def _fnt_children[Image: _NitroImage](
    image: Image,
    source: ROBinary,
    fat: tuple[tuple[int, int], ...],
    dirs: Mapping[int, tuple[tuple[str, bool, int], ...]],
    dir_id: int,
) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
    for name, is_dir, target_id in dirs[dir_id]:
        if is_dir:
            yield name, NitroDirectory(image, _fnt_children(image, source, fat, dirs, target_id), name)
        else:
            start, size = fat[target_id]
            yield name, _make_file(image, source, start, size, name)


class _NitroImage(_Stream, ROMFSImage):
    '''Shared base class for NitroROM and NitroARC filesystem images.'''
    __slots__ = ()


class NitroFile[Image: _NitroImage](_FilesystemFile[Image]):
    '''An independently seekable file within a NitroROM or NitroARC filesystem.'''
    __slots__ = ()

    FORMAT: ClassVar[str] = 'Nitro'

    def __init__(self: Self, image: Image, extents: tuple[_Extent, ...], name: str) -> None:
        super().__init__(image._source, image, extents, name)
        self._stat_metadata['extent_offset'] = self.extent_offset

    @property
    def extent_offset(self: Self) -> int | None:
        '''Byte offset within the parent stream of the start of the file's data.'''
        return self._extents[0].start if self._extents else None


class NitroDirectory[Image: _NitroImage](_Directory[Image]):
    '''A directory within a NitroROM or NitroARC filesystem whose children are wrapped lazily.'''
    __slots__ = ()


class NitroARCImage(_NitroImage):
    '''A NitroARC (NARC) filesystem over an arbitrary read-only seekable binary stream.

       Malformed headers, chunks, BTAF, or BTNF structures raise ValueError.
       Files not named in the BTNF are exposed at the root by zero-padded FAT index.
    '''
    __slots__ = ('_children_map',)

    FORMAT: ClassVar[str] = 'NitroARC'

    def __init__(self: Self, file: ROBinary, *, name: str = '') -> None:
        size = file.seek(0, 2)
        super().__init__(file, (_Extent(start=0, size=size),), name)
        if size < _NARC_HEADER_SIZE:
            raise ValueError('Truncated NitroARC header')

        header = self._at(0, _NARC_HEADER_SIZE)
        if header[0:4] != _NARC_MAGIC or _le16(header, 4) != _NARC_BOM:
            raise ValueError('Invalid NitroARC header')

        header_size = _le16(header, 0x0c)
        chunk_count = _le16(header, 0x0e)
        if header_size < _NARC_HEADER_SIZE or header_size > size:
            raise ValueError('Invalid NitroARC header size')

        chunks: dict[bytes, tuple[int, int]] = {}
        offset = header_size
        for _ in range(chunk_count):
            if offset + 8 > size:
                raise ValueError('Truncated NitroARC chunk header')
            chunk_hdr = self._at(offset, 8)
            chunk_id = chunk_hdr[0:4]
            chunk_size = _le32(chunk_hdr, 4)
            if chunk_size < 8 or offset + chunk_size > size:
                raise ValueError('Invalid NitroARC chunk size')
            chunks[chunk_id] = (offset, chunk_size)
            offset += chunk_size

        for required in (b'BTAF', b'BTNF', b'GMIF'):
            if required not in chunks:
                raise ValueError(f'Missing NitroARC {required.decode("ascii")} chunk')

        btaf_off, btaf_sz = chunks[b'BTAF']
        btnf_off, btnf_sz = chunks[b'BTNF']
        gmif_off, gmif_sz = chunks[b'GMIF']

        if btaf_sz < 0x0c:
            raise ValueError('Truncated NitroARC BTAF chunk')
        btaf = self._at(btaf_off, btaf_sz)
        num_files = _le16(btaf, 8)
        if 0x0c + num_files * 8 > btaf_sz:
            raise ValueError('Truncated NitroARC BTAF entries')

        fat = _parse_fat(btaf[0x0c:0x0c + num_files * 8], gmif_off + 8, gmif_off + gmif_sz, self.FORMAT)
        btnf_data = self._at(btnf_off + 8, btnf_sz - 8)
        dirs, referenced = _parse_fnt(btnf_data, len(fat), self.FORMAT) if btnf_data else ({_FNT_ROOT_ID: ()}, set())

        self._children_map = _Children(self._root_children(fat, dirs, referenced))

    def _root_children(
        self: Self,
        fat: tuple[tuple[int, int], ...],
        dirs: Mapping[int, tuple[tuple[str, bool, int], ...]],
        referenced: set[int],
    ) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        yield from _fnt_children(self, self._source, fat, dirs, _FNT_ROOT_ID)
        for file_id in range(len(fat)):
            if file_id not in referenced:
                name = f'{file_id:04d}'
                start, size = fat[file_id]
                yield name, _make_file(self, self._source, start, size, name)

    @property
    def fs_image(self: Self) -> ROMFSImage:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map


class NitroARCFile(ROMFSFile, NitroARCImage):
    '''A NitroARC archive embedded as a file within another ROM filesystem.

       Implements both `ROMFSFile` (for reading the raw archive bytes and
       referring to the containing `ROMFSImage` via `fs_image`) and `ROMFSImage`
       (for accessing the archive's `children`).
    '''
    __slots__ = ('_parent_image',)

    def __init__(self: Self, parent: ROMFSImage, source: ROBinary, name: str) -> None:
        self._parent_image = parent
        super().__init__(source, name=name)

    @property
    def fs_image(self: Self) -> ROMFSImage:
        return self._parent_image


class NitroROMImage(_NitroImage):
    '''A NitroROM filesystem from a decrypted Nintendo DS or DSi ROM stream.

       Expects a seekable stream starting at offset 0 of the NDS header
       (without any SuperCard copier header). Raises ValueError if the FNT,
       FAT, or overlay tables are missing, empty, or malformed.
    '''
    __slots__ = ('_children_map',)

    FORMAT: ClassVar[str] = 'NitroROM'

    def __init__(self: Self, file: ROBinary, *, name: str = '') -> None:
        size = file.seek(0, 2)
        super().__init__(file, (_Extent(start=0, size=size),), name)
        if size < 0x60:
            raise ValueError('Truncated NitroROM header')

        hdr = self._at(0x40, 0x20)
        fnt_off = _le32(hdr, 0)
        fnt_sz = _le32(hdr, 4)
        fat_off = _le32(hdr, 8)
        fat_sz = _le32(hdr, 0x0c)
        arm9_ovt_off = _le32(hdr, 0x10)
        arm9_ovt_sz = _le32(hdr, 0x14)
        arm7_ovt_off = _le32(hdr, 0x18)
        arm7_ovt_sz = _le32(hdr, 0x1c)

        if not fnt_sz or not fat_sz:
            raise ValueError('NitroROM has no filesystem')
        if fnt_off + fnt_sz > size or fat_off + fat_sz > size:
            raise ValueError('NitroROM FNT or FAT extends outside image')

        fat = _parse_fat(self._at(fat_off, fat_sz), 0, size, self.FORMAT)
        dirs, referenced = _parse_fnt(self._at(fnt_off, fnt_sz), len(fat), self.FORMAT)

        arm9_overlays = self._parse_overlays(arm9_ovt_off, arm9_ovt_sz, size, len(fat), referenced)
        arm7_overlays = self._parse_overlays(arm7_ovt_off, arm7_ovt_sz, size, len(fat), referenced)
        unreferenced = tuple(i for i in range(len(fat)) if i not in referenced)

        self._children_map = _Children(self._root_children(fat, dirs, arm9_overlays, arm7_overlays, unreferenced))

    def _parse_overlays(
        self: Self,
        offset: int,
        size: int,
        image_size: int,
        fat_count: int,
        referenced: set[int],
    ) -> tuple[tuple[int, int], ...]:
        if not size:
            return ()
        if size % _OVERLAY_ENTRY_SIZE or offset + size > image_size:
            raise ValueError('Invalid NitroROM overlay table')

        data = self._at(offset, size)
        entries: list[tuple[int, int]] = []
        for pos in range(0, size, _OVERLAY_ENTRY_SIZE):
            overlay_id = _le32(data, pos)
            file_id = _le32(data, pos + 0x18)
            if file_id >= fat_count:
                raise ValueError('NitroROM overlay file ID outside FAT')
            referenced.add(file_id)
            entries.append((overlay_id, file_id))
        return tuple(entries)

    def _overlay_children(
        self: Self,
        fat: tuple[tuple[int, int], ...],
        entries: Sequence[tuple[int, int]],
    ) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        for overlay_id, file_id in entries:
            name = f'{overlay_id:04d}'
            start, size = fat[file_id]
            yield name, _make_file(self, self._source, start, size, name)

    def _overlays_dir(
        self: Self,
        fat: tuple[tuple[int, int], ...],
        arm9: tuple[tuple[int, int], ...],
        arm7: tuple[tuple[int, int], ...],
    ) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        if arm9:
            yield 'arm9', NitroDirectory(self, self._overlay_children(fat, arm9), 'arm9')
        if arm7:
            yield 'arm7', NitroDirectory(self, self._overlay_children(fat, arm7), 'arm7')

    def _unreferenced_children(
        self: Self,
        fat: tuple[tuple[int, int], ...],
        unreferenced: tuple[int, ...],
    ) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        for file_id in unreferenced:
            name = f'{file_id:04d}'
            start, size = fat[file_id]
            yield name, _make_file(self, self._source, start, size, name)

    def _root_children(
        self: Self,
        fat: tuple[tuple[int, int], ...],
        dirs: Mapping[int, tuple[tuple[str, bool, int], ...]],
        arm9_overlays: tuple[tuple[int, int], ...],
        arm7_overlays: tuple[tuple[int, int], ...],
        unreferenced: tuple[int, ...],
    ) -> Iterator[tuple[str, ROMFSDir | ROMFSFile]]:
        yield from _fnt_children(self, self._source, fat, dirs, _FNT_ROOT_ID)
        if arm9_overlays or arm7_overlays:
            yield '.overlays', NitroDirectory(self, self._overlays_dir(fat, arm9_overlays, arm7_overlays), '.overlays')
        if unreferenced:
            yield '.unreferenced', NitroDirectory(self, self._unreferenced_children(fat, unreferenced), '.unreferenced')

    @property
    def fs_image(self: Self) -> Self:
        return self

    @property
    def children(self: Self) -> Mapping[str, ROMFSDir | ROMFSFile]:
        return self._children_map
