# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the Nintendo 3DS ExeFS and RomFS readers.

   Images are built from the layouts documented at https://www.3dbrew.org/wiki/ExeFS
   and https://www.3dbrew.org/wiki/RomFS.
'''

from io import BytesIO
from typing import TYPE_CHECKING
lazy import struct

import pytest

from frit.core.rom.base import ROMFSDir, ROMFSFile
lazy from frit.core.rom.fs.ctr import CTRRomFSImage, ExeFSImage

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

    from frit.core.rom.base import ROMFSImage

END: Final = 0xffff_ffff
# Level 3 follows the 0x60-byte IVFC header and 0x20 bytes of master hashes, aligned to its 4 KiB blocks.
LEVEL3: Final = 0x1000
DIRECTORIES: Final = LEVEL3 + 0x2c
FILES: Final = LEVEL3 + 0x68


def _exefs() -> bytearray:
    '''ExeFS with .code and icon, whose offsets are relative to the end of the 0x200-byte header.'''
    data = bytearray(0x600)
    struct.pack_into('<8sII', data, 0, b'.code', 0, 4)
    struct.pack_into('<8sII', data, 0x10, b'icon', 0x200, 3)
    data[0x200:0x204] = b'code'
    data[0x400:0x403] = b'ico'
    return data


def _romfs() -> bytearray:
    '''RomFS holding /a.bin and /sub/b.bin.'''
    data = bytearray(LEVEL3 + 0x100)
    struct.pack_into('<8sI', data, 0, b'IVFC\x00\x00\x01\x00', 0x20)
    # Level 3 logical offset, hash data size, and log2 block size.
    struct.pack_into('<QQI', data, 0x3c, 0, 0xd3, 12)
    # Header length, then offset and length of the directory hash, directory metadata, file hash, and file metadata
    # tables, then the file data offset.
    struct.pack_into('<10I', data, LEVEL3, 0x28, 0x28, 4, 0x2c, 0x38, 0x64, 4, 0x68, 0x58, 0xc0)
    # Directory entries: parent, next sibling, first child directory, first file, next in hash bucket, name length.
    struct.pack_into('<6I', data, DIRECTORIES, 0, END, 0x18, 0, END, 0)
    struct.pack_into('<6I', data, DIRECTORIES + 0x18, 0, END, END, 0x2c, END, 6)
    data[DIRECTORIES + 0x30:DIRECTORIES + 0x36] = 'sub'.encode('utf-16-le')
    # File entries: parent, next sibling, data offset, data size, next in hash bucket, name length.
    for offset, parent, data_offset, name in ((0, 0, 0, 'a.bin'), (0x2c, 0x18, 0x10, 'b.bin')):
        struct.pack_into('<IIQQII', data, FILES + offset, parent, END, data_offset, 3, END, 10)
        data[FILES + offset + 0x20:FILES + offset + 0x2a] = name.encode('utf-16-le')
    data[LEVEL3 + 0xc0:LEVEL3 + 0xc3] = b'aaa'
    data[LEVEL3 + 0xd0:LEVEL3 + 0xd3] = b'bbb'
    return data


def _walk(directory: ROMFSImage | ROMFSDir, prefix: str = '') -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for name, child in directory.children.items():
        if isinstance(child, ROMFSFile):
            files[prefix + name] = child.read()
        else:
            assert isinstance(child, ROMFSDir)
            files |= _walk(child, f'{prefix}{name}/')
    return files


class ShortStream(BytesIO):
    '''Stream that reports a larger size than it can read.'''

    __slots__ = ()

    def seek(self: Self, offset: int, whence: int = 0) -> int:
        position = super().seek(offset, whence)
        return position + 0x1000 if whence == 2 else position


def test_exefs() -> None:
    image = ExeFSImage(BytesIO(_exefs()))
    assert image.fs_image is image
    assert _walk(image) == {'.code': b'code', 'icon': b'ico'}


@pytest.mark.parametrize(('change', 'error'), [
    pytest.param(lambda data: struct.pack_into('<I', data, 0x18, 0x100), 'Invalid ExeFS file entry', id='unaligned'),
    pytest.param(lambda data: struct.pack_into('<I', data, 0x1c, 0x201), 'Invalid ExeFS file entry', id='past-end'),
    pytest.param(lambda data: struct.pack_into('<8s', data, 0x10, b'.code'), 'Invalid ExeFS file entry', id='duplicate'),
    pytest.param(lambda data: struct.pack_into('<8s', data, 0x10, b'a/b'), 'Invalid 3DS filesystem name', id='separator'),
    pytest.param(lambda data: struct.pack_into('<8s', data, 0x10, b'..'), 'Invalid 3DS filesystem name', id='parent'),
    pytest.param(lambda data: struct.pack_into('<8s', data, 0x10, b''), 'Invalid 3DS filesystem name', id='empty'),
])
def test_exefs_invalid(change: Callable[[bytearray], None], error: str) -> None:
    data = _exefs()
    change(data)
    with pytest.raises(ValueError, match=error):
        ExeFSImage(BytesIO(data))


def test_exefs_truncated_header() -> None:
    with pytest.raises(ValueError, match='Structure extends past the end of ExeFS'):
        ExeFSImage(BytesIO(bytes(0x100)))


def test_short_read() -> None:
    with pytest.raises(ValueError, match='Truncated ExeFS structure'):
        ExeFSImage(ShortStream(bytes(0x100)))


def test_romfs() -> None:
    image = CTRRomFSImage(BytesIO(_romfs()))
    assert image.fs_image is image
    assert _walk(image) == {'sub/b.bin': b'bbb', 'a.bin': b'aaa'}


@pytest.mark.parametrize(('change', 'error'), [
    pytest.param(lambda data: struct.pack_into('<4s', data, 0, b'IVFD'), 'Expected an IVFC RomFS header', id='magic'),
    pytest.param(lambda data: struct.pack_into('<I', data, 4, 0x20000), 'Expected an IVFC RomFS header', id='version'),
    pytest.param(lambda data: struct.pack_into('<I', data, 0x4c, 64), 'Invalid RomFS level block size', id='block-size'),
    pytest.param(lambda data: struct.pack_into('<Q', data, 0x44, 0x20), 'RomFS level extends past the section', id='level-small'),
    pytest.param(lambda data: struct.pack_into('<Q', data, 0x44, 0x200), 'RomFS level extends past the section', id='level-large'),
    pytest.param(lambda data: struct.pack_into('<I', data, LEVEL3 + 0xc, 0x20), 'Overlapping RomFS metadata regions', id='overlap'),
    pytest.param(lambda data: struct.pack_into('<I', data, LEVEL3 + 0x24, 0x80), 'Overlapping RomFS metadata regions',
                 id='metadata-past-data'),
    pytest.param(lambda data: struct.pack_into('<I', data, LEVEL3, 0x24), 'Invalid RomFS level header', id='header-size'),
    pytest.param(lambda data: struct.pack_into('<I', data, LEVEL3 + 0x24, 0x100), 'Invalid RomFS level header', id='data-offset'),
    pytest.param(lambda data: struct.pack_into('<I', data, DIRECTORIES + 4, 0x18), 'Invalid RomFS root entry', id='root-sibling'),
    pytest.param(lambda data: struct.pack_into('<I', data, DIRECTORIES + 0x14, 2), 'Invalid RomFS root entry', id='root-name'),
    pytest.param(lambda data: struct.pack_into('<I', data, LEVEL3 + 0x10, 0x10), 'RomFS record extends past its metadata table',
                 id='root-outside-table'),
])
def test_romfs_invalid_header(change: Callable[[bytearray], None], error: str) -> None:
    data = _romfs()
    change(data)
    with pytest.raises(ValueError, match=error):
        CTRRomFSImage(BytesIO(data))


def _sub_name(name: str) -> Callable[[bytearray], None]:
    def change(data: bytearray) -> None:
        encoded = name.encode('utf-16-le')
        struct.pack_into('<I', data, DIRECTORIES + 0x2c, len(encoded))
        data[DIRECTORIES + 0x30:DIRECTORIES + 0x30 + len(encoded)] = encoded
    return change


@pytest.mark.parametrize(('change', 'error'), [
    pytest.param(lambda data: struct.pack_into('<I', data, DIRECTORIES + 0x1c, 0x18), 'Cyclic RomFS directory link', id='sibling-cycle'),
    pytest.param(lambda data: struct.pack_into('<I', data, DIRECTORIES + 8, 0), 'Cyclic RomFS directory link', id='root-as-child'),
    pytest.param(lambda data: struct.pack_into('<I', data, DIRECTORIES + 8, 0x1a), 'RomFS record extends past its metadata table',
                 id='unaligned-child'),
    pytest.param(lambda data: struct.pack_into('<I', data, DIRECTORIES + 8, 0x34), 'RomFS record extends past its metadata table',
                 id='child-past-table'),
    pytest.param(lambda data: struct.pack_into('<I', data, DIRECTORIES + 0x18, 4), 'Invalid RomFS directory parent', id='parent'),
    pytest.param(lambda data: struct.pack_into('<I', data, DIRECTORIES + 0x2c, 5), 'Invalid RomFS filename extent', id='odd-name'),
    pytest.param(lambda data: struct.pack_into('<I', data, DIRECTORIES + 0x2c, 0x20), 'Invalid RomFS filename extent', id='long-name'),
    pytest.param(_sub_name('..'), 'Invalid 3DS filesystem name', id='dot-dot'),
    pytest.param(_sub_name('a:b'), 'Invalid 3DS filesystem name', id='colon'),
    pytest.param(lambda data: struct.pack_into('<I', data, FILES, 0x18), 'Invalid RomFS file entry', id='file-parent'),
    pytest.param(lambda data: struct.pack_into('<Q', data, FILES + 0x10, 0x14), 'Invalid RomFS file entry', id='file-past-level'),
    pytest.param(lambda data: struct.pack_into('<I', data, FILES + 4, 0), 'Cyclic RomFS file link', id='file-cycle'),
])
def test_romfs_invalid_entries(change: Callable[[bytearray], None], error: str) -> None:
    '''Directory and file records MUST be validated when they are listed.'''
    data = _romfs()
    change(data)
    image = CTRRomFSImage(BytesIO(data))
    with pytest.raises(ValueError, match=error):
        _walk(image)
