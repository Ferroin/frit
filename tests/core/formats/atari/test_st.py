# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for Atari ST ROM formats.'''

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.formats.atari import (
    ATARI_ST,
    ATARI_ST_CART,
    AtariSTCartRaw,
    AtariSTCartSTC,
    AtariSTCTRaw,
    AtariSTDIM,
    AtariSTDisk,
    AtariSTGEMDOS,
    AtariSTHDD,
    AtariSTIPF,
    AtariSTMFM,
    AtariSTMSA,
    AtariSTSTX,
    AtariSTTOS,
)
from frit.core.formats.atari.st import (
    AHDI_PART_STRUCT,
    CAPS_DATA_BODY_STRUCT,
    CAPS_INFO_BODY_STRUCT,
    CAPS_MAGIC_RECORD,
    CAPS_PLATFORM_ATARI_ST,
    CAPS_RECORD_HEADER_STRUCT,
    DIM_HEADER_STRUCT,
    MBR_PART_STRUCT,
    STX_HEADER_STRUCT,
    STX_SECTOR_BLOCK_STRUCT,
    STX_TRACK_HEADER_STRUCT,
    caps_record_crc,
    decode_dim,
    decode_msa,
    encode_st_to_msa,
    extract_stx_sectors,
    infer_st_geometry,
    parse_st_hdd_partitions,
    validate_stx,
)
from frit.core.rom.base import ROMFSFile, ROMMedia
from frit.core.rom.magnetic.base import MagneticMedia
from frit.core.rom.magnetic.disk.mfm import MFM_HEADER_SIZE, MFM_HEADER_STRUCT, MFM_TRACK_ENTRY_SIZE, MFM_TRACK_ENTRY_STRUCT
from frit.core.types.format import FormatMatch, InvalidFormat
from tests.upstream_ids import check_ids
lazy from tests.helpers import canonical_files

if TYPE_CHECKING:
    from pathlib import Path


def _make_raw_cart(magic: bytes = b'\xab\xcd\xef\x42', size: int = 0x1000) -> bytes:
    '''Build a synthetic Atari ST raw cartridge ROM image.'''
    assert size >= len(magic)
    return magic + bytes((i * 17) & 0xff for i in range(size - len(magic)))


def test_st_cart_raw_application(tmp_path: Path) -> None:
    '''Application cartridges (0xABCDEF42) are detected, read, and hashed.'''
    data = _make_raw_cart(b'\xab\xcd\xef\x42', 0x4000)
    path = tmp_path / 'app.rom'
    path.write_bytes(data)

    assert AtariSTCartRaw.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST_CART.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH

    rom = AtariSTCartRaw(path)
    assert rom.media == ROMMedia.CARTRIDGE
    assert rom.headers['Atari ST Cartridge Header']['Cartridge Type'].value == 'Application'
    check_ids(rom, data)


def test_st_cart_raw_diagnostic(tmp_path: Path) -> None:
    '''Diagnostic cartridges (0xFA52235F) are detected and report Diagnostic type.'''
    data = _make_raw_cart(b'\xfa\x52\x23\x5f', 0x20000)
    path = tmp_path / 'diag.img'
    path.write_bytes(data)

    assert AtariSTCartRaw.file_match(path) is FormatMatch.FULL_MATCH

    rom = AtariSTCartRaw(path)
    assert rom.headers['Atari ST Cartridge Header']['Cartridge Type'].value == 'Diagnostic'
    check_ids(rom, data)


def test_st_cart_raw_min_size_and_structure_match(tmp_path: Path) -> None:
    '''Minimum size (40 bytes) matches; unknown extension yields STRUCTURE_MATCH.'''
    data = _make_raw_cart(b'\xab\xcd\xef\x42', 40)
    path = tmp_path / 'tiny.bin'
    path.write_bytes(data)

    assert AtariSTCartRaw.file_match(path) is FormatMatch.STRUCTURE_MATCH
    assert AtariSTCartRaw.file_match(path, ignore_extensions=True) is FormatMatch.STRUCTURE_MATCH


@pytest.mark.parametrize(('data', 'expected'), (
    (_make_raw_cart(b'\xab\xcd\xef\x42', 39), FormatMatch.INVALID),
    (_make_raw_cart(b'\xab\xcd\xef\x42', 0x20001), FormatMatch.INVALID),
    (b'\x00\x00\x00\x00' + b'\x00' * 60, FormatMatch.BAD_STRUCTURE),
))
def test_st_cart_raw_rejects_invalid(tmp_path: Path, data: bytes, expected: FormatMatch) -> None:
    '''Cartridges with invalid size or magic are rejected.'''
    path = tmp_path / 'bad.rom'
    path.write_bytes(data)

    assert AtariSTCartRaw.file_match(path) is expected
    if expected is FormatMatch.BAD_STRUCTURE:
        with pytest.raises(InvalidFormat):
            AtariSTCartRaw(path)


def test_st_cart_stc_valid(tmp_path: Path) -> None:
    '''128 KiB STC cartridges with 4-byte prefix match and expose payload without header.'''
    payload = _make_raw_cart(b'\xab\xcd\xef\x42', 0x20000)
    data = b'\x00\x00\x00\x00' + payload
    path = tmp_path / 'app.stc'
    path.write_bytes(data)

    assert AtariSTCartSTC.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST_CART.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH

    rom = AtariSTCartSTC(path)
    assert rom.media == ROMMedia.CARTRIDGE
    assert rom.headers['Atari ST Cartridge Header']['Cartridge Type'].value == 'Application'
    assert canonical_files(rom) == {'.img': payload}
    check_ids(rom, data)


def test_st_cart_stc_diagnostic(tmp_path: Path) -> None:
    '''Diagnostic STC cartridges report Diagnostic type.'''
    payload = _make_raw_cart(b'\xfa\x52\x23\x5f', 0x20000)
    data = b'\xde\xad\xbe\xef' + payload
    path = tmp_path / 'diag.stc'
    path.write_bytes(data)

    assert AtariSTCartSTC.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariSTCartSTC(path)
    assert rom.headers['Atari ST Cartridge Header']['Cartridge Type'].value == 'Diagnostic'
    check_ids(rom, data)


@pytest.mark.parametrize(('data', 'expected'), (
    (b'\x00\x00\x00\x00' + _make_raw_cart(b'\xab\xcd\xef\x42', 0x10000), FormatMatch.INVALID),
    (b'\x00\x00\x00\x00' + _make_raw_cart(b'\xab\xcd\xef\x42', 0x20001), FormatMatch.INVALID),
    (b'\x00\x00\x00\x00' + b'\x00' * 0x20000, FormatMatch.BAD_STRUCTURE),
))
def test_st_cart_stc_rejects_invalid(tmp_path: Path, data: bytes, expected: FormatMatch) -> None:
    '''STC cartridges with wrong size or missing cartridge magic are rejected.'''
    path = tmp_path / 'bad.stc'
    path.write_bytes(data)

    assert AtariSTCartSTC.file_match(path) is expected
    if expected is FormatMatch.BAD_STRUCTURE:
        with pytest.raises(InvalidFormat):
            AtariSTCartSTC(path)


def test_st_cart_stc_to_raw_conversion(tmp_path: Path) -> None:
    '''STC cartridges convert losslessly to raw 128 KiB cartridge dumps.'''
    payload = _make_raw_cart(b'\xab\xcd\xef\x42', 0x20000)
    src = tmp_path / 'app.stc'
    src.write_bytes(b'\x12\x34\x56\x78' + payload)
    dst = tmp_path / 'app.rom'

    rom = AtariSTCartSTC(src)
    AtariSTCartRaw.convert(rom, dst)

    assert dst.read_bytes() == payload
    assert AtariSTCartRaw.file_match(dst) is FormatMatch.FULL_MATCH


