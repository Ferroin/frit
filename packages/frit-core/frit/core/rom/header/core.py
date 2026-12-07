# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Core header handling code for ROM formats'''

import logging

from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, Any, ClassVar, Final, Self, cast
lazy import os

lazy from threading import RLock

from .data import HeaderData, HeaderDataMeta
from ...types.info import InfoDict, ObjectInfo
from ...types.meta import MetaBase, _BaseMetaInfo
lazy from .exceptions import BadHeader, HeaderValidationError
lazy from .fields import HeaderFieldMap, HeaderFieldMeta, HeaderFields, HeaderFieldSequence, HeaderFieldSequenceMeta
lazy from ...struct import Structure
lazy from ...util import file_size, preserve_stream_position

if TYPE_CHECKING:
    import re

    from collections.abc import Callable

    from ...types.file import ROBinary

_LOGGER: Final = logging.getLogger(__name__)


@dataclass(kw_only=True, frozen=True, slots=True)
class _HeaderMetaBase(_BaseMetaInfo):
    '''Base class for header metadata.'''
    required: bool = True
    data: Sequence[HeaderDataMeta]

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'required': self.required,
            'data': [
                x.info for x in self.data
            ],
        }


class BaseHeader(
    MetaBase, ObjectInfo, Mapping[str, HeaderData], ABC,
    meta=_HeaderMetaBase,
    base=True,
):
    '''Base class used to represent a header for a ROM.

       Provides a mapping from data names to data values.'''
    __slots__ = (
        '_fields',
        '_offset',
        '_raw',
    )
    META: ClassVar[_HeaderMetaBase]

    @classmethod
    def __init_subclass__(
        cls: type[BaseHeader],
        /, *,
        base: bool = True,
        meta: type[_HeaderMetaBase],
        name: str | None = None,
        required: bool = True,
        data: Sequence[HeaderDataMeta] = (),
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(
            base=base,
            meta=meta,
            name=name,
            required=required,
            data=data,
            **kwargs,
        )

    @property
    @abstractmethod
    def fields(self: Self) -> HeaderFields: ...

    @property
    def info(self: Self) -> InfoDict:
        return {
            'name': self.META.name,
            'fields': cast(InfoDict, dict(self.fields)),
            'data': {
                k: v.info for k, v in self.items()
            },
        }


@dataclass(kw_only=True, frozen=True, slots=True)
class _FlatHeaderMeta(_HeaderMetaBase):
    regex: re.Pattern

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'regex': repr(self.regex),
        }


