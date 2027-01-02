# Copyright (c) 2026-2027 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for QCOW2 images based on QEMU's on-disk format specification.'''

import random
import struct
import zlib

from collections import Counter
from compression.zstd import compress as zstd_compress
lazy from gzip import compress as gzip_compress
lazy from io import BytesIO
lazy from pathlib import Path
lazy from unittest.mock import Mock
lazy from zipfile import ZipFile

import pytest

from frit.core.formats.ibm import pc
from frit.core.formats.ibm.pc import QCOW2, RawHardDisk
from frit.core.rom.base import ROMFile
from frit.core.rom.header.exceptions import BadHeader
from frit.core.types.format import FormatMatch
lazy from tests.upstream_ids import check_ids


def _qcow2(
    version: int = 3, *, encryption: int = 0, compression: str | None = None, backing: bytes = b'',
) -> tuple[bytearray, bytes]:
    cluster = 512
    payload = bytes(range(256)) * 2
    image = bytearray(cluster * 6)
    header_size = (112 if compression == 'zstd' else 104) if version == 3 else 72
    backing_offset = header_size + 16 if backing else 0
    struct.pack_into(
        '>4sIQIIQIIQQIIQ', image, 0,
        b'QFI\xfb', version, backing_offset, len(backing), 9, 3 * cluster,
        encryption, 1, cluster, cluster * 2, 1, 0, 0,
    )
    if version == 3:
        struct.pack_into('>QQQII', image, 72, 0, 0, 0, 4, header_size)
    if backing:
        struct.pack_into('>II3s', image, header_size, 0xe2792aca, 3, b'raw')
        image[backing_offset:backing_offset + len(backing)] = backing
    struct.pack_into('>Q', image, cluster, (1 << 63) | cluster * 3)
    struct.pack_into('>Q', image, cluster * 2, cluster * 5)
    for index in range(6):
        struct.pack_into('>H', image, cluster * 5 + index * 2, 1)
    if compression is not None:
        if compression == 'zstd':
            struct.pack_into('>Q', image, 72, 8)
            image[104] = 1
            encoded = zstd_compress(payload)
        else:
            encoder = zlib.compressobj(wbits=-15)
            encoded = encoder.compress(payload) + encoder.flush()
        assert len(encoded) <= cluster
        image[cluster * 4:cluster * 4 + len(encoded)] = encoded
        descriptor = (1 << 62) | cluster * 4
    else:
        image[cluster * 4:cluster * 5] = payload
        descriptor = (1 << 63) | cluster * 4
    struct.pack_into('>QQ', image, cluster * 3, descriptor, int(version == 3))
    return image, payload


@pytest.mark.parametrize(('version', 'compression'), ((2, None), (3, 'deflate'), (3, 'zstd')))
def test_qcow2_active_guest_disk(tmp_path: Path, version: int, compression: str | None) -> None:
    path = tmp_path / 'disk.qcow2'
    image, data = _qcow2(version, compression=compression)
    path.write_bytes(image)
    assert QCOW2.file_match(path) is FormatMatch.FULL_MATCH
    assert QCOW2.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH
    rom = QCOW2(path)
    assert rom.headers['QCOW2 header']['Version'].value == version
    assert rom.info['virtual_size'] == 1536
    assert rom['disk'].read(500) == data[:500]
    assert rom['disk'].read(24) == data[500:] + bytes(12)
    assert rom['disk'].read() == bytes(1012)


@pytest.mark.parametrize('encryption', (1, 2))
def test_qcow2_encrypted_is_detected_and_rejected_for_payload_access(tmp_path: Path, encryption: int) -> None:
    path = tmp_path / 'encrypted.qcow2'
    image, _ = _qcow2(encryption=encryption)
    path.write_bytes(image)
    assert QCOW2.file_match(path) is FormatMatch.FULL_MATCH
    with pytest.raises(BadHeader, match='Encrypted QCOW2'):
        QCOW2(path)


def test_qcow2_zero_cluster_and_raw_backing(tmp_path: Path) -> None:
    path = tmp_path / 'overlay.qcow2'
    image, data = _qcow2(backing=b'base.raw')
    path.write_bytes(image)
    (tmp_path / 'base.raw').write_bytes(b'B' * 1100)
    rom = QCOW2(path)
    assert rom['disk'].read() == data + bytes(512) + b'B' * 76 + bytes(436)


