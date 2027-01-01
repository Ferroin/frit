# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.dat.match.

   Expected hash values are computed independently with hashlib and zlib.'''

import hashlib
import zlib

from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, ClassVar, cast
lazy import gzip

lazy from io import BytesIO

import pytest

from frit.core.dat.types import FILE_HASHES, MATCH_HASHES, DatabaseEntry, DumpStatus, EntryItem, ItemKind
from frit.core.rom.base import ROMFile, ROMView, ROMViewRole, ViewDerivation
from tests.helpers import UNDERIVED_META, IdentifierROM, ViewHashes
lazy from frit.core.dat.match import (
    DEFAULT_MIN_MATCH,
    DERIVED_IDENTIFIERS,
    DIRECT_IDENTIFIERS,
    IDENTIFIERS,
    RECORDED_IDENTIFIER_NAMES,
    RECORDED_IDENTIFIERS,
    ItemMatch,
    MatchKind,
    MatchSubject,
    ROMMatcher,
    SubjectView,
    entry_kind,
    is_checkable,
    item_matches_view,
    required_items,
    unmatched_items,
)
lazy from frit.core.registry import FORMAT_REGISTRY
lazy from frit.core.rom.hash import IDENTIFIER_HASHES, OPTIONAL_HASHES, hash_data
lazy from tests.disc_descriptors import DescriptorTrack, cbn_image, write_ccd, write_companion_cue

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final, Self

    from frit.core.rom.base import ROM

DATA: Final = b'frit test data'


@dataclass(slots=True, kw_only=True)
class FakeROM:
    '''Stand-in for a ROM providing only what MatchSubject uses.'''
    META: ClassVar[SimpleNamespace] = UNDERIVED_META
    views: tuple[ROMView, ...] = ()
    unreproducible: frozenset[str] = frozenset()
    hashes: ViewHashes = field(default_factory=ViewHashes)
    path: Path = Path('game.bin')
    serial: object = None

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        return self.views

    @property
    def match_unreproducible(self: Self) -> frozenset[str]:
        return self.unreproducible


def view(
    data: bytes = DATA, *, name: str = 'game.bin', role: ROMViewRole = ROMViewRole.STORED, hashes: tuple[str, ...] = FILE_HASHES,
) -> SubjectView:
    return SubjectView(ROMView(name=name, role=role, data=ROMFile(file=BytesIO(data), name=name), part='raw'), hashes)


def digest(name: str) -> str:
    '''Return the value of one of the MATCH_HASHES for DATA, skipping the test if the package it needs is missing.'''
    if name in OPTIONAL_HASHES:
        module = pytest.importorskip(OPTIONAL_HASHES[name])
        return cast('str', getattr(module, name)(DATA).hexdigest())

    if name == 'crc32':
        return f'{zlib.crc32(DATA):08x}'

    if name == 'blake2b_256':
        return hashlib.blake2b(DATA, digest_size=32).hexdigest()

    return hashlib.new(name, DATA, usedforsecurity=False).hexdigest()


def test_match_kind_order() -> None:
    '''Match kinds MUST be ordered from weakest to strongest.'''
    assert list(MatchKind) == sorted(MatchKind)
    assert MatchKind.NAME < MatchKind.DERIVED_IDENTIFIER < MatchKind.IDENTIFIER < MatchKind.PARTIAL < MatchKind.DERIVED < MatchKind.EXACT
    assert DEFAULT_MIN_MATCH is MatchKind.DERIVED_IDENTIFIER


def test_subject_view() -> None:
    '''Subject views MUST expose their view and compute the hashes of its whole data once.'''
    subject = view(name='file.bin', role=ROMViewRole.DERIVED)
    subject.view.data.read(4)

    assert subject.name == 'file.bin'
    assert subject.role is ROMViewRole.DERIVED
    assert subject.size == len(DATA)
    assert subject.hashes == {
        'sha256': hashlib.sha256(DATA).hexdigest(),
        'sha1': hashlib.sha1(DATA, usedforsecurity=False).hexdigest(),
        'md5': hashlib.md5(DATA, usedforsecurity=False).hexdigest(),
        'crc32': f'{zlib.crc32(DATA):08x}',
    }
    assert subject.hashes is subject.hashes
    assert subject.derivations == frozenset()
    assert subject.path is None
    assert subject.info == {'name': 'file.bin', 'role': ROMViewRole.DERIVED, 'derivations': (), 'part': 'raw', 'size': len(DATA)}


def test_subject_view_origin() -> None:
    '''Subject views MUST expose the derivations and path of their view, and list the derivations in a fixed order.'''
    data = ROMFile(file=BytesIO(DATA), name='game.bin')
    derivations = frozenset({ViewDerivation.PATCHED, ViewDerivation.HEADER_REMOVED})
    derived = SubjectView(ROMView(name='game.bin', role=ROMViewRole.DERIVED, data=data, derivations=derivations))
    stored = SubjectView(ROMView(name='game.bin', role=ROMViewRole.STORED, data=data, path=Path('game.bin')))

    assert (derived.derivations, derived.path) == (derivations, None)
    assert derived.info['derivations'] == (ViewDerivation.HEADER_REMOVED, ViewDerivation.PATCHED)
    assert (stored.derivations, stored.path) == (frozenset(), Path('game.bin'))


@pytest.mark.parametrize('sheet', ('cue', 'ccd'))
@pytest.mark.parametrize('companions', ('listed', 'unlisted', 'different'))
def test_match_companion_files(sheet: str, companions: str, tmp_path: Path) -> None:
    '''The companion files of a disc MUST match by their own data, and be required if the entry lists them.'''
    if sheet == 'cue':
        path = write_companion_cue(tmp_path)
        extensions, extra = ('.cue', '.bin'), ['.cdt', '.sbi']
    else:
        track = DescriptorTrack(number=1, mode='MODE1', data=bytes(2352), lba=0)
        path = write_ccd(tmp_path, (track,), sub=bytes(96))
        extensions, extra = ('.ccd', '.img'), ['.sub']

    items = []
    for extension in (*extensions, *(() if companions == 'unlisted' else extra)):
        data = path.with_suffix(extension).read_bytes()
        if companions == 'different' and extension == extra[-1]:
            data = data[:-1] + b'?'
        digest = hashlib.sha1(data, usedforsecurity=False).hexdigest()
        items.append(EntryItem(name=f'Game{extension}', size=len(data), hashes=frozendict({'sha1': digest})))

    subject = MatchSubject(FORMAT_REGISTRY[f'unknown-{sheet}'](path))
    matches = tuple(
        ItemMatch(item=item, view=view, matched=matched)
        for item in items for view in subject.views if (matched := item_matches_view(item, view)) is not None
    )
    expected = [item.name for item in items if companions != 'different' or not item.name.endswith(extra[-1])]
    assert [match.item.name for match in matches] == expected
    assert [match.view.path for match in matches if match.view is not None] == [path.with_suffix(Path(name).suffix) for name in expected]
    assert entry_kind(DatabaseEntry(name='Game', items=tuple(items)), matches, subject.unreproducible) is (
        MatchKind.PARTIAL if companions == 'different' else MatchKind.EXACT
    )


@pytest.mark.parametrize(('name', 'kind'), (('disc.cbn', 'DERIVED'), ('disc.bin.gz', 'EXACT')))
def test_match_compressed_track(name: str, kind: str, tmp_path: Path) -> None:
    '''A track MUST match by its decompressed data, as DERIVED if FRIT decodes it from another disc image format.'''
    from tests.core.formats.sony.conftest import Disc, build_track, exe

    data = build_track(Disc(files={'PSX.EXE': exe()}))
    (tmp_path / name).write_bytes(cbn_image(data) if name.endswith('.cbn') else gzip.compress(data))
    cue = tmp_path / 'disc.cue'
    cue.write_text(f'FILE "{name}" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', encoding='ascii')
    items = tuple(
        EntryItem(name=item, size=len(content), hashes=frozendict({'sha1': hashlib.sha1(content, usedforsecurity=False).hexdigest()}))
        for item, content in (('Game.cue', cue.read_bytes()), ('Game.bin', data))
    )

    subject = MatchSubject(FORMAT_REGISTRY['sony-playstation-1-cue'](cue))
    matches = tuple(
        ItemMatch(item=item, view=view, matched=matched)
        for item in items for view in subject.views if (matched := item_matches_view(item, view)) is not None
    )
    assert [match.item.name for match in matches] == ['Game.cue', 'Game.bin']
    assert entry_kind(DatabaseEntry(name='Game', items=items), matches, subject.unreproducible) is MatchKind[kind]


def test_match_subject() -> None:
    '''Match subjects MUST wrap the views of the ROM and provide its usable identifiers and serial.'''
    rom = FakeROM(
        views=(view().view,),
        unreproducible=frozenset({'.cue'}),
        hashes=ViewHashes({'retroachievements_hash': 'Not Supported', 'libretro_crc': 'ABC|serial'}),
        serial='SLUS-00001',
    )
    subject = MatchSubject(cast('ROM', rom))

    assert subject.rom is cast('object', rom)
    assert tuple(v.view for v in subject.views) == rom.views
    assert subject.unreproducible == frozenset({'.cue'})
    assert subject.serial == 'SLUS-00001'
    assert subject.identifier('retroachievements_hash') is None
    assert subject.identifier('libretro_crc') == 'ABC|serial'

    rom.hashes['libretro_crc'] = 'changed'
    assert subject.identifier('libretro_crc') == 'ABC|serial'

    with pytest.raises(KeyError):
        subject.identifier('crc32')


@pytest.mark.parametrize('serial', (None, '', 7))
def test_match_subject_without_serial(serial: object) -> None:
    '''ROMs without a non-empty string serial number MUST have no serial.'''
    assert MatchSubject(cast('ROM', FakeROM(serial=serial))).serial is None


def test_identifiers() -> None:
    '''The identifiers MUST use the names used by frit.core.'''
    assert set(IDENTIFIERS) == IDENTIFIER_HASHES
    assert DIRECT_IDENTIFIERS == ('retroachievements_hash', 'libretro_crc')
    assert DERIVED_IDENTIFIERS == {'libretro_derived_id': 'libretro_crc'}
    assert IDENTIFIERS == (*DIRECT_IDENTIFIERS, *DERIVED_IDENTIFIERS)
    assert RECORDED_IDENTIFIERS['libretro_derived_id'] == RECORDED_IDENTIFIERS['libretro_crc']
    assert tuple(RECORDED_IDENTIFIERS) == IDENTIFIERS
    assert RECORDED_IDENTIFIER_NAMES == {'retroachievements_hash', 'libretro_crc', 'libretro_serial'}
    assert RECORDED_IDENTIFIER_NAMES.isdisjoint(MATCH_HASHES)


@pytest.mark.parametrize('derived_first', (False, True))
def test_identifier_order(derived_first: bool) -> None:
    '''The derived libretro ID MUST only be used if it is separate and matches by it are wanted, in the order given by the ROM.'''
    rom = IdentifierROM('A', 'B', derived_first=derived_first, path=Path('game.bin'))
    subject = MatchSubject(cast('ROM', rom))
    order = ('libretro_derived_id', 'libretro_crc') if derived_first else ('libretro_crc', 'libretro_derived_id')

    assert subject.has_distinct_derived_identifier('libretro_derived_id')
    assert subject.prefer_derived_identifier('libretro_derived_id') is derived_first
    for minimum in MatchKind:
        expected = order if minimum <= MatchKind.DERIVED_IDENTIFIER else ('libretro_crc',)
        assert subject.identifier_order('retroachievements_hash', minimum) == ('retroachievements_hash',)
        assert subject.identifier_order('libretro_crc', minimum) == expected
        assert subject.without_fallback().identifier_order('libretro_crc', minimum) == expected[:1]
    assert rom.computed == []

    for method in (subject.has_distinct_derived_identifier, subject.prefer_derived_identifier):
        with pytest.raises(KeyError):
            method('libretro_crc')
    with pytest.raises(KeyError):
        subject.identifier_order('libretro_derived_id', MatchKind.NAME)


@pytest.mark.parametrize('meta', (UNDERIVED_META, SimpleNamespace(libretro_derived_id=ViewHashes, lr_crc=ViewHashes, trimming=None)))
def test_identifier_order_same(meta: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A derived libretro ID that is always the libretro ID MUST NOT be used.'''
    monkeypatch.setattr(FakeROM, 'META', meta)
    subject = MatchSubject(cast('ROM', FakeROM()))
    assert not subject.has_distinct_derived_identifier('libretro_derived_id')
    assert not subject.prefer_derived_identifier('libretro_derived_id')
    assert subject.identifier_order('libretro_crc', MatchKind.NAME) == ('libretro_crc',)