def _make_tos(
    *,
    entry: int = 0x602e,
    version: int = 0x0104,
    base: int = 0x00fc_0000,
    date: int = 0x0406_1989,
    conf: int = 0x0001,
    ext: bytes = b'\x00\x00\x00\x00',
    size: int = 192 * 1024,
) -> bytes:
    '''Build a synthetic Atari ST TOS firmware ROM image.'''
    hdr = (
        entry.to_bytes(2, 'big')
        + version.to_bytes(2, 'big')
        + (base + 0x30).to_bytes(4, 'big')
        + base.to_bytes(4, 'big')
        + b'\x00\x01\x00\x00'
        + b'\x00\x00\x00\x00'
        + b'\x00\x00\x00\x00'
        + date.to_bytes(4, 'big')
        + conf.to_bytes(2, 'big')
        + b'\x12\x86'
        + b'\x00' * 12
        + ext
    )
    assert len(hdr) == 48
    return hdr + b'\x4e\x71' * ((size - 48) // 2)


def test_st_tos_valid_fc_and_e0(tmp_path: Path) -> None:
    '''Standard 192 KiB (0xFC0000) and 256 KiB EmuTOS (0xE00000) ROMs are parsed.'''
    data = _make_tos(version=0x0104, base=0x00fc_0000, date=0x0406_1989, conf=(1 << 1) | 1, size=192 * 1024)
    path = tmp_path / 'tos104de.img'
    path.write_bytes(data)

    assert AtariSTTOS.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariSTTOS(path)
    assert rom.media == ROMMedia.FIRMWARE
    hdr = rom.headers['Atari ST TOS Header']
    assert hdr['TOS Version'].value == '1.04'
    assert hdr['Base Address'].value == 0x00fc_0000
    assert hdr['Build Date'].value == '1989-04-06'
    assert hdr['Country'].value == 'Germany'
    assert hdr['Video Standard'].value == 'PAL'
    assert hdr['EmuTOS'].value is False
    check_ids(rom, data)

    emutos = _make_tos(version=0x0206, base=0x00e0_0000, date=0xabcd_ef01, conf=(99 << 1), ext=b'ETOS', size=256 * 1024)
    epath = tmp_path / 'etos256k.rom'
    epath.write_bytes(emutos)
    assert AtariSTTOS.file_match(epath) is FormatMatch.FULL_MATCH
    erom = AtariSTTOS(epath)
    ehdr = erom.headers['Atari ST TOS Header']
    assert ehdr['TOS Version'].value == '2.06'
    assert ehdr['Build Date'].value == '0xabcdef01'
    assert ehdr['Country'].value == 'Unknown (99)'
    assert ehdr['Video Standard'].value == 'NTSC'
    assert ehdr['EmuTOS'].value is True
    check_ids(erom, emutos)


def test_st_tos_000_boot_rom(tmp_path: Path) -> None:
    '''16 KiB TOS 0.00 early boot ROM is accepted and out-of-range BCD dates fall back to hex.'''
    data = _make_tos(version=0x0000, base=0x00fc_0000, date=0x9999_1989, size=16 * 1024)
    path = tmp_path / 'tos000.tos'
    path.write_bytes(data)
    assert AtariSTTOS.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariSTTOS(path)
    assert rom.headers['Atari ST TOS Header']['Build Date'].value == '0x99991989'


@pytest.mark.parametrize(('data', 'expected'), (
    (_make_tos(entry=0x601a), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (_make_tos(version=0x0099), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (_make_tos(version=0x0700), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (_make_tos(base=0x00fc_0000, size=256 * 1024), FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (_make_tos(base=0x0010_0000), FormatMatch.BAD_STRUCTURE),
    (b'\x00' * 0x4000, FormatMatch.BAD_STRUCTURE),
    (_make_tos(size=0x4000)[:-1], FormatMatch.INVALID),
))
def test_st_tos_rejects_invalid(tmp_path: Path, data: bytes, expected: FormatMatch) -> None:
    '''Invalid TOS headers, entry points, versions, base addresses, and sizes are rejected.'''
    path = tmp_path / 'bad.tos'
    path.write_bytes(data)
    assert AtariSTTOS.file_match(path) is expected


def _make_gemdos(
    *,
    text: bytes = b'\x4e\x75',
    data: bytes = b'',
    bss: int = 0,
    sym: bytes = b'',
    flags: int = 0x0000_0007,
    absflag: int = 0,
    reloc: bytes = b'\x00\x00\x00\x00',
) -> bytes:
    '''Build a synthetic Atari ST GEMDOS executable.'''
    hdr = (
        b'\x60\x1a'
        + len(text).to_bytes(4, 'big')
        + len(data).to_bytes(4, 'big')
        + bss.to_bytes(4, 'big')
        + len(sym).to_bytes(4, 'big')
        + b'\x00\x00\x00\x00'
        + flags.to_bytes(4, 'big')
        + absflag.to_bytes(2, 'big')
    )
    assert len(hdr) == 28
    return hdr + text + data + sym + reloc


@pytest.mark.parametrize('ext', ('.prg', '.tos', '.ttp', '.app'))
def test_st_gemdos_valid(tmp_path: Path, ext: str) -> None:
    '''Valid GEMDOS executables match across all extensions and expose PH header metadata.'''
    blob = _make_gemdos(text=b'\x4e\x71' * 16, data=b'HELLO\x00', bss=256, sym=b'\x00' * 14, flags=0x07, absflag=0)
    path = tmp_path / f'demo{ext}'
    path.write_bytes(blob)

    assert AtariSTGEMDOS.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH

    rom = AtariSTGEMDOS(path)
    assert rom.media == ROMMedia.DIGITAL_FILE
    hdr = rom.headers['Atari ST GEMDOS Header']
    assert hdr['Text Size'].value == 32
    assert hdr['Data Size'].value == 6
    assert hdr['BSS Size'].value == 256
    assert hdr['Symbol Table Size'].value == 14
    assert hdr['Program Flags'].value == 0x07
    assert hdr['Relocatable'].value is True
    assert hdr['Payload Size'].value == 28 + 32 + 6 + 14
    check_ids(rom, blob)


def test_st_gemdos_non_relocatable_minimal(tmp_path: Path) -> None:
    '''Minimal 28-byte non-relocatable GEMDOS header without trailing bytes is accepted.'''
    blob = _make_gemdos(text=b'', data=b'', absflag=1, reloc=b'')
    path = tmp_path / 'empty.prg'
    path.write_bytes(blob)

    assert AtariSTGEMDOS.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariSTGEMDOS(path)
    assert rom.headers['Atari ST GEMDOS Header']['Relocatable'].value is False


@pytest.mark.parametrize(('blob', 'expected'), (
    (_make_gemdos(text=b'\x00' * 100, reloc=b'')[:-10], FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'\x60\x1a' + b'\x00' * 26 + b'JAGR' + b'\x00' * 16, FormatMatch.PARTIAL_STRUCTURE_MATCH),
    (b'\x60\x1b' + b'\x00' * 40, FormatMatch.BAD_STRUCTURE),
    (b'\x60\x1a' + b'\x00' * 10, FormatMatch.INVALID),
))
def test_st_gemdos_rejects_invalid(tmp_path: Path, blob: bytes, expected: FormatMatch) -> None:
    '''Truncated GEMDOS files, Jaguar Server JAGR files, wrong magic, and short files are rejected.'''
    path = tmp_path / 'bad.prg'
    path.write_bytes(blob)
    assert AtariSTGEMDOS.file_match(path) is expected


def _make_st_fat_disk(
    *,
    tracks: int = 80,
    sides: int = 2,
    spt: int = 9,
    boot_opcode: int = 0x60,
    files: tuple[tuple[str, bytes], ...] = (),
) -> bytes:
    '''Build a synthetic Atari ST FAT12 .st floppy disk image.'''
    total_sectors = tracks * sides * spt
    img = bytearray(total_sectors * 512)
    # 68000 BRA.S or 0x00 boot opcode + Atari TOS BPB
    img[0] = boot_opcode
    img[1] = 0x38 if boot_opcode == 0x60 else 0x00
    img[2:8] = b'ATARI '
    img[0x0b:0x0d] = (512).to_bytes(2, 'little')
    img[0x0d] = 2  # sectors per cluster
    img[0x0e:0x10] = (1).to_bytes(2, 'little')  # reserved sectors
    img[0x10] = 2  # number of FATs
    img[0x11:0x13] = (112).to_bytes(2, 'little')  # root entries
    img[0x13:0x15] = total_sectors.to_bytes(2, 'little')
    img[0x15] = 0xf9 if sides == 2 else 0xf8
    spf = 3
    img[0x16:0x18] = spf.to_bytes(2, 'little')
    img[0x18:0x1a] = spt.to_bytes(2, 'little')
    img[0x1a:0x1c] = sides.to_bytes(2, 'little')
    # Initialize FATs
    for fat_idx in range(2):
        off = (1 + fat_idx * spf) * 512
        img[off:off + 3] = bytes((img[0x15], 0xff, 0xff))
    # Write optional files into root directory and data clusters
    root_off = (1 + 2 * spf) * 512
    data_off = root_off + 112 * 32
    next_cluster = 2
    for idx, (filename, content) in enumerate(files):
        stem, _, ext = filename.partition('.')
        name83 = stem.upper().ljust(8)[:8].encode('ascii') + ext.upper().ljust(3)[:3].encode('ascii')
        first_cluster = next_cluster if content else 0
        if content:
            cluster_size = 1024
            chunks = [content[i:i + cluster_size] for i in range(0, len(content), cluster_size)]
            for c_idx, chunk in enumerate(chunks):
                cluster = next_cluster + c_idx
                c_off = data_off + (cluster - 2) * cluster_size
                img[c_off:c_off + len(chunk)] = chunk
                nxt = (cluster + 1) if (c_idx + 1 < len(chunks)) else 0xfff
                for fat_idx in range(2):
                    fat_base = (1 + fat_idx * spf) * 512
                    pos = fat_base + (cluster * 3) // 2
                    if cluster % 2 == 0:
                        img[pos] = nxt & 0xff
                        img[pos + 1] = (img[pos + 1] & 0xf0) | ((nxt >> 8) & 0x0f)
                    else:
                        img[pos] = (img[pos] & 0x0f) | ((nxt & 0x0f) << 4)
                        img[pos + 1] = (nxt >> 4) & 0xff
            next_cluster += len(chunks)
        entry_off = root_off + idx * 32
        img[entry_off:entry_off + 11] = name83
        img[entry_off + 0x0b] = 0x20
        img[entry_off + 0x1a:entry_off + 0x1c] = first_cluster.to_bytes(2, 'little')
        img[entry_off + 0x1c:entry_off + 0x20] = len(content).to_bytes(4, 'little')
    return bytes(img)


def test_st_disk_fat_and_boot_checksum(tmp_path: Path) -> None:
    '''ST disk images with valid FAT12 BPB expose files; 0x1234 boot checksum matches heuristically.'''
    payload = b'ATARI ST HELLO WORLD' * 80
    data = _make_st_fat_disk(tracks=10, sides=2, spt=9, boot_opcode=0x60, files=(('README.TXT', payload), ('EMPTY', b'')))
    path = tmp_path / 'disk.st'
    path.write_bytes(data)

    assert AtariSTDisk.file_match(path) is FormatMatch.HEURISTIC_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.HEURISTIC_MATCH
    rom = AtariSTDisk(path)
    assert rom.media == MagneticMedia.FLOPPY_35
    assert rom.filesystem is not None
    assert rom['fs0'] is rom.filesystem
    assert rom['data'] is rom.filesystem
    assert rom.info['filesystem'] == 'FAT12'
    assert rom.info['volume_label'] == ''
    readme = rom.filesystem.children['README.TXT']
    assert isinstance(readme, ROMFSFile)
    readme.seek(0)
    assert readme.read() == payload
    assert 'EMPTY' in rom.filesystem.children
    check_ids(rom, data)

    # Non-FAT bootable ST disk with 0x1234 word checksum
    boot = bytearray(9 * 512)
    boot[0:2] = b'\x60\x1c'
    cur_sum = sum(int.from_bytes(boot[i:i + 2], 'big') for i in range(0, 510, 2)) & 0xffff
    boot[510:512] = ((0x1234 - cur_sum) & 0xffff).to_bytes(2, 'big')
    bpath = tmp_path / 'boot.st'
    bpath.write_bytes(bytes(boot))
    assert AtariSTDisk.file_match(bpath) is FormatMatch.HEURISTIC_MATCH
    brom = AtariSTDisk(bpath)
    assert brom.filesystem is None
    assert brom.info['filesystem'] is None
    assert brom.info['volume_label'] is None


def test_st_disk_extension_and_invalid(tmp_path: Path) -> None:
    '''Non-FAT/non-bootable .st images fall back to extension match; misaligned sizes are rejected.'''
    plain = b'\x00' * (9 * 512)
    ppath = tmp_path / 'plain.st'
    ppath.write_bytes(plain)
    assert AtariSTDisk.file_match(ppath) is FormatMatch.EXTENSION_MATCH

    misaligned = b'\x00' * (9 * 512 + 1)
    mpath = tmp_path / 'odd.st'
    mpath.write_bytes(misaligned)
    assert AtariSTDisk.file_match(mpath) is FormatMatch.EXTENSION_MATCH

    short = b'\x00' * 100
    spath = tmp_path / 'short.st'
    spath.write_bytes(short)
    assert AtariSTDisk.file_match(spath) is FormatMatch.INVALID


def test_st_msa_valid_and_codec(tmp_path: Path) -> None:
    '''Valid compressed and uncompressed MSA images match and decode accurately.'''
    raw = bytearray(_make_st_fat_disk(tracks=2, sides=2, spt=9))
    # Inject literal 0xE5 bytes and a mixed non-compressible track to cover all RLE paths
    raw[0x200:0x205] = b'\xe5\xe5\x01\x02\x03'
    track_size = 9 * 512
    raw[track_size:track_size * 2] = bytes((i * 37) & 0xff for i in range(track_size))
    msa_buf = BytesIO()
    encode_st_to_msa(BytesIO(bytes(raw)), len(raw), msa_buf)
    msa_data = msa_buf.getvalue()

    path = tmp_path / 'disk.msa'
    path.write_bytes(msa_data)
    assert AtariSTMSA.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariSTMSA(path)
    assert rom.media == MagneticMedia.FLOPPY_35
    hdr = rom.headers['Atari ST MSA Header']
    assert hdr['Sectors per Track'].value == 9
    assert hdr['Sides'].value == 2
    assert hdr['Starting Track'].value == 0
    assert hdr['Ending Track'].value == 1
    check_ids(rom, msa_data)

    decoded = BytesIO()
    assert decode_msa(BytesIO(msa_data), decoded) == (9, 2, 0, 1)
    assert decoded.getvalue() == bytes(raw)


def test_st_msa_rejects_invalid(tmp_path: Path) -> None:
    '''Invalid MSA headers, geometries, track lengths, and RLE streams are rejected.'''
    bad_cases = (
        (b'\x0e\x0f\x00\x00\x00\x00\x00\x00\x00\x00\x00\x01', FormatMatch.PARTIAL_STRUCTURE_MATCH),
        (b'\x0e\x0f\x00\x09\x00\x02\x00\x00\x00\x00\x00\x01', FormatMatch.PARTIAL_STRUCTURE_MATCH),
        (b'\x0e\x0f\x00\x09\x00\x00\x00\x05\x00\x02\x00\x01', FormatMatch.PARTIAL_STRUCTURE_MATCH),
        (b'\x0e\x0f\x00\x09\x00\x00\x00\x00\x00\x01\x00\x04\xe5\x00\x12\x00\x00', FormatMatch.PARTIAL_STRUCTURE_MATCH),
        (b'\x0e\x0f\x00\x09\x00\x00\x00\x00\x00\x00\x00\x00', FormatMatch.PARTIAL_STRUCTURE_MATCH),
        (b'\x0e\x0f\x00\x09\x00\x00\x00\x00\x00\x00\x20\x00' + b'\x00' * 16, FormatMatch.PARTIAL_STRUCTURE_MATCH),
        (b'\x0e\x0f\x00\x09\x00\x00\x00\x00\x00\x00\x00\x10' + b'\x00' * 4, FormatMatch.PARTIAL_STRUCTURE_MATCH),
        (b'\x0e\x0f\x00\x09\x00\x00\x00\x00\x00\x00\x00\x02\xe5\x00', FormatMatch.PARTIAL_STRUCTURE_MATCH),
        (b'\x0e\x0f\x00\x09\x00\x00\x00\x00\x00\x00\x00\x04\xe5\x00\x00\x00', FormatMatch.PARTIAL_STRUCTURE_MATCH),
        (b'\x0e\x0f\x00\x09\x00\x00\x00\x00\x00\x00\x00\x04\xe5\x00\xff\xff', FormatMatch.PARTIAL_STRUCTURE_MATCH),
        (b'\x0e\x0f\x00\x09\x00\x00\x00\x00\x00\x00\x00\x04\xe5\x00\x00\x10', FormatMatch.PARTIAL_STRUCTURE_MATCH),
        (b'\x0e\x0f\x00\x09\x00\x00\x00\x00\x00\x00\x00', FormatMatch.INVALID),
    )
    for idx, (blob, expected) in enumerate(bad_cases):
        path = tmp_path / f'bad_{idx}.msa'
        path.write_bytes(blob)
        assert AtariSTMSA.file_match(path) is expected

    with pytest.raises(ValueError, match='Truncated MSA header'):
        decode_msa(BytesIO(b'\x0e\x0f'))
    with pytest.raises(ValueError, match='Invalid MSA signature'):
        decode_msa(BytesIO(b'\x00\x00' + b'\x00' * 8))
    with pytest.raises(ValueError, match='Invalid MSA geometry'):
        decode_msa(BytesIO(b'\x0e\x0f\x00\x00\x00\x00\x00\x00\x00\x00'))
    with pytest.raises(ValueError, match='Invalid MSA track range'):
        decode_msa(BytesIO(b'\x0e\x0f\x00\x09\x00\x00\x00\x05\x00\x02'))
    # Standard-size fallback and unknown-size rejection in infer_st_geometry
    std_720k = bytes(80 * 2 * 9 * 512)
    assert infer_st_geometry(BytesIO(std_720k), len(std_720k)) == (9, 2, 80)
    with pytest.raises(ValueError, match='multiple of 512'):
        infer_st_geometry(BytesIO(b'\x00' * 100), 100)
    with pytest.raises(ValueError, match='Cannot determine floppy geometry'):
        infer_st_geometry(BytesIO(b'\x00' * (7 * 512)), 7 * 512)
    # Valid BPB fields but image size not divisible by track_bytes falls through
    mismatched_bpb = bytearray(_make_st_fat_disk(tracks=1, sides=1, spt=9)) + b'\x00' * 512
    with pytest.raises(ValueError, match='Cannot determine floppy geometry'):
        infer_st_geometry(BytesIO(bytes(mismatched_bpb)), len(mismatched_bpb))


def test_st_msa_roundtrip_conversions(tmp_path: Path) -> None:
    '''ST -> MSA -> ST round-trip is lossless, and partial-track MSA -> ST is rejected.'''
    raw = _make_st_fat_disk(tracks=4, sides=2, spt=9, files=(('TEST.PRG', b'\x60\x1a' + b'\x00' * 26),))
    st_src = tmp_path / 'src.st'
    st_src.write_bytes(raw)
    msa_path = tmp_path / 'out.msa'
    st_dst = tmp_path / 'roundtrip.st'

    AtariSTMSA.convert(AtariSTDisk(st_src), msa_path)
    assert AtariSTMSA.file_match(msa_path) is FormatMatch.FULL_MATCH
    msa_rom = AtariSTMSA(msa_path)
    assert msa_rom.filesystem is not None
    assert msa_rom['fs0'] is msa_rom.filesystem
    assert msa_rom.info['filesystem'] == 'FAT12'
    prg = msa_rom.filesystem.children['TEST.PRG']
    assert isinstance(prg, ROMFSFile)
    prg.seek(0)
    assert prg.read() == b'\x60\x1a' + b'\x00' * 26
    AtariSTDisk.convert(msa_rom, st_dst)
    assert st_dst.read_bytes() == raw

    # Non-FAT full-disk MSA has no filesystem
    nonfat_msa = b'\x0e\x0f\x00\x09\x00\x00\x00\x00\x00\x00\x00\x04\xe5\x00\x12\x00'
    nf_path = tmp_path / 'nonfat.msa'
    nf_path.write_bytes(nonfat_msa)
    nf_rom = AtariSTMSA(nf_path)
    assert nf_rom.filesystem is None
    assert nf_rom.info['filesystem'] is None

    # Partial MSA starting at track 1 cannot convert to raw .st and has no filesystem
    partial_msa = b'\x0e\x0f\x00\x09\x00\x00\x00\x01\x00\x01\x00\x04\xe5\x00\x12\x00'
    partial_path = tmp_path / 'partial.msa'
    partial_path.write_bytes(partial_msa)
    assert AtariSTMSA.file_match(partial_path) is FormatMatch.FULL_MATCH
    partial_rom = AtariSTMSA(partial_path)
    assert partial_rom.filesystem is None
    with pytest.raises(ValueError, match='Partial MSA'):
        AtariSTDisk.convert(partial_rom, tmp_path / 'fail.st')


def _make_dim_header(
    *,
    disk_conf: int = 1,
    used_only: int = 0,
    sides: int = 2,
    spt: int = 9,
    start_track: int = 0,
    end_track: int = 3,
    density: int = 0,
    recsiz: int = 512,
    clsiz: int = 2,
    rdlen: int = 7,
    fsiz: int = 3,
    fatrec: int = 4,
    datrec: int = 14,
    numcl: int = 29,
    bflags: int = 0,
) -> bytes:
    '''Build a 32-byte FastCopy Pro DIM header.'''
    return DIM_HEADER_STRUCT.pack(
        0x4242, disk_conf, used_only, 0, sides - 1, spt, start_track, end_track, density,
        recsiz, clsiz, recsiz * clsiz, rdlen, fsiz, fatrec, datrec, numcl, bflags,
    )


def test_st_dim_full_and_used_only(tmp_path: Path) -> None:
    '''Full and used-sectors-only DIM images (FAT12 and FAT16) match and decode.'''
    raw = _make_st_fat_disk(tracks=4, sides=2, spt=9, files=(('FILE.TXT', b'HELLO DIM!' * 50),))
    full_dim = _make_dim_header(used_only=0, sides=2, spt=9, start_track=0, end_track=3, density=1) + raw
    fpath = tmp_path / 'full.dim'
    fpath.write_bytes(full_dim)

    assert AtariSTDIM.file_match(fpath) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(fpath) is FormatMatch.FULL_MATCH
    rom = AtariSTDIM(fpath)
    assert rom.media == MagneticMedia.FLOPPY_35
    hdr = rom.headers['Atari ST DIM Header']
    assert hdr['Sectors per Track'].value == 9
    assert hdr['Sides'].value == 2
    assert hdr['Used Sectors Only'].value is False
    assert hdr['Density'].value == 'High Density'
    check_ids(rom, full_dim)
    out = BytesIO()
    assert decode_dim(BytesIO(full_dim), len(full_dim), out) == (9, 2, 0, 3, False)
    assert out.getvalue() == raw

    # User-specified geometry (disk_conf=0) ignores used_only=1 per Hatari dim.c
    user_geom_dim = _make_dim_header(disk_conf=0, used_only=1, sides=2, spt=9, start_track=0, end_track=3) + raw
    out_ug = BytesIO()
    assert decode_dim(BytesIO(user_geom_dim), len(user_geom_dim), out_ug) == (9, 2, 0, 3, False)
    assert out_ug.getvalue() == raw

    # Used-sectors-only FAT12 DIM (cluster 2 is used, rest are free)
    datrec = 14
    header_area = raw[:datrec * 512]
    cluster2 = raw[datrec * 512:(datrec + 2) * 512]
    sparse_dim = _make_dim_header(used_only=1, sides=2, spt=9, start_track=0, end_track=3, numcl=29) + header_area + cluster2
    spath = tmp_path / 'sparse.dim'
    spath.write_bytes(sparse_dim)
    assert AtariSTDIM.file_match(spath) is FormatMatch.FULL_MATCH
    srom = AtariSTDIM(spath)
    assert srom.headers['Atari ST DIM Header']['Used Sectors Only'].value is True
    assert srom.headers['Atari ST DIM Header']['Density'].value == 'Double Density'
    out2 = BytesIO()
    assert decode_dim(BytesIO(sparse_dim), len(sparse_dim), out2) == (9, 2, 0, 3, True)
    assert out2.getvalue() == raw

    # Used-sectors-only FAT16 DIM within declared disk geometry
    fat16_area = bytearray(4 * 512)
    fat16_area[2 * 512 + 4:2 * 512 + 6] = (0xffff).to_bytes(2, 'little')  # cluster 2 used
    fat16_dim = _make_dim_header(
        used_only=1, sides=1, spt=9, start_track=0, end_track=1,
        clsiz=1, rdlen=1, fsiz=1, fatrec=2, datrec=4, numcl=14, bflags=1,
    ) + bytes(fat16_area) + b'Z' * 512
    out3 = BytesIO()
    assert decode_dim(BytesIO(fat16_dim), len(fat16_dim), out3) == (9, 1, 0, 1, True)
    assert out3.getvalue()[4 * 512:5 * 512] == b'Z' * 512

    # Inconsistent used-sectors-only DIM geometries (matching Hatari's checks) are rejected:
    # 1) FAT12 numcl exceeding FAT12 entry capacity
    fat12_oob = _make_dim_header(
        used_only=1, sides=2, spt=9, start_track=0, end_track=39,
        clsiz=1, rdlen=1, fsiz=1, fatrec=1, datrec=2, numcl=400, bflags=0,
    ) + bytes(2 * 512)
    with pytest.raises(ValueError, match='Invalid DIM BPB'):
        decode_dim(BytesIO(fat12_oob), len(fat12_oob))

    # 2) start_track != 0 on a used-sectors-only image
    partial_used = _make_dim_header(
        used_only=1, sides=1, spt=9, start_track=1, end_track=1,
        clsiz=1, rdlen=1, fsiz=1, fatrec=1, datrec=2, numcl=5, bflags=0,
    ) + bytes(2 * 512)
    with pytest.raises(ValueError, match='Invalid DIM BPB'):
        decode_dim(BytesIO(partial_used), len(partial_used))


def test_st_dim_rejects_invalid(tmp_path: Path) -> None:
    '''Invalid DIM headers, flags, geometries, and truncated payloads are rejected.'''
    bad_dim_cases = (
        _make_dim_header(disk_conf=2) + bytes(512),
        _make_dim_header(spt=0) + bytes(512),
        _make_dim_header(used_only=0, sides=1, spt=9, start_track=0, end_track=0) + bytes(512),
        _make_dim_header(used_only=1, recsiz=256) + bytes(512),
        _make_dim_header(used_only=1, datrec=14) + bytes(512),
        _make_dim_header(used_only=1, sides=1, spt=9, start_track=0, end_track=0, fsiz=1, fatrec=1, datrec=2, numcl=3, bflags=1)
        + bytes(512) + b'\x00\x00\x00\x00\xff\xff' + bytes(506),
    )
    for idx, blob in enumerate(bad_dim_cases):
        path = tmp_path / f'bad_{idx}.dim'
        path.write_bytes(blob)
        assert AtariSTDIM.file_match(path) is FormatMatch.PARTIAL_STRUCTURE_MATCH

    with pytest.raises(ValueError, match='Truncated DIM header'):
        decode_dim(BytesIO(b'BB'), 2)


def test_st_dim_to_st_conversion(tmp_path: Path) -> None:
    '''Full and used-sectors-only DIM images starting at track 0 convert to raw .st.'''
    raw = _make_st_fat_disk(tracks=4, sides=2, spt=9, files=(('HELLO.TXT', b'DIM->ST'),))
    dim_path = tmp_path / 'full.dim'
    dim_path.write_bytes(_make_dim_header(used_only=0, sides=2, spt=9, start_track=0, end_track=3) + raw)
    st_out = tmp_path / 'out.st'

    AtariSTDisk.convert(AtariSTDIM(dim_path), st_out)
    assert st_out.read_bytes() == raw

    drom = AtariSTDIM(dim_path)
    assert drom.filesystem is not None
    assert drom['fs0'] is drom.filesystem
    assert drom.info['filesystem'] == 'FAT12'
    hello = drom.filesystem.children['HELLO.TXT']
    assert isinstance(hello, ROMFSFile)
    hello.seek(0)
    assert hello.read() == b'DIM->ST'

    nonfat_dim = tmp_path / 'nonfat.dim'
    nonfat_dim.write_bytes(_make_dim_header(used_only=0, sides=1, spt=9, start_track=0, end_track=0) + bytes(9 * 512))
    nf_drom = AtariSTDIM(nonfat_dim)
    assert nf_drom.filesystem is None
    assert nf_drom.info['filesystem'] is None

    partial_dim = tmp_path / 'partial.dim'
    partial_dim.write_bytes(_make_dim_header(used_only=0, sides=1, spt=9, start_track=1, end_track=1) + bytes(9 * 512))
    p_drom = AtariSTDIM(partial_dim)
    assert p_drom.filesystem is None
    with pytest.raises(ValueError, match='Partial DIM'):
        AtariSTDisk.convert(p_drom, tmp_path / 'fail.st')


def _make_stx_from_raw(raw: bytes, *, tracks: int = 2, sides: int = 2, spt: int = 9, with_sector_blocks: bool = True) -> bytes:
    '''Build a synthetic Pasti STX image from a raw .st sector image.'''
    track_blocks: list[bytes] = []
    pos = 0
    for cyl in range(tracks):
        for side in range(sides):
            track_num = cyl | (side << 7)
            secs = [raw[pos + i * 512:pos + (i + 1) * 512] for i in range(spt)]
            pos += spt * 512
            if with_sector_blocks:
                sec_hdrs = bytearray()
                sec_data = bytearray()
                for idx, sec in enumerate(secs):
                    sec_hdrs.extend(STX_SECTOR_BLOCK_STRUCT.pack(idx * 512, idx * 500, 0, cyl, side, idx + 1, 2, 0, 0, 0))
                    sec_data.extend(sec)
                fuzzy = b'\xff' * 4 if (cyl == 0 and side == 0) else b''
                payload = bytes(sec_hdrs) + fuzzy + bytes(sec_data)
                thdr = STX_TRACK_HEADER_STRUCT.pack(16 + len(payload), len(fuzzy), spt, 0x01, 6250, track_num, 0)
            else:
                payload = b''.join(secs)
                thdr = STX_TRACK_HEADER_STRUCT.pack(16 + len(payload), 0, spt, 0x00, 6250, track_num, 0)
            track_blocks.append(thdr + payload)
    main_hdr = STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 0x01, 0, len(track_blocks), 2, 0)
    return main_hdr + b''.join(track_blocks)


def test_st_stx_valid_and_sector_extraction(tmp_path: Path) -> None:
    '''Valid Pasti STX images (both sector-block and simple tracks) match and extract sectors.'''
    raw = _make_st_fat_disk(tracks=2, sides=2, spt=9, files=(('STX.TXT', b'PASTI'),))
    stx_data = _make_stx_from_raw(raw, tracks=2, sides=2, spt=9, with_sector_blocks=True)
    path = tmp_path / 'disk.stx'
    path.write_bytes(stx_data)

    assert AtariSTSTX.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariSTSTX(path)
    assert rom.media == MagneticMedia.FLOPPY_35
    hdr = rom.headers['Atari ST Pasti STX Header']
    assert hdr['Version'].value == 3
    assert hdr['Imaging Tool'].value == 'Atari Tool'
    assert hdr['Tracks'].value == 4
    assert hdr['Revision'].value == 2
    assert rom.filesystem is not None
    assert rom['fs0'] is rom.filesystem
    assert rom.info['filesystem'] == 'FAT12'
    stx_file = rom.filesystem.children['STX.TXT']
    assert isinstance(stx_file, ROMFSFile)
    stx_file.seek(0)
    assert stx_file.read() == b'PASTI'
    check_ids(rom, stx_data)
    assert validate_stx(BytesIO(stx_data), len(stx_data)) == (4, 2, True)

    out = BytesIO()
    assert extract_stx_sectors(BytesIO(stx_data), out) is True
    assert out.getvalue() == raw

    simple_stx = _make_stx_from_raw(raw, tracks=2, sides=2, spt=9, with_sector_blocks=False)
    out2 = BytesIO()
    assert extract_stx_sectors(BytesIO(simple_stx), out2) is True
    assert out2.getvalue() == raw

    # Non-FAT STX image exposes no filesystem
    nf_stx = STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 1, 0, 1, 0, 0) + STX_TRACK_HEADER_STRUCT.pack(16 + 512, 0, 1, 0, 0, 0, 0) + bytes(512)
    nf_path = tmp_path / 'nonfat.stx'
    nf_path.write_bytes(nf_stx)
    nf_rom = AtariSTSTX(nf_path)
    assert nf_rom.filesystem is None
    assert nf_rom.info['filesystem'] is None
    # STX with valid spt/sides in boot sector but invalid FAT BPB
    bad_fat_boot = bytearray(512)
    bad_fat_boot[0x18:0x1a] = (9).to_bytes(2, 'little')
    bad_fat_boot[0x1a:0x1c] = (1).to_bytes(2, 'little')
    bf_stx = (
        STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 1, 0, 1, 0, 0)
        + STX_TRACK_HEADER_STRUCT.pack(16 + 512, 0, 1, 0, 0, 0, 0)
        + bytes(bad_fat_boot)
    )
    bf_path = tmp_path / 'badfat.stx'
    bf_path.write_bytes(bf_stx)
    assert AtariSTSTX(bf_path).filesystem is None


def test_st_stx_rejects_invalid(tmp_path: Path) -> None:
    '''Invalid STX headers, track sizes, and truncated payloads are rejected.'''
    bad_cases = (
        STX_HEADER_STRUCT.pack(b'RSY\x00', 2, 1, 0, 1, 2, 0) + bytes(16),  # bad version
        STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 1, 0, 1, 1, 0) + bytes(16),  # bad revision
        STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 1, 0, 0, 2, 0) + bytes(16),  # 0 tracks
        STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 1, 0, 2, 2, 0) + STX_TRACK_HEADER_STRUCT.pack(16, 0, 0, 0, 0, 0, 0),  # missing track 2
        STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 1, 0, 1, 2, 0) + STX_TRACK_HEADER_STRUCT.pack(8, 0, 0, 0, 0, 0, 0),   # block_size < 16
        STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 1, 0, 1, 2, 0) + STX_TRACK_HEADER_STRUCT.pack(999, 0, 0, 0, 0, 0, 0),  # block_size > file
        STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 1, 0, 1, 2, 0) + STX_TRACK_HEADER_STRUCT.pack(16, 4, 1, 1, 0, 0, 0),   # payload too small
    )
    for idx, blob in enumerate(bad_cases):
        path = tmp_path / f'bad_{idx}.stx'
        path.write_bytes(blob)
        assert AtariSTSTX.file_match(path) is FormatMatch.PARTIAL_STRUCTURE_MATCH

    with pytest.raises(ValueError, match='Truncated STX header'):
        validate_stx(BytesIO(b'RSY\x00'), 4)

    # Edge cases in extract_stx_sectors: RNF sector, missing track 0, invalid BPB
    rnf_sec = STX_SECTOR_BLOCK_STRUCT.pack(0, 0, 0, 0, 0, 1, 2, 0, 0x10, 0)
    rnf_stx = STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 0x99, 0, 1, 0, 0) + STX_TRACK_HEADER_STRUCT.pack(32, 0, 1, 1, 0, 0, 0) + rnf_sec
    assert extract_stx_sectors(BytesIO(rnf_stx), BytesIO()) is False
    bad_bpb_stx = STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 1, 0, 1, 0, 0) + STX_TRACK_HEADER_STRUCT.pack(16 + 512, 0, 1, 0, 0, 0, 0) + bytes(512)
    assert extract_stx_sectors(BytesIO(bad_bpb_stx), BytesIO()) is False


