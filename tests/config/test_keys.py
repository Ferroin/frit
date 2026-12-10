# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for configuration key path parsing, canonicalization, formatting, and lookup.'''

from typing import TYPE_CHECKING, Annotated
lazy import collections.abc

import pytest

from pydantic import BaseModel, Field

from frit.config import ConfigKeyError, ListWriteOp, canonicalize_config_key, format_config_key, parse_config_key, resolve_config_key

if TYPE_CHECKING:
    from frit.config import AnyKeySegment

type _AliasedSeq = Annotated[list[str] | None, 'meta']
type _UntypedList = list
type _UntypedTuple = tuple
type _UntypedDict = dict
type _FixedTuple = tuple[int, str]
type _UnionSeq = bool | tuple[str, ...]
type _UnionScalar = int | str


class _ExtraModel(BaseModel):
    '''Auxiliary model exercising annotation forms not present on `Config`.'''

    seq: _AliasedSeq = Field(default=None)
    untyped_list: _UntypedList = Field(default_factory=list)
    untyped_tuple: _UntypedTuple = ()
    untyped_dict: _UntypedDict = Field(default_factory=dict)
    fixed_tuple: _FixedTuple = (1, 'a')
    union_seq: _UnionSeq = False
    union_scalar: _UnionScalar = 1
    plain_map: collections.abc.Mapping[str, int] = Field(default_factory=dict)


@pytest.mark.parametrize(('expr', 'allow_write', 'expected'), (
    ('version', False, ('version',)),
    ('cache.rom-info.disk-entries', False, ('cache', 'rom-info', 'disk-entries')),
    ('cache.rom_info.disk_entries', False, ('cache', 'rom_info', 'disk_entries')),
    ('["cache"]["rom-info"]["disk-entries"]', False, ('cache', 'rom-info', 'disk-entries')),
    ("['cache']['rom-info']", False, ('cache', 'rom-info')),
    ('plugins["frit.core.formats"].nintendo_wii.rvz_compression', False, ('plugins', 'frit.core.formats', 'nintendo_wii', 'rvz_compression')),
    (r'plugins["a\"b\\c"].opt', False, ('plugins', 'a"b\\c', 'opt')),
    (r"plugins['a\'b'].opt", False, ('plugins', "a'b", 'opt')),
    ('hashes[0]', False, ('hashes', 0)),
    ('hashes[-1]', False, ('hashes', -1)),
    ('[0]', False, (0,)),
    ('hashes[]', True, ('hashes', ListWriteOp.APPEND)),
    ('hashes[+]', True, ('hashes', ListWriteOp.EXTEND)),
    ('exclude-formats.rom[]', True, ('exclude-formats', 'rom', ListWriteOp.APPEND)),
    ('plugins["frit.core.dat.databases"].redump.systems[+]', True, ('plugins', 'frit.core.dat.databases', 'redump', 'systems', ListWriteOp.EXTEND)),
))
def test_parse_config_key_valid(expr: str, allow_write: bool, expected: tuple[AnyKeySegment, ...]) -> None:
    '''Valid Python/JSON-style key paths MUST parse into their sequence of segments.'''
    assert parse_config_key(expr, allow_list_write_ops=allow_write) == expected