def test_without_fallback_shares() -> None:
    '''What a subject without fallbacks computes MUST be shared with the original subject.'''
    rom = IdentifierROM('A', 'Not Supported', derived_first=True, path=Path('game.bin'), views=(view().view,))
    subject = MatchSubject(cast('ROM', rom))
    first = subject.without_fallback()

    assert first.views is subject.views
    assert first.identifier('libretro_derived_id') is None
    assert subject.identifier('libretro_derived_id') is None
    assert subject.identifier('libretro_crc') == first.identifier('libretro_crc') == 'A'
    assert rom.computed == ['libretro_derived_id', 'libretro_crc']


@pytest.mark.parametrize('item, expected', (
    (EntryItem(name='a', size=len(DATA), hashes=frozendict({'crc32': f'{zlib.crc32(DATA):08x}'})), frozenset({'crc32'})),
    (EntryItem(name='a', hashes=frozendict({
        'crc32': f'{zlib.crc32(DATA):08x}', 'md5': hashlib.md5(DATA, usedforsecurity=False).hexdigest(),
    })), frozenset({'crc32', 'md5'})),
    (EntryItem(name='a', size=1, hashes=frozendict({'crc32': f'{zlib.crc32(DATA):08x}'})), None),
    (EntryItem(name='a', hashes=frozendict({'crc32': f'{zlib.crc32(DATA):08x}', 'sha1': '0' * 40})), None),
    (EntryItem(name='a', size=len(DATA)), None),
    (EntryItem(name='a', hashes=frozendict({'retroachievements_hash': '0' * 32})), None),
))
def test_item_matches_view(item: EntryItem, expected: frozenset[str] | None) -> None:
    '''Files MUST match only if their size and every recorded file hash match, and at least one hash is recorded.'''
    assert item_matches_view(item, view()) == expected


