# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Binary data structure parsing for frit.

   This module fills the same functional role as the struct module from
   the Python standard library, but with a number of differences:

   - ‘native’ types, byte ordering, and alignment are unsupported.
   - Byte transformations for things like endianness correction may be
     applied prior to unpacking.
   - Byte order is a per-field property, not a per-structure property.
   - Arbitrary byte-width integers are supported (such as 24-bit
     integers).
   - A number of variable-length types are supported.
   - Bit-packed compound fields are supported.
   - Structures are defined using descriptive dataclasses and enumerations
     instead of a terse string format.'''

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field as dataclass_field
from enum import Enum, auto, unique
lazy import struct as _struct

lazy from array import array
lazy from itertools import batched
lazy from math import ceil
lazy from operator import index
lazy from typing import Any, Final, Self, cast

try:
    import frit.native.struct as _native_struct
except ImportError:
    _use_native_struct = False
else:
    _use_native_struct = True

_INT_CHARS: Final = frozendict({
    1: 'B',
    2: 'H',
    4: 'I',
    8: 'Q',
})

_SINT_CHARS: Final = frozendict({
    1: 'b',
    2: 'h',
    4: 'i',
    8: 'q',
})

_FLOAT_CHARS: Final = frozendict({
    2: 'e',
    4: 'f',
    8: 'd',
})


# BEATS integers above 70 bits cannot describe real file sizes or offsets,
# and unbounded encodings make decoding quadratic in the run length.
_BEATS_INTEGER_MAX_BYTES: Final = 10
_BEATS_INTEGER_LIMIT: Final = 1 << 70


_BYTE_ORDER_SWAP_FORMATS: Final = frozendict({
    (1, 0): ('H', 2),
    (1, 0, 3, 2): ('H', 2),
    (3, 2, 1, 0): ('I', 4),
})

_BYTE_ORDER_MIN_STRIDED_BLOCKS: Final = 16


def byte_order_transform(data: bytes, transform: Sequence[int]) -> bytes:
    '''Reorder the bytes in each block using transform as the sequence of source indices.'''
    order = tuple(transform)
    width = len(order)
    identity = tuple(range(width))
    if tuple(sorted(order)) != identity:
        raise ValueError('Invalid transform matrix')

    if len(data) % width != 0:
        raise ValueError('Data length is invalid for specified transform')

    # Preserve the validation order, including integer conversion only for nonempty input.
    if not data:
        return b'' if not _use_native_struct else _native_struct.byte_order_transform(b'', identity)

    order = tuple(map(index, order))
    if _use_native_struct:
        return _native_struct.byte_order_transform(bytes(data), order)
    if order == identity:
        return bytes(data)

    if (word_format := _BYTE_ORDER_SWAP_FORMATS.get(order)) is not None:
        typecode, word_size = word_format
        words = array(typecode)
        if words.itemsize == word_size:
            words.frombytes(data)
            words.byteswap()
            return words.tobytes()

    # On short inputs, the per-position slice setup costs more than walking the blocks.
    if len(data) < width * _BYTE_ORDER_MIN_STRIDED_BLOCKS:
        return bytes(block[source] for block in batched(data, width, strict=True) for source in order)

    result = bytearray(len(data))
    for destination, source in enumerate(order):
        result[destination::width] = data[source::width]
    return bytes(result)


@unique
class FieldType(Enum):
    '''Enumerable of types for structure fields.

       INTEGER indicates an unsigned fixed-width integer. The size
       parameter is a count of bytes in the integer. Parsed to an int.

       SIGNED_INTEGER indicates a signed fixed-width integer. The size
       parameter is a count of bytes in the integer. Parsed to an int.

       BEATS_VARIABLE_INTEGER indicates a bit-packed variable-width integer as used
       in UPS or BPS patches. The size parameter must be 0. Parsed to
       an int. Endianness is ignored. Encodings are limited to 10 bytes,
       so values must be less than 2 ** 70.

       PACKED_BCD indicates an unsigned bit-packed fixed-width BCD encoded
       integer. The extra parameter is the number of BCD digits in the
       field. If the number of digits is odd, the most significant
       nybble in the field will be ignored. The size parameter is computed
       automatically based on the number of digits. Bytes are ordered from
       the most significant digits by default, or from the least significant
       digits if the field is little-endian. Parsed to an int.

       FLOAT indicates a signed IEEE 754 floating point value in a
       binary representation. The size parameter is the number of bytes
       in the float, and must be one of 2, 4, or 8. Parsed to a float.

       FIXED_STRING indicates a fixed-length byte string. The size
       parameter is the length of the byte string. Parsed to a bytes
       object. Endianness is ignored.

       VARIABLE_STRING indicates a variable-length byte string using a
       fixed byte value to indicate the end of the string (functionally,
       a C-style string with an arbitrary terminator byte). The size
       parameter must be 0. The extra parameter indicates the exact
       byte value that terminates the string. Parsed to a bytes object
       _without_ the terminator byte. Endianness is ignored.

       PASCAL_STRING indicates a variable-length byte string with the
       length encoded as an INTEGER at the start of the string. The size
       parameter indicates the number of bytes used for the integer that
       encodes the length. Parsed to a bytes object without the length
       bytes. Endianness impacts the parsing of the length, but not the
       parsing of the rest of the string.

       BEATS_STRING indicates a variable length byte string with the
       length encoded as a BEATS_VARIABLE_INTEGER at the start of the
       string. The size parameter must be 0, and the extra parameter is
       ignored. Parsed to a
       bytes object without the length bytes. Endianness is ignored.

       COMPOUND indicates a fixed-width unsigned integer that should be
       parsed as a series of bit-packed sub-fields. The size parameter
       must be 0, as the size is inferred from the sum of the sizes of
       the subfields rounded up to the nearest byte. The extra parameter must be a sequence of
       CompoundField instances describing the individual subfields. Parsed
       to a CompoundData instance. COMPOUND fields are always
       parsed as big-endian, and the subfields are always processed in
       that order as well. Endianness is ignored.
       '''
    __slots__ = ()
    INTEGER = auto()
    SIGNED_INTEGER = auto()
    BEATS_VARIABLE_INTEGER = auto()
    PACKED_BCD = auto()
    FLOAT = auto()
    FIXED_STRING = auto()
    VARIABLE_STRING = auto()
    PASCAL_STRING = auto()
    BEATS_STRING = auto()
    COMPOUND = auto()


@unique
class CompoundFieldType(Enum):
    '''Enumerable of types for subfields of compound fields.

       BOOLEAN indicates a single-bit boolean value. The size parameter
       is ignored. Parsed to a bool.

       INTEGER indicates an unsigned fixed-width integer. The size
       parameter is the number of bits in the integer. Parsed to an int.

       BCD indicates an unsigned bit-packed fixed-width BCD
       encoded integer. The size parameter is the number of bits in
       the integer and must be a multiple of 4. Parsed to an int.'''
    __slots__ = ()
    BOOLEAN = auto()
    INTEGER = auto()
    BCD = auto()


@dataclass(kw_only=True, frozen=True, slots=True)
class Field:
    '''Describe a field in a binary Structure.'''
    type: FieldType = dataclass_field(doc='The encoding of the field.')
    size: int = dataclass_field(default=0, doc='The field size in type-dependent units.')
    little_endian: bool = dataclass_field(default=False, doc='Use little-endian byte order instead of the default big-endian order.')
    extra: Any = dataclass_field(default=None, doc='Type-specific parameters, such as a terminator byte, BCD digit count, or compound subfields.')
    name: str | None = dataclass_field(default=None, doc='Optional name for accessing this field in a Data instance instead of using its index.')
    _compound_layout: bytes | None = dataclass_field(default=None, init=False, compare=False, repr=False)

    @property
    def variable(self: Self) -> bool:
        return self.type in {
            FieldType.BEATS_VARIABLE_INTEGER,
            FieldType.VARIABLE_STRING,
            FieldType.PASCAL_STRING,
            FieldType.BEATS_STRING,
        }

    def __post_init__(self: Self) -> None:
        if self.type not in {
            FieldType.PACKED_BCD,
            FieldType.VARIABLE_STRING,
            FieldType.BEATS_STRING,
            FieldType.COMPOUND,
        } and self.extra is not None:
            raise ValueError(f'Extra data is not supported for {self.type.name}')

        if self.type in {
            FieldType.BEATS_VARIABLE_INTEGER,
            FieldType.VARIABLE_STRING,
            FieldType.BEATS_STRING,
            FieldType.COMPOUND,
        }:
            if self.size != 0:
                raise ValueError(f'User-specified size is not supported for {self.type.name}')
        elif self.type is FieldType.FLOAT and self.size not in {2, 4, 8}:
            raise ValueError('Only sizes of 2, 4, or 8 are supported for FLOAT')
        elif self.type is not FieldType.PACKED_BCD and self.size < 1:
            raise ValueError(f'Size must be a positive integer for {self.type.name}')

        if self.type is FieldType.VARIABLE_STRING and (not isinstance(self.extra, bytes) or len(self.extra) != 1):
            raise ValueError('Extra data for VARIABLE_STRING must be a one-item bytes object')

        if self.type is FieldType.PACKED_BCD:
            if not (isinstance(self.extra, int) and self.extra > 0):
                raise ValueError('Extra data for PACKED_BCD must be integer number of digits to unpack')

            object.__setattr__(
                self,
                'size',
                ceil(self.extra / 2),
            )

        if self.type is FieldType.COMPOUND:
            if not all(tuple(map(lambda x: isinstance(x, CompoundField), self.extra))):
                raise ValueError('Extra data for COMPOUND must be a sequence of CompoundField instances')

            if self.little_endian:
                raise ValueError('COMPOUND fields must be big endian')

            named_fields = tuple(filter(lambda x: (x.name is not None), self.extra))

            if len({x.name for x in named_fields}) != len(named_fields):
                raise ValueError('CompoundField names must be unique within a COMPOUND')

            object.__setattr__(
                self,
                'size',
                ceil(sum(map(lambda x: x.size, self.extra)) / 8),
            )
            if type(self.extra) is tuple:
                object.__setattr__(self, '_compound_layout', _compile_compound_layout(self.extra))


@dataclass(kw_only=True, frozen=True, slots=True)
class CompoundField:
    '''Class representing a subfield in a COMPOUND field.

       `type` indicates the subfield type.

       `size` indicates the subfield size in bits.

       `name` is an optional name for the subfield. If specified, then the
       data for the subfield in a CompoundData instance can be accessed
       by name instead of just by numeric index.'''
    type: CompoundFieldType
    size: int = 0
    name: str | None = None

    def __post_init__(self: Self) -> None:
        if self.type is CompoundFieldType.BOOLEAN:
            object.__setattr__(self, 'size', 1)

        if self.type is CompoundFieldType.BCD:
            if self.size % 4 != 0:
                raise ValueError('Size for COMPOUND BCD must be an exact multiple of 4.')


_COMPOUND_LAYOUT_KINDS: Final = frozendict({
    CompoundFieldType.BOOLEAN: 0,
    CompoundFieldType.INTEGER: 1,
    CompoundFieldType.BCD: 2,
})


def _compile_compound_layout(fields: tuple[CompoundField, ...]) -> bytes | None:
    # The native layout supports up to 64 bits per subfield, with no limit
    # on the total width other than the size of a Python bytes object.
    layout = bytearray()
    for field in fields:
        if type(field.type) is not CompoundFieldType or type(field.size) is not int or not 1 <= field.size <= 64:
            return None
        layout.append((_COMPOUND_LAYOUT_KINDS[field.type] << 6) | (field.size - 1))
    return bytes(layout) if layout else None


def _unpack_integer(data: bytes, field: Field, offset: int = 0) -> tuple[int, int]:
    if len(data) - offset < field.size:
        raise ValueError('Insufficient data to unpack')

    d = data[offset:offset + field.size]

    if field.size in _INT_CHARS:
        endian = '<' if field.little_endian else '>'
        return (_struct.unpack(f'{endian}{_INT_CHARS[field.size]}', d)[0], field.size)

    return (
        int.from_bytes(
            d,
            byteorder='little' if field.little_endian else 'big',
            signed=False,
        ),
        field.size,
    )


def _pack_integer(value: int, field: Field) -> bytes:
    if value not in range(0, 2 ** (field.size * 8)):
        raise ValueError(f'{value} out of range for {field.size} byte integer')

    return value.to_bytes(
        field.size,
        byteorder='little' if field.little_endian else 'big',
        signed=False,
    )


def _unpack_signed_integer(data: bytes, field: Field, offset: int = 0) -> tuple[int, int]:
    if len(data) - offset < field.size:
        raise ValueError('Insufficient data to unpack')

    d = data[offset:offset + field.size]

    if field.size in _INT_CHARS:
        endian = '<' if field.little_endian else '>'
        return (_struct.unpack(f'{endian}{_SINT_CHARS[field.size]}', d)[0], field.size)

    return (
        int.from_bytes(
            d,
            byteorder='little' if field.little_endian else 'big',
            signed=True,
        ),
        field.size,
    )


def _pack_signed_integer(value: int, field: Field) -> bytes:
    if value not in range(-(2 ** (field.size * 8 - 1)), 2 ** (field.size * 8 - 1)):
        raise ValueError(f'{value} out of range for {field.size} byte signed integer')

    return value.to_bytes(
        field.size,
        byteorder='little' if field.little_endian else 'big',
        signed=True,
    )


def _unpack_beats_integer(data: bytes, _field: Field, offset: int = 0) -> tuple[int, int]:
    if _use_native_struct and type(data) is bytes and type(offset) is int and offset >= 0:
        return _native_struct.unpack_beats_integer(data, offset)

    if len(data) - offset < 1:
        raise ValueError('Insufficient data to unpack')

    ret = 0
    shift = 1

    for idx, v in enumerate(data[offset:offset + _BEATS_INTEGER_MAX_BYTES]):
        ret += (v & 0x7f) * shift

        if v & 0x80:
            return (ret, idx + 1)

        shift <<= 7
        ret += shift

    if len(data) - offset > _BEATS_INTEGER_MAX_BYTES:
        raise ValueError(f'Integer exceeds {_BEATS_INTEGER_MAX_BYTES} bytes.')

    raise ValueError('Integer terminator not found.')


def _pack_beats_integer(value: int, _field: Field) -> bytes:
    if value < 0:
        raise ValueError('Values for BEATS_VARIABLE_INTEGER must be non-negative integers')

    if value >= _BEATS_INTEGER_LIMIT:
        raise ValueError(f'Values for BEATS_VARIABLE_INTEGER must fit in {_BEATS_INTEGER_MAX_BYTES} bytes')

    ret = []

    while True:
        x = value & 0x7f
        value >>= 7

        if value == 0:
            ret.append(0x80 | x)
            break

        ret.append(x)
        value -= 1

    return bytes(ret)


def _unpack_packed_bcd(data: bytes, field: Field, offset: int = 0) -> tuple[int, int]:
    if len(data) - offset < field.size:
        raise ValueError('Insufficient data to unpack')

    raw = data[offset:offset + field.size]
    d = (raw[::-1] if field.little_endian else raw).hex()

    if field.extra % 2 == 1:
        d = d[0x1:]

    return (int(d), field.size)


def _pack_packed_bcd(value: int, field: Field) -> bytes:
    if value < 0:
        raise ValueError('PACKED_BCD values must be non-negative integers')

    if value == 0:
        return b'\0' * field.size

    v = str(value)

    if len(v) > field.extra:
        raise ValueError(f'{v} has too many digits to pack as PACKED_BCD with {field.extra} digits')

    ret = bytes.fromhex(v.zfill(field.size * 2)).rjust(field.size, b'\0')
    return ret[::-1] if field.little_endian else ret


def _unpack_float(data: bytes, field: Field, offset: int = 0) -> tuple[float, int]:
    if len(data) - offset < field.size:
        raise ValueError('Insufficient data to unpack')

    d = data[offset:offset + field.size]
    endian = '<' if field.little_endian else '>'

    return (
        _struct.unpack(f'{endian}{_FLOAT_CHARS[field.size]}', d)[0],
        field.size,
    )


def _pack_float(value: float, field: Field) -> bytes:
    endian = '<' if field.little_endian else '>'

    return _struct.pack(f'{endian}{_FLOAT_CHARS[field.size]}', value)


def _unpack_fixed_string(data: bytes, field: Field, offset: int = 0) -> tuple[bytes, int]:
    if len(data) - offset < field.size:
        raise ValueError('Insufficient data to unpack')

    return (data[offset:offset + field.size], field.size)


def _pack_fixed_string(value: bytes, field: Field) -> bytes:
    if len(value) > field.size:
        raise ValueError(f'Bytes object is too long to pack into a fixed string of size {field.size}')

    return value.ljust(field.size, b'\0')


def _unpack_variable_string(data: bytes, field: Field, offset: int = 0) -> tuple[bytes, int]:
    if len(data) - offset < 1:
        raise ValueError('Insufficient data to unpack')

    try:
        sz = data.index(field.extra, offset) - offset
    except ValueError:
        raise ValueError('String terminator not found')

    return (data[offset:offset + sz], sz + 1)


def _pack_variable_string(value: bytes, field: Field) -> bytes:
    return value + cast(bytes, field.extra)


def _unpack_pascal_string(data: bytes, field: Field, offset: int = 0) -> tuple[bytes, int]:
    if len(data) - offset < field.size:
        raise ValueError('Insufficient data to unpack')

    size, consumed = _unpack_integer(data, field, offset)
    total = consumed + size

    if len(data) - offset < total:
        raise ValueError('Insufficient data to unpack')

    return (
        data[offset + consumed:offset + total],
        total,
    )


def _pack_pascal_string(value: bytes, field: Field) -> bytes:
    try:
        sz = _pack_integer(len(value), field)
    except ValueError:
        raise ValueError(f'Bytes object is too long to pack into a Pascal string using a {field.size} byte size field')

    return sz + value


def _unpack_beats_string(data: bytes, field: Field, offset: int = 0) -> tuple[bytes, int]:
    size, consumed = _unpack_beats_integer(data, field, offset)
    total = consumed + size

    if len(data) - offset < total:
        raise ValueError('Insufficient data to unpack')

    return (
        data[offset + consumed:offset + total],
        total,
    )


def _pack_beats_string(value: bytes, field: Field) -> bytes:
    sz = _pack_beats_integer(len(value), field)

    return sz + value


def _unpack_compound(data: bytes, field: Field, offset: int = 0) -> tuple[CompoundData, int]:
    if len(data) - offset < field.size:
        raise ValueError('Insufficient data to unpack')

    d = data[offset:offset + field.size]

    return (
        CompoundData(d, field),
        field.size,
    )


def _pack_compound(value: Sequence[bool | int], field: Field) -> bytes:
    if _use_native_struct and type(value) in (tuple, list) and (layout := getattr(field, '_compound_layout', None)) is not None:
        result = _native_struct.pack_compound(value, layout)
        if result is not None:
            return result

    if len(value) != len(field.extra):
        raise ValueError('Incorrect number of subfields for compound field')

    v = 0
    idx = 0

    for subfield_value, subfield_type in zip(value, field.extra):
        match subfield_type.type:
            case CompoundFieldType.BOOLEAN:
                if not isinstance(subfield_value, bool):
                    raise TypeError(f'Incorrect subfield type for subfield {idx}')

                v = v << 1

                if subfield_value:
                    v |= 0x1
            case CompoundFieldType.INTEGER:
                if not isinstance(subfield_value, int):
                    raise TypeError(f'Incorrect subfield type for subfield {idx}')

                if subfield_value < 0:
                    raise ValueError(f'Integer subfield {idx} must be a non-negative integer')

                if subfield_value.bit_length() > subfield_type.size:
                    raise ValueError(f'{subfield_value} is too large to pack into an integer subfield of {subfield_type.size} bits')

                v = v << subfield_type.size
                v |= subfield_value
            case CompoundFieldType.BCD:
                if not isinstance(subfield_value, int):
                    raise TypeError(f'Incorrect subfield type for subfield {idx}')

                if subfield_value < 0:
                    raise ValueError(f'Integer subfield {idx} must be a non-negative integer')

                tmp = str(subfield_value)

                if len(tmp) * 4 > subfield_type.size:
                    raise ValueError(f'{subfield_value} is too large to pack into a BCD subfield of {subfield_type.size} bits')

                v = v << subfield_type.size
                v |= int(tmp, 16)

        idx += 1

    return _pack_integer(v, Field(
        type=FieldType.INTEGER,
        size=field.size,
        little_endian=False,
    ))


class _BaseData[T](Mapping[str | int, T]):
    '''Base class for field data mappings.'''
    __slots__ = (
        '__index',
        '__items',
        '__name',
    )

    def __init__(self: Self) -> None:
        self.__items: tuple[T, ...] = tuple()
        self.__index: frozendict[int, str] = frozendict()
        self.__name: frozendict[str, int] = frozendict()

    def __len__(self: Self) -> int:
        return len(self.__items)

    def __contains__(self: Self, key: Any) -> bool:
        match key:
            case int():
                return key in range(0, len(self))
            case str():
                return key in self.__name

        return False

    def __iter__(self: Self) -> Iterator[str | int]:
        return iter([
            self.__index.get(x, x) for x in range(0, len(self))
        ])

    def __getitem__(self: Self, key: Any) -> T:
        match key:
            case int():
                return self.__items[key]
            case str():
                return self.__items[self.__name[key]]

        raise IndexError

    def _populate(self: Self, items: Sequence[T], index: frozendict[int, str], name: frozendict[str, int]) -> None:
        self.__items = tuple(items)
        self.__index = index
        self.__name = name


class CompoundData(_BaseData[int | bool]):
    '''Class representing parsed COMPOUND field data.

       CompoundData instances map from the name or index of subfields
       of the COMPOUND field they represent to the corresponding values.

       Converting a CompoundData object to an integer will produce the
       integer value of the field as a whole.

       CompoundData instances compare equal if all of their subfields
       have the same values. They do not compare equal to integers;
       use int(data) for comparisons of the packed numeric value.

       CompoundData instances are hashable, with the hash being based
       solely on the values of the subfields.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self, data: bytes, field: Field) -> None:
        if _use_native_struct and type(data) is bytes and (layout := getattr(field, '_compound_layout', None)) is not None:
            self.__value, decoded = _native_struct.unpack_compound(data, layout)
            index = {idx: subfield.name for idx, subfield in enumerate(field.extra) if subfield.name is not None}
            self._populate(decoded, frozendict(index), frozendict({name: idx for idx, name in index.items()}))
            return

        self.__value, _ = _unpack_integer(data, field)

        value = self.__value
        items: list[int | bool] = []
        index = dict()

        for idx, f in reversed(tuple(map(lambda _values: (_values[0], _values[1]), enumerate(field.extra)))):
            mask = (1 << f.size) - 1
            v: int | bool = value & mask
            value = value >> f.size

            match f.type:
                case CompoundFieldType.BOOLEAN:
                    v = bool(v)
                case CompoundFieldType.BCD:
                    v = int(f'{v:x}')

            items.insert(0, v)

            if f.name is not None:
                index[idx] = f.name

        self._populate(items, frozendict(index), frozendict({name: idx for idx, name in index.items()}))

    def __repr__(self: Self) -> str:
        return f'<CompoundData:{repr(dict(self))}>'

    def __index__(self: Self) -> int:
        return self.__value

    def __eq__(self: Self, v: Any) -> bool:
        if isinstance(v, CompoundData):
            return tuple(self.values()) == tuple(v.values())

        return False

    def __hash__(self: Self) -> int:
        return hash(tuple(self.values()))


