# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the disk address translation of spanned ZIP archives.

   Spanned archives are built as described in sections 4.3 and 8 of the PKWARE APPNOTE
   (https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT): every volume but the last is named .z01, .z02, and
   so on, the first starts with the spanning signature, and the central directory, ZIP64 end record and locator, and
   end record give the disk on which each structure starts, with offsets relative to the start of that disk.
'''

from dataclasses import dataclass
from struct import pack, pack_into, unpack_from
from typing import TYPE_CHECKING
lazy from zipfile import BadZipFile, ZipFile

import pytest

lazy from frit.core.file.container._zip_volumes import open_volumes
lazy from frit.core.file.container.zip import Zip

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

PAYLOAD: Final = bytes(range(256))


@dataclass(frozen=True, slots=True, kw_only=True)
class Layout:
    '''Values written to the end records of a two-disk archive whose central directory starts on disk 1.'''

    zip64: bool = False
    disk: int = 1
    cd_disk: int = 1
    cd_offset: int = 0
    end_disk: int = 1
    end_offset: int = 0
    disks: int = 2
    last_disk: int = 1
    end64_size: int = 44
    second_disk: int = 1
    second_offset: int = 0
    second_extra: bytes | None = None


def _write(tmp_path: Path, layout: Layout = Layout()) -> Path:
    '''Write set.z01 and set.zip. The first member's data cross the boundary, and the second member is on disk 1.

       Offset fields of the layout are added to the correct values.'''
    path = tmp_path / 'set.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('first.bin', PAYLOAD)
        archive.writestr('second.bin', b'second')
    data = path.read_bytes()
    directory = data.index(b'PK\x01\x02')
    end = data.index(b'PK\x05\x06', directory)
    boundary = data.index(b'PK\x03\x04', 4) - 32
    cd = bytearray(data[directory:end])
    # The first local header follows the spanning signature.
    pack_into('<I', cd, 42, 4)
    second = cd.index(b'PK\x01\x02', 4)
    offset, = unpack_from('<I', cd, second + 42)
    pack_into('<I', cd, second + 42, offset - boundary + layout.second_offset)
    if layout.second_extra is None:
        pack_into('<H', cd, second + 34, layout.second_disk)
    else:
        pack_into('<H', cd, second + 34, 0xffff)
        pack_into('<H', cd, second + 30, len(layout.second_extra))
        cd.extend(layout.second_extra)
    cd_offset = directory - boundary + layout.cd_offset
    tail = bytearray()
    if layout.zip64:
        end64 = directory - boundary + len(cd)
        tail.extend(pack('<4sQ2H2I4Q', b'PK\x06\x06', layout.end64_size, 45, 45, layout.last_disk, layout.cd_disk, 2, 2, len(cd),
                         cd_offset))
        tail.extend(pack('<4sIQI', b'PK\x06\x07', layout.end_disk, end64 + layout.end_offset, layout.disks))
    tail.extend(pack('<4s4H2IH', b'PK\x05\x06', layout.disk, layout.cd_disk, 2, 2, len(cd), cd_offset, 0))
    path.with_suffix('.z01').write_bytes(b'PK\x07\x08' + data[:boundary])
    path.write_bytes(data[boundary:directory] + cd + tail)
    return path


@pytest.mark.parametrize('zip64', (False, True))
def test_spanned(tmp_path: Path, zip64: bool) -> None:
    archive = Zip(_write(tmp_path, Layout(zip64=zip64)))
    with archive.open_member('first.bin') as source:
        assert source.read() == PAYLOAD
    with archive.open_member('second.bin') as source:
        assert source.read() == b'second'


@pytest.mark.parametrize(('layout', 'message'), [
    pytest.param(Layout(zip64=True, disks=3), 'Invalid ZIP64 volume count', id='volume-count'),
    pytest.param(Layout(zip64=True, disks=1), 'Invalid ZIP64 volume count', id='one-volume'),
    pytest.param(Layout(zip64=True, end_disk=2), 'Invalid ZIP64 end record disk', id='end-disk'),
    pytest.param(Layout(zip64=True, end_offset=-4), 'Missing ZIP64 end record', id='end-offset'),
    pytest.param(Layout(zip64=True, last_disk=0), 'Invalid ZIP64 end record', id='last-disk'),
    pytest.param(Layout(zip64=True, end64_size=48), 'Invalid ZIP64 end record', id='end64-size'),
    pytest.param(Layout(cd_disk=2), 'Invalid ZIP central directory disk', id='cd-disk'),
    pytest.param(Layout(cd_offset=1), 'Invalid ZIP central directory offset', id='cd-offset'),
    pytest.param(Layout(cd_disk=0), 'Invalid ZIP central directory offset', id='cd-past-disk'),
])
def test_invalid_end_records(tmp_path: Path, layout: Layout, message: str) -> None:
    '''End records MUST be rejected unless every disk and offset they give is consistent.'''
    with pytest.raises(BadZipFile, match=message):
        open_volumes(_write(tmp_path, layout))


def test_zip64_disk_after_other_extra(tmp_path: Path) -> None:
    '''The ZIP64 extra field MUST be found after other extra fields.'''
    extra = pack('<2H', 0x5455, 1) + b'\0' + pack('<2HI', 1, 4, 1)
    archive = Zip(_write(tmp_path, Layout(second_extra=extra)))
    with archive.open_member('second.bin') as source:
        assert source.read() == b'second'


@pytest.mark.parametrize(('layout', 'message'), [
    pytest.param(Layout(second_disk=2), 'Invalid ZIP member disk', id='disk'),
    pytest.param(Layout(second_offset=0x200), 'Invalid ZIP local header offset', id='offset'),
    pytest.param(Layout(second_extra=pack('<2H', 0x5455, 1) + b'\0'), 'Missing ZIP64 member disk', id='no-zip64-extra'),
    pytest.param(Layout(second_extra=pack('<2HI', 1, 2, 1)[:6]), 'Missing ZIP64 member disk', id='short-zip64-extra'),
])
def test_invalid_members(tmp_path: Path, layout: Layout, message: str) -> None:
    '''Each member's disk and local header offset MUST lie within the archive.'''
    with pytest.raises(BadZipFile, match=message):
        Zip(_write(tmp_path, layout))


def test_no_end_record(tmp_path: Path) -> None:
    '''Signatures whose comment length does not reach the end of the file MUST NOT be taken as end records.'''
    path = tmp_path / 'data.zip'
    path.write_bytes(b'PK\x05\x06' + bytes(30))
    assert open_volumes(path) is None