@pytest.mark.parametrize('name', MATCH_HASHES)
def test_match_single_hash(name: str) -> None:
    '''Every hash MUST be usable on its own, without computing or comparing the others.'''
    value = digest(name)
    subject = MatchSubject(cast('ROM', FakeROM(views=(view().view,))), (name,))
    selected, = subject.views
    others = dict.fromkeys(MATCH_HASHES, '0')

    assert subject.hashes == selected.hash_names == (name,)
    assert selected.hashes == {name: value}
    assert item_matches_view(EntryItem(name='a', hashes=frozendict(others | {name: value})), selected) == frozenset({name})
    assert item_matches_view(EntryItem(name='a', hashes=frozendict(others)), selected) is None
    assert item_matches_view(EntryItem(name='a', hashes=frozendict({k: v for k, v in others.items() if k != name})), selected) is None


def test_match_selected_hashes() -> None:
    '''Every selected hash that is recorded MUST be equal, and at least one MUST be recorded.'''
    selected = view(hashes=('sha512', 'md5'))

    def matched(**hashes: str) -> frozenset[str] | None:
        return item_matches_view(EntryItem(name='a', hashes=frozendict(hashes)), selected)

    assert matched(sha512=digest('sha512')) == frozenset({'sha512'})
    assert matched(sha512=digest('sha512'), md5=digest('md5'), sha1='0') == frozenset({'sha512', 'md5'})
    assert matched(sha512=digest('sha512'), md5='0') is None
    assert matched(sha512='0', md5=digest('md5')) is None
    assert matched(sha1=digest('sha1')) is None
    assert matched() is None