_FIELD_UNPACKERS: Final = frozendict({
    FieldType.INTEGER: _unpack_integer,
    FieldType.SIGNED_INTEGER: _unpack_signed_integer,
    FieldType.BEATS_VARIABLE_INTEGER: _unpack_beats_integer,
    FieldType.PACKED_BCD: _unpack_packed_bcd,
    FieldType.FLOAT: _unpack_float,
    FieldType.FIXED_STRING: _unpack_fixed_string,
    FieldType.VARIABLE_STRING: _unpack_variable_string,
    FieldType.PASCAL_STRING: _unpack_pascal_string,
    FieldType.BEATS_STRING: _unpack_beats_string,
    FieldType.COMPOUND: _unpack_compound,
})

_FIELD_PACKERS: Final[
    frozendict[
        FieldType,
        Callable[[int, Field], bytes] | Callable[[float, Field], bytes] |
        Callable[[bytes, Field], bytes] | Callable[[Sequence[bool | int], Field], bytes]
    ]
] = frozendict({
    FieldType.INTEGER: _pack_integer,
    FieldType.SIGNED_INTEGER: _pack_signed_integer,
    FieldType.BEATS_VARIABLE_INTEGER: _pack_beats_integer,
    FieldType.PACKED_BCD: _pack_packed_bcd,
    FieldType.FLOAT: _pack_float,
    FieldType.FIXED_STRING: _pack_fixed_string,
    FieldType.VARIABLE_STRING: _pack_variable_string,
    FieldType.PASCAL_STRING: _pack_pascal_string,
    FieldType.BEATS_STRING: _pack_beats_string,
    FieldType.COMPOUND: _pack_compound,
})

