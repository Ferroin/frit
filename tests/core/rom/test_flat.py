# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.flat.'''

from dataclasses import replace
from typing import TYPE_CHECKING
lazy import gzip
lazy import hashlib
lazy import zlib

lazy from io import BytesIO
lazy from shutil import copyfile
lazy from zipfile import ZipFile

import pytest

from frit.core.file import SharedFileView, open_file
from frit.core.formats.doom.doom import BEX, DeHackEd
from frit.core.formats.j2me.midp import JAD
from frit.core.formats.lowresnx.lowresnx import LowResNX
from frit.core.formats.nintendo.gameboy import GameBoyColor
from frit.core.formats.sega.sms import SMSModern
from frit.core.types.format import FormatMatch
lazy from frit.core.file.container.gzip import GZip
lazy from frit.core.file.patch.ips import IPSPatch
lazy from frit.core.formats.atari.a2600 import Atari2600
lazy from frit.core.formats.atari.a5200 import Atari5200
lazy from frit.core.formats.bandai.wonderswan import WonderSwanWSR
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom import flat
lazy from frit.core.rom.base import ROMViewRole, ViewDerivation
lazy from frit.core.rom.flat import HeaderROM
lazy from frit.core.rom.hash import ContainerHash, RecordedDigest
lazy from tests.helpers import canonical_files

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from frit.core.rom.flat import FlatROM


@pytest.mark.parametrize('cls, name, expected', (
    (GameBoyColor, 'synthetic.sms', FormatMatch.BAD_STRUCTURE),
    (SMSModern, 'short.sms', FormatMatch.INVALID),
    (SMSModern, 'synthetic.sms', FormatMatch.FULL_MATCH),
))
def test_match_preserves_position(
    cls: type[FlatROM], name: str, expected: FormatMatch, get_test_data: Callable[[str], Path], tmp_path: Path,
) -> None:
    '''Format matching MUST restore the caller's file position whatever the result.'''
    path = tmp_path / name

    if name == 'short.sms':
        path.write_bytes(b'\0' * 1000)
    else:
        copyfile(get_test_data(name), path)

    info = open_file(path)
    info.file.seek(5)
    assert cls._match_format(info) == expected
    assert info.file.tell() == 5


@pytest.mark.parametrize('name, expected', (
    ('game.a26', FormatMatch.EXTENSION_MATCH),
    ('game.bin', FormatMatch.POSSIBLE_MATCH),
    ('game.md', FormatMatch.NO_MATCH),
))
def test_headerless_match_limited_to_extension(name: str, expected: FormatMatch, tmp_path: Path) -> None:
    '''Formats without headers MUST NOT report a better match than the extension check provides.'''
    path = tmp_path / name
    path.write_bytes(b'\0' * 4096)
    assert Atari2600.file_match(path) == expected


def test_headerless_size_mismatch_invalid(tmp_path: Path) -> None:
    '''Formats without headers MUST still reject files of an unsupported size.'''
    path = tmp_path / 'game.a26'
    path.write_bytes(b'\0' * 100)
    assert Atari2600.file_match(path) == FormatMatch.INVALID


def test_partial_header_match_beats_headerless(tmp_path: Path) -> None:
    '''A partially valid header match MUST outrank formats without headers.'''
    data = bytearray(0x8000)
    data[0x7ff0:0x7ff8] = b'TMR SEGA'
    data[0x7fff] = 0x4c
    path = tmp_path / 'game.sms'
    path.write_bytes(data)
    detected = tuple(map(lambda x: x[0], FORMAT_REGISTRY.detect_format(path)))
    assert Atari5200 not in detected
    assert SMSModern in detected