def _encode_mfm_bytes(data: bytes) -> bytes:
    '''Encode data bytes into simple MFM bytes matching frit.core.rom.magnetic.disk.mfm.decode_mfm_bytes.'''
    out = bytearray()
    for byte in data:
        hi = byte >> 4
        lo = byte & 0x0f
        for nib in (hi, lo):
            encoded = (
                ((nib & 0x08) << 3)
                | ((nib & 0x04) << 2)
                | ((nib & 0x02) << 1)
                | (nib & 0x01)
            )
            out.append(encoded)
    return bytes(out)


def _make_mfm_image(tracks: dict[tuple[int, int], dict[int, bytes]], *, iftype: int = 0x04, sides: int = 1) -> bytes:
    '''Build a synthetic HxC MFM floppy disk image.'''
    sync = b'\x44\x89\x44\x89\x44\x89'
    track_count = max(t for t, _ in tracks) + 1
    entries: list[tuple[int, int, bytes]] = []
    for (cyl, side), sectors in sorted(tracks.items()):
        buf = bytearray()
        for sec_id, payload in sorted(sectors.items()):
            buf.extend(sync)
            buf.extend(_encode_mfm_bytes(bytes((0xfe, cyl, side, sec_id, 2, 0, 0))))
            buf.extend(sync)
            buf.extend(_encode_mfm_bytes(bytes((0xfb,)) + payload))
        entries.append((cyl, side, bytes(buf)))
    table_offset = MFM_HEADER_SIZE
    data_offset = table_offset + len(entries) * MFM_TRACK_ENTRY_SIZE
    hdr = MFM_HEADER_STRUCT.pack(b'HXCMFM\x00', track_count, sides, 300, 250, iftype, table_offset)
    table = bytearray()
    body = bytearray()
    cur = data_offset
    for cyl, side, blob in entries:
        table.extend(MFM_TRACK_ENTRY_STRUCT.pack(cyl, side, len(blob), cur))
        body.extend(blob)
        cur += len(blob)
    return hdr + bytes(table) + bytes(body)