# Integers are accepted for FLOAT fields, as for struct.pack().
_FIELD_TYPES: Final[frozendict[FieldType, type | tuple[type, ...]]] = frozendict({
    FieldType.INTEGER: int,
    FieldType.SIGNED_INTEGER: int,
    FieldType.BEATS_VARIABLE_INTEGER: int,
    FieldType.PACKED_BCD: int,
    FieldType.FLOAT: (int, float),
    FieldType.FIXED_STRING: bytes,
    FieldType.VARIABLE_STRING: bytes,
    FieldType.PASCAL_STRING: bytes,
    FieldType.BEATS_STRING: bytes,
})


class Data(_BaseData[int | float | bytes | CompoundData]):
    '''Class representing processed structure data.

       Data instances map from field names or indices to the values of
       the corresponding fields.

       Data instances compare equal if all of their fields compare equal.

       Data instances are hashable, with the hash being based on the values of the fields.'''
    __slots__ = (
        '__size',
    )

    def __init__(self: Self, data: bytes, structure: Structure, offset: int = 0) -> None:
        if offset < 0 or offset > len(data):
            raise ValueError('Offset is outside of the data')

        if structure.size is not None:
            if len(data) - offset < structure.size:
                raise ValueError('Specified data length does not match structure size')

        if structure.transform is not None:
            data = byte_order_transform(data[offset:], structure.transform)
            offset = 0

        fields = structure.fields
        items = []
        size = 0

        for field in fields:
            value, consumed = _FIELD_UNPACKERS[field.type](data, field, offset + size)
            items.append(cast('int | float | bytes | CompoundData', value))
            size += consumed

        self.__size = size
        self._populate(items, *structure._field_maps(fields))

    def __repr__(self: Self) -> str:
        return f'<Data:{repr(dict(self))}>'

    def __eq__(self: Self, v: Any) -> bool:
        if isinstance(v, Data):
            return tuple(self.values()) == tuple(v.values())

        return False

    def __hash__(self: Self) -> int:
        return hash(tuple(self.values()))

    @property
    def size(self: Self) -> int:
        '''The total size of the data within the structure that was decoded.'''
        return self.__size


