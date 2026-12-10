# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Parsing, schema canonicalization, formatting, and lookup of configuration key paths.

Key paths select values within a frit configuration document using Python and JSON access syntax:

- Dot-separated identifiers (`cache.rom-info.disk-entries` or `cache.rom_info.disk_entries`).
- Single- or double-quoted string keys in brackets (`plugins["frit.core.formats"].nintendo_wii.rvz_compression`),
  which are required when a mapping key contains dots, brackets, whitespace, or other non-identifier characters.
- Signed integer indices in brackets (`hashes[0]`, `hashes[-1]`) selecting an item of a list or tuple.
- Terminal write-only list operators `[]` (`ListWriteOp.APPEND`, appending a single element) and `[+]`
  (`ListWriteOp.EXTEND`, extending a list with another list), accepted only when `allow_list_write_ops=True` is passed
  to `parse_config_key()`.
'''

import re

from enum import Enum, unique
from typing import TYPE_CHECKING, Annotated, Any, TypeAliasType, Union, cast, get_args, get_origin
lazy import ast
lazy import json
lazy import types

lazy from collections.abc import Mapping, Sequence

lazy from pydantic import BaseModel

from .loader import ConfigError
lazy from .model import Config

if TYPE_CHECKING:
    from typing import Final

#: Pattern matching an unquoted identifier segment in a dotted key path.
_IDENTIFIER_RE: Final = re.compile(r'[A-Za-z_][A-Za-z0-9_-]*')
#: Pattern matching a signed base-10 integer index inside `[...]`.
_INDEX_RE: Final = re.compile(r'-?(?:0|[1-9][0-9]*)')


@unique
class ListWriteOp(Enum):
    '''Terminal write-only operations on a configuration list.'''

    __slots__ = ()
    #: Append a single element (`key[]`).
    APPEND = '[]'
    #: Extend the list with a sequence of elements (`key[+]`).
    EXTEND = '[+]'


#: A read/replace segment in a configuration key path: a mapping key (`str`) or sequence index (`int`).
type KeySegment = str | int
#: Any segment in a parsed key path, optionally ending with a `ListWriteOp` when write operators are enabled.
type AnyKeySegment = KeySegment | ListWriteOp
#: A read/replace configuration key path without terminal list write operators.
type KeyPath = tuple[KeySegment, ...]
#: A configuration key path that may end with a `ListWriteOp`.
type WriteKeyPath = tuple[AnyKeySegment, ...]


class ConfigKeyError(ConfigError):
    '''Raised when a configuration key path has invalid syntax or cannot be resolved.'''

    __slots__ = ()

    def __init__(self: ConfigKeyError, message: str, *, reason: str = 'Invalid configuration key') -> None:
        super().__init__(message, reason=reason)


def _parse_quoted_key(expr: str, pos: int) -> tuple[str, int]:
    '''Parse a single- or double-quoted key literal starting at `pos` inside `[...]` and return `(key, end_pos)`.'''
    quote = expr[pos]
    index = pos + 1
    length = len(expr)
    while index < length:
        char = expr[index]
        if char == '\\':
            index += 2
            continue
        if char == quote:
            literal = expr[pos:index + 1]
            try:
                value = cast('str', json.loads(literal) if quote == '"' else ast.literal_eval(literal))
            except (SyntaxError, ValueError) as e:
                raise ConfigKeyError(f'Invalid quoted key {literal} in {expr!r}: {e}') from e
            return value, index + 1
        index += 1
    raise ConfigKeyError(f'Unterminated quoted key in {expr!r} at offset {pos}')


def _parse_bracket(expr: str, pos: int, *, allow_list_write_ops: bool) -> tuple[AnyKeySegment, int]:
    '''Parse a bracketed segment starting at `expr[pos] == "["` and return `(segment, next_pos)`.'''
    length = len(expr)
    cursor = pos + 1
    if cursor >= length:
        raise ConfigKeyError(f'Unterminated "[" in {expr!r} at offset {pos}')

    if expr[cursor] == ']':
        if not allow_list_write_ops:
            raise ConfigKeyError(f'List append operator "[]" is not allowed in {expr!r}')
        return ListWriteOp.APPEND, cursor + 1

    if expr[cursor:cursor + 2] == '+]':
        if not allow_list_write_ops:
            raise ConfigKeyError(f'List extend operator "[+]" is not allowed in {expr!r}')
        return ListWriteOp.EXTEND, cursor + 2

    if expr[cursor] in ('"', "'"):
        key, cursor = _parse_quoted_key(expr, cursor)
        if cursor >= length or expr[cursor] != ']':
            raise ConfigKeyError(f'Expected "]" after quoted key in {expr!r} at offset {cursor}')
        return key, cursor + 1

    close = expr.find(']', cursor)
    if close == -1:
        raise ConfigKeyError(f'Unterminated "[" in {expr!r} at offset {pos}')

    token = expr[cursor:close]
    if not _INDEX_RE.fullmatch(token):
        raise ConfigKeyError(
            f'Invalid bracket index {token!r} in {expr!r}; use an integer index or a quoted string key',
        )
    return int(token), close + 1


def parse_config_key(expr: str, *, allow_list_write_ops: bool = False) -> WriteKeyPath:
    '''Parse a Python/JSON-style configuration key path expression into segments.

    Raises `ConfigKeyError` if `expr` is empty, has invalid syntax, or uses `[]` or `[+]` when `allow_list_write_ops`
    is `False` or before the end of the path.
    '''
    if not expr:
        raise ConfigKeyError('Configuration key must not be empty')

    segments: list[AnyKeySegment] = []
    pos = 0
    length = len(expr)

    while pos < length:
        if segments:
            if isinstance(segments[-1], ListWriteOp):
                raise ConfigKeyError(f'List operator "{segments[-1].value}" must be at the end of {expr!r}')
            if expr[pos] == '.':
                pos += 1
                if pos >= length or expr[pos] in ('.', '['):
                    raise ConfigKeyError(f'Expected identifier after "." in {expr!r} at offset {pos}')
                match = _IDENTIFIER_RE.match(expr, pos)
                if match is None:
                    raise ConfigKeyError(f'Invalid identifier in {expr!r} at offset {pos}')
                segments.append(match.group(0))
                pos = match.end()
                continue
            if expr[pos] == '[':
                segment, pos = _parse_bracket(expr, pos, allow_list_write_ops=allow_list_write_ops)
                segments.append(segment)
                continue
            raise ConfigKeyError(f'Unexpected character {expr[pos]!r} in {expr!r} at offset {pos}')

        if expr[pos] == '[':
            segment, pos = _parse_bracket(expr, pos, allow_list_write_ops=allow_list_write_ops)
            if isinstance(segment, ListWriteOp):
                raise ConfigKeyError(f'List operator "{segment.value}" requires a target key in {expr!r}')
            segments.append(segment)
            continue

        match = _IDENTIFIER_RE.match(expr, pos)
        if match is None:
            raise ConfigKeyError(f'Invalid key {expr!r} at offset {pos}')
        segments.append(match.group(0))
        pos = match.end()

    return tuple(segments)


def format_config_key(path: Sequence[AnyKeySegment]) -> str:
    '''Format `path` back into a canonical Python/JSON-style configuration key string.'''
    parts: list[str] = []
    for segment in path:
        if isinstance(segment, ListWriteOp):
            parts.append(segment.value)
        elif isinstance(segment, int):
            parts.append(f'[{segment}]')
        elif _IDENTIFIER_RE.fullmatch(segment):
            parts.append(f'.{segment}' if parts else segment)
        else:
            parts.append(f'[{json.dumps(segment)}]')
    return ''.join(parts)


def _unwrap_annotation(annotation: object) -> object:
    '''Strip type aliases, `Annotated` metadata, and `None` from `annotation`.'''
    while True:
        if isinstance(annotation, TypeAliasType):
            annotation = annotation.__value__
            continue
        origin = get_origin(annotation)
        if origin is Annotated:
            annotation = get_args(annotation)[0]
        elif origin is Union or origin is types.UnionType:
            rest = tuple(x for x in get_args(annotation) if x is not type(None))
            if len(rest) != 1:
                return Union[rest]  # noqa: UP007
            annotation = rest[0]
        else:
            return annotation


def _sequence_item_annotation(annotation: object) -> tuple[bool, object]:
    '''Return `(is_sequence, item_annotation)` for `annotation` after unwrapping.'''
    unwrapped = _unwrap_annotation(annotation)
    if unwrapped in (list, tuple, Sequence):
        return True, object
    origin = get_origin(unwrapped)
    if origin in (list, Sequence):
        return True, get_args(unwrapped)[0]
    if origin is tuple:
        args = get_args(unwrapped)
        if len(args) == 2 and args[1] is Ellipsis:
            return True, args[0]
        return True, object
    return False, object


def _mapping_value_annotation(annotation: object) -> tuple[bool, object]:
    '''Return `(is_mapping, value_annotation)` for `annotation` after unwrapping.'''
    unwrapped = _unwrap_annotation(annotation)
    if unwrapped in (dict, frozendict, Mapping):
        return True, object
    origin = get_origin(unwrapped)
    if origin in (dict, frozendict, Mapping):
        return True, get_args(unwrapped)[1]
    return False, object


def _match_model_field(model: type[BaseModel], segment: str) -> tuple[str, object] | None:
    '''Find a field on `model` matching `segment` by field name, alias, or underscored alias.'''
    for name, info in model.model_fields.items():
        alias = info.alias
        underscored_alias = None if alias is None else alias.replace('-', '_')
        if segment in (name, alias, underscored_alias):
            return (alias or name, info.annotation)
    return None


def canonicalize_config_key(
    path: Sequence[AnyKeySegment],
    model: type[BaseModel] | None = None,
) -> WriteKeyPath:
    '''Normalize model field names and aliases in `path` to their canonical configuration file keys.

    Both underscored Python attribute names (`rom_info`, `max_disk_usage`) and hyphenated aliases (`rom-info`,
    `max-disk-usage`) are accepted on `Config` and its nested `BaseModel` sections, normalizing to the serialized
    configuration key (`rom-info`, `max-disk-usage`).
    Raises `ConfigKeyError` if a segment addresses an unknown field on a `BaseModel`, indexes a non-sequence model
    field with an integer or list operator, or traverses through a scalar model field.
    '''
    current: object = Config if model is None else model
    normalized: list[AnyKeySegment] = []

    for index, segment in enumerate(path):
        prefix = format_config_key(normalized)
        unwrapped = _unwrap_annotation(current)

        if isinstance(unwrapped, type) and issubclass(unwrapped, BaseModel):
            if not isinstance(segment, str):
                target = prefix or unwrapped.__name__
                raise ConfigKeyError(f'{target} is a mapping section and cannot be indexed with {segment!r}')

            matched = _match_model_field(unwrapped, segment)
            if matched is None:
                where = f' in {prefix}' if prefix else ''
                raise ConfigKeyError(f'Unknown configuration key {segment!r}{where}')

            canonical_key, current = matched
            normalized.append(canonical_key)
            continue

        is_seq, item_type = _sequence_item_annotation(unwrapped)
        if is_seq:
            if isinstance(segment, str):
                raise ConfigKeyError(f'{prefix} is a list and must be indexed with an integer, not {segment!r}')
            normalized.append(segment)
            current = item_type
            continue

        is_map, value_type = _mapping_value_annotation(unwrapped)
        if is_map or unwrapped in (object, Any):
            if isinstance(segment, (int, ListWriteOp)) and is_map:
                raise ConfigKeyError(f'{prefix} is a mapping and cannot be indexed with {segment!r}')
            normalized.append(segment)
            current = value_type if is_map else object
            continue

        # Unions such as `PluginModuleSettings` (`bool | None | frozendict[str, PluginSettings]`) allow mapping access.
        origin = get_origin(unwrapped)
        if origin is Union or origin is types.UnionType:
            union_maps = [
                _mapping_value_annotation(branch)
                for branch in get_args(unwrapped)
            ]
            union_seqs = [
                _sequence_item_annotation(branch)
                for branch in get_args(unwrapped)
            ]
            if isinstance(segment, str) and any(flag for flag, _ in union_maps):
                normalized.append(segment)
                current = next(val for flag, val in union_maps if flag)
                continue
            if isinstance(segment, (int, ListWriteOp)) and any(flag for flag, _ in union_seqs):
                normalized.append(segment)
                current = next(val for flag, val in union_seqs if flag)
                continue

        failing = format_config_key((*normalized, *path[index:index + 1]))
        raise ConfigKeyError(f'{prefix} is a scalar option and cannot be indexed as {failing}')

    return tuple(normalized)


def resolve_config_key(document: Mapping[str, object], path: Sequence[KeySegment]) -> object:
    '''Return the value at canonical `path` in `document`, or raise `ConfigKeyError` if any segment is missing.'''
    node: object = document
    traversed: list[KeySegment] = []

    for segment in path:
        here = format_config_key(traversed) or 'configuration'
        traversed.append(segment)
        at = format_config_key(traversed)

        if isinstance(segment, str):
            if not isinstance(node, Mapping):
                raise ConfigKeyError(f'{here} is not a mapping (cannot read {at})')
            if segment not in node:
                if traversed[:-1] == ['plugins'] and any(k.startswith(f'{segment}.') for k in node if isinstance(k, str)):
                    raise ConfigKeyError(
                        f'Key {at} is not set; quote dotted plugin module names in brackets, such as plugins["{segment}..."]',
                    )
                raise ConfigKeyError(f'Key {at} is not set')
            node = node[segment]
        else:
            if isinstance(node, (str, bytes, bytearray)) or not isinstance(node, Sequence):
                raise ConfigKeyError(f'{here} is not a list (cannot read {at})')
            size = len(node)
            try:
                node = node[segment]
            except IndexError as e:
                raise ConfigKeyError(f'List index {segment} out of range for {here} (length {size})') from e

    return node


__all__: Final = (
    'AnyKeySegment',
    'ConfigKeyError',
    'KeyPath',
    'KeySegment',
    'ListWriteOp',
    'WriteKeyPath',
    'canonicalize_config_key',
    'format_config_key',
    'parse_config_key',
    'resolve_config_key',
)