@pytest.mark.parametrize(('expr', 'allow_write', 'match'), (
    ('', False, 'must not be empty'),
    ('.cache', False, 'Invalid key'),
    ('-bad', False, 'Invalid key'),
    ('cache.', False, 'Expected identifier after "."'),
    ('cache..path', False, 'Expected identifier after "."'),
    ('cache.[0]', False, 'Expected identifier after "."'),
    ('cache.0bad', False, 'Invalid identifier'),
    ('cache$path', False, 'Unexpected character'),
    ('hashes[', False, 'Unterminated "\\["'),
    ('hashes[0', False, 'Unterminated "\\["'),
    ('hashes[01]', False, 'Invalid bracket index'),
    ('hashes[abc]', False, 'Invalid bracket index'),
    ('hashes[+1]', False, 'Invalid bracket index'),
    ('plugins["unterminated]', False, 'Unterminated quoted key'),
    ('plugins["bad\\"]', False, 'Unterminated quoted key'),
    (r'plugins["\x00"]', False, 'Invalid quoted key'),
    (r"plugins['\x0']", False, 'Invalid quoted key'),
    ('plugins["mod"extra]', False, 'Expected "\\]" after quoted key'),
    ('plugins["mod"', False, 'Expected "\\]" after quoted key'),
    ('hashes[]', False, 'List append operator "\\[\\]" is not allowed'),
    ('hashes[+]', False, 'List extend operator "\\[\\+\\]" is not allowed'),
    ('[]', True, 'requires a target key'),
    ('[+]', True, 'requires a target key'),
    ('hashes[].extra', True, 'must be at the end'),
    ('hashes[+][0]', True, 'must be at the end'),
))
def test_parse_config_key_invalid(expr: str, allow_write: bool, match: str) -> None:
    '''Malformed key paths and disallowed write operators MUST raise ConfigKeyError.'''
    error = ConfigKeyError('probe', reason='custom reason')
    assert error.reason == 'custom reason'
    with pytest.raises(ConfigKeyError, match=match):
        parse_config_key(expr, allow_list_write_ops=allow_write)


@pytest.mark.parametrize(('path', 'expected'), (
    (('version',), 'version'),
    (('cache', 'rom-info', 'disk-entries'), 'cache.rom-info.disk-entries'),
    (('plugins', 'frit.core.formats', 'nintendo_wii'), 'plugins["frit.core.formats"].nintendo_wii'),
    (('a.b', 'c'), '["a.b"].c'),
    (('hashes', 0), 'hashes[0]'),
    (('hashes', -2), 'hashes[-2]'),
    (('hashes', ListWriteOp.APPEND), 'hashes[]'),
    (('hashes', ListWriteOp.EXTEND), 'hashes[+]'),
))
def test_format_config_key(path: tuple[AnyKeySegment, ...], expected: str) -> None:
    '''Canonical key paths MUST format cleanly back into Python/JSON-style expressions.'''
    assert format_config_key(path) == expected


@pytest.mark.parametrize(('raw', 'canonical'), (
    (('cache', 'rom_info', 'disk_entries'), ('cache', 'rom-info', 'disk-entries')),
    (('cache', 'rom-info', 'disk-entries'), ('cache', 'rom-info', 'disk-entries')),
    (('exclude_formats', 'rom', 0), ('exclude-formats', 'rom', 0)),
    (('exclude-formats', 'rom', ListWriteOp.APPEND), ('exclude-formats', 'rom', ListWriteOp.APPEND)),
    (('mcp', 'submission_cache', 'max_disk_usage'), ('mcp', 'submission-cache', 'max-disk-usage')),
    (('mcp', 'submission_cache', 'disk_usage'), ('mcp', 'submission-cache', 'max-disk-usage')),
    (('verify_container_hashes',), ('verify-container-hashes',)),
    (('temp_files', 'compression_level'), ('temp-files', 'compression-level')),
    (('limits', 'max_expanded_size'), ('limits', 'max-expanded-size')),
    (('limits', 'patch', 'max_patch_size'), ('limits', 'patch', 'max-patch-size')),
    (
        ('plugins', 'frit.core.formats', 'nintendo_wii', 'priorities', 'nintendo-wii-iso'),
        ('plugins', 'frit.core.formats', 'nintendo_wii', 'priorities', 'nintendo-wii-iso'),
    ),
    (
        ('plugins', 'frit.core.dat.databases', 'redump', 'systems', ListWriteOp.EXTEND),
        ('plugins', 'frit.core.dat.databases', 'redump', 'systems', ListWriteOp.EXTEND),
    ),
))
def test_canonicalize_config_key_valid(raw: tuple[AnyKeySegment, ...], canonical: tuple[AnyKeySegment, ...]) -> None:
    '''Underscored Python field names and hyphenated aliases MUST canonicalize to config-file keys.'''
    assert canonicalize_config_key(raw) == canonical


