# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for shared patch behavior, bounded snapshots, and ownership-aware cleanup.'''

from io import BytesIO
from typing import TYPE_CHECKING, cast
lazy import importlib
lazy import os
lazy import pkgutil
lazy import zlib

lazy from dataclasses import replace
lazy from pathlib import Path
lazy from zipfile import ZipFile

import pytest

from frit.core.file.patch.ips import IPSPatch
from frit.core.file.patch.ups import UPSPatch
from frit.core.types.format import FormatMatch
lazy import frit.core.file.patch as patch_package
lazy import frit.core.file.patch.base as base_module

lazy from frit.core.file import open_file
lazy from frit.core.file.patch.base import (
    DEFAULT_LIMITS,
    GenerateFlag,
    Patch,
    PatchLimits,
    Reader,
    generation_observer,
    observe_generation,
    report_generated,
)
lazy from frit.core.file.patch.bps import BPSPatch
lazy from frit.core.file.patch.bsdiff import BSDiffPatch
lazy from frit.core.file.patch.exceptions import InvalidPatch, InvalidSource, UnreadablePatch
lazy from frit.core.file.patch.rup import RUPPatch
lazy from frit.core.file.patch.vcdiff import VCDIFFPatch

lazy from .helpers import bsdiff_encode, detection_only_format, rup_entry, rup_header
lazy from ....helpers import ShortStream

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import BinaryIO, Final, Self

    from frit.core.file.tempfile import SpooledCompressedTempFile
    from frit.core.types.file import RWBinaryFile


def make_patch(tmp_path: Path) -> BPSPatch:
    path = tmp_path / 'base.bps'
    path.write_bytes(BPSPatch.generate(BytesIO(b'old source'), BytesIO(b'new')))
    return BPSPatch(path, BytesIO(b'old source'))


def test_seek_bounds(tmp_path: Path) -> None:
    with make_patch(tmp_path) as patch:
        assert patch.seek(-1, os.SEEK_END) == 2
        assert patch.seek(-1, os.SEEK_CUR) == 1
        assert patch.seek(2, os.SEEK_CUR) == 3
        for offset, whence in ((1, os.SEEK_CUR), (-4, os.SEEK_END), (4, os.SEEK_SET), (-1, os.SEEK_SET)):
            with pytest.raises(OSError):
                patch.seek(offset, whence)
            assert patch.tell() == 3
        patch.seek(0)
        assert patch.read(-2) == b'new'


@pytest.mark.parametrize('populated', (False, True))
def test_closed_operations(populated: bool, tmp_path: Path) -> None:
    patch = make_patch(tmp_path)
    if populated:
        assert patch.read() == b'new'
    patch.close()
    patch.close()
    assert patch.closed
    for operation in (lambda: patch.read(), lambda: patch.seek(0), patch.tell, patch.readable,
                      patch.seekable, patch.writable, patch.__enter__, lambda: patch.with_source(BytesIO()),
                      lambda: patch.apply(cast('RWBinaryFile', BytesIO()))):
        with pytest.raises(ValueError, match='closed'):
            operation()
    assert patch._temp is None or patch._temp.closed


def test_in_place_shrink(tmp_path: Path) -> None:
    with make_patch(tmp_path) as patch:
        source = BytesIO(b'old source')
        patch.apply(cast('RWBinaryFile', source))
        assert source.read() == b'new'


def test_rebinding_uses_an_independent_handle(tmp_path: Path) -> None:
    path = tmp_path / 'borrowed.bps'
    path.write_bytes(BPSPatch.generate(BytesIO(b'old source'), BytesIO(b'new')))
    with BPSPatch(path, BytesIO(b'old source')) as patch:
        with patch.with_source(BytesIO(b'old source')) as rebound:
            assert rebound.read() == b'new'
        assert not patch.closed
        assert patch.read() == b'new'


def count_verify(monkeypatch: pytest.MonkeyPatch, result: bool | None = None) -> list[int]:
    '''Count calls to BPSPatch.verify(), optionally overriding the result.'''
    calls = [0]
    original = BPSPatch.verify

    def verify(self: BPSPatch, file: object = None) -> bool:
        calls[0] += 1
        return original(self, cast('BytesIO', file)) if result is None else result

    monkeypatch.setattr(BPSPatch, 'verify', verify)
    return calls