def test_st_mfm_interface_and_boot_detection(tmp_path: Path) -> None:
    '''Atari ST MFM images match via interface mode 0x02/0x03 or Atari ST boot sector.'''
    raw = _make_st_fat_disk(tracks=1, sides=1, spt=9)
    boot = raw[:512]
    # Interface mode 0x02 (Atari ST DD) and 0x03 (Atari ST HD)
    mfm_if = _make_mfm_image({(0, 0): {1: bytes(512)}}, iftype=0x02, sides=1)
    p1 = tmp_path / 'iftype.mfm'
    p1.write_bytes(mfm_if)
    assert AtariSTMFM.file_match(p1) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(p1) is FormatMatch.FULL_MATCH
    rom = AtariSTMFM(p1)
    assert rom.media == MagneticMedia.FLOPPY_35
    assert rom.headers['HxC MFM floppy header']['Tracks'].value == 1
    check_ids(rom, mfm_if)

    p_hd = tmp_path / 'iftype_hd.mfm'
    p_hd.write_bytes(_make_mfm_image({(0, 0): {1: bytes(512)}}, iftype=0x03, sides=1))
    assert AtariSTMFM.file_match(p_hd) is FormatMatch.FULL_MATCH

    # Amiga DD/HD interface modes (0x04/0x05) without an Atari ST boot sector MUST be rejected
    for amiga_if in (0x04, 0x05):
        p_amiga = tmp_path / f'amiga_{amiga_if:02x}.mfm'
        p_amiga.write_bytes(_make_mfm_image({(0, 0): {1: bytes(512)}}, iftype=amiga_if, sides=1))
        assert AtariSTMFM.file_match(p_amiga) is FormatMatch.BAD_STRUCTURE

    # Generic interface mode with Atari ST 0x60 FAT boot sector and readable FAT12 filesystem
    raw_full = _make_st_fat_disk(tracks=2, sides=1, spt=9, files=(('MFM.TXT', b'HXC MFM'),))
    tracks_map = {
        (cyl, 0): {sec: raw_full[(cyl * 9 + sec - 1) * 512:(cyl * 9 + sec) * 512] for sec in range(1, 10)}
        for cyl in range(2)
    }
    mfm_boot = _make_mfm_image(tracks_map, iftype=0x07, sides=1)
    p2 = tmp_path / 'boot.mfm'
    p2.write_bytes(mfm_boot)
    assert AtariSTMFM.file_match(p2) is FormatMatch.FULL_MATCH
    mrom = AtariSTMFM(p2)
    assert mrom.filesystem is not None
    assert mrom['fs0'] is mrom.filesystem
    assert mrom.info['filesystem'] == 'FAT12'
    mfm_file = mrom.filesystem.children['MFM.TXT']
    assert isinstance(mfm_file, ROMFSFile)
    mfm_file.seek(0)
    assert mfm_file.read() == b'HXC MFM'

    # Interface mode 0x02 with non-FAT / missing track 0 / missing sector 1 / bad FAT BPB
    assert rom.filesystem is None
    assert rom.info['filesystem'] is None
    p_not0 = tmp_path / 'if_not0.mfm'
    p_not0.write_bytes(_make_mfm_image({(1, 0): {1: bytes(512)}, (2, 0): {1: bytes(512)}}, iftype=0x02, sides=1))
    # Ensure table has 1 entry for track 1 (no track 0) by setting track_count=1
    not0_raw = bytearray(_make_mfm_image({(1, 0): {1: bytes(512)}}, iftype=0x02, sides=1))
    not0_raw[7:9] = (1).to_bytes(2, 'little')
    p_not0.write_bytes(bytes(not0_raw))
    assert AtariSTMFM(p_not0).filesystem is None
    p_nosec1 = tmp_path / 'if_nosec1.mfm'
    p_nosec1.write_bytes(_make_mfm_image({(0, 0): {2: bytes(512)}}, iftype=0x02, sides=1))
    assert AtariSTMFM(p_nosec1).filesystem is None
    bad_fat = bytearray(512)
    bad_fat[0x18:0x1a] = (9).to_bytes(2, 'little')
    bad_fat[0x1a:0x1c] = (1).to_bytes(2, 'little')
    p_badfat = tmp_path / 'if_badfat.mfm'
    p_badfat.write_bytes(_make_mfm_image({(0, 0): {1: bytes(bad_fat)}}, iftype=0x02, sides=1))
    assert AtariSTMFM(p_badfat).filesystem is None

    # Generic interface mode with non-ST (FM Towns IPL4) or blank boot sector is rejected
    ipl4 = b'IPL4' + bytes(508)
    p3 = tmp_path / 'fmtowns.mfm'
    p3.write_bytes(_make_mfm_image({(0, 0): {1: ipl4}}, iftype=0x07, sides=1))
    assert AtariSTMFM.file_match(p3) is FormatMatch.BAD_STRUCTURE

    p4 = tmp_path / 'generic.mfm'
    p4.write_bytes(_make_mfm_image({(0, 0): {1: bytes(512)}}, iftype=0x07, sides=1))
    assert AtariSTMFM.file_match(p4) is FormatMatch.BAD_STRUCTURE

    # Missing track (0, 0) with generic interface mode (valid 1-track table for track 1) is rejected
    p5 = tmp_path / 'notrack0.mfm'
    not0_gen = bytearray(_make_mfm_image({(1, 0): {1: boot}}, iftype=0x07, sides=1))
    not0_gen[7:9] = (1).to_bytes(2, 'little')
    p5.write_bytes(bytes(not0_gen))
    assert AtariSTMFM.file_match(p5) is FormatMatch.BAD_STRUCTURE


