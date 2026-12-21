# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''NeoSD conversion vectors based on MAME hash/neogeo.xml and the NeoSD header.
   https://github.com/mamedev/mame/blob/master/hash/neogeo.xml
   https://github.com/carmiker/lithogen/blob/master/src/neowrite.c
'''

from contextlib import contextmanager
from typing import TYPE_CHECKING
lazy import runpy
lazy import struct
lazy import sys
lazy import zlib

lazy from dataclasses import replace
lazy from pathlib import Path
lazy from zipfile import ZipFile

import pytest

lazy from frit.core.formats._plugin.neosd import catalog_layouts
lazy from frit.core.formats.arcade.arcade import ArcadeROM
lazy from frit.core.formats.snk.neosd import NeoGeoAESNeoSD
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.systems import neogeo as _neogeo
lazy from frit.core.types.format import InvalidFormat
lazy from tests.helpers import private_rom_plugin

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import BinaryIO, Final

CHIPS: Final = frozendict({
    '123-p1.p1': b'ABCD', '123-s1.s1': b'S', '123-m1.m1': b'M', '123-v11.v11': b'abc', '123-v21.v21': b'ef',
    '123-c1.c1': b'135', '123-c2.c2': b'246', '123-c3.c3': b'7', '123-c4.c4': b'8',
})


def _image(path: Path, payload: bytes = b'ABCDSMabcef12345678', sizes: tuple[int, ...] = (4, 1, 1, 3, 2, 8)) -> NeoGeoAESNeoSD:
    header = bytearray(4096)
    struct.pack_into('<4s6I', header, 0, b'NEO\x01', *sizes)
    struct.pack_into('<I', header, 0x28, 0x123)
    path.write_bytes(header + payload)
    return NeoGeoAESNeoSD(path)


def _files(path: Path) -> dict[str, bytes]:
    with ZipFile(path) as z:
        return {name: z.read(name) for name in z.namelist()}


def test_generic(tmp_path: Path) -> None:
    source = _image(tmp_path / 'renamed.neo')
    part = source['patched']
    part.seek(7)
    target = tmp_path / 'output.zip'
    ArcadeROM.convert(source, target)
    assert part.tell() == 7
    expected = dict(CHIPS)
    del expected['123-c3.c3'], expected['123-c4.c4']
    assert _files(target) == expected | {'123-c1.c1': b'1357', '123-c2.c2': b'2468'}
    another = tmp_path / 'again.zip'
    ArcadeROM.convert(source, another)
    assert target.read_bytes() == another.read_bytes()
    with pytest.raises(FileExistsError):
        ArcadeROM.convert(source, target)
    rebuilt = tmp_path / 'rebuilt.neo'
    NeoGeoAESNeoSD.convert(ArcadeROM(target), rebuilt)
    assert rebuilt.read_bytes()[4096:] == source.path.read_bytes()[4096:]
    assert struct.unpack_from('<I', rebuilt.read_bytes(), 0x28) == (0x123,)


def test_catalog_and_dat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Reuse a synthetic wired layout with the same half-bank continuation used by Metal Slug.
    chips = _neogeo.socket_layout(tuple(_neogeo._identify(k, v) for k, v in CHIPS.items()))
    layout = _neogeo.Layout(name='demo', chips=(replace(chips[0], swap=True), *chips[1:]), year='2026', publisher='FRIT')
    assert any(game.name == 'mslug' and any(chip.swap for chip in game.chips) for game in _neogeo.builtin_catalog())
    monkeypatch.setattr(_neogeo, 'builtin_catalog', lambda: (layout,))
    assert FORMAT_REGISTRY['neosd'] is NeoGeoAESNeoSD
    source = _image(tmp_path / 'image.neo', b'CDABSMabcef12345678')
    named = tmp_path / 'known.zip'
    ArcadeROM.convert(source, named)
    assert _files(named) == CHIPS

    # The override has completely different labels and supplies CRC32 only.
    dat = tmp_path / 'layout.dat'
    records = ''.join(f'<rom name="socket{i}" size="{len(v)}" crc="{zlib.crc32(v):08x}"/>' for i, v in enumerate(CHIPS.values()))
    dat.write_text(f'<datafile><game name="custom">{records}<rom name="sm1.sm1"/></game></datafile>')
    with private_rom_plugin(monkeypatch, 'snk_neosd', {'layout_dat': str(dat)}):
        custom = tmp_path / 'custom.zip'
        ArcadeROM.convert(source, custom)
        assert _files(custom) == {f'socket{i}': data for i, data in enumerate(CHIPS.values())}
        rebuilt = tmp_path / 'again.neo'
        NeoGeoAESNeoSD.convert(ArcadeROM(custom), rebuilt)
        assert rebuilt.read_bytes()[4096:] == source.path.read_bytes()[4096:]
        # Bad chip content of the right size must never receive catalog filenames.
        source = _image(tmp_path / 'modified.neo', b'CDABSMabcef1234567X')
        other = tmp_path / 'modified.zip'
        ArcadeROM.convert(source, other)
        assert '123-p1.p1' in _files(other)
    assert catalog_layouts() == (layout,)


def test_dat_socket_layout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dat = tmp_path / 'override.dat'
    records = ''.join(f'<rom name="{k}" size="{len(v)}" crc="{zlib.crc32(v):08x}"/>' for k, v in CHIPS.items())
    invalid = ('<rom name="../escape" size="1" crc="11111111"/>', '<rom name="test-p1.p1"/>',
               '<rom name="other" size="1" crc="11111111"/>', '<rom name="test-s1.s1" size="1" crc="11111111"/>',
               records + records, '')
    games = ''.join(f'<game name="invalid">{items}</game>' for items in invalid)
    dat.write_text(f'<datafile>{games}<game name="demo">{records}</game></datafile>')
    source = _image(tmp_path / 'padded.neo', b'ABCDSMabc\xffef12345678', (4, 1, 1, 4, 2, 8))
    output = tmp_path / 'named.zip'
    with private_rom_plugin(monkeypatch, 'snk_neosd', {'layout_dat': str(dat)}):
        ArcadeROM.convert(source, output)
    assert _files(output) == CHIPS


@pytest.mark.parametrize('content', (None, '', '<datafile><game name="empty"/></datafile>'))
def test_unusable_dat(content: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dat = tmp_path / 'bad.dat'
    if content is not None:
        dat.write_text(content)
    with private_rom_plugin(monkeypatch, 'snk_neosd', {'layout_dat': str(dat)}), pytest.raises(InvalidFormat):
        catalog_layouts()


@pytest.mark.parametrize('names', (
    ('test-p1.p1', 'other-p1.p1'), ('test-p1.p1', 'test-c2.c2'), ('nothing',), ('test-m1.m1',),
    ('test-p1.p1', 'test-c1.c1'), ('a/test-p1.p1', 'b/test-c1.c1'), ('a/test-p1.p1', 'b/test-p1.p1'),
))
def test_invalid_set(names: tuple[str, ...], tmp_path: Path) -> None:
    path = tmp_path / 'game.zip'
    with ZipFile(path, 'w') as archive:
        for name in names:
            archive.writestr(name, b'abc')
    with pytest.raises(InvalidFormat):
        NeoGeoAESNeoSD.convert(ArcadeROM(path), tmp_path / 'out.neo')
    assert not (tmp_path / 'out.neo').exists()


def test_odd_sprite_region(tmp_path: Path) -> None:
    rom = _image(tmp_path / 'odd.neo', b'x', (0, 0, 0, 0, 0, 1))
    path = tmp_path / 'odd.zip'
    ArcadeROM.convert(rom, path)
    assert _files(path) == {'123-c1.c1': b'x'}
    rebuilt = tmp_path / 'odd-again.neo'
    NeoGeoAESNeoSD.convert(ArcadeROM(path), rebuilt)
    assert rebuilt.read_bytes()[4096:] == b'x'


def test_invalid_image_and_output_error(tmp_path: Path) -> None:
    target = tmp_path / 'out.zip'
    source = _image(tmp_path / 'bad.neo', b'')
    with pytest.raises(InvalidFormat, match='region sizes'):
        ArcadeROM.convert(source, target)
    assert not list(tmp_path.glob('out*'))


@pytest.mark.parametrize('direction', ('unpack', 'pack'))
def test_output_staged(direction: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Conversion output MUST NOT be visible while written, and a failed conversion MUST leave nothing.'''
    source: NeoGeoAESNeoSD | ArcadeROM = _image(tmp_path / 'source.neo')
    if direction == 'pack':
        ArcadeROM.convert(source, tmp_path / 'source.zip')
        source = ArcadeROM(tmp_path / 'source.zip')
    out = tmp_path / 'out'
    out.mkdir()
    target = out / ('game.zip' if direction == 'unpack' else 'game.neo')
    real = _neogeo.new_output
    fail = True

    @contextmanager
    def staged(path: Path) -> Iterator[BinaryIO]:
        with real(path) as output:
            yield output
            assert not path.exists()
            if fail:
                raise OSError('write failed')

    monkeypatch.setattr(_neogeo, 'new_output', staged)
    convert = (ArcadeROM if direction == 'unpack' else NeoGeoAESNeoSD).convert
    with pytest.raises(OSError, match='write failed'):
        convert(source, target)
    assert not list(out.iterdir())

    fail = False
    convert(source, target)
    assert list(out.iterdir()) == [target]