def test_read_verifies_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Reads after the first MUST NOT verify the attached source again.'''
    with make_patch(tmp_path) as patch:
        calls = count_verify(monkeypatch)
        assert patch.read(1) == b'n'
        first = calls[0]
        assert b''.join(patch.read(1) for _ in range(2)) == b'ew'
        patch.seek(0)
        assert patch.read() == b'new'
        assert calls[0] == first


def test_read_failed_verification_not_cached(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Failed verification MUST be repeated on every read.'''
    with make_patch(tmp_path) as patch:
        calls = count_verify(monkeypatch, False)
        for _ in range(2):
            with pytest.raises(InvalidSource):
                patch.read(1)
        assert calls[0] == 2


def test_read_without_source(tmp_path: Path) -> None:
    '''Reads without an attached source MUST fail.'''
    make_patch(tmp_path).close()
    with BPSPatch(tmp_path / 'base.bps') as patch:
        with pytest.raises(OSError, match='No source'):
            patch.read()
        with pytest.raises(OSError, match='No source'):
            BPSPatch.convert(patch)


def test_convert_verifies_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    '''Conversion MUST NOT verify the source once per read.'''
    with make_patch(tmp_path) as patch:
        calls = count_verify(monkeypatch)
        BPSPatch.convert(patch)
        converted = calls[0]
        assert patch.read(1) == b'n'
        assert calls[0] == converted <= 2


class GuardedStream(BytesIO):
    __slots__ = ('total', 'fail')

    def __init__(self: Self, data: bytes, *, fail: bool = False) -> None:
        super().__init__(data)
        self.total = 0
        self.fail = fail

    def read(self: Self, size: int | None = -1, /) -> bytes:
        assert size is not None and 0 <= size <= 65536
        if self.fail:
            return b''
        data = super().read(size)
        self.total += len(data)
        return data


def test_reader_boundaries() -> None:
    reader = Reader(ShortStream(b'\x01\x03abc'), 0, 5)
    assert reader.number() == 3
    payload = reader.payload(3)
    assert bytes(payload) == b'abc'
    assert tuple(payload.chunks()) == (b'abc',)
    assert payload == Reader(BytesIO(b'abc'), 0, 3).payload(3)
    assert hash(payload) == hash(Reader(BytesIO(b'abc'), 0, 3).payload(3))
    for size in (-1, 1, 1 << 200):
        with pytest.raises(InvalidPatch):
            reader.skip(size)
    with pytest.raises(InvalidPatch, match='Truncated'):
        Reader(BytesIO(b'a'), 0, 2).read(2)


@pytest.mark.parametrize('kind', ('bsdiff', 'rup'))
@pytest.mark.parametrize('limit', ('patch', 'decoded', 'output', 'records'))
def test_resource_limits(kind: str, limit: str, tmp_path: Path) -> None:
    path = tmp_path / f'budget.{kind}'
    path.write_bytes(bsdiff_encode(((3, 0, 0),), b'\0' * 3, b'', 3) if kind == 'bsdiff' else rup_header() + rup_entry(b'abc', b'ABC') + b'\0')
    limits = replace(DEFAULT_LIMITS, **{f'max_{limit}_size' if limit != 'records' else 'max_records': 0})
    cls = BSDiffPatch if kind == 'bsdiff' else RUPPatch
    with pytest.raises(InvalidPatch, match='budget'):
        cls(path, limits=limits)
    unlimited = PatchLimits(max_patch_size=None, max_decoded_size=None, max_output_size=None, max_records=None)
    with cls(path, BytesIO(b'abc'), limits=unlimited) as patch:
        assert patch.read() == (b'abc' if kind == 'bsdiff' else b'ABC')


def test_metadata_limits(tmp_path: Path) -> None:
    path = tmp_path / 'metadata.rup'
    path.write_bytes(rup_header() + rup_entry(b'a', b'b', b'x' * 1075) + b'\0')
    with pytest.raises(InvalidPatch, match='filename'):
        RUPPatch(path, limits=replace(DEFAULT_LIMITS, max_metadata_size=1074))
    with pytest.raises(InvalidPatch, match='metadata'):
        RUPPatch(path, limits=replace(DEFAULT_LIMITS, max_metadata_size=0))
    with pytest.raises(ValueError):
        PatchLimits(max_output_size=-1)