def _make_caps_rec(rec_id: bytes, body: bytes) -> bytes:
    raw = CAPS_RECORD_HEADER_STRUCT.pack(rec_id, 12 + len(body), 0) + body
    return CAPS_RECORD_HEADER_STRUCT.pack(rec_id, 12 + len(body), caps_record_crc(raw)) + body


def _make_caps_info(*, platform: int = CAPS_PLATFORM_ATARI_ST) -> bytes:
    body = CAPS_INFO_BODY_STRUCT.pack(
        1, 2, 1, 42, 1, 0, 0, 79, 0, 1, 20260101, 0,
        platform, 0, 0, 0, 1, 0, 0, 0, 0,
    )
    return _make_caps_rec(b'INFO', body)


def test_st_ipf_valid_and_invalid(tmp_path: Path) -> None:
    '''Atari ST IPF images match and expose CAPS metadata; non-ST/CTRaw/corrupt CAPS are rejected.'''
    ipf = (
        CAPS_MAGIC_RECORD
        + _make_caps_info(platform=CAPS_PLATFORM_ATARI_ST)
        + _make_caps_rec(b'IMGE', b'\x00' * 68)
        + _make_caps_rec(b'DATA', CAPS_DATA_BODY_STRUCT.pack(0, 0, 0, 0))
    )
    path = tmp_path / 'disk.ipf'
    path.write_bytes(ipf)
    assert AtariSTIPF.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariSTIPF(path)
    assert rom.media == MagneticMedia.FLOPPY_35
    hdr = rom.headers['Atari ST IPF Header']
    assert hdr['Encoder'].value == 'SPS'
    assert hdr['Release'].value == 42
    assert hdr['Revision'].value == 1
    assert hdr['Cylinders'].value == 80
    assert hdr['Sides'].value == 2
    assert hdr['Tracks'].value == 1
    assert hdr['Disk Number'].value == 1
    check_ids(rom, ipf)

    # Amiga IPF (platform=1), CTRaw (TRCK record), and corrupt CRC are rejected
    amiga_ipf = CAPS_MAGIC_RECORD + _make_caps_info(platform=1) + _make_caps_rec(b'IMGE', b'\x00' * 68)
    ctraw = CAPS_MAGIC_RECORD + _make_caps_info(platform=CAPS_PLATFORM_ATARI_ST) + _make_caps_rec(b'TRCK', b'\x00' * 16)
    corrupt = bytearray(ipf)
    corrupt[-1] ^= 0xff
    for idx, blob in enumerate((amiga_ipf, ctraw, bytes(corrupt))):
        bpath = tmp_path / f'bad_{idx}.ipf'
        bpath.write_bytes(blob)
        assert AtariSTIPF.file_match(bpath) is FormatMatch.BAD_STRUCTURE


