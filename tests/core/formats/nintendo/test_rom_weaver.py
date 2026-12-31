# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for the formats of GBA, DS, DSi and 3DS ROMs that Rom Weaver trimmed.

   They use the files that Rom Weaver made, which are described in `tests/data/trim.md`.'''

from typing import TYPE_CHECKING, Final, cast
lazy import hashlib
lazy import zlib

import pytest

lazy from frit.core.file.expansion import get_max_expanded_size, set_max_expanded_size
lazy from frit.core.formats.nintendo import ds, gba, n3ds
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.base import ROMFSFile, ViewDerivation
lazy from frit.core.rom.cartridge.rom_weaver import Footer, RomWeaverROM
lazy from frit.core.rom.flat import FlatROM
lazy from frit.core.rom.trim import Padding
lazy from frit.core.types.format import FormatMatch, InvalidFormat
lazy from tests.core.formats.nintendo.test_ds import _expected_ra_hash
lazy from tests.frontend.rom_library import write_zcci
lazy from tests.helpers import gbatek_crc16, synthetic_cci, synthetic_nds_rom
lazy from tests.trim_roms import TRIM_ROMS

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from frit.core.rom.base import ROM

SUFFIX: Final = '-rom-weaver-trimmed'
GBA: Final = 'nintendo-gameboy-advance'
DS: Final = 'nintendo-ds-decrypted'
DSI: Final = 'nintendo-dsi-decrypted'
CCI: Final = 'nintendo-3ds-cci'

#: The files of Rom Weaver, with the ROMs they were made of, and the formats of these.
FILES: Final = (
    ('gba-ff.gba', 'gba-ff.gba', 'nintendo-gameboy-advance'),
    ('gba-00.gba', 'gba-00.gba', 'nintendo-gameboy-advance'),
    ('ds.nds', 'ds.nds', 'nintendo-ds-decrypted'),
    ('dsi.dsi', 'dsi.dsi', 'nintendo-dsi-decrypted'),
    ('3ds.cci', '3ds.cci', 'nintendo-3ds-cci'),
    ('3ds.zcci', '3ds.cci', 'nintendo-3ds-zcci'),
)
EACH_FILE: Final = pytest.mark.parametrize(('name', 'original', 'untrimmed'), FILES)
EACH_FLAT_FILE: Final = pytest.mark.parametrize(('name', 'original', 'untrimmed'), FILES[:4])


def _format(format_id: str) -> type[ROM]:
    return cast('type[ROM]', FORMAT_REGISTRY[format_id])


def _open(format_id: str, path: Path, *, autopatch: bool = False) -> ROM:
    return cast('Callable[..., ROM]', _format(format_id))(path, **({'autopatch': True} if autopatch else {}))


def _read(rom: ROM, part: str) -> bytes:
    data = rom[part]
    data.seek(0)
    return data.read()


def _detected(path: Path) -> list[str]:
    return [fmt.META.id for fmt, _ in FORMAT_REGISTRY.detect_format(path)]


@EACH_FILE
def test_detection(name: str, original: str, untrimmed: str, get_test_data: Callable[[str], Path]) -> None:
    '''A file with a footer MUST only have the format for it, whose untrimmed counterpart MUST reject it.'''
    path = get_test_data(f'trim/rom-weaver-footer-{name}')
    assert _detected(path) == [untrimmed + SUFFIX]
    assert _format(untrimmed + SUFFIX).file_match(path) is FormatMatch.FULL_MATCH
    assert _format(untrimmed).file_match(path) is FormatMatch.BAD_STRUCTURE

    without = get_test_data(f'trim/rom-weaver-{name}') if name != 'gba-00.gba' else None
    if without is not None:
        assert _detected(without) == [untrimmed]
        assert _format(untrimmed + SUFFIX).file_match(without) is FormatMatch.BAD_STRUCTURE
        with pytest.raises(InvalidFormat):
            _open(untrimmed + SUFFIX, without)


@EACH_FILE
def test_parts(name: str, original: str, untrimmed: str, get_test_data: Callable[[str], Path]) -> None:
    '''The parts, hashes and other information MUST be those of the stored file, with the full dump as the `data` part.'''
    path = get_test_data(f'trim/rom-weaver-footer-{name}')
    rom = _open(untrimmed + SUFFIX, path)
    source = TRIM_ROMS[original]
    full = source.full()
    assert isinstance(rom, RomWeaverROM)

    data = _read(rom, 'patched' if 'patched' in rom else 'uncompressed')
    footer = rom.footer
    assert data[-footer.footer_size:] == footer.to_bytes()
    assert footer == Footer(padding_byte=source.byte, removed=len(full) - (len(data) - footer.footer_size))
    assert _read(rom, 'raw') == path.read_bytes()
    assert _read(rom, 'trimmed') == data[:-footer.footer_size]
    assert _read(rom, 'data') == full

    assert rom.hashes['sha1'] == hashlib.sha1(data, usedforsecurity=False).hexdigest()
    assert rom.padding_candidates() == (Padding(size=len(full), byte=source.byte),)
    assert {key: rom.info[key] for key in ('full_size', 'padding_byte', 'bytes_removed', 'footer_size')} == {
        'full_size': len(full), 'padding_byte': source.byte, 'bytes_removed': footer.removed, 'footer_size': 12,
    }

    views = [(view.part, view.derivations, view.data.size) for view in rom.match_views]
    compressed = [('uncompressed', {ViewDerivation.DECOMPRESSED}, len(data))] if name.endswith('.zcci') else []
    assert views == [('raw', frozenset(), path.stat().st_size), *compressed]
    canonical = rom.canonical_data
    assert canonical is None or [file.view.data.size for file in canonical.files] == [len(data)]


@EACH_FLAT_FILE
def test_identifiers(name: str, original: str, untrimmed: str, get_test_data: Callable[[str], Path]) -> None:
    '''Identifiers MUST be those that rcheevos and RetroArch calculate, which know nothing of the footer and hash the stored file.'''
    path = get_test_data(f'trim/rom-weaver-footer-{name}')
    hashes = _open(untrimmed + SUFFIX, path).hashes
    data = path.read_bytes()
    expected = hashlib.md5(data, usedforsecurity=False).hexdigest() if name.endswith('.gba') else _expected_ra_hash(data)
    assert hashes['retroachievements_hash'] == expected
    assert hashes['libretro_crc'] == f'{zlib.crc32(data):08X}|crc'


@pytest.mark.parametrize('footer', (False, True))
@pytest.mark.parametrize(('name', 'code', 'expected'), (
    ('game.cci', b'CTR-P-FRIT', 'CTR-P-FRIT|serial'),
    ('game.3ds', b'CTR-P-FRIT', 'CTR-P-FRIT|serial'),
    ('game.cci', b'', None),
    ('game.zcci', b'CTR-P-FRIT', None),
))
def test_3ds_identifiers(name: str, code: bytes, expected: str | None, footer: bool, tmp_path: Path) -> None:
    '''The libretro identifier of a cartridge image MUST be the one that RetroArch finds, with and without a footer.

       RetroArch's detect_3ds_game() reads the product code at 0x150 of the NCCH header that the first partition of `.3ds` and
       `.cci` files starts with, here at 0x4000. If there is none, and for other extensions, the CRC32 of the whole file is used.'''
    data = bytearray(synthetic_cci(0x800_0000))
    data[0x4150:0x4150 + len(code)] = code
    if footer:
        data += Footer(padding_byte=0xff, removed=0x800_0000 - len(data)).to_bytes()
    path = tmp_path / name
    if name.endswith('.zcci'):
        write_zcci(path, bytes(data))
    else:
        path.write_bytes(data)

    format_id = ('nintendo-3ds-zcci' if name.endswith('.zcci') else CCI) + (SUFFIX if footer else '')
    assert _open(format_id, path).hashes['libretro_crc'] == (expected or f'{zlib.crc32(path.read_bytes()):08X}|crc')


@EACH_FILE
def test_conversion(name: str, original: str, untrimmed: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Conversion to an untrimmed format MUST give the original ROM, also if the target is compressed.'''
    rom = _open(untrimmed + SUFFIX, get_test_data(f'trim/rom-weaver-footer-{name}'))
    targets = ('nintendo-3ds-cci', 'nintendo-3ds-zcci') if untrimmed.startswith('nintendo-3ds') else (untrimmed,)

    for target in targets:
        path = tmp_path / f'full.{target.rpartition("-")[2] if len(targets) > 1 else name.rpartition(".")[2]}'
        _format(target).convert(rom, path)
        assert _detected(path) == [target]
        assert _open(target, path)['data'].read() == TRIM_ROMS[original].full()