def test_normalization_budget(tmp_path: Path) -> None:
    path = tmp_path / 'normalization.rup'
    original = b'\x80\x37\x12\x40abcd'
    path.write_bytes(rup_header() + rup_entry(original, b'new data', kind=4) + b'\0')
    swapped = b'\x37\x80\x40\x12badc'
    limits = replace(DEFAULT_LIMITS, max_normalization_size=0)
    with pytest.raises(InvalidSource, match='budget'):
        RUPPatch(path, BytesIO(swapped), limits=limits)
    with RUPPatch(path, BytesIO(original), limits=limits) as patch:
        assert patch.read() == b'new data'
    with RUPPatch(path, BytesIO(swapped), limits=replace(limits, max_normalization_size=None)) as patch:
        assert patch.read() == b'new data'


SOURCE: Final = b'old source'
TARGET: Final = b'new data!!'
FORMATS: Final = ('ips', 'ups', 'bps', 'vcdiff', 'bsdiff', 'rup')


def format_patch(kind: str, tmp_path: Path) -> tuple[type[Patch], Path]:
    '''Write a patch of the given format that turns SOURCE into TARGET.'''
    cls: type[Patch]

    match kind:
        case 'bsdiff':
            cls = BSDiffPatch
            data = bsdiff_encode(((len(SOURCE), 0, 0),), bytes((b - a) & 0xff for a, b in zip(SOURCE, TARGET, strict=True)), b'',
                                 len(TARGET))
        case 'rup':
            cls = RUPPatch
            data = rup_header() + rup_entry(SOURCE, TARGET) + b'\0'
        case 'ips':
            cls, data = IPSPatch, IPSPatch.generate(BytesIO(SOURCE), BytesIO(TARGET))
        case 'ups':
            cls, data = UPSPatch, UPSPatch.generate(BytesIO(SOURCE), BytesIO(TARGET))
        case 'bps':
            cls, data = BPSPatch, BPSPatch.generate(BytesIO(SOURCE), BytesIO(TARGET))
        case _:
            cls, data = VCDIFFPatch, VCDIFFPatch.generate(BytesIO(SOURCE), BytesIO(TARGET))

    path = tmp_path / f'patch.{kind}'
    path.write_bytes(data)
    return cls, path


def malform(kind: str, path: Path) -> None:
    '''Corrupt a patch written by format_patch() so that it still matches its format but fails to parse.'''
    data = path.read_bytes()

    match kind:
        case 'ips':
            data = data[:-4] + b'EOF'
        case 'ups' | 'bps':
            body = data[:-13] + data[-12:-4]
            data = body + zlib.crc32(body).to_bytes(4, 'little')
        case _:
            data = data[:-1]

    path.write_bytes(data)


def track_storage(monkeypatch: pytest.MonkeyPatch) -> list[SpooledCompressedTempFile]:
    '''Record the storage created by each patch constructor.'''
    created: list[SpooledCompressedTempFile] = []
    original = base_module.SpooledCompressedTempFile

    def tracked() -> SpooledCompressedTempFile:
        storage = original()
        created.append(storage)
        return storage

    monkeypatch.setattr(base_module, 'SpooledCompressedTempFile', tracked)
    return created


def track_open(monkeypatch: pytest.MonkeyPatch) -> list[BinaryIO]:
    '''Record the files opened through open_shared() by the patch modules.

       The modules import open_shared() by name, so it is replaced in each of them.'''
    opened: list[BinaryIO] = []

    for info in pkgutil.iter_modules(patch_package.__path__):
        module = importlib.import_module(f'{patch_package.__name__}.{info.name}')
        original = getattr(module, 'open_shared', None)
        if original is None:
            continue

        def tracked_open(path: Path | str, original: Callable[[Path | str], BinaryIO] = original) -> BinaryIO:
            file = original(path)
            opened.append(file)
            return file

        monkeypatch.setattr(module, 'open_shared', tracked_open)
    return opened