def test_selected_hashes_single_pass() -> None:
    '''All of the selected hashes MUST be computed together, keeping the position of the data.'''
    reads: list[int] = []

    class Counted(BytesIO):
        __slots__ = ()

        def read(self: Self, size: int | None = -1) -> bytes:
            ret = super().read(size)
            reads.append(len(ret))
            return ret

    names = tuple(name for name in MATCH_HASHES if name not in OPTIONAL_HASHES)
    subject = SubjectView(ROMView(name='a', role=ROMViewRole.STORED, data=ROMFile(file=Counted(DATA), name='a')), names)
    subject.view.data.seek(3)
    reads.clear()

    assert subject.hashes == {name: digest(name) for name in names}
    assert sum(reads) == len(DATA)
    assert subject.view.data.tell() == 3


def test_match_subject_hashes() -> None:
    '''Subjects MUST use the default hashes unless told otherwise, check the names, and list them strongest first.'''
    rom = cast('ROM', FakeROM(views=(view().view,), hashes=ViewHashes({'libretro_crc': 'ABC|crc'})))

    assert MatchSubject(rom).hashes == MatchSubject(rom).views[0].hash_names == FILE_HASHES
    assert MatchSubject(rom, ['crc32', 'SHA512', 'md5', 'crc32']).hashes == ('sha512', 'md5', 'crc32')

    for name in ('bogus', 'shake_128', 'sha224', 'ra_hash', 'libretro_crc', ''):
        with pytest.raises(ValueError, match='Unknown hash names'):
            MatchSubject(rom, ('md5', name))

    empty = MatchSubject(rom, ())
    assert empty.hashes == ()
    assert item_matches_view(EntryItem(name='a', hashes=frozendict({'md5': digest('md5')})), empty.views[0]) is None
    assert empty.identifier('libretro_crc') == 'ABC|crc'