class _FlatHeader(
    BaseHeader, ABC,
    meta=_FlatHeaderMeta,
    base=True,
):
    '''Base class used to represent a flat header in a ROM file.

       Subclasses describe the header with keyword arguments in their
       class definition, which are used to populate their META class
       variable, as described for the META classes of FixedHeader and
       VariableHeader.'''
    __slots__ = (
        '__data',
        '_fields',
        '__file',
        '__lock',
        '__parsed_files',
        '_offset',
        '_raw',
        '__rcheck_keys',
    )
    META: ClassVar[_FlatHeaderMeta]

    def __init__(self: Self, file: ROBinary) -> None:
        _LOGGER.debug(f'Parsing {self.META.name}')
        self.__data: dict[str, HeaderData] = dict()
        self.__file = file
        self.__lock = RLock()
        self.__parsed_files: dict[Callable[[ROBinary], object], object] | None = None
        self._fields = HeaderFields(dict())
        self._offset = 0
        self._raw = b''
        self.__rcheck_keys: set[str] = set()
        self._init_header(file)
        self._validate_required_fields()

    @classmethod
    def __init_subclass__(
        cls: type[_FlatHeader],
        /, *,
        base: bool = True,
        meta: type[_FlatHeaderMeta],
        name: str | None = None,
        required: bool = True,
        data: Sequence[HeaderDataMeta] = (),
        regex: re.Pattern | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(
            base=base,
            meta=meta,
            name=name,
            required=required,
            data=data,
            regex=regex,
            **kwargs,
        )

    @abstractmethod
    def _init_header(self: Self, file: ROBinary) -> None:
        '''Method to initialize the header content.'''

    def _reset(self: Self) -> None:
        '''Discard any header data parsed so far, such as after a candidate offset fails.'''
        self.__data.clear()
        self.__parsed_files = None
        self._fields = HeaderFields(dict())
        self._offset = 0
        self._raw = b''

    def _parse_file_once[T](self: Self, file: ROBinary, parser: Callable[[ROBinary], T], /) -> T:
        '''Reuse the result of a whole-file parser for this header's field hooks.

           Successful results, including None, are shared between fields.
           Parsers read with the stream cursor protected and restored.
        '''
        if file is not self.__file:
            with preserve_stream_position(file):
                return parser(file)

        with self.__lock:
            if self.__parsed_files is None:
                self.__parsed_files = {}
            cache = self.__parsed_files
            if parser not in cache:
                with preserve_stream_position(file):
                    cache[parser] = parser(file)
            return cast('T', cache[parser])

    def _validate_required_fields(self: Self) -> None:
        for item in self.META.data:
            if item.must_validate:
                self.__populate_data_item(item.name)

    def __len__(self: Self) -> int:
        return len(self.META.data)

    def __iter__(self: Self) -> Iterator[str]:
        return iter([x.name for x in self.META.data])

    def __getitem__(self: Self, key: str) -> HeaderData:
        with self.__lock:
            if key in self.__rcheck_keys:
                raise RuntimeError(f'Recursion detected when processing header data item {key} for {self.META.name}')

            self.__rcheck_keys.add(key)

            try:
                self.__populate_data_item(key)
            finally:
                self.__rcheck_keys.remove(key)

            return self.__data[key]

    def __contains__(self: Self, key: Any) -> bool:
        return key in {x.name for x in self.META.data}

    @property
    def name(self: Self) -> str:
        return self.META.name

    @property
    def raw(self: Self) -> bytes:
        '''The raw header data for the ROM header.'''
        return self._raw

    @property
    def fields(self: Self) -> HeaderFields:
        '''The raw header fields from the ROM header.'''
        return self._fields

    @property
    def offset(self: Self) -> int:
        '''The offset in the ROM file that the header was loaded from.'''
        return self._offset

    def __populate_data_item(self: Self, key: str) -> None:
        if key in self.__data:
            return

        d: HeaderDataMeta | None = None

        for i in self.META.data:
            if i.name == key:
                d = i
                break

        if d is None:
            raise RuntimeError

        value = d.parse(self, self.__file)
        valid, validation_info = d.validate(value, self, self.__file)

        if not valid and d.must_validate:
            # Rejecting a header is a normal outcome of format detection, so it is not reported as a warning.
            error = HeaderValidationError(self.META.name, d.name, validation_info)
            _LOGGER.debug('%s: Validation of %s failed: %s', self.__class__.__name__, d.name, validation_info)
            raise error

        self.__data[d.name] = HeaderData(
            value=value,
            valid=valid,
            validation_status=validation_info,
        )


@dataclass(kw_only=True, frozen=True, slots=True)
class _FixedHeaderMeta(_FlatHeaderMeta):
    '''Dataclass for describing the general properties of a fixed-size ROM header.

       `name` is a descriptive name of what the header is.

       `regex` is a re.Pattern instance that matches the header
       data. This is used internally as a way to quickly reject obviously
       invalid headers, which helps speed up format matching. The raw
       header data will be passed to the fullmatch() method of this
       object.

       `offset` is the offset within the file where the header is
       found. A negative offset is relative to the end of the file. If
       specified as a sequence of integers, each of those locations
       will be tried in turn, and the first one that validates
       successfully will be used.

       `size` is a property giving the size of the header data, computed
       from the structure of its fields; it is not given when subclassing.

       `transform` is an optional byte order transformation matrix
       as would be used with frit.core.struct.byte_order_transform(). If
       specified, it will be applied to the header data prior to parsing.

       `required` indicates whether the header is required.

       `fields` is a sequence of HeaderFieldMeta objects describing the
       fields of the header.

       `data` is a sequence of HeaderDataMeta objects describing the
       actual data encoded by the header.'''
    offset: int | Sequence[int] = 0
    fields: Sequence[HeaderFieldMeta]
    transform: Sequence[int] | None = None

    @property
    def size(self: Self) -> int:
        assert self.structure.size is not None

        return self.structure.size

    @cached_property
    def structure(self: Self) -> Structure:
        return Structure(
            self.fields,
            transform=self.transform,
        )

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'offset': self.offset if isinstance(self.offset, int) else list(self.offset),
            'size': self.size,
            'transform': list(self.transform) if self.transform is not None else None,
            'fields': [
                x.info for x in self.fields
            ],
        }

    def __post_init__(self: Self) -> None:
        if any(tuple(map(lambda x: x.variable, self.fields))):
            raise ValueError('Variable length fields must use VariableHeaderMeta, not FixedHeaderMeta')


