# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for frit.core.rom.header.core'''

import logging
import re

from io import BytesIO
from typing import TYPE_CHECKING

import pytest

from frit.core.rom.header.core import BaseHeader, FixedHeader, VariableHeader
from frit.core.rom.header.data import HeaderDataMeta, parse_direct, validate_magic_number, validate_via_header_regex
from frit.core.rom.header.fields import FieldType, HeaderFieldMeta
lazy from frit.core.rom.header.exceptions import BadHeader

if TYPE_CHECKING:
    from typing import Self

    from frit.core.types.file import ROBinary


class _FixedBCDHeader(
    FixedHeader,
    name='Test fixed BCD header',
    regex=re.compile(rb'..', re.DOTALL),
    fields=(HeaderFieldMeta(name='Value', type=FieldType.PACKED_BCD, extra=4),),
    data=(HeaderDataMeta(name='Value', parser=parse_direct(int, 'Value')),),
):
    '''Fixed header whose regex does not constrain its packed BCD field.'''
    __slots__ = ()


class _VariableBCDHeader(
    VariableHeader,
    name='Test variable BCD header',
    regex=re.compile(rb'(..)', re.DOTALL),
    min_offset=0,
    min_size=2,
    max_size=2,
    fields=(HeaderFieldMeta(name='Value', type=FieldType.PACKED_BCD, extra=4),),
    data=(HeaderDataMeta(name='Value', parser=parse_direct(int, 'Value')),),
):
    '''Variable header whose regex does not constrain its packed BCD field.'''
    __slots__ = ()


@pytest.mark.parametrize('header', (_FixedBCDHeader, _VariableBCDHeader))
def test_undecodable_fields(header: type[FixedHeader | VariableHeader]) -> None:
    '''Fields that cannot be decoded MUST raise BadHeader.'''
    with pytest.raises(BadHeader):
        header(BytesIO(b'\xff\xff'))


@pytest.mark.parametrize('header', (_FixedBCDHeader, _VariableBCDHeader))
def test_decodable_fields(header: type[FixedHeader | VariableHeader]) -> None:
    '''Valid packed BCD fields MUST still decode.'''
    assert header(BytesIO(b'\x12\x34')).fields['Value'] == 1234


