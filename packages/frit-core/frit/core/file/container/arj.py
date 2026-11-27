# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Read ARJ archive files using the optional 7-Zip engine.'''

from typing import TYPE_CHECKING, Final
lazy from zlib import crc32

from ._seven_zip import AVAILABLE, ReadOnlyNativeArchive
from ...types.format import PRIORITY_DIRECTORY
lazy from ._seven_zip import _Part

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from typing import BinaryIO

_SIGNATURE: Final = b'\x60\xea'
_CONTINUES: Final = 0x04
_CONTINUATION: Final = 0x08


def _header(source: BinaryIO) -> bytes:
    prefix = source.read(4)
    if len(prefix) != 4 or not prefix.startswith(_SIGNATURE):
        raise OSError('Missing ARJ header')
    size = int.from_bytes(prefix[2:], 'little')
    if size == 0:
        return b''
    if not 30 <= size <= 2_600:
        raise OSError('Invalid ARJ header size')
    header = source.read(size)
    checksum = source.read(4)
    if len(header) != size or len(checksum) != 4 or crc32(header) != int.from_bytes(checksum, 'little'):
        raise OSError('Invalid ARJ header checksum')
    while True:
        extension = source.read(2)
        if len(extension) != 2:
            raise OSError('Missing ARJ extended header')
        size = int.from_bytes(extension, 'little')
        if size == 0:
            return header
        source.seek(size + 4, 1)


def _volumes(first: Path) -> Iterator[Path]:
    yield first
    extension = first.suffix.lower()
    # ARJ supports .arj followed by .a01 through .a99 and finally .a00.
    # A set can also begin at .a00, .a01, .000, or .001.
    if extension in ('.000', '.001'):
        extensions = (f'.{n:03d}' for n in range(int(extension[1:]) + 1, 1_000))
    else:
        extensions = (f'.a{n % 100:02d}' for n in range(2 if extension == '.a01' else 1, 100 if extension == '.a00' else 101))
    for ext in extensions:
        path = first.with_suffix(ext)
        if not path.is_file():
            path = first.with_suffix(ext.upper())
        yield path
    raise OSError('Too many ARJ volumes')


class ARJ(
    ReadOnlyNativeArchive,
    name='ARJ archive',
    id='arj',
    file_extensions=frozenset({'.arj', '.a00', '.a01', '.000', '.001'}),
    priority=PRIORITY_DIRECTORY,
):
    '''A read-only ARJ archive.'''

    __slots__ = ()
    _ARCHIVE_TYPE = 'arj'
    _SIGNATURE = _SIGNATURE

    @classmethod
    def _catalog(cls: type[ARJ], path: Path, password: str | None) -> dict[str, tuple[_Part, ...]]:
        members: dict[str, tuple[_Part, ...]] = {}
        pending: list[_Part] = []
        size = 0
        for volume in _volumes(path):
            with volume.open('rb') as source:
                main = _header(source)
                if not main or main[6] != 2:
                    raise OSError('Invalid ARJ main header')
                entries = cls._entries(volume, password)
                for index, entry in enumerate(entries):
                    header = _header(source)
                    if not header:
                        raise OSError('Missing ARJ file header')
                    source.seek(int.from_bytes(header[0x0c:0x10], 'little'), 1)
                    name = entry.name.rstrip('/') + '/' if entry.directory else entry.name
                    flags = header[4]
                    if flags & _CONTINUATION:
                        offset = int.from_bytes(header[0x1e:0x22], 'little')
                        if not pending or index != 0 or pending[0][2].name != entry.name or header[0] < 34 or offset != size:
                            raise OSError(f'Invalid ARJ continuation for {name!r}')
                    elif pending:
                        raise OSError(f'Missing ARJ continuation before {name!r}')
                    pending.append((volume, index, entry))
                    size += entry.size
                    if flags & _CONTINUES:
                        if entry.directory or index != len(entries) - 1:
                            raise OSError(f'Invalid split ARJ member {name!r}')
                    else:
                        # Keep positions in volume order even if a later entry replaces a duplicate name.
                        members.pop(name, None)
                        members[name] = tuple(pending)
                        pending.clear()
                        size = 0
                if _header(source):
                    raise OSError('Unlisted ARJ file header')
            if not main[4] & _CONTINUES:
                break
            if not entries and pending:
                raise OSError('Missing ARJ continuation')
        if pending:
            raise OSError('Missing ARJ continuation')
        return members


FORMATS: Final = (ARJ,) if AVAILABLE else ()