def test_shared_sample_bus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    chips = (_neogeo._identify('game-p1.p1', b'P'), _neogeo._identify('game-v1.v1', b'abcdef'))
    layout = _neogeo.Layout(name='shared', chips=_neogeo.socket_layout(chips), shared_v1=3)
    monkeypatch.setattr(_neogeo, 'builtin_catalog', lambda: (layout,))
    source = tmp_path / 'shared.zip'
    with ZipFile(source, 'w') as z:
        z.writestr(chips[0].name, b'P')
        z.writestr(chips[1].name, b'abcdef')
    image = tmp_path / 'shared.neo'
    NeoGeoAESNeoSD.convert(ArcadeROM(source), image)
    raw = image.read_bytes()
    assert raw[4096:] == b'Pabcabcdef'
    output = tmp_path / 'again.zip'
    ArcadeROM.convert(NeoGeoAESNeoSD(image), output)
    assert _files(output) == _files(source)
    image.write_bytes(raw[:4097] + b'X' + raw[4098:])
    output = tmp_path / 'modified.zip'
    ArcadeROM.convert(NeoGeoAESNeoSD(image), output)
    assert _files(output)['000-v11.v11'] == b'Xbc'


def test_invalid_header_during_conversion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    image = _image(tmp_path / 'image.neo')
    monkeypatch.setattr(_neogeo, '_read', lambda part: b'')
    with pytest.raises(InvalidFormat, match='header'):
        ArcadeROM.convert(image, tmp_path / 'invalid.zip')