class _RetryHeader(
    FixedHeader,
    name='Test retried fixed header',
    regex=re.compile(rb'..', re.DOTALL),
    offset=(0, 2, 4),
    fields=(
        HeaderFieldMeta(name='Value', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Magic', type=FieldType.INTEGER, size=1),
    ),
    data=(
        HeaderDataMeta(name='Value', parser=parse_direct(int, 'Value'), validator=validate_via_header_regex, must_validate=True),
        HeaderDataMeta(name='Magic', parser=parse_direct(int, 'Magic'), validator=validate_magic_number(0x5a, int), must_validate=True),
    ),
):
    '''Fixed header tried at several offsets, whose second data item only validates at the right offset.'''
    __slots__ = ()


def test_offset_retry_discards_failed_values() -> None:
    '''Values validated at a failed offset MUST NOT be reused for the offset that succeeds.'''
    header = _RetryHeader(BytesIO(b'\x01\x00\x02\x5a\x03\x00'))
    assert header.offset == 0x2
    assert header['Value'].value == 2
    assert header.raw == b'\x02\x5a'


def test_validation_failure_not_warned(caplog: pytest.LogCaptureFixture) -> None:
    '''A header rejected by validation MUST only log why at the debug level, as rejecting headers is normal during detection.'''
    with caplog.at_level(logging.DEBUG), pytest.raises(BadHeader):
        _RetryHeader(BytesIO(b'\x01\x00'))
    assert not [record for record in caplog.records if record.levelno > logging.DEBUG]
    assert '_RetryHeader: Validation of Magic failed: Invalid magic number (got 0, expected 90)' in caplog.messages


def test_offset_retry_all_failed() -> None:
    '''A header whose every offset fails validation MUST be rejected.'''
    with pytest.raises(BadHeader):
        _RetryHeader(BytesIO(b'\x01\x00\x02\x00\x03\x00'))


class _EndHeader(
    FixedHeader,
    name='Test fixed header at the end of the file',
    regex=re.compile(rb'..', re.DOTALL),
    offset=-2,
    fields=(HeaderFieldMeta(name='Value', type=FieldType.INTEGER, size=2),),
    data=(HeaderDataMeta(name='Value', parser=parse_direct(int, 'Value')),),
):
    '''Fixed header located relative to the end of the file.'''
    __slots__ = ()


class _EndRetryHeader(
    FixedHeader,
    name='Test retried fixed header at the end of the file',
    regex=re.compile(rb'..', re.DOTALL),
    offset=(-4, -2, 0),
    fields=(
        HeaderFieldMeta(name='Value', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Magic', type=FieldType.INTEGER, size=1),
    ),
    data=(
        HeaderDataMeta(name='Value', parser=parse_direct(int, 'Value')),
        HeaderDataMeta(name='Magic', parser=parse_direct(int, 'Magic'), validator=validate_magic_number(0x5a, int), must_validate=True),
    ),
):
    '''Fixed header tried at several offsets, some of them relative to the end of the file.'''
    __slots__ = ()


@pytest.mark.parametrize('data', (b'\x12\x34', b'\xff\xff\xff\x12\x34'))
def test_negative_offset(data: bytes) -> None:
    '''A negative offset MUST be taken relative to the end of the file.'''
    header = _EndHeader(BytesIO(data))
    assert header.offset == len(data) - 2
    assert header.fields['Value'] == 0x1234


def test_negative_offset_before_start() -> None:
    '''A negative offset that reaches past the start of the file MUST be rejected.'''
    with pytest.raises(BadHeader):
        _EndHeader(BytesIO(b'\x12'))


@pytest.mark.parametrize('data, offset, value', (
    (b'\x00\x00\x01\x5a\x02\x5a\x03\x00', 0x4, 2),  # 4 bytes before the end
    (b'\x00\x00\x01\x5a\x02\x00\x03\x5a', 0x6, 3),  # 2 bytes before the end
    (b'\x01\x5a', 0, 1),  # too small for the first offset, and the second and third coincide
    (b'\x01\x5a\x00', 0, 1),  # only the absolute offset fits a header that validates
))
def test_negative_offset_retry(data: bytes, offset: int, value: int) -> None:
    '''Negative offsets in a sequence MUST be resolved against the end of the file, skipping those that do not fit.'''
    header = _EndRetryHeader(BytesIO(data))
    assert header.offset == offset
    assert header['Value'].value == value


def test_fixed_header_mapping() -> None:
    header = _FixedBCDHeader(BytesIO(b'\x12\x34'))
    assert len(header) == 1
    assert 'Value' in header
    assert 'missing' not in header
    assert header.name == 'Test fixed BCD header'


@pytest.mark.parametrize('data', (b'', b'\x12'))
def test_fixed_header_wrong_length(data: bytes) -> None:
    with pytest.raises(BadHeader):
        _FixedBCDHeader(BytesIO(data))


def test_header_recursion() -> None:
    def recursive(header: BaseHeader) -> int:
        value = header['Value'].value
        assert isinstance(value, int)
        return value

    class RecursiveHeader(
        _FixedBCDHeader,
        name='Recursive header',
        fields=_FixedBCDHeader.META.fields,
        regex=_FixedBCDHeader.META.regex,
        data=(HeaderDataMeta(name='Value', parser=recursive),),
    ):
        __slots__ = ()

    with pytest.raises(RuntimeError, match='Recursion detected'):
        RecursiveHeader(BytesIO(b'\x12\x34'))['Value']


@pytest.mark.parametrize(('pattern', 'capture', 'error'), (
    (rb'prefix([A-Z]+)', b'AB', None),
    (rb'prefix([A-Z]+)', b'A', 'too short'),
    (rb'prefix([A-Z]+)?', b'', 'did not capture'),
    (rb'prefix', b'', 'did not capture'),
))
def test_variable_header_capture(pattern: bytes, capture: bytes, error: str | None) -> None:
    '''The first capture determines the header bytes, offset, and minimum size.'''
    class CapturedHeader(
        VariableHeader,
        name='Captured header',
        regex=re.compile(pattern),
        min_offset=4, min_size=2, max_size=16,
        fields=(HeaderFieldMeta(name='Value', type=FieldType.INTEGER, size=1),),
        data=(HeaderDataMeta(name='Value', parser=parse_direct(int, 'Value')),),
    ):
        __slots__ = ()

    stream = BytesIO(b'----!!prefix' + capture + b'.')
    stream.seek(1)
    if error is None:
        header = CapturedHeader(stream)
        assert header.offset == 12
        assert header.raw == capture
        assert header.fields['Value'] == ord('A')
    else:
        with pytest.raises(BadHeader, match=error):
            CapturedHeader(stream)
    assert stream.tell() == 1


@pytest.mark.parametrize('max_count', (None, 0, 1, 2))
def test_variable_header_repetition(max_count: int | None) -> None:
    from frit.core.rom.header.fields import HeaderFieldSequenceMeta

    class RepeatedHeader(
        VariableHeader,
        name='Repeated header',
        regex=re.compile(rb'(.*)', re.DOTALL),
        min_offset=0, min_size=0, max_size=2,
        fields=(HeaderFieldSequenceMeta(
            name='items', min_count=1, max_count=max_count,
            fields=(HeaderFieldMeta(name='value', type=FieldType.INTEGER, size=1),),
        ),),
        data=(HeaderDataMeta(name='Value', type=int, parser=lambda header: 1),),
    ):
        __slots__ = ()

    if max_count == 0:
        with pytest.raises(BadHeader, match='Insufficient copies'):
            RepeatedHeader(BytesIO(b'\x01\x02'))
    else:
        header = RepeatedHeader(BytesIO(b'\x01\x02'))
        values = header.fields.get_sequence('items')
        assert tuple(item.get_value(int, 'value') for item in values) == ((1,) if max_count == 1 else (1, 2))
        assert header.META.info['min_size'] == 0
    with pytest.raises(BadHeader, match='Insufficient copies'):
        RepeatedHeader(BytesIO())


def test_fixed_header_rejects_variable_fields() -> None:
    with pytest.raises(ValueError, match='Variable length fields'):
        class InvalidHeader(
            FixedHeader,
            name='Invalid fixed header',
            regex=re.compile(rb'.*'),
            fields=(HeaderFieldMeta(name='text', type=FieldType.VARIABLE_STRING, extra=b'\0'),),
            data=_FixedBCDHeader.META.data,
        ):
            __slots__ = ()


def test_flat_header_concurrent_getitem() -> None:
    '''Concurrent _FlatHeader.__getitem__() calls MUST NOT raise spurious recursion errors or interleave seeks.'''
    from threading import Barrier, Thread
    from time import sleep

    def slow_parse(header: BaseHeader, file: ROBinary) -> bytes:
        file.seek(0)
        sleep(0.01)
        return file.read(4)

    class ConcurrentHeader(
        FixedHeader,
        name='Concurrent header',
        regex=re.compile(rb'.{4}'),
        fields=(HeaderFieldMeta(name='magic', type=FieldType.INTEGER, size=4),),
        data=(
            HeaderDataMeta(name='first', type=bytes, parser=slow_parse),
            HeaderDataMeta(name='second', type=bytes, parser=lambda h, f: h['first'].value),
        ),
    ):
        __slots__ = ()

    header = ConcurrentHeader(BytesIO(b'ABCD'))
    barrier = Barrier(4)
    results: list[object] = []
    errors: list[BaseException] = []

    def reader(key: str) -> None:
        barrier.wait()
        try:
            results.append(header[key].value)
        except BaseException as exc:
            errors.append(exc)

    threads = [
        Thread(target=reader, args=('first',)),
        Thread(target=reader, args=('first',)),
        Thread(target=reader, args=('second',)),
        Thread(target=reader, args=('second',)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert results == [b'ABCD'] * 4


class _ForwardOnly(BytesIO):
    '''A stream that records the offsets it is read from.'''

    __slots__ = ('reads',)

    def __init__(self: Self, data: bytes) -> None:
        super().__init__(data)
        self.reads: list[int] = []

    def read(self: Self, size: int | None = -1, /) -> bytes:
        self.reads.append(self.tell())
        return super().read(size)


@pytest.mark.parametrize('data, offset', (
    (b'\x01\x5a\x00\x00\x02\x5a\x03\x00', 0x4),  # the first offset tried, 4 bytes before the end, validates
    (b'\x01\x5a\x00\x00\x02\x00\x03\x00', 0),  # only the last offset tried validates
))
def test_offset_candidates_read_forward(data: bytes, offset: int) -> None:
    '''Every candidate location MUST be read in ascending order before any is checked, and checked in the declared order.'''
    stream = _ForwardOnly(data)
    header = _EndRetryHeader(stream)
    assert header.offset == offset
    header_reads = [position for position in stream.reads if position in {0, 4, 6}]
    assert header_reads == [0, 4, 6]