def test_st_ctraw_valid_and_invalid(tmp_path: Path) -> None:
    '''Atari ST CTRaw captures with TRCK records match; IPF images without TRCK are rejected.'''
    ctraw = (
        CAPS_MAGIC_RECORD
        + _make_caps_info(platform=CAPS_PLATFORM_ATARI_ST)
        + _make_caps_rec(b'CTEI', b'\x00' * 16)
        + _make_caps_rec(b'TRCK', b'\x00' * 16)
        + _make_caps_rec(b'DATA', CAPS_DATA_BODY_STRUCT.pack(0, 0, 0, 0))
    )
    path = tmp_path / 'capture.ctr'
    path.write_bytes(ctraw)
    assert AtariSTCTRaw.file_match(path) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(path) is FormatMatch.FULL_MATCH
    rom = AtariSTCTRaw(path)
    assert rom.media == MagneticMedia.FLOPPY_35
    hdr = rom.headers['Atari ST CTRaw Header']
    assert hdr['Tracks'].value == 1
    assert hdr['Cylinders'].value == 80
    check_ids(rom, ctraw)

    ipf_no_trck = CAPS_MAGIC_RECORD + _make_caps_info(platform=CAPS_PLATFORM_ATARI_ST) + _make_caps_rec(b'IMGE', b'\x00' * 68)
    bpath = tmp_path / 'not_ctr.ctr'
    bpath.write_bytes(ipf_no_trck)
    assert AtariSTCTRaw.file_match(bpath) is FormatMatch.BAD_STRUCTURE