def test_regenerate_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    script = Path(__file__).resolve().parents[4] / 'tools' / 'neogeo-catalog.py'
    rom = '<rom name="part.bin" offset="0x0" size="0x2" crc="12345678" sha1="abc" loadflag="load16_word_swap"/>'
    swapped = rom.replace('offset="0x0"', 'offset="0x2"')
    continuation = '<rom offset="0" size="2" loadflag="continue"/>'
    areas = (
        ('supported', 'maincpu', swapped + continuation),
        ('sparse', 'maincpu', rom.replace('offset="0x0"', 'offset="0x4"')),
        ('missing', 'maincpu', swapped),
        ('protected', 'audiocrypt', rom),
        ('unsupported', 'maincpu', rom.replace('load16_word_swap', 'load32_byte')),
        ('unequal', 'sprites', rom.replace('load16_word_swap', 'load16_byte')),
    )
    games = ''.join(f'<software name="{name}"><part><dataarea name="{region}">{chips}</dataarea></part></software>'
                    for name, region, chips in areas)
    xml = tmp_path / 'source.xml'
    xml.write_text(f'<softwarelist>{games}<software name="empty"/></softwarelist>')
    monkeypatch.setattr(sys, 'argv', [str(script), str(xml)])
    runpy.run_path(str(script), run_name='__main__')
    rows = [row for row in capsys.readouterr().out.splitlines() if not row.startswith('#')]
    assert rows == ['@supported\t\t\t\t0', '0 0 4 1 12345678 abc part.bin']
