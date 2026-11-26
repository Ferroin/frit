# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Check legacy A/V, parent ranges, sparse hunks, and partial writes.'''

import argparse
import struct
import sys

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final
lazy from binascii import crc_hqx
lazy from random import Random

from benchmark import CHUNK
lazy from benchmark import command, create_legacy, create_raw, fixtures
lazy from prototype import layout, open_reader, read_header, read_hunks, write_chd

lazy from frit.core.threads import set_max_threads

PROTOTYPES: Final = ('c', 'cython', 'rust')
QUARTER_HUNK: Final = CHUNK // 4


def compare(backend: str, image: Path, expected: bytes, *, parents: tuple[Path, ...] = ()) -> None:
    with image.open('rb') as stream:
        header = read_header(stream)
    hunks = read_hunks(backend, image, range(header.hunk_count), workers=4, parents=parents)
    actual = b''.join(hunks)
    if actual != expected.ljust(header.hunk_count * header.hunk_bytes, b'\0'):
        raise RuntimeError(f'{backend} produced incorrect hunks for {image.name}')


def check_legacy_av(directory: Path, av_image: Path, av_raw: Path, chdman: str) -> None:
    with av_image.open('rb') as stream:
        header = read_header(stream)
        hunk_bytes = header.hunk_bytes
        entries = tuple(header.read_map(stream))[:4]
        payloads = []
        for entry in entries:
            if entry.storage != layout.HunkStorage.COMPRESSED:
                raise RuntimeError('expected four compressed A/V hunks')
            stream.seek(entry.offset)
            payloads.append(layout.read_exact(stream, entry.length))
    raw = av_raw.read_bytes()[:len(entries) * hunk_bytes]
    for version in (3, 4):
        image = directory / f'v{version}-av.chd'
        create_legacy(image, raw, version, hunk_bytes, codec=3, payloads=payloads)
        check_extraction(directory, image, raw, chdman)
        for backend in PROTOTYPES:
            compare(backend, image, raw)


def check_extraction(directory: Path, image: Path, expected: bytes, chdman: str) -> None:
    extracted = directory / 'extracted.raw'
    command(chdman, 'extractraw', '-i', image, '-o', extracted)
    if extracted.read_bytes() != expected:
        raise RuntimeError(f'chdman extracted unexpected data from {image.name}')
    extracted.unlink()


def check_parent_geometry(directory: Path, chdman: str) -> None:
    parent = directory / 'zlib.chd'
    disk_raw = (directory / 'disk.raw').read_bytes()
    with parent.open('rb') as stream:
        digest = read_header(stream).sha1
    if digest is None:
        raise RuntimeError('parent SHA-1 is missing')
    # Deliberately use a different hunk size and a range that crosses a parent hunk boundary.
    offset = CHUNK - 512
    logical = disk_raw[offset:offset + QUARTER_HUNK]
    target = offset // 512
    code = layout._V5Code.PARENT
    frequencies = [0] * 16
    frequencies[code] = 1
    encoder = layout.HuffmanEncoder(frequencies, 8)
    bits = layout.BitWriter()
    encoder.export_tree_rle(bits)
    encoder.encode(bits, code)
    bits.write(target, target.bit_length())
    encoded = bits.tobytes()
    crc = crc_hqx(bytes((code,)) + bytes(3) + target.to_bytes(6, 'big') + bytes(2), 0xffff)
    hunk_map = struct.pack('>I', len(encoded)) + (124).to_bytes(6, 'big') + struct.pack(
        '>HBBBB', crc, 0, 0, target.bit_length(), 0,
    ) + encoded
    header = struct.pack(
        '>8sII4s4s4s4sQQQII20s20s20s', layout.MAGIC, 124, 5, b'zlib', bytes(4), bytes(4), bytes(4),
        len(logical), 124, 0, QUARTER_HUNK, 512, bytes(20), bytes(20), digest,
    )
    child = directory / 'different-geometry.chd'
    child.write_bytes(header + hunk_map)
    wrong_parent = directory / 'wrong-parent.chd'
    source = directory / 'wrong-parent.raw'
    source.write_bytes(b'x' * CHUNK)
    create_raw(chdman, wrong_parent, source, 'zlib', CHUNK, 512)
    for backend in PROTOTYPES:
        compare(backend, child, logical, parents=(parent,))
        for invalid in ((), (wrong_parent,)):
            try:
                with open_reader(backend, child, invalid):
                    raise RuntimeError(f'{backend} accepted a missing or mismatched parent')
            except (OSError, ValueError):
                pass


def check_writes(directory: Path, chdman: str) -> None:
    raw = directory / 'partial.raw'
    repeat = b'a' * CHUNK
    data = bytes(CHUNK) + repeat + repeat + Random(513).randbytes(CHUNK) + b'z' * 512  # nosec B311
    raw.write_bytes(data)
    for backend in PROTOTYPES:
        for codecs in ((), ('zlib', 'zstd', 'lzma', 'huff')):
            image = directory / f'{backend}-partial.chd'
            write_chd(backend, raw, image, hunk_bytes=CHUNK, unit_bytes=512, codecs=codecs, workers=4)
            check_extraction(directory, image, data, chdman)
            for reader in PROTOTYPES:
                compare(reader, image, data)
            with image.open('rb') as stream:
                header = read_header(stream)
                hunks = header.read_map(stream)
                if codecs:
                    if hunks[2].storage != layout.HunkStorage.SELF or hunks[3].storage != layout.HunkStorage.UNCOMPRESSED:
                        raise RuntimeError(f'{backend} did not exercise the expected duplicate and raw hunk paths')
                elif hunks[0].storage != layout.HunkStorage.UNALLOCATED:
                    raise RuntimeError(f'{backend} did not create a sparse zero hunk')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, default=Path(__file__).resolve().parent / 'tmp')
    parser.add_argument('--chdman', default='chdman')
    parser.add_argument('--ffmpeg', default='ffmpeg')
    args = parser.parse_args()
    sys.path.insert(0, str(args.build))
    set_max_threads(4)
    with TemporaryDirectory() as temporary_dir:
        directory = Path(temporary_dir)
        av = next(case for case in fixtures(directory, 8, args.chdman, args.ffmpeg) if case.name == 'avhu')
        check_legacy_av(directory, av.image, av.raw, args.chdman)
        check_parent_geometry(directory, args.chdman)
        check_writes(directory, args.chdman)
    sys.stdout.write('CHD prototype interoperability checks passed.\n')


if __name__ == '__main__':
    main()