def _byteswap16(data: bytes) -> bytes:
    out = bytearray(len(data))
    out[0::2] = data[1::2]
    out[1::2] = data[0::2]
    return bytes(out)


def test_st_hdd_ahdi_icd_mbr_and_swapped(tmp_path: Path) -> None:
    '''AHDI, ICD, DOS MBR, and 16-bit byte-swapped IDE hard disk images match and parse.'''
    part_img = _make_st_fat_disk(tracks=2, sides=1, spt=9, files=(('HD.TXT', b'AHDI DISK'),))
    part_sectors = len(part_img) // 512
    total_sectors = 1 + part_sectors * 2

    # AHDI image
    root = bytearray(512)
    root[0x1c2:0x1c6] = total_sectors.to_bytes(4, 'big')
    AHDI_PART_STRUCT.pack_into(root, 0x1c6, 0x01, b'GEM', 1, part_sectors)
    ahdi_blob = bytes(root) + part_img + bytes(part_sectors * 512)
    p_ahdi = tmp_path / 'disk.hd'
    p_ahdi.write_bytes(ahdi_blob)
    assert AtariSTHDD.file_match(p_ahdi) is FormatMatch.FULL_MATCH
    assert ATARI_ST.file_match(p_ahdi) is FormatMatch.FULL_MATCH
    for ext in ('.acsi', '.ahd', '.ide', '.scsi', '.shd'):
        p_alias = tmp_path / f'disk{ext}'
        p_alias.write_bytes(ahdi_blob)
        assert AtariSTHDD.file_match(p_alias) is FormatMatch.FULL_MATCH
    rom = AtariSTHDD(p_ahdi)
    assert rom.media == MagneticMedia.HARD_DISK
    hdr = rom.headers['Atari ST Hard Disk Partition Table']
    assert hdr['Partition Scheme'].value == 'AHDI'
    assert hdr['Byte Swapped'].value is False
    assert hdr['Partitions'].value == 1
    assert len(rom.filesystems) == 1 and rom.filesystems[0] is not None
    assert rom['fs0'] is rom.filesystems[0]
    assert rom['data'] is rom.filesystems[0]
    assert rom.info['filesystems'] == ('FAT12',)
    hd_file = rom.filesystems[0].children['HD.TXT']
    assert isinstance(hd_file, ROMFSFile)
    hd_file.seek(0)
    assert hd_file.read() == b'AHDI DISK'
    check_ids(rom, ahdi_blob)

    # ICD image (adds non-FAT ICD entry at 0x156)
    icd_root = bytearray(root)
    AHDI_PART_STRUCT.pack_into(icd_root, 0x156, 0x01, b'BGM', 1 + part_sectors, part_sectors)
    p_icd = tmp_path / 'icd.img'
    p_icd.write_bytes(bytes(icd_root) + part_img + bytes(part_sectors * 512))
    assert AtariSTHDD.file_match(p_icd) is FormatMatch.FULL_MATCH
    irom = AtariSTHDD(p_icd)
    assert irom.headers['Atari ST Hard Disk Partition Table']['Partition Scheme'].value == 'ICD'
    assert irom.headers['Atari ST Hard Disk Partition Table']['Partitions'].value == 2
    assert irom.filesystems[0] is not None and irom.filesystems[1] is None

    # 16-bit byte-swapped IDE AHDI image (with one FAT12 partition and one non-FAT partition)
    p_swap = tmp_path / 'ide.img'
    p_swap.write_bytes(_byteswap16(bytes(icd_root) + part_img + bytes(part_sectors * 512)))
    assert AtariSTHDD.file_match(p_swap) is FormatMatch.FULL_MATCH
    srom = AtariSTHDD(p_swap)
    assert srom.headers['Atari ST Hard Disk Partition Table']['Byte Swapped'].value is True
    assert srom.filesystems[0] is not None and srom.filesystems[1] is None
    shd = srom.filesystems[0].children['HD.TXT']
    assert isinstance(shd, ROMFSFile)
    shd.seek(0)
    assert shd.read() == b'AHDI DISK'

    # Non-FAT AHDI image has no recognized filesystems
    nf_root = bytearray(512)
    nf_root[0x1c2:0x1c6] = (2).to_bytes(4, 'big')
    AHDI_PART_STRUCT.pack_into(nf_root, 0x1c6, 0x01, b'RAW', 1, 1)
    p_nf = tmp_path / 'raw_part.hd'
    p_nf.write_bytes(bytes(nf_root) + bytes(512))
    nf_rom = AtariSTHDD(p_nf)
    assert nf_rom.filesystems == (None,)
    assert nf_rom.info['filesystems'] == ()

    # Atari ST DOS MBR image with 68000 0x60 branch and FAT partition
    mbr_root = bytearray(512)
    mbr_root[0:2] = b'\x60\x1c'
    MBR_PART_STRUCT.pack_into(mbr_root, 0x1be, 0x80, b'\x00\x00\x00', 0x01, b'\x00\x00\x00', 1, part_sectors)
    mbr_root[0x1fe:0x200] = b'\x55\xaa'
    p_mbr = tmp_path / 'mbr.hd'
    p_mbr.write_bytes(bytes(mbr_root) + part_img + bytes(part_sectors * 512))
    assert AtariSTHDD.file_match(p_mbr) is FormatMatch.FULL_MATCH
    assert AtariSTHDD(p_mbr).headers['Atari ST Hard Disk Partition Table']['Partition Scheme'].value == 'MBR'

    # Atari ST DOS MBR image with 0x1234 root-sector checksum (HDDRIVER / EmuTOS)
    mbr_csum = bytearray(512)
    MBR_PART_STRUCT.pack_into(mbr_csum, 0x1be, 0x80, b'\x00\x00\x00', 0x06, b'\x00\x00\x00', 1, part_sectors)
    mbr_csum[0x1fe:0x200] = b'\x55\xaa'
    cur_sum = sum(int.from_bytes(mbr_csum[i:i + 2], 'big') for i in range(0, 512, 2)) & 0xffff
    mbr_csum[0x100:0x102] = ((0x1234 - cur_sum) & 0xffff).to_bytes(2, 'big')
    p_mbr_csum = tmp_path / 'mbr_csum.hd'
    p_mbr_csum.write_bytes(bytes(mbr_csum) + part_img + bytes(part_sectors * 512))
    assert AtariSTHDD.file_match(p_mbr_csum) is FormatMatch.FULL_MATCH


