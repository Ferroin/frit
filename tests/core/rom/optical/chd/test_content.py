# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for CHD content detection by metadata tag.

   Tags are those defined in MAME's src/lib/util/chd.h: CHT2, CHTR, and CHCD for CDs, CHGD and CHGT for GD-ROMs, `DVD `
   for DVDs, GDDD for hard disks, and AVAV for A/V media.
'''

from typing import TYPE_CHECKING
lazy import gc
lazy import hashlib
lazy import zipfile
lazy import zlib

lazy from dataclasses import replace
lazy from io import BytesIO

import pytest

from frit.core.rom.base import ROMMedia
from frit.core.rom.magnetic.base import MagneticMedia
from frit.core.rom.optical.base import OpticalMedia
from frit.core.rom.optical.chd.file import CHDLogicalFile
from frit.core.rom.optical.chd.hard_disk import CHDHardDisk
from frit.core.rom.optical.chd.laserdisc import CHDLaserdisc
lazy from frit.core.file import open_file
lazy from frit.core.formats.fallback.disc import GenericCHD, GenericCUE
lazy from frit.core.formats.media.cd import AudioCDCHD
lazy from frit.core.rom import hash as hash_module
lazy from frit.core.rom.base import ROMTuning
lazy from frit.core.rom.hash import select_hashes
lazy from frit.core.rom.optical.chd import cd as chd_cd_module, file as chd_file_module
lazy from frit.core.rom.optical.chd.cd import CHDCD
lazy from frit.core.rom.optical.chd.content import CHDParentError, open_chd, open_chd_file
lazy from frit.core.rom.optical.chd.dvd import CHDDVD, write_dvd_chd
lazy from frit.core.rom.optical.chd.file import CHDFile, CHDTuning, MetadataEntry, write_chd
lazy from frit.core.threads import get_max_threads, set_max_threads
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.helpers import wait_for_new_timestamp

lazy from .builder import CHILD_SHA1, LegacyHunk, build_legacy, build_v5_uncompressed, chgd, cht2

pytestmark = pytest.mark.usefixtures('chd_backend')

if TYPE_CHECKING:
    from collections.abc import Callable, Collection
    from concurrent.futures import Future, ThreadPoolExecutor
    from pathlib import Path
    from typing import BinaryIO

    from frit.core.file import FileObjectInfo
    from frit.core.rom.hash import FullHash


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


@pytest.mark.parametrize('tag, data, message', (
    (b'GDDD', b'', 'geometry'),
    (b'GDDD', b'CYLS:1,HEADS:1,SECS:1,BPS:512', 'does not match'),
    (b'GDDD', b'CYLS:1,HEADS:0,SECS:8,BPS:512', 'does not match'),
    (b'AVAV', b'', 'A/V metadata'),
    (b'AVAV', b'FPS:30.000000 WIDTH:64 HEIGHT:0 INTERLACED:0 CHANNELS:2 SAMPLERATE:48000', 'A/V metadata'),
    (b'AVAV', b'FPS:0.000000 WIDTH:64 HEIGHT:32 INTERLACED:0 CHANNELS:2 SAMPLERATE:48000', 'A/V metadata'),
))
def test_invalid_metadata(tag: bytes, data: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        open_chd(chd_with(tag, data))


def test_content_views_require_metadata() -> None:
    raw = CHDFile(chd_with(b'NOPE'))
    with pytest.raises(ValueError, match='does not contain hard disk metadata'):
        CHDHardDisk(raw)
    with pytest.raises(ValueError, match='does not contain A/V metadata'):
        CHDLaserdisc(raw)


def test_legacy_hard_disk_geometry() -> None:
    view = open_chd(chd_with(b'GDDD', b'CYLS:1,HEADS:2,SECS:4,BPS:512'))
    assert isinstance(view, CHDHardDisk)
    assert view.geometry == (1, 2, 4, 512)
    assert view.read() == bytes(4096)


def test_unrecognized() -> None:
    view = open_chd(chd_with(b'NOPE'))
    assert type(view) is CHDLogicalFile
    assert view.read() == bytes(4096)


@pytest.mark.parametrize('fixture, view_type, media, size', (
    ('raw', CHDLogicalFile, ROMMedia.UNKNOWN, 1025),
    ('hard-disk', CHDHardDisk, MagneticMedia.HARD_DISK, 2048),
    ('laserdisc', CHDLaserdisc, OpticalMedia.LASERDISC, 31524),
))
def test_extra_content(
    chd_fixture: Callable[[str], BinaryIO], tmp_path: Path, fixture: str, view_type: type[CHDLogicalFile],
    media: ROMMedia | MagneticMedia | OpticalMedia, size: int,
) -> None:
    encoded = chd_fixture(fixture).read()
    path = tmp_path / 'image.chd'
    path.write_bytes(encoded)

    with open_file(path) as opened:
        view = open_chd_file(opened)
        assert type(view) is view_type
        if isinstance(view, CHDHardDisk):
            assert view.geometry == (1, 1, 4, 512)

    assert GenericCHD.file_match(path) is FormatMatch.FULL_MATCH
    rom = GenericCHD(path)
    assert rom.media is media
    assert set(rom) == {'data', 'raw'}
    assert not rom.disc_regions
    assert rom['raw'].read() == encoded
    assert rom.size == size
    # chdman records the SHA-1 of the logical bytes at this offset in a v5 header.
    digest = encoded[64:84].hex()
    assert hashlib.sha1(rom['data'].read(), usedforsecurity=False).hexdigest() == digest
    assert rom.hashes.container['raw_sha1'].value == digest
    with pytest.raises(InvalidFormat, match='requires a CD, GD-ROM, or DVD-style CHD'):
        GenericCUE.convert(rom, tmp_path / 'image.cue')


@pytest.mark.parametrize('version', (3, 4))
def test_legacy_laserdisc(chd_fixture: Callable[[str], BinaryIO], version: int) -> None:
    source = chd_fixture('laserdisc')
    chd = CHDFile(source)
    entry = chd.hunk_map[0]
    decoded = chd.read_hunk(0)
    source.seek(entry.offset)
    compressed = source.read(entry.length)
    legacy = build_legacy(
        version, hunk_bytes=chd.header.hunk_bytes, compression=3,
        hunks=(LegacyHunk(kind=1, data=compressed, crc=zlib.crc32(decoded)),),
        metadata=tuple((item.tag, item.data) for item in chd.metadata),
    )
    view = open_chd(BytesIO(legacy))
    assert isinstance(view, CHDLaserdisc)
    assert view.read() == decoded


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

    # Only the modification time of the directory shows the parent added to it.
    wait_for_new_timestamp(tmp_path)
    parent.rename(tmp_path / parent.name)
    assert GenericCHD.file_match(child) is FormatMatch.FULL_MATCH
    rom = GenericCHD(child)
    assert hashlib.sha1(rom['data'].read(), usedforsecurity=False).hexdigest() == CHILD_SHA1


def test_parent_handle_lifetime(chd_fixture: Callable[[str], BinaryIO], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from frit.core.rom.optical.chd import content

    parent = tmp_path / 'parent.chd'
    child = tmp_path / 'child.chd'
    parent.write_bytes(chd_fixture('dvd-parent').read())
    child.write_bytes(chd_fixture('dvd-child').read())
    parents: list[FileObjectInfo] = []

    def record(path: Path, *, skip_container_formats: Collection[str]) -> FileObjectInfo:
        handle = open_file(path, skip_container_formats=skip_container_formats)
        parents.append(handle)
        return handle

    monkeypatch.setattr(content, 'open_file', record)
    with open_file(child) as opened:
        view = open_chd_file(opened, parent_path=parent)
        assert [handle.closed for handle in parents] == [False]
        assert isinstance(view, CHDDVD)
        assert hashlib.sha1(view.read(), usedforsecurity=False).hexdigest() == CHILD_SHA1
        del view
        gc.collect()
        assert parents[-1].closed
        assert not opened.closed

        def fail(*_args: object) -> None:
            raise ValueError('bad content')

        monkeypatch.setattr(content, '_content_view', fail)
        with pytest.raises(ValueError, match='bad content'):
            open_chd_file(opened, parent_path=parent)
        assert parents[-1].closed
        assert not opened.closed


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
    # The rewritten archive keeps its size, so only its modification time shows the change.
    wait_for_new_timestamp(archive)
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


@pytest.mark.parametrize('first_access', ('whole', 'components', 'precomputed'))
def test_single_track_cd_hashes_computed_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first_access: str) -> None:
    '''A lone track that is the whole disc MUST report the whole-disc digests instead of computing its own.'''
    frame_size = 2448
    frames = [bytes((i,)) * 2352 + bytes(96) for i in range(4)]
    tag, data = cht2(1, 'AUDIO', 4)
    path = tmp_path / 'track.chd'
    with path.open('w+b') as output:
        raw = b''.join(frames)
        write_chd(output, BytesIO(raw), logical_bytes=len(raw), hunk_bytes=frame_size * 4, unit_bytes=frame_size,
                  codecs=('zlib',), metadata=(MetadataEntry(tag=tag, flags=1, data=data),))

    hashes = GenericCHD(path).hashes
    fed: list[int] = []
    update = hash_module._update_hashes

    def record(stream: BinaryIO, digests: Collection[FullHash], *, size: int | None) -> None:
        fed.append(len(digests))
        update(stream, digests, size=size)

    monkeypatch.setattr(hash_module, '_update_hashes', record)
    expected = hashlib.sha256(b''.join(frame[:2352] for frame in frames)).hexdigest()
    with select_hashes(('sha256', 'md5')):
        if first_access == 'components':
            assert hashes.components['track01']['sha256'] == expected
        elif first_access == 'precomputed':
            with select_hashes(('sha256',)):
                assert hashes['sha256'] == expected
        assert hashes['sha256'] == expected
        assert hashes.components['track01'] == {'md5': hashes['md5'], 'sha256': expected}
    assert fed == ([1, 1] if first_access == 'precomputed' else [2])


@pytest.mark.parametrize('first_access', ('whole', 'components', 'container'))
def test_cd_hashes_share_logical_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first_access: str, chd_backend: str,
) -> None:
    '''Whole, track, and recorded CHD digests MUST share a pass through the logical data.'''
    frame_size = 2448
    hunk_size = frame_size * 4
    frames = [(bytes((i, 255 - i)) * 1176) + bytes((i,)) * 96 for i in range(12)]
    raw = b''.join(frames)
    metadata = tuple(
        MetadataEntry(tag=tag, flags=1, data=data)
        for tag, data in (cht2(1, 'AUDIO', 3), cht2(2, 'AUDIO', 5))
    )
    path = tmp_path / 'tracks.chd'
    with path.open('w+b') as output:
        write_chd(output, BytesIO(raw), logical_bytes=len(raw), hunk_bytes=hunk_size, unit_bytes=frame_size,
                  codecs=('zlib',), metadata=metadata)

    reads = []
    read_range = CHDFile._read_range
    submit = chd_file_module.ThreadPoolExecutor.submit
    extract_frames = chd_cd_module.extract_frames
    submitted: list[int] = []
    submissions_at_extraction = []

    def record(chd: CHDFile, offset: int, size: int, *, partial: bool) -> bytes:
        reads.append((offset, size, partial))
        return read_range(chd, offset, size, partial=partial)

    def record_submit(
        executor: ThreadPoolExecutor, run: Callable[..., bytes], load: Callable[[int], bytes], offset: int,
    ) -> Future[bytes]:
        submitted.append(offset)
        return submit(executor, run, load, offset)

    def record_extraction(data: bytes, *, frame_size: int, offset: int, size: int) -> bytes:
        submissions_at_extraction.append(tuple(submitted))
        return extract_frames(data, frame_size=frame_size, offset=offset, size=size)

    monkeypatch.setattr(CHDFile, '_read_range', record)
    tuning = ROMTuning(chd=CHDTuning(hash_window_bytes=hunk_size))
    monkeypatch.setattr(GenericCHD, 'META', replace(GenericCHD.META, tuning=tuning))
    hashes = GenericCHD(path).hashes
    monkeypatch.setattr(chd_file_module.ThreadPoolExecutor, 'submit', record_submit)
    monkeypatch.setattr(chd_cd_module, 'extract_frames', record_extraction)
    first = b''.join(bytes((255 - i, i)) * 1176 for i in range(3))
    second = b''.join(bytes((255 - i, i)) * 1176 for i in range(4, 9))
    previous_threads = get_max_threads()
    set_max_threads(2)
    try:
        with select_hashes(('sha256',)):
            if first_access == 'components':
                assert hashes.components['track01']['sha256'] == hashlib.sha256(first).hexdigest()
            elif first_access == 'container':
                assert hashes.container['raw_sha1'].valid
            info = hashes.info
            assert info['sha256'] == hashlib.sha256(first + second).hexdigest()
            assert hashes.components == {
                'track01': {'sha256': hashlib.sha256(first).hexdigest()},
                'track02': {'sha256': hashlib.sha256(second).hexdigest()},
            }
            assert hashes.container['raw_sha1'].value == hashlib.sha1(raw, usedforsecurity=False).hexdigest()
            assert all(checksum.valid for checksum in hashes.container.values())
    finally:
        set_max_threads(previous_threads)
    assert submissions_at_extraction[0] == (() if chd_backend == 'python' else (hunk_size,))
    assert reads == [(offset, hunk_size, False) for offset in range(0, len(raw), hunk_size)]


def test_open_chd_content_parent_error_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Cover finalize failure, unreadable explicit parent, cyclic explicit parent, missing parent digest, and bad sibling CHD.'''
    from io import BytesIO

    import frit.core.rom.optical.chd.content as content_mod

    from frit.core.file import open_file
    from frit.core.rom.optical.chd.file import CHDFile, CHDHeader

    parent_path = tmp_path / 'parent.chd'
    with parent_path.open('wb') as out:
        write_dvd_chd(out, BytesIO(bytes(2048)), logical_bytes=2048, hunk_bytes=2048)

    # Build a child CHD v5 whose parent_sha1 is parent_path's sha1.
    with parent_path.open('rb') as pf:
        parent_sha1 = CHDFile(pf).header.sha1
    assert parent_sha1 is not None
    child_bytes = bytearray(parent_path.read_bytes())
    child_bytes[104:124] = parent_sha1
    child_path = tmp_path / 'child.chd'
    child_path.write_bytes(child_bytes)

    # 1. Explicit parent_path that cannot be opened as a CHD.
    bad_parent = tmp_path / 'bad.chd'
    bad_parent.write_bytes(b'not a chd')
    with open_file(child_path) as fobj, pytest.raises(CHDParentError, match='Cannot open CHD parent'):
        open_chd_file(fobj, parent_path=bad_parent)

    # 2. Explicit parent_path that is cyclic (self-parent).
    self_child = tmp_path / 'self.chd'
    self_child.write_bytes(child_bytes)
    with open_file(self_child) as fobj, pytest.raises(CHDParentError, match='cyclic'):
        open_chd_file(fobj, parent_path=self_child)

    # 3. Sibling invalid .chd is skipped during parent search (parent.chd is still found).
    with open_file(child_path) as fobj:
        view = open_chd_file(fobj)
        assert view.chd._parent is not None

    # 4. finalize() failure closes owned ExitStack and re-raises.
    def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError('finalize failed')

    monkeypatch.setattr(content_mod, 'finalize', _boom)
    with open_file(child_path) as fobj, pytest.raises(RuntimeError, match='finalize failed'):
        open_chd_file(fobj, parent_path=parent_path)
    monkeypatch.undo()

    # 5. Header with has_parent=True and no parent digest.
    monkeypatch.setattr(CHDHeader, 'has_parent', property(lambda _self: True))
    with open_file(parent_path) as fobj, pytest.raises(CHDParentError, match='no parent digest'):
        open_chd_file(fobj)