class FixedHeader(
    _FlatHeader,
    meta=_FixedHeaderMeta,
    base=True,
):
    '''Base class for fixed-length headers.'''
    __slots__ = ()
    META: ClassVar[_FixedHeaderMeta]

    @classmethod
    def __init_subclass__(
        cls: type[FixedHeader],
        /, *,
        base: bool = False,
        meta: type[_FixedHeaderMeta] = _FixedHeaderMeta,
        name: str | None = None,
        required: bool = True,
        data: Sequence[HeaderDataMeta] = (),
        regex: re.Pattern | None = None,
        offset: int | Sequence[int] = 0,
        fields: Sequence[HeaderFieldMeta],
        transform: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(
            base=base,
            meta=meta,
            name=name,
            required=required,
            data=data,
            regex=regex,
            offset=offset,
            fields=fields,
            transform=transform,
            **kwargs,
        )

    def _init_header(self: Self, file: ROBinary) -> None:
        with preserve_stream_position(file):
            size = file_size(file)

            if isinstance(self.META.offset, int):
                offset = self.META.offset + size if self.META.offset < 0 else self.META.offset

                if offset < 0:
                    raise BadHeader('File is too small to hold the header')

                file.seek(offset, os.SEEK_SET)
                self.__init_fixed_header_from_data(file.read(self.META.size))
                self._offset = offset
            else:
                candidates = tuple(
                    offset for offset in (offset + size if offset < 0 else offset for offset in self.META.offset)
                    if offset >= 0 and offset + self.META.size <= size
                )
                # Every candidate location is read up front, in ascending order, before any is checked, as seeking
                # backwards in a stream that decompresses its data on the fly decompresses it again from the start.
                regions: dict[int, bytes] = {}

                for offset in sorted(set(candidates)):
                    file.seek(offset, os.SEEK_SET)
                    regions[offset] = file.read(self.META.size)

                for offset in candidates:
                    try:
                        self._offset = offset
                        self.__init_fixed_header_from_data(regions[offset])
                        self._validate_required_fields()
                        break
                    except BadHeader:
                        # Values parsed or validated at a failed offset MUST NOT be reused.
                        self._reset()
                else:
                    raise BadHeader('Failed to parse header')

    def __init_fixed_header_from_data(self: Self, data: bytes) -> None:
        if len(data) != self.META.size:
            raise BadHeader(f'Got {len(data)} bytes of data but expected {self.META.size} bytes instead.')

        if self.META.regex.fullmatch(data) is None:
            raise BadHeader('Header data does not match the required format')

        try:
            field_data = self.META.structure.unpack(data)
        except ValueError as error:
            raise BadHeader('Header fields could not be decoded') from error

        self._fields = HeaderFields(field_data)
        self._raw = data


@dataclass(kw_only=True, frozen=True, slots=True)
class _VariableHeaderMeta(_FlatHeaderMeta):
    '''Dataclass for describing the general properties of a variable-size ROM header.

       `name` is a descriptive name of what the header is.

       `regex` is a re.Pattern object used for matching the header. The
       search() method of this object will be called on the expected
       header data (the contents of the file from `min_offset` to
       `min_offset` + `max_size`), and if the data contains a header
       should return a re.Match object whose first capture group
       contains the header data.

       `min_offset` is the earliest offset in the file where the header
       might be found.

       `min_size` is the smallest expected size of the header.

       `max_size` is the largest expected size of the header.

       `fields` is a sequence of HeaderFieldMeta or HeaderFieldSequenceMeta
       objects describing the fields of the header.

       `required` indicates whether the header is required.

       `data` is a sequence of HeaderDataMeta objects describing the
       actual data encoded by the header.'''
    min_offset: int
    min_size: int
    max_size: int
    fields: Sequence[HeaderFieldMeta | HeaderFieldSequenceMeta]

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'min_offset': self.min_offset,
            'min_size': self.min_size,
            'max_size': self.max_size,
            'fields': [
                x.info for x in self.fields
            ],
        }