def test_canonicalize_extra_annotations() -> None:
    '''Sequence, tuple, untyped collection, and union-sequence annotations MUST canonicalize accurately.'''
    assert canonicalize_config_key(('seq', 0), _ExtraModel) == ('seq', 0)
    assert canonicalize_config_key(('untyped_list', 0, 'nested'), _ExtraModel) == ('untyped_list', 0, 'nested')
    assert canonicalize_config_key(('untyped_tuple', 0), _ExtraModel) == ('untyped_tuple', 0)
    assert canonicalize_config_key(('untyped_dict', 'k', 0), _ExtraModel) == ('untyped_dict', 'k', 0)
    assert canonicalize_config_key(('fixed_tuple', 1), _ExtraModel) == ('fixed_tuple', 1)
    assert canonicalize_config_key(('union_seq', ListWriteOp.APPEND), _ExtraModel) == ('union_seq', ListWriteOp.APPEND)

    with pytest.raises(ConfigKeyError, match='plain_map is a mapping'):
        canonicalize_config_key(('plain_map', 0), _ExtraModel)

    with pytest.raises(ConfigKeyError, match='union_seq is a scalar option'):
        canonicalize_config_key(('union_seq', 'bad'), _ExtraModel)

    with pytest.raises(ConfigKeyError, match='union_scalar is a scalar option'):
        canonicalize_config_key(('union_scalar', 'bad'), _ExtraModel)


@pytest.mark.parametrize(('raw', 'match'), (
    ((0,), 'Config is a mapping section'),
    (('cache', 0), 'cache is a mapping section'),
    (('bogus',), "Unknown configuration key 'bogus'$"),
    (('cache', 'bogus'), "Unknown configuration key 'bogus' in cache"),
    (('hashes', 'first'), 'hashes is a list and must be indexed with an integer'),
    (('plugins', 0), 'plugins is a mapping and cannot be indexed with 0'),
    (('plugins', ListWriteOp.APPEND), 'plugins is a mapping'),
    (('version', 'sub'), 'version is a scalar option'),
    (('dats', 0), 'dats is a scalar option'),
    (('hashes', 0, 'sub'), r'hashes\[0\] is a scalar option'),
    (('plugins', 'mod', 0), r'plugins\.mod is a scalar option'),
))
def test_canonicalize_config_key_invalid(raw: tuple[AnyKeySegment, ...], match: str) -> None:
    '''Invalid field lookups and incompatible segment kinds MUST raise ConfigKeyError.'''
    with pytest.raises(ConfigKeyError, match=match):
        canonicalize_config_key(raw)


def test_resolve_config_key() -> None:
    '''Values MUST be looked up across nested dicts and sequences, reporting clear errors when absent.'''
    doc: dict[str, object] = {
        'version': 1,
        'dats': None,
        'hashes': ['crc32', 'sha1'],
        'cache': {'rom-info': {'disk-entries': 5000}},
        'plugins': {'frit.core.formats': {'nintendo_wii': {'rvz_compression': 'zstd'}}},
    }
    assert resolve_config_key(doc, ('version',)) == 1
    assert resolve_config_key(doc, ('dats',)) is None
    assert resolve_config_key(doc, ('hashes', 0)) == 'crc32'
    assert resolve_config_key(doc, ('hashes', -1)) == 'sha1'
    assert resolve_config_key(doc, ('cache', 'rom-info', 'disk-entries')) == 5000
    assert resolve_config_key(doc, ('plugins', 'frit.core.formats', 'nintendo_wii', 'rvz_compression')) == 'zstd'

    with pytest.raises(ConfigKeyError, match='Key logging is not set'):
        resolve_config_key(doc, ('logging', 'level'))

    with pytest.raises(ConfigKeyError, match='quote dotted plugin module names in brackets'):
        resolve_config_key(doc, ('plugins', 'frit', 'core', 'formats'))

    with pytest.raises(ConfigKeyError, match='Key plugins.other is not set'):
        resolve_config_key(doc, ('plugins', 'other'))

    with pytest.raises(ConfigKeyError, match='version is not a mapping'):
        resolve_config_key(doc, ('version', 'sub'))

    with pytest.raises(ConfigKeyError, match='version is not a list'):
        resolve_config_key(doc, ('version', 0))

    with pytest.raises(ConfigKeyError, match=r'hashes\[0\] is not a list'):
        resolve_config_key(doc, ('hashes', 0, 0))

    with pytest.raises(ConfigKeyError, match='List index 5 out of range for hashes'):
        resolve_config_key(doc, ('hashes', 5))
