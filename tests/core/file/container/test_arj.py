# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the ARJ header walk and volume catalog.

   Archives are built from Robert Jung's ARJ Technical Information
   (https://github.com/FarGroup/FarManager/blob/master/plugins/multiarc/arc.doc/arj.txt): each header is the 0xEA60
   signature, the basic header size, the basic header, its CRC-32, and extended headers ending with a zero size. Main
   headers have file type 2, and the 0x04 flag marks an archive or file that continues in the next volume, and 0x08 a
   file continued from the previous volume, which records its offset in the extended file position field.

   The member listing of the 7-Zip engine is replaced with the listing the archive is built from, so that the catalog
   checks of the headers are tested without frit.native.seven_zip.
'''

from dataclasses import dataclass
from struct import pack
from typing import TYPE_CHECKING
lazy import zlib

lazy from io import BytesIO
lazy from pathlib import Path

import pytest

lazy from frit.core.file.container.arj import ARJ, _header, _volumes

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from typing import Final

CONTINUES: Final = 0x04
CONTINUATION: Final = 0x08


@dataclass(frozen=True, slots=True, kw_only=True)
class Member:
    '''A member as listed by the 7-Zip engine.'''

    name: str
    size: int
    directory: bool = False
    anti: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class Part:
    '''A local file header and its data.'''

    name: str
    data: bytes = b'data'
    flags: int = 0
    offset: int = 0
    listed: bool = True
    directory: bool = False


def _header_bytes(fields: bytes, name: bytes, *, extended: bytes = b'') -> bytes:
    basic = fields + name + b'\0\0'
    return pack('<HH', 0xEA60, len(basic)) + basic + pack('<I', zlib.crc32(basic)) + extended + b'\0\0'


def _volume(*parts: Part, continues: bool = False, file_type: int = 2) -> bytes:
    main = pack('<8B4I3H', 30, 3, 1, 0, CONTINUES if continues else 0, 0, file_type, 0, 0, 0, 0, 0, 0, 0, 0)
    archive = _header_bytes(main, b'archive.arj')
    for part in parts:
        extra = pack('<I', part.offset) if part.flags & CONTINUATION else b''
        local = pack('<8B4I3H', 30 + len(extra), 3, 1, 0, part.flags, 0, 3 if part.directory else 0, 0, 0,
                     len(part.data), len(part.data), zlib.crc32(part.data), 0, 0, 0)
        archive += _header_bytes(local + extra, part.name.encode()) + part.data
    return archive + pack('<HH', 0xEA60, 0)


@pytest.fixture
def write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:
    '''Write volumes, listing their members as the 7-Zip engine would, and return the path of the first.'''
    listings: dict[Path, tuple[Member, ...]] = {}

    def entries(_cls: type[ARJ], path: Path, _password: str | None) -> tuple[Member, ...]:
        return listings[path]

    monkeypatch.setattr(ARJ, '_entries', classmethod(entries))

    def write_volumes(*volumes: Sequence[Part], continues: Sequence[bool] = (), file_type: int = 2) -> Path:
        paths = [tmp_path / ('archive.arj' if not index else f'archive.a{index:02d}') for index in range(len(volumes))]
        for index, (path, parts) in enumerate(zip(paths, volumes, strict=True)):
            more = continues[index] if continues else index < len(volumes) - 1
            path.write_bytes(_volume(*parts, continues=more, file_type=file_type))
            listings[path] = tuple(
                Member(name=part.name, size=len(part.data), directory=part.directory) for part in parts if part.listed
            )
        return paths[0]

    return write_volumes


def test_catalog_split_member(write: Callable[..., Path]) -> None:
    first = write(
        (Part(name='a.bin'), Part(name='split.bin', data=b'abc', flags=CONTINUES)),
        (Part(name='split.bin', data=b'de', flags=CONTINUATION, offset=3), Part(name='a.bin', data=b'new')),
    )
    catalog = ARJ._catalog(first, None)
    assert list(catalog) == ['split.bin', 'a.bin']
    assert [(path.name, index) for path, index, _ in catalog['split.bin']] == [('archive.arj', 1), ('archive.a01', 0)]
    assert [(path.name, index) for path, index, _ in catalog['a.bin']] == [('archive.a01', 1)]


@pytest.mark.parametrize(('volumes', 'options', 'message'), [
    pytest.param(((Part(name='a.bin'),),), {'file_type': 0}, 'Invalid ARJ main header', id='main-type'),
    pytest.param(((Part(name='a.bin'), Part(name='b.bin', listed=False)),), {}, 'Unlisted ARJ file header', id='unlisted'),
    pytest.param(((Part(name='a.bin', flags=CONTINUATION),),), {}, 'Invalid ARJ continuation', id='no-previous-part'),
    pytest.param(((Part(name='a.bin', flags=CONTINUES),), (Part(name='b.bin', flags=CONTINUATION, offset=4),)), {},
                 'Invalid ARJ continuation', id='other-name'),
    pytest.param(((Part(name='a.bin', flags=CONTINUES),), (Part(name='a.bin', flags=CONTINUATION, offset=3),)), {},
                 'Invalid ARJ continuation', id='offset'),
    pytest.param(((Part(name='a.bin', flags=CONTINUES),), (Part(name='b.bin'), Part(name='a.bin', flags=CONTINUATION, offset=4))),
                 {}, 'Missing ARJ continuation before', id='not-first'),
    pytest.param(((Part(name='a.bin', flags=CONTINUES), Part(name='b.bin')),), {'continues': (True,)},
                 'Invalid split ARJ member', id='split-not-last'),
    pytest.param(((Part(name='d', flags=CONTINUES, directory=True),),), {'continues': (True,)},
                 'Invalid split ARJ member', id='split-directory'),
    pytest.param(((Part(name='a.bin', flags=CONTINUES),),), {'continues': (False,)}, 'Missing ARJ continuation', id='last-volume'),
    pytest.param(((Part(name='a.bin', flags=CONTINUES),), ()), {'continues': (True, True)}, 'Missing ARJ continuation',
                 id='empty-volume'),
])
def test_catalog_errors(write: Callable[..., Path], volumes: tuple[tuple[Part, ...], ...], options: dict[str, object],
                        message: str) -> None:
    with pytest.raises(OSError, match=message):
        ARJ._catalog(write(*volumes, **options), None)


def test_catalog_missing_file_header(write: Callable[..., Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Members listed by the engine MUST each have a local file header.'''
    first = write((Part(name='a.bin'),))
    monkeypatch.setattr(ARJ, '_entries', classmethod(lambda _cls, _path, _password: (Member(name='a.bin', size=4),) * 2))
    with pytest.raises(OSError, match='Missing ARJ file header'):
        ARJ._catalog(first, None)


def test_header_extended_headers() -> None:
    '''Extended headers MUST be skipped together with their CRC-32.'''
    header = _header_bytes(bytes(30), b'name', extended=pack('<H', 3) + b'ext' + bytes(4))
    source = BytesIO(header + b'next')
    assert _header(source) == bytes(30) + b'name\0\0'
    assert source.read() == b'next'


@pytest.mark.parametrize(('data', 'message'), [
    pytest.param(b'\x60', 'Missing ARJ header', id='short'),
    pytest.param(pack('<HH', 0xEA60, 29), 'Invalid ARJ header size', id='small'),
    pytest.param(pack('<HH', 0xEA60, 2601), 'Invalid ARJ header size', id='large'),
    pytest.param(_header_bytes(bytes(30), b'name')[:-2], 'Missing ARJ extended header', id='no-extended'),
    pytest.param(_header_bytes(bytes(30), b'name')[:-6], 'Invalid ARJ header checksum', id='truncated-crc'),
])
def test_header_errors(data: bytes, message: str) -> None:
    with pytest.raises(OSError, match=message):
        _header(BytesIO(data))


@pytest.mark.parametrize(('first', 'count'), (('archive.a00', 99), ('archive.arj', 100), ('archive.001', 998)))
def test_too_many_volumes(first: str, count: int) -> None:
    '''Volume names MUST end after the last supported extension.'''
    volumes = _volumes(Path('/nonexistent', first))
    names = [next(volumes).name for _ in range(count + 1)]
    assert names[0] == first
    with pytest.raises(OSError, match='Too many ARJ volumes'):
        next(volumes)