class Structure:
    '''Class defining a structure to be parsed.'''
    __slots__ = (
        '__fields',
        '__index',
        '__name',
        '__size',
        '__transform',
    )

    def __init__(
        self: Self,
        fields: Sequence[Field],
        /, *,
        transform: Sequence[int] | None = None,
    ) -> None:
        self.__fields = tuple(fields)

        self.__index = frozendict({idx: field.name for idx, field in enumerate(self.__fields) if field.name is not None})
        self.__name = frozendict({name: idx for idx, name in self.__index.items()})

        if len(self.__index) != len(self.__name):
            raise ValueError('Field names must be unique within a Structure')

        if any(map(lambda x: x.variable, self.__fields)):
            self.__size: int | None = None
        else:
            self.__size = sum(map(lambda x: x.size, self.__fields))

        self.__transform: tuple[int, ...] | None = None

        if transform is not None:
            if list(sorted(transform)) != list(range(0, len(transform))):
                raise ValueError('Invalid transform matrix')

            self.__transform = tuple(transform)

    @property
    def size(self: Self) -> int | None:
        '''The total expected size of the structure.

           A value of None indicates that there are variable-width fields
           in the structure.'''
        return self.__size

    @property
    def fields(self: Self) -> tuple[Field, ...]:
        '''A tuple of the fields in the structure.'''
        return self.__fields

    @property
    def transform(self: Self) -> tuple[int, ...] | None:
        '''Transformation matrix for the structure.'''
        return self.__transform

    def _field_maps(self: Self, fields: tuple[Field, ...]) -> tuple[frozendict[int, str], frozendict[str, int]]:
        if fields is self.__fields:
            return self.__index, self.__name

        # Subclasses can override the fields property.
        index = frozendict({idx: field.name for idx, field in enumerate(fields) if field.name is not None})
        return index, frozendict({name: idx for idx, name in index.items()})

    def unpack(self: Self, data: bytes, offset: int = 0) -> Data:
        '''Unpack the structure stored at the given offset within the specified data.

           Only the bytes the structure occupies are copied out of data.'''
        return Data(data, self, offset)

    def pack(self: Self, data: Sequence[int | float | bytes | Sequence[bool | int]]) -> bytes:
        '''Pack the specified data into a structure.'''
        if len(data) != len(self.fields):
            raise ValueError('Incorrect number of fields for structure')

        idx = 0
        ret = bytearray()

        for d, f in zip(data, self.fields):
            if f.type in _FIELD_TYPES:
                if not isinstance(d, _FIELD_TYPES[f.type]):
                    raise ValueError(f'Invalid type for field at index {idx}')

            pack = cast('Callable[[int | float | bytes | Sequence[bool | int], Field], bytes]', _FIELD_PACKERS[f.type])
            ret += pack(d, f)
            idx += 1

        if self.transform is not None:
            inverse = tuple(self.transform.index(i) for i in range(len(self.transform)))
            return byte_order_transform(bytes(ret), inverse)

        return bytes(ret)