def test_qcow2_archive_references(tmp_path: Path) -> None:
    '''An image in an archive MUST only find the backing files in it, unlike a data file given by the caller.'''
    host = tmp_path / 'base.raw'
    host.write_bytes(b'H' * 1100)

    for number, (backing, usable) in enumerate(((str(host), False), ('../base.raw', True))):
        path = tmp_path / f'{number}.zip'
        with ZipFile(path, 'w') as archive:
            archive.writestr('overlay.qcow2', _qcow2(backing=backing.encode())[0])
            archive.writestr('base.raw', b'B' * 1100)

        if usable:
            assert QCOW2(path)['disk'].read()[1024:1100] == b'B' * 76
        else:
            with pytest.raises(BadHeader):
                QCOW2(path)

    assert pc._referenced_path(tmp_path / '0.zip' / 'overlay.qcow2', host, skip_container_formats=frozenset()) == host


def test_qcow2_references_skipped_formats(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The files that an image refers to MUST be looked up without the container formats that are skipped.'''
    join = Mock(wraps=pc.join_sibling)
    monkeypatch.setattr(pc, 'join_sibling', join)
    path = tmp_path / 'overlay.qcow2'
    path.write_bytes(_qcow2(backing=b'base.raw')[0])
    (tmp_path / 'base.raw').write_bytes(b'B' * 1100)
    QCOW2(path, skip_container_formats=('7z',))
    join.assert_called_once_with(tmp_path, 'base.raw', frozenset({'7z'}))


def test_qcow2_bad_table_geometry(tmp_path: Path) -> None:
    path = tmp_path / 'bad.qcow2'
    image, _ = _qcow2()
    struct.pack_into('>Q', image, 40, 513)
    path.write_bytes(image)
    assert QCOW2.file_match(path) is FormatMatch.BAD_STRUCTURE


def test_qcow2_external_data_at_offset_zero(tmp_path: Path) -> None:
    path = tmp_path / 'external.qcow2'
    external = tmp_path / 'external.raw'
    image, payload = _qcow2()
    struct.pack_into('>Q', image, 72, 4)
    struct.pack_into('>Q', image, 3 * 512, 1 << 63)
    external.write_bytes(payload)
    path.write_bytes(image)
    assert QCOW2.file_match(path) is FormatMatch.FULL_MATCH
    with pytest.raises(BadHeader, match='external data file is required'):
        QCOW2(path)
    assert QCOW2(path, data_file=external)['disk'].read() == payload + bytes(1024)

    name = b'external.raw'
    struct.pack_into('>II', image, 104, 0x44415441, len(name))
    image[112:112 + len(name)] = name
    named = tmp_path / 'named-external.qcow2'
    named.write_bytes(image)
    rom = QCOW2(named)
    assert rom['disk'].read() == payload + bytes(1024)
    assert rom.secondary_paths == (external,)
    override = tmp_path / 'override.raw'
    override.write_bytes(b'O' * len(payload))
    rom = QCOW2(named, data_file=override)
    assert rom['disk'].read(512) == b'O' * 512
    assert rom.secondary_paths == (override,)
    assert rom.unmovable_paths == set()

    # Only the name in the image matters, not the path given by the caller.
    name = external.as_posix().encode()
    struct.pack_into('>II', image, 104, 0x44415441, len(name))
    image[112:112 + len(name)] = name
    named = tmp_path / 'absolute-external.qcow2'
    named.write_bytes(image)
    assert QCOW2(named).unmovable_paths == {external}
    assert QCOW2(named, data_file=override).unmovable_paths == set()


def test_qcow2_extended_l2_subclusters(tmp_path: Path) -> None:
    path = tmp_path / 'extended.qcow2'
    cluster = 1 << 14
    image = bytearray(cluster * 5)
    struct.pack_into(
        '>4sIQIIQIIQQIIQ', image, 0, b'QFI\xfb', 3, 0, 0, 14, cluster, 0,
        1, cluster, cluster * 2, 1, 0, 0,
    )
    struct.pack_into('>QQQII', image, 72, 16, 0, 0, 4, 104)
    struct.pack_into('>Q', image, cluster, cluster * 3)
    descriptor = (1 << 63) | cluster * 4
    struct.pack_into('>QQ', image, cluster * 3, descriptor, (1 << 33) | 1)
    image[cluster * 4:cluster * 5] = b'Q' * cluster
    path.write_bytes(image)
    assert QCOW2(path)['disk'].read() == b'Q' * 512 + bytes(cluster - 512)

    struct.pack_into('>Q', image, cluster * 3 + 8, (1 << 32) | 1)
    invalid = tmp_path / 'invalid-subcluster.qcow2'
    invalid.write_bytes(image)
    with pytest.raises(ValueError, match='subcluster allocation'):
        QCOW2(invalid)['disk'].read(1)


def test_qcow2_backing_chain_and_cycle(tmp_path: Path) -> None:
    path = tmp_path / 'child.qcow2'
    parent = tmp_path / 'parent.qcow2'
    image, _ = _qcow2(backing=b'parent.qcow2')
    struct.pack_into('>II5s', image, 104, 0xe2792aca, 5, b'qcow2')
    struct.pack_into('>Q', image, 3 * 512, 0)
    path.write_bytes(image)
    parent_image, payload = _qcow2(backing=b'grandparent.raw')
    parent.write_bytes(parent_image)
    grandparent = tmp_path / 'grandparent.raw'
    grandparent.write_bytes(b'G' * 1536)
    rom = QCOW2(path)
    assert rom['disk'].read(512) == payload
    assert rom.secondary_paths == (parent, grandparent)
    assert rom.info['paths'] == {
        'primary_path': path, 'secondary_paths': (Path(parent.name), Path(grandparent.name)), 'auxiliary_paths': (),
    }

    for name, backing in (('first.qcow2', b'second.qcow2'), ('second.qcow2', b'first.qcow2')):
        image, _ = _qcow2(backing=backing)
        struct.pack_into('>II5s', image, 104, 0xe2792aca, 5, b'qcow2')
        (tmp_path / name).write_bytes(image)
    with pytest.raises(BadHeader, match='cyclic'):
        QCOW2(tmp_path / 'first.qcow2')


def test_qcow2_unmovable_paths(tmp_path: Path) -> None:
    '''Only the files that an image of the chain gives by an absolute path MUST be marked.'''
    child, parent, base = (tmp_path / name for name in ('child.qcow2', 'parent.qcow2', 'base.raw'))
    base.write_bytes(b'G' * 1536)
    image, _ = _qcow2(backing=b'parent.qcow2')
    struct.pack_into('>II5s', image, 104, 0xe2792aca, 5, b'qcow2')
    child.write_bytes(image)
    parent.write_bytes(_qcow2(backing=base.as_posix().encode())[0])

    assert (QCOW2(child).secondary_paths, QCOW2(child).unmovable_paths) == ((parent, base), {base})
    assert QCOW2(parent).unmovable_paths == {base}


def test_raw_qcow2_round_trip_and_sparse_output(tmp_path: Path) -> None:
    raw = tmp_path / 'source.raw'
    qcow = tmp_path / 'image.qcow2'
    output = tmp_path / 'output.img'
    data = b'A' * 512 + bytes(16 * 65536 - 512) + b'B' * 512
    raw.write_bytes(data)

    source_disk = RawHardDisk(raw)
    source_disk['disk'].seek(128)
    assert QCOW2.convert(source_disk, qcow) is None
    assert source_disk['disk'].tell() == 128
    assert qcow.stat().st_size < raw.stat().st_size

    converted = QCOW2(qcow)
    assert converted['disk'].read() == data
    assert RawHardDisk.convert(converted, output) is None
    assert converted['disk'].tell() == len(data)
    assert output.read_bytes() == data

    with pytest.raises(FileExistsError):
        RawHardDisk.convert(converted, output)
    assert output.read_bytes() == data


def test_qcow2_conversion_writes_empty_data_clusters_as_sparse(tmp_path: Path) -> None:
    raw = tmp_path / 'zero.raw'
    target = tmp_path / 'zero.qcow2'
    raw.write_bytes(bytes(1024))
    assert QCOW2.convert(RawHardDisk(raw), target) is None
    assert QCOW2(target)['disk'].read() == bytes(1024)


@pytest.mark.parametrize(('offset', 'replacement', 'reason'), (
    (0, b'XXXX', 'signature'),
    (96, (7).to_bytes(4, 'big'), 'refcount order'),
    (16, bytes(4), 'backing file name extent'),
    (120, b'\0', 'file name'),
    (108, (600).to_bytes(4, 'big'), 'header extension extent'),
    (72, (16).to_bytes(8, 'big'), 'allocation table geometry'),
))
def test_qcow2_invalid_header_fields(offset: int, replacement: bytes, reason: str) -> None:
    image, _ = _qcow2(backing=b'base.raw')
    image[offset:offset + len(replacement)] = replacement
    with pytest.raises(ValueError, match=reason):
        pc.read_qcow2(BytesIO(image))


def test_qcow2_unknown_extension_is_ignored() -> None:
    image, _ = _qcow2(backing=b'base.raw')
    struct.pack_into('>I', image, 104, 0x12345678)
    layout = pc.read_qcow2(BytesIO(image))
    assert layout.backing_name == 'base.raw'
    assert layout.backing_format is None


@pytest.mark.parametrize(('version', 'field', 'descriptor', 'reason'), (
    (3, 512, 3, 'L2 table offset'),
    (3, 1536, 2050, 'data cluster offset'),
    (2, 1536, 1, 'zero descriptor'),
    (3, 1536, 1 << 62, 'compressed QCOW2 cluster offset'),
))
def test_qcow2_invalid_cluster_descriptors(tmp_path: Path, version: int, field: int, descriptor: int, reason: str) -> None:
    image, _ = _qcow2(version)
    struct.pack_into('>Q', image, field, descriptor)
    path = tmp_path / 'descriptor.qcow2'
    path.write_bytes(image)
    with pytest.raises(ValueError, match=reason):
        QCOW2(path)['disk'].read(1)


@pytest.mark.parametrize('valid_deflate', (False, True))
def test_qcow2_invalid_deflate_data(tmp_path: Path, valid_deflate: bool) -> None:
    image, _ = _qcow2(compression='deflate')
    encoder = zlib.compressobj(wbits=-15)
    data = encoder.compress(b'A') + encoder.flush() if valid_deflate else b'\xff' * 8
    image[2048:2560] = data.ljust(512, b'\0')
    path = tmp_path / 'invalid.qcow2'
    path.write_bytes(image)
    reason = 'expanded QCOW2 cluster size' if valid_deflate else 'Invalid compressed QCOW2 cluster$'
    with pytest.raises(ValueError, match=reason):
        QCOW2(path)['disk'].read(1)


@pytest.mark.parametrize(('descriptor', 'reason'), (
    ((1 << 62) | 2048, 'cannot be compressed'),
    ((1 << 63) | 512, 'external data offset'),
))
def test_qcow2_inconsistent_external_data(tmp_path: Path, descriptor: int, reason: str) -> None:
    image, _ = _qcow2()
    struct.pack_into('>Q', image, 72, 4)
    struct.pack_into('>II8s', image, 104, 0x44415441, 8, b'data.raw')
    struct.pack_into('>Q', image, 1536, descriptor)
    (tmp_path / 'data.raw').write_bytes(bytes(1536))
    path = tmp_path / 'external.qcow2'
    path.write_bytes(image)
    with pytest.raises(ValueError, match=reason):
        QCOW2(path)['disk'].read(1)


@pytest.mark.parametrize(('encryption', 'incompatible', 'reason'), (
    (1, 0, 'Encrypted'),
    (0, 1, 'incompatible features'),
    (0, 8, 'compression type'),
))
def test_qcow2_payload_opener_checks_layout(tmp_path: Path, encryption: int, incompatible: int, reason: str) -> None:
    image, _ = _qcow2(encryption=encryption)
    struct.pack_into('>Q', image, 72, incompatible)
    source = BytesIO(image)
    with pytest.raises(ValueError, match=reason):
        pc.open_qcow2(source, pc.read_qcow2(source), tmp_path / 'image.qcow2', references=[])


def test_qcow2_unknown_backing_type(tmp_path: Path) -> None:
    image, _ = _qcow2(backing=b'base.raw')
    image[112:115] = b'xyz'
    (tmp_path / 'base.raw').write_bytes(b'B' * 512)
    path = tmp_path / 'unknown-backing.qcow2'
    path.write_bytes(image)
    with pytest.raises(BadHeader, match='Unsupported QCOW backing format'):
        QCOW2(path)


@pytest.mark.parametrize('raw_external', (False, True))
def test_qcow2_external_zero_offset_requires_copied_bit(tmp_path: Path, raw_external: bool) -> None:
    image, data = _qcow2()
    struct.pack_into('>Q', image, 72, 4)
    struct.pack_into('>Q', image, 88, 2 if raw_external else 0)
    external = tmp_path / 'data.raw'
    external.write_bytes(data + bytes(1024))
    for allocated in (False, True):
        struct.pack_into('>Q', image, 1536, (1 << 63) if allocated else 0)
        metadata = tmp_path / f'disk-{allocated}.qcow2'
        metadata.write_bytes(image)
        rom = QCOW2(metadata, data_file=external)
        assert rom['disk'].read(512) == (data if allocated else bytes(512))
        assert rom.secondary_paths == (external,)


def test_qcow2_external_data_rejects_internal_snapshots(tmp_path: Path) -> None:
    image, _ = _qcow2()
    struct.pack_into('>IQ', image, 60, 1, 2560)
    struct.pack_into('>Q', image, 72, 4)
    path = tmp_path / 'external-snapshot.qcow2'
    path.write_bytes(image)
    with pytest.raises(BadHeader, match='cannot have internal snapshots'):
        QCOW2(path)


def test_qcow2_external_file_honors_excluded_container_formats(tmp_path: Path) -> None:
    image, _ = _qcow2()
    struct.pack_into('>Q', image, 72, 4)
    struct.pack_into('>Q', image, 1536, 1 << 63)
    path = tmp_path / 'disk.qcow2'
    path.write_bytes(image)
    external = tmp_path / 'external.raw.gz'
    data = b'X' * 512
    encoded = gzip_compress(data, compresslevel=0, mtime=0)
    external.write_bytes(encoded)
    assert QCOW2(path, data_file=external)['disk'].read(512) == data
    assert QCOW2(path, data_file=external, skip_container_formats={'gzip'})['disk'].read(512) == encoded[:512]


def test_qcow2_backing_chain_honors_excluded_container_formats(tmp_path: Path) -> None:
    path = tmp_path / 'disk.qcow2'
    image, _ = _qcow2(backing=b'parent.qcow2')
    struct.pack_into('>II5s', image, 104, 0xe2792aca, 5, b'qcow2')
    struct.pack_into('>Q', image, 512, 0)
    path.write_bytes(image)
    parent, _ = _qcow2(backing=b'base.raw.gz')
    struct.pack_into('>Q', parent, 512, 0)
    (tmp_path / 'parent.qcow2').write_bytes(parent)
    data = b'B' * 1536
    encoded = gzip_compress(data, compresslevel=0, mtime=0)
    (tmp_path / 'base.raw.gz').write_bytes(encoded)
    assert QCOW2(path)['disk'].read() == data
    assert QCOW2(path, skip_container_formats={'gzip'})['disk'].read() == encoded[:1536]


@pytest.mark.parametrize('compression', (None, 'deflate', 'zstd'))
@pytest.mark.parametrize('backing', (b'', b'base.raw'))
def test_qcow2_libretro_id(tmp_path: Path, compression: str | None, backing: bytes) -> None:
    '''The libretro ID MUST be the CRC32 of the file, as RetroArch does not list `.qcow2` in extension_to_file_type().'''
    path = tmp_path / 'disk.qcow2'
    image, _ = _qcow2(compression=compression, backing=backing)
    path.write_bytes(image)
    (tmp_path / 'base.raw').write_bytes(b'B' * 1536)
    check_ids(QCOW2(path), bytes(image))


def _guest_disk(cluster: int) -> bytes:
    '''A disk with zero, compressible, and incompressible clusters, and a partial one at the end.'''
    noise = random.Random(1)
    parts = [bytes(cluster), noise.randbytes(cluster), b'text' * (cluster // 4)]
    parts += [noise.randbytes(cluster // 4) + bytes(cluster - cluster // 4) for _ in range(12)]
    parts += [noise.randbytes(cluster), noise.randbytes(cluster // 2).ljust(cluster, b'x'), b'end!' * 128]
    return b''.join(parts)


@pytest.mark.parametrize('cluster', (512, 65536, 2 * 1024 * 1024))
@pytest.mark.parametrize(('compression', 'level'), (('none', None), ('zlib', None), ('zlib', 9), ('zstd', None), ('zstd', 1)))
def test_qcow2_options(tmp_path: Path, compression: str, level: int | None, cluster: int) -> None:
    '''The compression and cluster size MUST be used, with the data unchanged and a refcount for each use of a cluster.'''
    data = _guest_disk(cluster)
    source = tmp_path / 'disk.img'
    source.write_bytes(data)
    target = tmp_path / 'disk.qcow2'
    QCOW2.convert(RawHardDisk(source), target, {'compression': compression, 'compression-level': level, 'cluster-size': cluster})

    assert QCOW2(target)['disk'].read() == data
    with target.open('rb') as stream:
        layout = pc.read_qcow2(stream)
        image = target.read_bytes()
    assert layout.cluster_size == cluster
    assert layout.compression == (1 if compression == 'zstd' else 0)
    assert bool(layout.incompatible) is (compression == 'zstd')

    # The image must be consistent in the way `qemu-img check` verifies.
    uses = Counter((0, *range(layout.refcount_offset // cluster, layout.refcount_offset // cluster + layout.refcount_clusters)))
    blocks = [
        offset for offset, in struct.iter_unpack('>Q', image[layout.refcount_offset:][:layout.refcount_clusters * cluster]) if offset
    ]
    uses.update(offset // cluster for offset in blocks)
    guest_clusters = -(-len(data) // cluster)
    l1 = struct.unpack_from(f'>{-(-guest_clusters // (cluster // 8))}Q', image, layout.l1_offset)
    uses.update(range(layout.l1_offset // cluster, (layout.l1_offset + len(l1) * 8 - 1) // cluster + 1))
    compressed = 0
    for table in l1:
        offset = table & (1 << 63) - 1
        if not offset:
            continue
        uses[offset // cluster] += 1
        for entry, in struct.iter_unpack('>Q', image[offset:offset + cluster]):
            if entry & 1 << 62:
                compressed += 1
                shift = 62 - (layout.cluster_bits - 8)
                start = (entry & (1 << shift) - 1) // 512
                end = start + ((entry & (1 << 62) - 1) >> shift)
                uses.update(range(start * 512 // cluster, end * 512 // cluster + 1))
            elif entry:
                assert entry & 1 << 63
                uses[(entry & (1 << 63) - 1) // cluster] += 1
    refcounts = [count for offset in blocks for count, in struct.iter_unpack('>H', image[offset:offset + cluster])]
    assert {index: count for index, count in enumerate(refcounts) if count} == uses
    assert (compressed > 0) is (compression != 'none')


@pytest.mark.parametrize(('options', 'error'), (
    ({'compression': 'lzma'}, "Invalid value 'lzma'"),
    ({'compression': 'none', 'compression-level': 3}, 'does not accept a compression level'),
    ({'compression': 'zlib', 'compression-level': 10}, 'from 1 to 9'),
    ({'compression-level': 0}, 'from 1 to 22'),
    ({'cluster-size': 1000}, 'power of two'),
    ({'cluster-size': 256}, 'power of two'),
    ({'cluster-size': 4 * 1024 * 1024}, 'power of two'),
))
def test_qcow2_invalid_options(options: dict[str, str | int], error: str) -> None:
    '''Options that are not valid MUST be rejected without needing a source.'''
    assert QCOW2.META.converter is not None
    with pytest.raises(ValueError, match=error):
        QCOW2.META.converter.check_options(options)


def test_write_qcow2_invalid_parameters() -> None:
    source = ROMFile(file=BytesIO(bytes(512)), name='disk')
    with pytest.raises(ValueError, match='Invalid QCOW2 cluster size'):
        pc.write_qcow2(source, BytesIO(), cluster_size=1000)
    with pytest.raises(ValueError, match="Unknown QCOW2 compression: 'lz4'"):
        pc.write_qcow2(source, BytesIO(), compression='lz4')