def test_st_hdd_rejects_invalid(tmp_path: Path) -> None:
    '''Blank sectors, invalid AHDI/MBR tables, and bad sizes are rejected.'''
    p_blank = tmp_path / 'blank.hd'
    p_blank.write_bytes(bytes(1024))
    assert AtariSTHDD.file_match(p_blank) is FormatMatch.BAD_STRUCTURE

    bad_ahdi = bytearray(512)
    bad_ahdi[0x1c2:0x1c6] = (2).to_bytes(4, 'big')
    AHDI_PART_STRUCT.pack_into(bad_ahdi, 0x1c6, 0x01, b'BAD', 1, 1)
    p_bad_ahdi = tmp_path / 'bad_ahdi.hd'
    p_bad_ahdi.write_bytes(bytes(bad_ahdi) + bytes(512))
    assert AtariSTHDD.file_match(p_bad_ahdi) is FormatMatch.BAD_STRUCTURE

    bad_mbr_status = bytearray(512)
    MBR_PART_STRUCT.pack_into(bad_mbr_status, 0x1be, 0x42, b'\x00\x00\x00', 0x01, b'\x00\x00\x00', 1, 1)
    bad_mbr_status[0x1fe:0x200] = b'\x55\xaa'
    p_bad_mbr1 = tmp_path / 'bad_mbr1.hd'
    p_bad_mbr1.write_bytes(bytes(bad_mbr_status) + bytes(512))
    assert AtariSTHDD.file_match(p_bad_mbr1) is FormatMatch.BAD_STRUCTURE

    bad_mbr_bounds = bytearray(512)
    MBR_PART_STRUCT.pack_into(bad_mbr_bounds, 0x1be, 0x00, b'\x00\x00\x00', 0x01, b'\x00\x00\x00', 1, 99)
    bad_mbr_bounds[0x1fe:0x200] = b'\x55\xaa'
    p_bad_mbr2 = tmp_path / 'bad_mbr2.hd'
    p_bad_mbr2.write_bytes(bytes(bad_mbr_bounds) + bytes(512))
    assert AtariSTHDD.file_match(p_bad_mbr2) is FormatMatch.BAD_STRUCTURE

    # Generic Linux (type 0x83) and x86 DOS (0xEB + FAT) MBR images MUST NOT match AtariSTHDD
    linux_mbr = bytearray(512)
    MBR_PART_STRUCT.pack_into(linux_mbr, 0x1be, 0x80, b'\x00\x00\x00', 0x83, b'\x00\x00\x00', 1, 1)
    linux_mbr[0x1fe:0x200] = b'\x55\xaa'
    p_linux = tmp_path / 'linux.img'
    p_linux.write_bytes(bytes(linux_mbr) + bytes(512))
    assert AtariSTHDD.file_match(p_linux) is FormatMatch.BAD_STRUCTURE

    dos_mbr = bytearray(512)
    dos_mbr[0:2] = b'\xeb\x3c'
    MBR_PART_STRUCT.pack_into(dos_mbr, 0x1be, 0x80, b'\x00\x00\x00', 0x06, b'\x00\x00\x00', 1, 1)
    dos_mbr[0x1fe:0x200] = b'\x55\xaa'
    p_dos = tmp_path / 'dos.img'
    p_dos.write_bytes(bytes(dos_mbr) + bytes(512))
    assert AtariSTHDD.file_match(p_dos) is FormatMatch.BAD_STRUCTURE

    with pytest.raises(ValueError, match='Invalid Atari ST hard disk image size'):
        parse_st_hdd_partitions(b'\x00' * 100, 100)


def test_st_disk_edge_branches() -> None:
    '''Cover DIM out-of-bounds cluster rejection and STX out-of-bounds/short sector extraction.'''
    # DIM used cluster whose target offset exceeds total_sectors MUST be rejected (matching Hatari)
    fat16_area = bytearray(2 * 512)
    fat16_area[512 + 4:512 + 6] = (0xffff).to_bytes(2, 'little')  # cluster 2 used
    oob_dim = (
        _make_dim_header(
            used_only=1, sides=1, spt=2, start_track=0, end_track=0,
            clsiz=2, rdlen=1, fsiz=1, fatrec=1, datrec=2, numcl=1, bflags=1,
        )
        + bytes(fat16_area)
        + bytes(1024)
    )
    with pytest.raises(ValueError, match='Invalid DIM BPB'):
        decode_dim(BytesIO(oob_dim), len(oob_dim), BytesIO())

    # STX sector-block with out-of-bounds DataOffset
    oob_sec = STX_SECTOR_BLOCK_STRUCT.pack(9999, 0, 0, 0, 0, 1, 2, 0, 0, 0)
    oob_stx = STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 1, 0, 1, 0, 0) + STX_TRACK_HEADER_STRUCT.pack(32, 0, 1, 1, 0, 0, 0) + oob_sec
    assert extract_stx_sectors(BytesIO(oob_stx), BytesIO()) is False

    # STX simple track claiming 1 sector with < 512 bytes in the file
    short_stx = STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 1, 0, 1, 0, 0) + STX_TRACK_HEADER_STRUCT.pack(16 + 512, 0, 1, 0, 0, 0, 0) + bytes(10)
    assert extract_stx_sectors(BytesIO(short_stx), BytesIO()) is False

    # Two-track simple STX where track 0 claims 2 sectors inside a 1-sector block MUST be rejected
    # by validate_stx and MUST NOT read track 1 into track 0 during extraction.
    boot_sec = bytearray(512)
    boot_sec[0x18:0x1a] = (2).to_bytes(2, 'little')
    boot_sec[0x1a:0x1c] = (1).to_bytes(2, 'little')
    track0 = STX_TRACK_HEADER_STRUCT.pack(16 + 512, 0, 2, 0, 0, 0, 0) + bytes(boot_sec)
    track1 = STX_TRACK_HEADER_STRUCT.pack(16 + 512, 0, 1, 0, 0, 1, 0) + b'NEXT_TRACK' + bytes(502)
    overrun_stx = STX_HEADER_STRUCT.pack(b'RSY\x00', 3, 1, 0, 2, 0, 0) + track0 + track1
    with pytest.raises(ValueError, match='too small for track data'):
        validate_stx(BytesIO(overrun_stx), len(overrun_stx))
    out_overrun = BytesIO()
    assert extract_stx_sectors(BytesIO(overrun_stx), out_overrun) is True
    assert out_overrun.getvalue()[512:1024] == bytes(512)