def fail_attach(self: Patch) -> None:
    raise InvalidSource('simulated source failure')


@pytest.mark.parametrize('kind', FORMATS)
@pytest.mark.parametrize('failure', ('parse', 'attach'))
def test_constructor_cleanup(kind: str, failure: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failed constructor MUST close the file it opened and the storage, and retain the traceback.'''
    cls, path = format_patch(kind, tmp_path)
    error: type[Exception] = InvalidPatch

    if failure == 'parse':
        malform(kind, path)
    else:
        monkeypatch.setattr(cls, '_attach', fail_attach)
        error = InvalidSource

    with monkeypatch.context() as patcher:
        opened = track_open(patcher)
        created = track_storage(patcher)

        with pytest.raises(error) as retained:
            cls(path, BytesIO(SOURCE))

        assert retained.value.__traceback__ is not None
        assert opened and all(file.closed for file in opened)
        assert created and all(storage.closed for storage in created)


@pytest.mark.parametrize('kind', FORMATS)
@pytest.mark.parametrize('valid', (False, True))
def test_borrowed_file_untouched(kind: str, valid: bool, tmp_path: Path) -> None:
    '''A patch MUST leave a borrowed open_file() result open, readable, and at its original position.'''
    cls, path = format_patch(kind, tmp_path)

    if not valid:
        malform(kind, path)

    data = path.read_bytes()

    with open_file(path) as info:
        info.file.seek(3)

        if valid:
            patch = cls(info, BytesIO(SOURCE))
            assert info.file.tell() == 3
            assert patch.name == info.file.name
            patch.close()
            assert patch.closed
        else:
            with pytest.raises(InvalidPatch):
                cls(info)

        assert not info.file.closed
        assert info.file.tell() == 3
        assert info.file.read() == data[3:]


@pytest.mark.parametrize('kind', FORMATS)
def test_patch_size_limit(kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''The patch size limit MUST be enforced for every format, releasing the storage.'''
    cls, path = format_patch(kind, tmp_path)
    size = path.stat().st_size

    with monkeypatch.context() as patcher:
        created = track_storage(patcher)

        with pytest.raises(InvalidPatch, match=f'{kind.upper()} patch exceeds configured resource budget'):
            cls(path, limits=replace(DEFAULT_LIMITS, max_patch_size=size - 1))

        assert created and all(storage.closed for storage in created)

    with cls(path, BytesIO(SOURCE), limits=replace(DEFAULT_LIMITS, max_patch_size=size)) as patch:
        assert patch.read() == TARGET


@pytest.mark.parametrize('kind', FORMATS)
def test_patch_outlives_input(kind: str, tmp_path: Path) -> None:
    '''A loaded patch MUST keep working after its patch file is deleted or the borrowed file is closed.'''
    cls, path = format_patch(kind, tmp_path)

    with open_file(path) as info:
        borrowed = cls(info, BytesIO(SOURCE))

    owned = cls(path, BytesIO(SOURCE))
    path.unlink()

    for patch in (borrowed, owned):
        with patch:
            assert patch.read() == TARGET
            assert patch.name == str(path)


@pytest.mark.parametrize('kind', ('bsdiff', 'rup'))
def test_complete_io_and_closed_state(kind: str, tmp_path: Path) -> None:
    path = tmp_path / f'short.{kind}'
    path.write_bytes(bsdiff_encode(((3, 0, 0),), b'\0' * 3, b'', 3) if kind == 'bsdiff' else rup_header() + rup_entry(b'abc', b'XYZ') + b'\0')
    cls = BSDiffPatch if kind == 'bsdiff' else RUPPatch
    patch = cls(path)
    output = ShortStream()
    patch.apply(ShortStream(b'abc'), cast('RWBinaryFile', output))
    assert output.getvalue() == (b'abc' if kind == 'bsdiff' else b'XYZ')
    source = ShortStream(b'abc')
    patch.apply(cast('RWBinaryFile', source))
    assert source.getvalue() == (b'abc' if kind == 'bsdiff' else b'XYZ')
    with pytest.raises(IOError):
        patch.apply(GuardedStream(b'abc', fail=True), cast('RWBinaryFile', BytesIO()))
    patch.close()
    with pytest.raises(ValueError, match='closed'):
        patch.verify(BytesIO(b'abc'))
    with pytest.raises(ValueError, match='closed'):
        patch.with_source(BytesIO(b'abc'))


def test_rup_snapshot_reads(tmp_path: Path) -> None:
    data = b'a' * 131072
    path = tmp_path / 'snapshot.rup'
    path.write_bytes(rup_header() + rup_entry(data, b'b' * len(data)) + b'\0')
    source = GuardedStream(data)
    with RUPPatch(path, source) as patch:
        source.total = 0
        assert patch.read(1) == b'b'
        reads = source.total
        for _ in range(100):
            assert patch.read(1) == b'b'
        assert source.total == reads
        source.seek(0)
        source.write(b'c')
        assert patch.verify()
        assert not patch.verify(source)
        assert patch.read(1) == b'b'
        with pytest.raises(InvalidSource):
            patch.apply(source, cast('RWBinaryFile', BytesIO()))


def test_bounded_large_payloads(tmp_path: Path) -> None:
    source = b'a' * 131072
    path = tmp_path / 'large.rup'
    target = b'b' * 196608
    path.write_bytes(rup_header() + rup_entry(source, target) + b'\0')
    with RUPPatch(path, GuardedStream(source)) as patch:
        assert patch.read() == target
        assert patch.files[0].records[0].data == bytes((3,)) * len(source)
        assert patch.files[0].overflow == bytes((157,)) * (len(target) - len(source))
        with patch.with_source(BytesIO(target)) as reverse:
            assert reverse.read() == source
    path = tmp_path / 'large.bsdiff'
    path.write_bytes(bsdiff_encode(((len(source), 70000, 0),), b'\0' * len(source), b'x' * 70000, len(source) + 70000))
    with BSDiffPatch(path, GuardedStream(source)) as patch:
        assert patch.read() == source + b'x' * 70000
        with patch.with_source(BytesIO(source)) as duplicate:
            assert duplicate == patch


@pytest.mark.parametrize('kind', ('bsdiff', 'rup'))
def test_rebinding_borrowed_handle(kind: str, tmp_path: Path) -> None:
    path = tmp_path / f'borrowed.{kind}'
    path.write_bytes(bsdiff_encode(((3, 0, 0),), b'\0' * 3, b'', 3) if kind == 'bsdiff' else rup_header() + rup_entry(b'abc', b'XYZ') + b'\0')
    cls = BSDiffPatch if kind == 'bsdiff' else RUPPatch
    info = open_file(path)
    with cls(info, BytesIO(b'abc')) as patch:
        with patch.with_source(BytesIO(b'abc')) as rebound:
            assert rebound.read() == (b'abc' if kind == 'bsdiff' else b'XYZ')
        assert not patch.closed
        assert patch.read() == (b'abc' if kind == 'bsdiff' else b'XYZ')


@pytest.mark.parametrize('kind', FORMATS)
def test_with_source_archive_member(kind: str, tmp_path: Path) -> None:
    '''with_source() MUST work for patches loaded from archive members and keep the limits and constructor options.'''
    cls, path = format_patch(kind, tmp_path)
    archive = tmp_path / 'patches.zip'

    with ZipFile(archive, 'w') as stream:
        stream.writestr(path.name, path.read_bytes())

    path.unlink()
    limits = replace(DEFAULT_LIMITS, max_records=100)

    with open_file(archive / path.name) as info:
        patch = RUPPatch(info, BytesIO(SOURCE), entry=0, limits=limits) if kind == 'rup' else cls(info, BytesIO(SOURCE), limits=limits)

    with patch:
        rebound = patch.with_source(BytesIO(SOURCE))

    with rebound:
        assert type(rebound) is cls
        assert rebound == patch
        assert rebound.name == patch.name
        assert rebound.path == patch.path
        assert rebound._limits is limits
        assert rebound.read() == TARGET

        if isinstance(rebound, RUPPatch):
            assert rebound._entry == 0


@pytest.mark.parametrize('name, expected', (
    ('patch.ips', FormatMatch.EXTENSION_MATCH),
    ('PATCH.IPS', FormatMatch.EXTENSION_MATCH),
    ('patch.ips1', FormatMatch.EXTENSION_MATCH),
    ('patch.IPS9', FormatMatch.EXTENSION_MATCH),
    ('patch.ips0', FormatMatch.NO_MATCH),
    ('patch.ipsx', FormatMatch.NO_MATCH),
    ('patch.ips12', FormatMatch.NO_MATCH),
    ('patch.bin', FormatMatch.NO_MATCH),
))
def test_extension_match(name: str, expected: FormatMatch, tmp_path: Path) -> None:
    '''Patch extensions MUST match exactly, ignoring case, or with a softpatch slot number.'''
    assert super(IPSPatch, IPSPatch)._match_format(tmp_path / name) == expected


def test_check_flags() -> None:
    '''Generation flags MUST be validated against the format's declarations, with defaults filled in.'''
    assert IPSPatch.check_flags({}) == {'ips32': False, 'truncate': False}
    checked = IPSPatch.check_flags({'ips32': True})
    assert checked == {'ips32': True, 'truncate': False}
    assert isinstance(checked, frozendict)
    assert UPSPatch.check_flags({}) == {}
    with pytest.raises(ValueError, match="Unknown flag 'xdelta3' for ips patches"):
        IPSPatch.check_flags({'xdelta3': True})
    with pytest.raises(ValueError, match="Flag 'ips32' for ips patches must be of type bool"):
        IPSPatch.check_flags({'ips32': 1})


def test_check_int_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Integer flags MUST reject booleans.'''
    flags = frozendict({'level': GenerateFlag(type=int, default=3, doc='Level.')})
    monkeypatch.setattr(UPSPatch, 'META', replace(UPSPatch.META, generate_flags=flags))
    assert UPSPatch.check_flags({'level': 9}) == {'level': 9}
    with pytest.raises(ValueError, match='must be of type int'):
        UPSPatch.check_flags({'level': True})


@pytest.mark.parametrize('kind', FORMATS)
def test_ignore_extensions(kind: str, tmp_path: Path) -> None:
    '''Patch detection with ignore_extensions=True MUST report STRUCTURE_MATCH regardless of file extension.'''
    cls, path = format_patch(kind, tmp_path)
    renamed = tmp_path / f'{kind}.dat'
    renamed.write_bytes(path.read_bytes())

    assert super(IPSPatch, IPSPatch)._match_format(path, ignore_extensions=True) == FormatMatch.NO_MATCH
    assert cls.file_match(path, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH
    assert cls.file_match(renamed, ignore_extensions=True) == FormatMatch.STRUCTURE_MATCH


def test_patch_stream_capabilities(tmp_path: Path) -> None:
    with make_patch(tmp_path) as patch:
        assert patch.readable()
        assert patch.seekable()
        assert not patch.writable()
        with pytest.raises(OSError, match='Unsupported seek type'):
            patch.seek(0, 999)
        assert patch.tell() == 0


@pytest.mark.parametrize('patch_type', (IPSPatch, UPSPatch))
def test_verify_without_source(patch_type: type[IPSPatch | UPSPatch], tmp_path: Path) -> None:
    path = tmp_path / ('patch.' + patch_type.META.id)
    path.write_bytes(patch_type.generate(BytesIO(b'old'), BytesIO(b'new')))
    with patch_type(path) as patch:
        assert not patch.verify()
        assert patch != object()
        assert not patch.readable()
        assert not patch.seekable()
        assert not patch.writable()


def test_detection_only_format(tmp_path: Path) -> None:
    '''A format that subclasses PatchFormat directly MUST be detectable, but MUST NOT be readable.'''
    fmt = detection_only_format()
    path = tmp_path / 'patch.det'
    path.write_bytes(b'patch')

    assert not fmt.META.read
    assert not fmt.META.create
    assert fmt.META.info['supports_reading'] is False
    assert fmt.file_match(path) == FormatMatch.EXTENSION_MATCH
    assert fmt.file_match(tmp_path / 'patch.det2') == FormatMatch.EXTENSION_MATCH
    assert fmt.file_match(path, ignore_extensions=True) == FormatMatch.NO_MATCH
    assert fmt.file_match(tmp_path / 'patch.ips') == FormatMatch.NO_MATCH

    with pytest.raises(UnreadablePatch, match='Detection-only patch files can be detected but not read'):
        fmt(path)


def test_readable_format_meta() -> None:
    '''Formats that subclass Patch MUST be marked as readable, whether or not they support creation.'''
    for fmt, create in ((IPSPatch, True), (BSDiffPatch, False)):
        assert fmt.META.read
        assert fmt.META.create is create
        assert fmt.META.info['supports_reading'] is True
        assert fmt.META.info['supports_creation'] is create


def test_generation_observer() -> None:
    '''Generation observers MUST only be active within their context, and nest.'''
    outer: list[int] = []
    inner: list[int] = []
    assert generation_observer() is None
    report_generated(1)

    with observe_generation(outer.append):
        assert generation_observer() == outer.append
        report_generated(2)
        with observe_generation(inner.append):
            report_generated(3)
        report_generated(4)

    assert generation_observer() is None
    assert (outer, inner) == ([2, 4], [3])


@pytest.mark.parametrize('cls', ('BPSPatch', 'IPSPatch', 'UPSPatch', 'VCDIFFPatch'))
@pytest.mark.parametrize('source, target', (
    (bytes(range(256)) * 1024, bytes(range(256)) * 1024),
    (bytes(range(256)) * 1024, bytes(range(256)) * 512 + b'\xff' * 4096 + bytes(range(256)) * 496),
    (bytes(range(256)) * 1024, bytes(range(256)) * 1020 + bytes(range(255, -1, -1)) * 128),
    (bytes(range(256)) * 4096, bytes(range(256)) * 2048),
    (b'', bytes(range(256)) * 16),
))
def test_generate_progress(cls: str, source: bytes, target: bytes) -> None:
    '''Built-in generators MUST report positions within the target that reach its end.'''
    fmt = {'BPSPatch': BPSPatch, 'IPSPatch': IPSPatch, 'UPSPatch': UPSPatch, 'VCDIFFPatch': VCDIFFPatch}[cls]
    flags = {'truncate': True} if fmt is IPSPatch and len(target) < len(source) else {}
    reports: list[int] = []

    with observe_generation(reports.append):
        fmt.generate(BytesIO(source), BytesIO(target), flags)

    assert reports
    assert all(0 <= position <= len(target) for position in reports)
    assert max(reports) == len(target)


def _snapshot(data: bytes) -> base_module._Snapshot:
    return base_module._Snapshot(stream=BytesIO(data), size=len(data), name='patch', path=Path('patch'))


def test_populate() -> None:
    '''populate() MUST apply formats using the default reader once, through the wrapper, and keep the result.'''
    data = UPSPatch.generate(BytesIO(SOURCE), BytesIO(TARGET))
    wrapped: list[object] = []

    def wrap(file: RWBinaryFile) -> RWBinaryFile:
        wrapped.append(file)
        return file

    with UPSPatch(_snapshot(data), BytesIO(SOURCE)) as patch:
        before = patch.requires_application
        patch.populate(wrap)
        assert (before, patch.requires_application) == (True, False)
        patch.populate(wrap)
        assert len(wrapped) == 1
        assert patch.read() == TARGET


def test_populate_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    '''A failed application MUST leave the patch unpopulated, and a retry MUST discard its partial output.'''
    data = UPSPatch.generate(BytesIO(SOURCE), BytesIO(TARGET))
    with UPSPatch(_snapshot(data), BytesIO(SOURCE)) as patch:
        def fail(file: RWBinaryFile) -> RWBinaryFile:
            file.write(b'partial output')
            raise OSError('failed')

        with pytest.raises(OSError, match='failed'):
            patch.populate(fail)
        assert patch.requires_application
        assert patch.read() == TARGET


def test_populate_overlay() -> None:
    '''Formats with their own reader MUST NOT require application, and populate() MUST do nothing for them.'''
    data = IPSPatch.generate(BytesIO(SOURCE), BytesIO(TARGET))
    with IPSPatch(_snapshot(data), BytesIO(SOURCE)) as patch:
        assert not patch.requires_application
        patch.populate(lambda file: pytest.fail('unexpected application'))
        assert patch.read() == TARGET
