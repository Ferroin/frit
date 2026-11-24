# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CHD content detection by metadata tag.

   Tags are those defined in MAME's src/lib/util/cdrom.h, harddisk.h, and
   avhuff.h: CHT2, CHTR, and CHCD for CDs, CHGD and CHGT for GD-ROMs, `DVD `
   for DVDs, GDDD for hard disks, and AVAV for A/V media.
'''

from typing import TYPE_CHECKING
lazy import hashlib
lazy import zipfile

lazy from io import BytesIO

import pytest

lazy from frit.core.file import open_file
lazy from frit.core.formats.fallback.disc import GenericCHD, GenericCUE
lazy from frit.core.formats.media.cd import AudioCDCHD
lazy from frit.core.rom.optical.chd.cd import CHDCD
lazy from frit.core.rom.optical.chd.content import CHDParentError, open_chd, open_chd_file
lazy from frit.core.rom.optical.chd.dvd import CHDDVD, write_dvd_chd
lazy from frit.core.types.format import FormatMatch, InvalidFormat

lazy from .builder import CHILD_SHA1, LegacyHunk, build_legacy, build_v5_uncompressed, chgd, cht2

pytestmark = pytest.mark.usefixtures('chd_backend')

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import BinaryIO


def chd_with(tag: bytes, data: bytes = b'\0', hunk: int = 0x1000) -> BytesIO:
    return BytesIO(build_legacy(4, hunk_bytes=hunk, hunks=[LegacyHunk(kind=2, data=bytes(hunk), no_crc=True)], metadata=[(tag, data)],
                                compression=0))


def test_dispatch(chd_fixture: Callable[[str], BinaryIO]) -> None:
    assert isinstance(open_chd(chd_fixture('cd')), CHDCD)
    dvd = open_chd(chd_fixture('dvd-zlib'), name='dvd.chd')
    assert isinstance(dvd, CHDDVD)
    assert dvd.name == 'dvd.chd'
    assert isinstance(open_chd(chd_with(*cht2(1, 'MODE1', 1), hunk=0x2640)), CHDCD)

    for tag in (b'CHGD', b'CHGT'):
        gd_rom = open_chd(chd_with(*chgd(1, 'MODE1', 1, tag=tag), hunk=0x2640))
        assert isinstance(gd_rom, CHDCD)
        assert gd_rom.gd_rom


@pytest.mark.parametrize('tag', [b'GDDD', b'AVAV'])
def test_unsupported(tag: bytes) -> None:
    with pytest.raises(NotImplementedError):
        open_chd(chd_with(tag))


def test_unrecognized() -> None:
    with pytest.raises(ValueError, match='Unrecognized'):
        open_chd(chd_with(b'NOPE'))


def test_dvd_parent_lookup(
    chd_fixture: Callable[[str], BinaryIO], tmp_path: Path,
) -> None:
    child = tmp_path / 'child.chd'
    child.write_bytes(chd_fixture('dvd-child').read())
    wrong = tmp_path / 'a-wrong.chd'
    wrong.write_bytes(chd_fixture('dvd-none').read())

    assert GenericCHD.file_match(child) is FormatMatch.INVALID
    with pytest.raises(InvalidFormat, match='requires a parent'):
        GenericCHD(child)
    with open_file(child) as opened, pytest.raises(CHDParentError, match='does not match'):
        open_chd_file(opened, parent_path=wrong)

    directory = tmp_path / 'other'
    directory.mkdir()
    parent = directory / 'renamed.CHD'
    parent.write_bytes(chd_fixture('dvd-parent').read())
    with open_file(child) as opened:
        dvd = open_chd_file(opened, parent_path=parent)
        assert isinstance(dvd, CHDDVD)
        assert hashlib.sha1(dvd.read(), usedforsecurity=False).hexdigest() == CHILD_SHA1

    parent.rename(tmp_path / parent.name)
    assert GenericCHD.file_match(child) is FormatMatch.FULL_MATCH
    rom = GenericCHD(child)
    assert hashlib.sha1(rom['data'].read(), usedforsecurity=False).hexdigest() == CHILD_SHA1


def test_cd_parent_chain_in_archive(tmp_path: Path) -> None:
    hunk_size = 4 * 2448
    frames = (b'\x42' * 2352 + bytes(96)) * 4
    root_sha1 = b'\x11' * 20
    middle_sha1 = b'\x22' * 20
    metadata = [cht2(1, 'AUDIO', 4)]
    root = bytearray(build_v5_uncompressed(hunk_bytes=hunk_size, blocks=[1], data=frames, metadata=metadata))
    root[84:104] = root_sha1
    middle = bytearray(build_v5_uncompressed(hunk_bytes=hunk_size, blocks=[0], data=b'', parent_sha1=root_sha1, metadata=metadata))
    middle[84:104] = middle_sha1
    child = build_v5_uncompressed(hunk_bytes=hunk_size, blocks=[0], data=b'', parent_sha1=middle_sha1, metadata=metadata)
    archive = tmp_path / 'discs.zip'
    with zipfile.ZipFile(archive, 'w') as output:
        output.writestr('set/root.chd', root)
        output.writestr('set/middle.chd', middle)
        output.writestr('set/child.chd', child)

    source = archive / 'set/child.chd'
    assert AudioCDCHD.file_match(source) is FormatMatch.FULL_MATCH
    rom = GenericCHD(source)
    expected = b'\x42' * (4 * 2352)
    assert rom['data'].read() == expected
    cue = tmp_path / 'extracted.cue'
    GenericCUE.convert(rom, cue)
    assert GenericCUE(cue)['data'].read() == expected

    root[104:124] = middle_sha1
    with zipfile.ZipFile(archive, 'w') as output:
        output.writestr('set/root.chd', root)
        output.writestr('set/middle.chd', middle)
        output.writestr('set/child.chd', child)
    with open_file(source) as opened, pytest.raises(CHDParentError, match='cyclic'):
        open_chd_file(opened)


@pytest.mark.parametrize('changed', (False, True))
def test_rom_chd_header_hashes(tmp_path: Path, changed: bool) -> None:
    path = tmp_path / 'disc.chd'
    data = b'ABCD' * 2048
    with path.open('w+b') as output:
        write_dvd_chd(output, BytesIO(data), logical_bytes=len(data), codecs=('zlib',))
    if changed:
        # The combined SHA1 starts at offset 0x54 in CHD v5.
        with path.open('r+b') as output:
            output.seek(0x54)
            first = output.read(1)
            output.seek(0x54)
            output.write(bytes((first[0] ^ 1,)))

    hashes = GenericCHD(path).hashes
    assert hashes['sha256'] == hashes.components['track01']['sha256'] == hashlib.sha256(data).hexdigest()
    assert hashes.container['raw_sha1'].type == 'sha1'
    assert hashes.container['raw_sha1'].value == hashlib.sha1(data, usedforsecurity=False).hexdigest()
    assert hashes.container['raw_sha1'].valid
    assert hashes.container['sha1'].value == path.read_bytes()[0x54:0x68].hex()
    assert hashes.container['sha1'].valid is not changed