@pytest.mark.usefixtures('missing_optional_hashes')
def test_match_subject_missing_package() -> None:
    '''Selecting a hash whose package is not installed MUST fail with an error naming the package.'''
    with pytest.raises(ValueError, match=r'frit-core\[blake3\]'):
        MatchSubject(cast('ROM', FakeROM()), ('md5', 'blake3'))


@pytest.mark.parametrize('recorded', (*MATCH_HASHES, 'retroachievements_hash', None))
@pytest.mark.parametrize('selected', (FILE_HASHES, ('sha1',), ('crc32', 'md5'), ()))
def test_is_checkable(selected: tuple[str, ...], recorded: str | None) -> None:
    '''A file MUST be checkable exactly if data with the recorded values would match it.'''
    value = digest(recorded) if recorded in selected else '0' * 32
    item = EntryItem(name='a', size=len(DATA), hashes=frozendict({} if recorded is None else {recorded: value}))

    assert is_checkable(item, selected) is (item_matches_view(item, view(hashes=selected)) is not None)


@pytest.mark.parametrize('recorded', ('sha1', 'md5'))
@pytest.mark.parametrize('selected', (FILE_HASHES, ('md5',)))
def test_is_checkable_disk(selected: tuple[str, ...], recorded: str, get_test_data: Callable[[str], Path]) -> None:
    '''A disk MUST only be checkable if its SHA-1 is recorded and selected.'''
    data = get_test_data('chd-raw.chd').read_bytes()
    value = bytes.fromhex('6c96e06d b071f85d a8bb601b e46c1e67 974a65c5').hex() if recorded == 'sha1' else hashlib.md5(data).hexdigest()
    disk = EntryItem(name='disk', kind=ItemKind.DISK, hashes=frozendict({recorded: value}))

    assert is_checkable(disk, selected) is (item_matches_view(disk, view(data, hashes=selected)) is not None)