class VariableHeader(
    _FlatHeader,
    meta=_VariableHeaderMeta,
    base=True,
):
    '''Base class for variable length headers.'''
    __slots__ = ()
    META: ClassVar[_VariableHeaderMeta]

    @classmethod
    def __init_subclass__(
        cls: type[VariableHeader],
        /, *,
        base: bool = False,
        meta: type[_VariableHeaderMeta] = _VariableHeaderMeta,
        name: str | None = None,
        required: bool = True,
        data: Sequence[HeaderDataMeta] = (),
        regex: re.Pattern | None = None,
        min_offset: int,
        min_size: int,
        max_size: int,
        fields: Sequence[HeaderFieldMeta | HeaderFieldSequenceMeta],
        **kwargs: Any,
    ) -> None:
        super().__init_subclass__(
            base=base,
            meta=meta,
            name=name,
            required=required,
            data=data,
            regex=regex,
            min_offset=min_offset,
            min_size=min_size,
            max_size=max_size,
            fields=fields,
            **kwargs,
        )

    def _init_header(self: Self, file: ROBinary) -> None:
        with preserve_stream_position(file):
            file.seek(self.META.min_offset, os.SEEK_SET)
            data = file.read(self.META.max_size)

        if (header := self.META.regex.search(data)) is None:
            raise BadHeader('No valid header data found matching required format')

        if header.re.groups < 1 or (data := header[1]) is None:
            raise BadHeader('Header match did not capture header data')
        if len(data) < self.META.min_size:
            raise BadHeader('Captured header data is too short')

        fields: HeaderFieldMap = dict()
        self._offset = self.META.min_offset + header.start(1)
        self._raw = data

        for f in self.META.fields:
            if f.name is None:
                raise RuntimeError

            match f:
                case HeaderFieldMeta():
                    s = Structure((f,))

                    try:
                        v = s.unpack(data)
                    except ValueError as error:
                        raise BadHeader(f'Header field {f.name} could not be decoded') from error

                    data = data[v.size:]
                    fields[f.name] = v[f.name]
                case HeaderFieldSequenceMeta():
                    max_fields = f.max_count
                    items: HeaderFieldSequence = []

                    if max_fields is None:
                        max_fields = 65536

                    while len(items) < max_fields:
                        s = Structure(f.fields)

                        try:
                            v = s.unpack(data)
                        except ValueError:
                            break

                        data = data[v.size:]
                        items.append(v)

                    if len(items) < f.min_count:
                        raise BadHeader(f'Insufficient copies of field {f.name}')

                    fields[f.name] = items
                case _:
                    raise RuntimeError

        self._fields = HeaderFields(fields)