def test_headerless_mismatch_not_opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Formats without headers MUST NOT open a file whose extension does not match.'''
    path = tmp_path / 'game.md'
    path.write_bytes(b'\0' * 4096)

    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError('file opened for a header-less format with a mismatched extension')

    monkeypatch.setattr(flat, 'open_file', fail)
    assert Atari2600.file_match(path) == FormatMatch.NO_MATCH


def _sms_rom(tmp_path: Path, size: int, product: bytes = b'\0\0') -> Path:
    '''Write a zero-filled Master System ROM whose header reports a 32 KiB ROM size.'''
    data = bytearray(size)
    data[0x7ff0:0x7ff8] = b'TMR SEGA'
    data[0x7ffc:0x7ffe] = product
    data[0x7fff] = 0x4c  # Export Master System region, 32 KiB size code.
    path = tmp_path / 'game.sms'
    path.write_bytes(data)
    return path


@pytest.mark.parametrize('size, product, expected', (
    (0x8000, b'\0\0', FormatMatch.FULL_MATCH),
    (0x10000, b'\0\0', FormatMatch.SIZE_MISMATCH),
    (0x10000, b'RK', FormatMatch.PARTIAL_STRUCTURE_MATCH),
))
def test_size_mismatch_match(size: int, product: bytes, expected: FormatMatch, tmp_path: Path) -> None:
    '''ROM size check failures alone MUST yield SIZE_MISMATCH, while other validation failures MUST still yield a partial match.'''
    assert SMSModern.file_match(_sms_rom(tmp_path, size, product)) == expected


def test_size_mismatch_ranking() -> None:
    '''SIZE_MISMATCH MUST rank above partial structure matches and below full structure matches.'''
    assert FormatMatch.PARTIAL_STRUCTURE_MATCH < FormatMatch.SIZE_MISMATCH < FormatMatch.STRUCTURE_MATCH < FormatMatch.FULL_MATCH


def test_skip_container_formats(tmp_path: Path) -> None:
    '''Excluded container formats MUST NOT be used when detecting or loading a ROM.'''
    compressed = tmp_path / 'game.a26.gz'
    compressed.write_bytes(gzip.compress(bytes(4096)))
    archive = tmp_path / 'set.zip'

    with ZipFile(archive, 'w') as output:
        output.writestr('game.a26', bytes(4096))

    assert Atari2600.file_match(compressed) == FormatMatch.EXTENSION_MATCH
    assert Atari2600.file_match(compressed, skip_container_formats=('gz',)) == FormatMatch.NO_MATCH
    assert FORMAT_REGISTRY.detect_format(archive, formats=('atari-2600',)) == [(Atari2600, FormatMatch.EXTENSION_MATCH)]
    assert FORMAT_REGISTRY.detect_format(archive, formats=('atari-2600',), skip_container_formats=('zip',)) == []

    rom = Atari2600(compressed, skip_container_formats=('gzip',))
    assert rom.skip_container_formats == frozenset({'gzip'})
    assert rom['raw'].read() == compressed.read_bytes()
    assert Atari2600(archive).path == archive / 'game.a26'
    assert Atari2600(archive, skip_container_formats=('zip',)).path == archive


def test_ignore_extensions_flat_rom(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''FlatROM detection with ignore_extensions=True MUST run heuristic checks and report STRUCTURE_MATCH for headers.'''
    sms = _sms_rom(tmp_path, 0x8000, b'\0\0')
    sms_renamed = tmp_path / 'sms_rom.dat'
    sms_renamed.write_bytes(sms.read_bytes())

    assert SMSModern.file_match(sms, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH
    assert SMSModern.file_match(sms_renamed, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH

    a26_path = tmp_path / 'game.dat'
    a26_path.write_bytes(bytearray(4096))

    assert Atari2600.file_match(a26_path) == FormatMatch.NO_MATCH
    assert Atari2600.file_match(a26_path, ignore_extensions=True) == FormatMatch.NO_MATCH

    a26_heuristic_path = tmp_path / 'game2.dat'
    a26_heuristic_path.write_bytes(bytearray(4096))
    monkeypatch.setattr(Atari2600, '_heuristic_match', classmethod(lambda cls, file, size: True))
    assert Atari2600.file_match(a26_heuristic_path, ignore_extensions=True) == FormatMatch.HEURISTIC_MATCH


def test_match_views_unpatched(tmp_path: Path) -> None:
    '''An unpatched flat ROM MUST provide only its stored file as a view.'''
    rom = SMSModern(_sms_rom(tmp_path, 0x8000), autopatch=True)

    assert tuple((view.part, view.role, view.name) for view in rom.match_views) == (('raw', ROMViewRole.STORED, 'game.sms'),)
    assert rom.match_views[0].data is rom['raw']
    assert rom.match_views[0].derivations == frozenset()
    assert rom.match_views[0].path == rom.path
    assert rom.match_unreproducible == frozenset()


def test_match_views_patched(tmp_path: Path) -> None:
    '''A patched flat ROM MUST provide only its patched data as a DERIVED view.'''
    path = _sms_rom(tmp_path, 0x8000)
    original = path.read_bytes()
    patched = b'\xff' + original[1:]
    patch = tmp_path / 'fix.ips'
    patch.write_bytes(IPSPatch.generate(BytesIO(original), BytesIO(patched)))
    rom = SMSModern(path, patches=(patch,))

    view, = rom.match_views
    assert (view.part, view.role) == ('patched', ROMViewRole.DERIVED)
    assert view.derivations == {ViewDerivation.PATCHED}
    assert view.path is None
    view.data.seek(0)
    assert view.data.read() == patched


def test_match_views_patched_copier_header(tmp_path: Path) -> None:
    '''A patched ROM with a copier header MUST provide both the patched image and its patched payload.'''
    header = b'NES\x1a' + bytes((1, 1)) + bytes(10)
    original = header + bytes(24 * 1024)
    patched = header + b'\xff' + original[len(header) + 1:]
    path = tmp_path / 'game.nes'
    path.write_bytes(original)
    patch = tmp_path / 'fix.ips'
    patch.write_bytes(IPSPatch.generate(BytesIO(original), BytesIO(patched)))
    rom = FORMAT_REGISTRY['nintendo-entertainment-system-ines'](path, patches=(patch,))

    assert tuple((view.part, view.role) for view in rom.match_views) == (
        ('patched', ROMViewRole.DERIVED), ('data', ROMViewRole.DERIVED),
    )
    whole, payload = rom.match_views
    assert whole.derivations == {ViewDerivation.PATCHED}
    assert payload.derivations == {ViewDerivation.PATCHED, ViewDerivation.HEADER_REMOVED}
    assert whole.path is payload.path is None
    whole.data.seek(0)
    payload.data.seek(0)
    assert whole.data.read() == patched
    assert payload.data.read() == patched[len(header):]


def test_match_views_copier_header(get_test_data: Callable[[str], Path]) -> None:
    '''A ROM with a copier header MUST provide the data without the header as a DERIVED view.'''
    rom = FORMAT_REGISTRY['nintendo-entertainment-system-ines'](get_test_data('240pee.nes'))

    assert tuple((view.part, view.role) for view in rom.match_views) == (('raw', ROMViewRole.STORED), ('data', ROMViewRole.DERIVED))
    assert rom.match_views[1].data.size == rom['raw'].size - 0x10
    assert tuple((view.derivations, view.path) for view in rom.match_views) == (
        (frozenset(), rom.path), (frozenset({ViewDerivation.HEADER_REMOVED}), None),
    )
    data = rom.path.read_bytes()
    assert rom.hashes['sha256'] == hashlib.sha256(data).hexdigest()
    assert set(rom.hashes.components) == {'raw'}
    assert rom.hashes.components['raw']['sha256'] == hashlib.sha256(data[0x10:]).hexdigest()
    assert rom.hashes['retroachievements_hash'] == hashlib.md5(data[0x10:], usedforsecurity=False).hexdigest()

    rom._parts['data'] = rom['patched']

    assert tuple(view.part for view in rom.match_views) == ('raw',)



def test_canonical_data(get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Only ROMs of a format that declares an extension, and that have a header, MUST have canonical data.'''
    fmt = FORMAT_REGISTRY['nintendo-entertainment-system-ines']
    assert isinstance(fmt, type) and issubclass(fmt, HeaderROM)
    path = get_test_data('240pee.nes')
    assert canonical_files(fmt(path)) == {'.nes': path.read_bytes()[0x10:]}

    rom = fmt(path)
    rom._parts['data'] = rom['patched']
    assert rom.canonical_data is None

    monkeypatch.setattr(fmt, 'META', replace(fmt.META, canonical_extension=None))
    assert fmt(path).canonical_data is None


def test_header_rom_forwards_patch_limits(get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''HeaderROM MUST pass keyword arguments such as patch_limits on to FlatROM.'''
    import frit.core.rom.flat as flat_module

    from frit.core.file.patch import PatchLimits

    seen: list[object] = []
    real = flat_module.open_file

    def recording(*args: object, **kwargs: object) -> object:
        seen.append(kwargs.get('patch_limits'))
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(flat_module, 'open_file', recording)
    limits = PatchLimits(max_output_size=1 << 20)
    cls = FORMAT_REGISTRY['nintendo-entertainment-system-ines']
    assert isinstance(cls, type) and issubclass(cls, HeaderROM)
    cls(get_test_data('240pee.nes'), patch_limits=limits)
    assert seen == [limits]

def test_footer_hashes(tmp_path: Path) -> None:
    data = b'program'
    image = data + b'WSRF' + bytes(28)
    path = tmp_path / 'sample.wsr'
    path.write_bytes(image)
    rom = WonderSwanWSR(path)

    assert rom.hashes['sha256'] == hashlib.sha256(image).hexdigest()
    assert rom.hashes.components['raw']['sha256'] == hashlib.sha256(data).hexdigest()


def test_gzip_container_hashes(tmp_path: Path) -> None:
    first = gzip.compress(b'abc', mtime=0)
    second = gzip.compress(bytes(4096), mtime=0)
    path = tmp_path / 'game.a26.gz'
    path.write_bytes(first + second + bytes(2))
    rom = Atari2600(path)

    assert rom.hashes['sha256'] == hashlib.sha256(b'abc' + bytes(4096)).hexdigest()
    assert rom.hashes.components == {}
    assert rom.hashes.serializable_info == {
        'crc32': rom.hashes['crc32'], 'md5': rom.hashes['md5'], 'sha1': rom.hashes['sha1'], 'sha256': rom.hashes['sha256'],
        'retroachievements_hash': rom.hashes['retroachievements_hash'], 'libretro_crc': rom.hashes['libretro_crc'],
        'libretro_derived_id': rom.hashes['libretro_crc'], 'components': {},
        'container': {
            'game.a26.gz:member01:crc32': {'type': 'crc32', 'value': '352441c2', 'valid': True},
            'game.a26.gz:member02:crc32': {'type': 'crc32', 'value': 'c71c0011', 'valid': True},
        },
    }


def test_gzip_bad_trailer_hash(tmp_path: Path) -> None:
    member = bytearray(gzip.compress(b'abc', mtime=0))
    member[-8] ^= 1
    path = tmp_path / 'game.a26.gz'
    path.write_bytes(member)
    stored = GZip(path).recorded_hashes()['member01:crc32']
    assert (stored.type, stored.value, stored.valid) == ('crc32', '352441c3', False)


def test_zip_member_recorded_crc(tmp_path: Path) -> None:
    '''A ROM stored unchanged in a ZIP member MUST take its CRC32 from the archive, unless it is patched.'''
    path = tmp_path / 'game.zip'
    with ZipFile(path, 'w') as archive:
        archive.writestr('game.a26', b'abc' + bytes(4093))

    member = path / 'game.a26'
    rom = Atari2600(member)
    crc = f'{zlib.crc32(b"abc" + bytes(4093)):08x}'
    assert rom._whole_storage_digests == {'game.a26:crc32': RecordedDigest(type='crc32', value=crc)}
    assert rom.hashes['crc32'] == crc
    assert rom.hashes.container == {'game.a26:crc32': ContainerHash(type='crc32', value=crc, valid=None)}

    patch = tmp_path / 'game.ips'
    patch.write_bytes(b'PATCH\x00\x00\x00\x00\x01xEOF')
    patched = Atari2600(member, patches=(patch,))
    assert patched._whole_storage_digests == {}
    assert patched.hashes.container == {'game.a26:crc32': ContainerHash(type='crc32', value=crc, valid=True)}


@pytest.mark.parametrize('ignore_extensions', (False, True))
def test_text_probes_bound_reads_and_restore_cursor(
    ignore_extensions: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    path = tmp_path / 'ordinary.txt'
    path.write_bytes(b'Generic-Attribute: ordinary text\n' * 8192)
    read = SharedFileView.read
    bytes_read = 0

    def count_read(view: SharedFileView, size: int = -1) -> bytes:
        nonlocal bytes_read
        data = read(view, size)
        bytes_read += len(data)
        return data

    with open_file(path) as info:
        monkeypatch.setattr(SharedFileView, 'read', count_read)
        info.file.seek(23)
        for fmt in (BEX, DeHackEd, JAD, LowResNX):
            assert fmt.file_match(info, ignore_extensions=ignore_extensions) == FormatMatch.NO_MATCH
            assert info.file.tell() == 23
        assert bytes_read <= 52 * 1024