@pytest.mark.parametrize('broken', ((), ('b',), ('a', 'b')))
def test_readable(broken: tuple[str, ...], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Only the views that cannot be read MUST be left out, and no data MUST be hashed twice, or used for identifiers.'''
    hashed = []

    def compute(stream: ROMFile, names: tuple[str, ...]) -> frozendict[str, str]:
        hashed.append(stream.name)
        if stream.name in broken:
            raise OSError(f'{stream.name} is damaged')
        return hash_data(stream, names)

    views = tuple(ROMView(name=name, role=ROMViewRole.STORED, data=ROMFile(file=BytesIO(name.encode()), name=name)) for name in ('a', 'b'))
    rom = FakeROM(views=views, hashes=ViewHashes({'retroachievements_hash': '0' * 32}), serial='SLUS-00001', unreproducible=frozenset({'.cue'}))
    monkeypatch.setattr('tests.helpers.hash_data', compute)
    subject = MatchSubject(cast('ROM', rom), ('sha1',))
    readable, errors = subject.readable()

    assert [found.name for found in readable.views] == [name for name in ('a', 'b') if name not in broken]
    assert [(found.name, str(error)) for found, error in errors] == [(name, f'{name} is damaged') for name in broken]
    assert [found.hashes['sha1'] for found in readable.views] == [
        hashlib.sha1(found.name.encode(), usedforsecurity=False).hexdigest() for found in readable.views
    ]
    assert hashed == ['a', 'b']
    assert (readable.hashes, readable.unreproducible) == (subject.hashes, subject.unreproducible)
    assert (readable.serial, readable.identifier('retroachievements_hash')) == (None, None)
    assert (subject.serial, subject.identifier('retroachievements_hash')) == ('SLUS-00001', '0' * 32)


def test_disk_item_needs_sha1(get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Disks MUST NOT match, and CHD headers MUST NOT be read for them, unless SHA-1 is selected.'''
    data = get_test_data('chd-raw.chd').read_bytes()
    overall = bytes.fromhex('6c96e06d b071f85d a8bb601b e46c1e67 974a65c5').hex()
    disk = EntryItem(name='disk', kind=ItemKind.DISK, hashes=frozendict({'sha1': overall, 'md5': '0' * 32}))

    assert item_matches_view(disk, view(data, hashes=('sha1',))) == frozenset({'sha1'})
    monkeypatch.setattr('frit.core.dat.match.read_header_sha1', lambda *_args: pytest.fail('CHD header was read'))
    assert item_matches_view(disk, view(data, hashes=('sha256', 'md5'))) is None


def test_disk_item_matches_only_stored_header(get_test_data: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch) -> None:
    '''Only a stored overall CHD SHA-1 must match a disk, regardless of the disk's other hashes or size.'''
    data = get_test_data('chd-raw.chd').read_bytes()
    overall = bytes.fromhex('6c96e06d b071f85d a8bb601b e46c1e67 974a65c5').hex()
    raw = bytes.fromhex('c18822bb d0420690 23d56c79 e4ad8f10 d40ed433').hex()
    file_hash = hashlib.sha1(data, usedforsecurity=False).hexdigest()
    stored, derived = view(data), view(data, role=ROMViewRole.DERIVED)

    def disk(**hashes: str) -> EntryItem:
        return EntryItem(name='disk', kind=ItemKind.DISK, size=1, hashes=frozendict(hashes))

    assert item_matches_view(EntryItem(name='file', hashes=frozendict(sha1=overall)), stored) is None
    assert item_matches_view(EntryItem(name='file', hashes=frozendict(sha1=file_hash)), stored) == frozenset({'sha1'})

    def unexpected_read(*args: object) -> None:
        pytest.fail('CHD header was read a second time or from a derived view')

    assert stored.disk_sha1 == overall
    monkeypatch.setattr('frit.core.dat.match.read_header_sha1', unexpected_read)
    assert item_matches_view(disk(sha1=overall, md5='0' * 32), stored) == frozenset({'sha1'})
    assert item_matches_view(disk(sha1=file_hash), stored) is None
    assert item_matches_view(disk(sha1=raw), stored) is None
    assert item_matches_view(disk(md5='0' * 32), stored) is None
    assert item_matches_view(disk(sha1=overall), derived) is None


def _matches(entry: DatabaseEntry, *pairs: tuple[int, SubjectView | None]) -> tuple[ItemMatch, ...]:
    return tuple(ItemMatch(item=entry.items[i], view=v, matched=frozenset({'crc32'})) for i, v in pairs)


def test_entry_kind() -> None:
    '''Entries MUST be EXACT, DERIVED, or PARTIAL depending on which files matched and how.'''
    stored = view()
    derived = view(role=ROMViewRole.DERIVED)
    entry = DatabaseEntry(name='Game', items=(
        EntryItem(name='game.cue'),
        EntryItem(name='game.bin'),
        EntryItem(name='missing.bin', dump_status=DumpStatus.NODUMP),
        EntryItem(name='sample.wav', kind=ItemKind.SAMPLE),
    ))

    assert entry_kind(entry, (), frozenset()) is None
    assert entry_kind(entry, _matches(entry, (0, None)), frozenset()) is None
    assert entry_kind(entry, _matches(entry, (0, stored), (1, stored)), frozenset()) is MatchKind.EXACT
    assert entry_kind(entry, _matches(entry, (0, stored), (1, derived)), frozenset()) is MatchKind.DERIVED
    assert entry_kind(entry, _matches(entry, (1, stored)), frozenset()) is MatchKind.PARTIAL
    assert entry_kind(entry, _matches(entry, (1, stored)), frozenset({'.cue'})) is MatchKind.DERIVED
    assert entry_kind(entry, _matches(entry, (1, derived)), frozenset({'.cue'})) is MatchKind.DERIVED
    assert entry_kind(entry, _matches(entry, (0, stored)), frozenset({'.cue'})) is MatchKind.PARTIAL


def test_entry_kind_sheet() -> None:
    '''A sheet without recorded data MUST only be replaced by the sheet of the ROM itself, and only if other data matched.'''
    stored = view()
    entry = DatabaseEntry(name='Game', items=(EntryItem(name='Game.CUE'), EntryItem(name='game.bin')))

    assert entry_kind(entry, (), frozenset(), '.cue') is None
    assert entry_kind(entry, _matches(entry, (1, stored)), frozenset(), '.cue') is MatchKind.DERIVED
    assert entry_kind(entry, _matches(entry, (1, stored)), frozenset(), '.ccd') is MatchKind.PARTIAL
    assert unmatched_items(entry, _matches(entry, (1, stored)), frozenset(), '.cue') == ((), (entry.items[0],))
    assert unmatched_items(entry, _matches(entry, (1, stored)), frozenset()) == ((entry.items[0],), ())


def test_required_items() -> None:
    '''Files that were not dumped and samples MUST NOT be required, and the order of the others MUST be kept.'''
    entry = DatabaseEntry(name='Game', items=(
        EntryItem(name='b.bin'),
        EntryItem(name='missing.bin', dump_status=DumpStatus.NODUMP),
        EntryItem(name='sample.wav', kind=ItemKind.SAMPLE),
        EntryItem(name='a.chd', kind=ItemKind.DISK, dump_status=DumpStatus.BAD),
    ))

    assert required_items(entry) == (entry.items[0], entry.items[3])
    assert required_items(DatabaseEntry(name='Empty')) == ()


def test_item_match_info() -> None:
    '''The info of a file match MUST describe the file, the view, and the matched hashes.'''
    item = EntryItem(name='a')
    v = view()

    assert ItemMatch(item=item, view=v, matched=frozenset({'crc32'})).info == {
        'item': item.info, 'view': v.info, 'matched': frozenset({'crc32'}),
    }
    assert ItemMatch(item=item, view=None, matched=frozenset()).info['view'] is None


def test_rom_matcher_match() -> None:
    '''ROMMatcher.match() MUST match a MatchSubject for the ROM with the given minimum.'''
    calls = []

    class Matcher(ROMMatcher):
        __slots__ = ()

        def match_subject(self: Self, subject: MatchSubject, /, *, minimum: MatchKind = MatchKind.IDENTIFIER) -> tuple[()]:
            calls.append((subject.rom, minimum))
            return ()

    rom = cast('ROM', FakeROM())

    assert Matcher().match(rom) == ()
    assert Matcher().match(rom, minimum=MatchKind.NAME) == ()
    assert calls == [(rom, MatchKind.DERIVED_IDENTIFIER), (rom, MatchKind.NAME)]


def test_subject_view_hashes_concurrent() -> None:
    '''Concurrent SubjectView.hashes reads MUST serialize hashing and return identical, uncorrupted digests.'''
    from hashlib import sha256
    from io import BytesIO
    from threading import Barrier, Thread
    from time import sleep

    from frit.core.dat.match import SubjectView
    from frit.core.rom.base import ROMPart, ROMView, ROMViewRole

    payload = b'0123456789abcdef' * 0x1_4000  # > 1 MiB so multiple reads happen

    class SlowStream(BytesIO):
        __slots__ = ('inside', 'overlaps')

        def __init__(self: Self, data: bytes) -> None:
            super().__init__(data)
            self.inside = 0
            self.overlaps = 0

        @property
        def size(self: Self) -> int:
            return len(payload)

        def read(self: Self, size: int | None = -1) -> bytes:
            self.inside += 1
            if self.inside > 1:
                self.overlaps += 1
            sleep(0.01)
            try:
                return super().read(size)
            finally:
                self.inside -= 1

    stream = SlowStream(payload)
    stream.seek(42)
    rom_view = ROMView(name='game.bin', role=ROMViewRole.STORED, part='data', data=cast('ROMPart', stream))
    subjects = tuple(SubjectView(rom_view) for _ in range(2))
    expected_sha256 = sha256(payload).hexdigest()

    barrier = Barrier(4)
    results: list[frozendict[str, str]] = []

    def worker(subject: SubjectView) -> None:
        barrier.wait()
        results.append(subject.hashes)

    threads = [Thread(target=worker, args=(subject,)) for subject in subjects * 2]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert stream.overlaps == 0
    assert len(results) == 4
    assert all(r['sha256'] == expected_sha256 for r in results)
    assert stream.tell() == 42
    assert all(sum(other is result for other in results) == 2 for result in results)


def test_match_subject_identifier_concurrent() -> None:
    '''Concurrent MatchSubject.identifier() calls MUST compute each identifier at most once.'''
    from threading import Barrier, Thread
    from time import sleep

    calls = 0

    class CountingHashes(ViewHashes):
        __slots__ = ()

        def __getitem__(self: Self, key: str) -> str:
            nonlocal calls
            calls += 1
            sleep(0.01)
            return super().__getitem__(key)

    rom = FakeROM(hashes=CountingHashes({'libretro_crc': 'ABC|serial'}))
    subject = MatchSubject(cast('ROM', rom))
    barrier = Barrier(4)
    results: list[str | None] = []

    def worker() -> None:
        barrier.wait()
        results.append(subject.identifier('libretro_crc'))

    threads = [Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert calls == 1
    assert results == ['ABC|serial'] * 4


def test_views_use_hashes_of_rom() -> None:
    '''The hashes of views MUST be taken from the ROM, which can know them already, once they are needed.'''
    calls: list[tuple[ROMView, tuple[str, ...]]] = []

    class KnownHashes(ViewHashes):
        __slots__ = ()

        def match_digests(self: Self, view: ROMView, names: tuple[str, ...]) -> frozendict[str, str]:
            calls.append((view, names))
            return frozendict(dict.fromkeys(names, 'known'))

    stored = view().view
    subject = MatchSubject(cast('ROM', FakeROM(views=(stored,), hashes=KnownHashes())), ('md5', 'sha1'))
    assert calls == []
    for _ in range(2):
        assert subject.views[0].hashes == {'md5': 'known', 'sha1': 'known'}
    assert [(seen, set(names)) for seen, names in calls] == [(stored, {'md5', 'sha1'})]


@pytest.mark.parametrize('cached', (False, True))
@pytest.mark.parametrize('case', (
    'fallback', 'opt-out', 'intact', 'partial', 'unreported-partial', 'wrong-size', 'sizeless', 'exact-only',
))
def test_headerless_fallback(cached: bool, case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''Only an eligible database can hash headerless data, and intact matches take precedence across the collection.'''
    from dataclasses import replace

    from frit.core.dat.base import MemoryDatabase
    from frit.core.dat.collection import DatabaseCollection
    from frit.core.dat.formats.frit_cache import DATCache, write_cache

    stored = b'header' + DATA
    headerless = replace(view().view, role=ROMViewRole.DERIVED, part='data', derivations=frozenset({ViewDerivation.HEADER_REMOVED}))
    rom = cast('ROM', FakeROM(views=(view(stored).view, headerless)))
    subject = MatchSubject(rom, ('sha1',), match_headered=case != 'opt-out')
    assert len(subject.views) == 1
    assert len(subject.headerless_views) == int(case != 'opt-out')
    assert headerless.header_required

    def item(content: bytes, name: str, size: int | None) -> EntryItem:
        return EntryItem(name=name, size=size, hashes=frozendict(sha1=hashlib.sha1(content, usedforsecurity=False).hexdigest()))

    size = None if case == 'sizeless' else len(DATA) + int(case == 'wrong-size')
    bare = MemoryDatabase((DatabaseEntry(name='Bare', items=(item(DATA, 'bare.bin', size),)),))
    database = DATCache(write_cache(bare, tmp_path / 'cache')) if cached else bare
    databases = [database]
    if case in {'intact', 'partial', 'unreported-partial'}:
        items: tuple[EntryItem, ...] = (item(stored, 'stored.bin', len(stored)),)
        if case != 'intact':
            items += (item(b'missing', 'missing.bin', 7),)
        databases.append(MemoryDatabase((DatabaseEntry(name='Intact', items=items),)))

    expected = {
        'fallback': MatchKind.DERIVED, 'sizeless': MatchKind.DERIVED, 'intact': MatchKind.EXACT, 'partial': MatchKind.PARTIAL,
    }.get(case)
    if case not in {'fallback', 'sizeless'}:
        original = ViewHashes.match_digests

        def guard(self: ViewHashes, source: ROMView, names: tuple[str, ...]) -> frozendict[str, str]:
            assert source is not headerless
            return original(self, source, names)

        monkeypatch.setattr(ViewHashes, 'match_digests', guard)

    minimum = {'exact-only': MatchKind.EXACT, 'unreported-partial': MatchKind.DERIVED}.get(case, MatchKind.PARTIAL)
    matches = DatabaseCollection(databases).match_subject(subject, minimum=minimum)
    assert tuple(match.kind for match in matches) == (() if expected is None else (expected,))