@pytest.mark.parametrize(('name', 'module'), (('gba-ff.gba', 'gba'), ('ds.nds', 'ds'), ('dsi.dsi', 'ds'), ('3ds.cci', 'n3ds')))
def test_largest_size(name: str, module: str, tmp_path: Path) -> None:
    '''A footer MUST be accepted up to the largest full dump of the format, also without a limit for expanded data.'''
    read = {'gba': gba._read_gba_footer, 'ds': ds._read_ds_footer, 'n3ds': n3ds._read_cartridge_footer}[module]
    largest = {'gba': 64 << 20, 'ds': 512 << 20, 'n3ds': 8 << 30}[module]
    data = TRIM_ROMS[name].full()[:0x1000]
    limit = get_max_expanded_size()
    set_max_expanded_size(None)

    try:
        for extra in (0, 1):
            path = tmp_path / name
            path.write_bytes(data + Footer(padding_byte=0xff, removed=largest - len(data) + extra).to_bytes())
            with path.open('rb') as file:
                assert (read(file) is None) is bool(extra)
    finally:
        set_max_expanded_size(limit)


def test_expanded_limit(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''A file whose full dump exceeds the limit for expanded data MUST be treated like one without a footer.'''
    # This is a new file, as the formats of files that were checked before are cached.
    path = tmp_path / 'game.gba'
    path.write_bytes(get_test_data('trim/rom-weaver-footer-gba-ff.gba').read_bytes())
    limit = get_max_expanded_size()
    set_max_expanded_size(len(TRIM_ROMS['gba-ff.gba'].full()) - 1)
    try:
        assert _detected(path) == ['nintendo-gameboy-advance']
    finally:
        set_max_expanded_size(limit)


def _ips(offset: int, data: bytes) -> bytes:
    return b'PATCH' + offset.to_bytes(3) + len(data).to_bytes(2) + data + b'EOF'


def test_patched(get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''The footer MUST be that of the patched data, whose full dump is available, but not compared with DATs.'''
    data = get_test_data('trim/rom-weaver-footer-gba-ff.gba').read_bytes()
    path = tmp_path / 'game.gba'
    path.write_bytes(data)
    patch = tmp_path / 'game.ips'

    patch.write_bytes(_ips(0x1000, b'patched'))
    rom = _open(f'nintendo-gameboy-advance{SUFFIX}', path, autopatch=True)
    changed = data[:0x1000] + b'patched' + data[0x1007:]
    assert _read(rom, 'patched') == changed
    assert _read(rom, 'trimmed') == changed[:-12]
    assert _read(rom, 'data') == changed[:-12].ljust(len(TRIM_ROMS['gba-ff.gba'].full()), b'\xff')
    assert rom.padding_candidates() == ()

    for damaging in (_ips(len(data) - 1, bytes((data[-1] ^ 1,))), _ips(len(data), b'more')):
        patch.write_bytes(damaging)
        with pytest.raises(InvalidFormat):
            _open(f'nintendo-gameboy-advance{SUFFIX}', path, autopatch=True)


@pytest.mark.parametrize('autopatch', (False, True))
@EACH_FLAT_FILE
def test_candidates_without_patches(
    name: str, original: str, untrimmed: str, autopatch: bool, get_test_data: Callable[[str], Path],
) -> None:
    '''The full dump MUST be compared with DATs if patches are looked for, but there are none.'''
    rom = _open(untrimmed + SUFFIX, get_test_data(f'trim/rom-weaver-footer-{name}'), autopatch=autopatch)
    candidate, = rom.padding_candidates()
    assert candidate == Padding(size=TRIM_ROMS[original].size, byte=TRIM_ROMS[original].byte)


@pytest.mark.parametrize('untrimmed', sorted({entry[2] for entry in FILES}))
def test_metadata(untrimmed: str) -> None:
    '''The formats MUST only differ from their untrimmed counterparts where the footer requires it.'''
    plain, trimmed = _format(untrimmed).META, _format(untrimmed + SUFFIX).META
    for field in ('file_extensions', 'preferred_extension', 'platform', 'ra_hash', 'supports_softpatching'):
        assert getattr(plain, field) == getattr(trimmed, field), field
    assert trimmed.aliases == {f'{name}-rwt' for name in (untrimmed, *plain.aliases)}
    assert plain.trimming is not None and trimmed.trimming is not None
    assert (trimmed.trimming.sizes, trimmed.trimming.part) == (plain.trimming.sizes, 'trimmed')


@EACH_FILE
def test_trimming(name: str, original: str, untrimmed: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''Conversion of a full dump MUST give the same ROM as Rom Weaver, which converts back to the full dump.'''
    full = TRIM_ROMS[original].full()
    path = tmp_path / name
    if name.endswith('.zcci'):
        write_zcci(path, full)
    else:
        path.write_bytes(full)

    trimmed = tmp_path / f'trimmed-{name}'
    _format(untrimmed + SUFFIX).convert(_open(untrimmed, path), trimmed)
    assert _detected(trimmed) == [untrimmed + SUFFIX]
    rom = _open(untrimmed + SUFFIX, trimmed)
    part = 'uncompressed' if 'uncompressed' in rom else 'raw'
    assert _read(rom, part) == _read(_open(untrimmed + SUFFIX, get_test_data(f'trim/rom-weaver-footer-{name}')), part)
    assert _read(rom, 'data') == full


@pytest.mark.parametrize('source', ('cci', 'zcci'))
@pytest.mark.parametrize('footer', (True, False))
def test_3ds_trimming(footer: bool, source: str, get_test_data: Callable[[str], Path], tmp_path: Path) -> None:
    '''The 3DS formats MUST convert into each other, keeping the trimmed data and the footer.'''
    target = 'cci' if source == 'zcci' else 'zcci'
    expected = _read(_open(f'nintendo-3ds-cci{SUFFIX}', get_test_data('trim/rom-weaver-footer-3ds.cci')), 'raw')

    if footer:
        path = get_test_data(f'trim/rom-weaver-footer-3ds.{source}')
    elif source == 'zcci':
        path = write_zcci(tmp_path / 'full.zcci', TRIM_ROMS['3ds.cci'].full())
    else:
        path = tmp_path / 'full.cci'
        path.write_bytes(TRIM_ROMS['3ds.cci'].full())

    written = tmp_path / f'trimmed.{target}'
    _format(f'nintendo-3ds-{target}{SUFFIX}').convert(_open(f'nintendo-3ds-{source}{SUFFIX if footer else ""}', path), written)
    assert _detected(written) == [f'nintendo-3ds-{target}{SUFFIX}']
    assert _read(_open(f'nintendo-3ds-{target}{SUFFIX}', written), 'uncompressed') == expected


def test_gba_without_used_data(tmp_path: Path) -> None:
    '''The smallest size of a ROM MUST be kept if there is only padding after the header.'''
    path = tmp_path / 'game.gba'
    path.write_bytes(TRIM_ROMS['gba-ff.gba'].full()[:0xc0].ljust(0x20_0400, b'\xff'))
    trimmed = tmp_path / 'trimmed.gba'
    _format(GBA + SUFFIX).convert(_open(GBA, path), trimmed)
    assert trimmed.stat().st_size == 1024 + 12
    assert _read(_open(GBA + SUFFIX, trimmed), 'data') == path.read_bytes()


def _with_used_size(data: bytes, offset: int, size: int) -> bytes:
    changed = bytearray(data)
    changed[offset:offset + 4] = size.to_bytes(4, 'little')
    changed[0x15e:0x160] = gbatek_crc16(bytes(changed[:0x15e])).to_bytes(2, 'little')
    return bytes(changed)


@pytest.mark.parametrize('compressed', (False, True))
@pytest.mark.parametrize(('name', 'format_id', 'change', 'message'), (
    ('gba-ff.gba', GBA, lambda data: data.rstrip(b'\xff'), 'no padding'),
    ('ds.nds', DS, lambda data: data.rstrip(b'\xff'), 'no padding'),
    ('ds.nds', DS, lambda data: data[:-1] + b'\0', 'first that differs is at 0xfffff'),
    ('ds.nds', DS, lambda data: _with_used_size(data, 0x80, 0), 'is not possible'),
    ('ds.nds', DS, lambda data: _with_used_size(data, 0x80, len(data) + 1), 'is not possible'),
    ('ds-enhanced.nds', DS, lambda data: _with_used_size(data, 0x210, 0), 'is not possible'),
    # This is enough for the header of a DS ROM, but would cut into that of a DSi ROM.
    ('ds-enhanced.nds', DS, lambda data: _with_used_size(data, 0x210, 0xfff), 'is not possible'),
    ('dsi.dsi', DSI, lambda data: _with_used_size(data, 0x210, 0xfff), 'is not possible'),
    ('dsi.dsi', DSI, lambda data: data[:-1] + b'\0', 'first that differs is at 0x1ffffff'),
    ('3ds.cci', CCI, lambda data: data.rstrip(b'\xff'), 'no padding'),
    ('3ds.cci', CCI, lambda data: data[:-1] + b'\0', 'first that differs is at 0x7ffffff'),
))
def test_untrimmable(
    name: str, format_id: str, change: Callable[[bytes], bytes], message: str, compressed: bool, tmp_path: Path,
) -> None:
    '''A ROM whose trim could not be reversed MUST be rejected without writing anything.'''
    data = change(TRIM_ROMS[name].full())
    path = tmp_path / name

    if compressed:
        if format_id != CCI:
            pytest.skip('Only 3DS images have a compressed format')
        format_id = 'nintendo-3ds-zcci'
        path = write_zcci(tmp_path / 'game.zcci', data)
    else:
        path.write_bytes(data)

    rom = _open(format_id, path)
    with pytest.raises(InvalidFormat, match=message):
        _format(format_id + SUFFIX).convert(rom, tmp_path / 'trimmed')
    assert [entry.name for entry in tmp_path.iterdir()] == [path.name]


@pytest.mark.parametrize('name', ('ds.nds', 'ds-enhanced.nds'))
def test_ds_used_size(name: str, tmp_path: Path) -> None:
    '''The signature MUST be kept, and so MUST the DSi data of a ROM that has any.'''
    path = tmp_path / name
    path.write_bytes(TRIM_ROMS[name].full())
    trimmed = tmp_path / 'trimmed.nds'
    _format(DS + SUFFIX).convert(_open(DS, path), trimmed)
    assert trimmed.read_bytes()[:-12] == TRIM_ROMS[name].build()


@pytest.mark.parametrize('size', (0xff4, 0x1000))
def test_header_cut_by_footer(size: int, tmp_path: Path) -> None:
    '''An optional header that is only complete with the bytes of the footer MUST be left out, and MUST NOT prevent detection.'''
    data = synthetic_nds_rom(0x02, b'VTEE', 0)[:size]
    path = tmp_path / 'game.nds'
    path.write_bytes(data + Footer(padding_byte=0xff, removed=0x2_0000 - size).to_bytes())

    assert _detected(path) == [DS + SUFFIX]
    rom = _open(DS + SUFFIX, path)
    assert isinstance(rom, FlatROM)
    assert len(rom.headers) == (1 if size < 0x1000 else 2)
    assert _read(rom, 'trimmed') == data


@pytest.mark.parametrize('compressed', (False, True))
@pytest.mark.parametrize('magic', (b'RW\xff', b'RWT\x01\xff'))
def test_footer_in_partition(magic: bytes, compressed: bool, tmp_path: Path) -> None:
    '''An image whose last partition ends like a footer MUST have the format without one, as the partition is only complete with it.'''
    end = magic + (0x1000).to_bytes(5, 'little')
    end += zlib.crc32(end).to_bytes(4, 'little')
    data = synthetic_cci(0x800_0000)
    data = data[:-len(end)] + end
    path = tmp_path / ('game.zcci' if compressed else 'game.cci')
    if compressed:
        write_zcci(path, data)
    else:
        path.write_bytes(data)

    format_id = 'nintendo-3ds-zcci' if compressed else CCI
    assert _detected(path) == [format_id]
    assert _read(_open(format_id, path), 'data') == data


@pytest.mark.parametrize(('format_id', 'unit_code'), ((DS, 0x00), (DS, 0x02), (DSI, 0x03)))
def test_filesystem(format_id: str, unit_code: int, tmp_path: Path) -> None:
    '''The files in a DS or DSi ROM MUST be readable from the full dump that the footer describes.

       The tables follow GBATEK, DS Cartridge NitroROM and NitroARC File Systems.'''
    names = (8).to_bytes(4, 'little') + (0).to_bytes(2, 'little') + (1).to_bytes(2, 'little') + b'\x08file.txt\x00'
    addresses = (0x1_0000).to_bytes(4, 'little') + (0x1_0005).to_bytes(4, 'little')
    data = bytearray(synthetic_nds_rom(unit_code, b'ATEE', 0 if unit_code else None))
    data[0x1_0000:0x1_0005] = b'hello'
    for pointer, position, table in ((0x40, 0x1_1000, names), (0x48, 0x1_2000, addresses)):
        data[pointer:pointer + 8] = position.to_bytes(4, 'little') + len(table).to_bytes(4, 'little')
        data[position:position + len(table)] = table
    data[0x15e:0x160] = gbatek_crc16(bytes(data[:0x15e])).to_bytes(2, 'little')

    path = tmp_path / ('game.dsi' if format_id == DSI else 'game.nds')
    path.write_bytes(data + Footer(padding_byte=0xff, removed=0x10_0000).to_bytes())
    rom = _open(format_id + SUFFIX, path)
    assert isinstance(rom, (ds.NintendoDSRomWeaver, ds.NintendoDSiRomWeaver))
    assert rom.filesystem is not None
    assert rom['fs0'] is rom['data'] is rom.filesystem
    file = rom.filesystem.children['file.txt']
    assert isinstance(file, ROMFSFile)
    assert file.read() == b'hello'
    assert _read(rom, 'data') == bytes(data).ljust(len(data) + 0x10_0000, b'\xff')
