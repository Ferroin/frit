# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tests for shared frontend configuration querying, redaction, value parsing, and atomic editing.'''

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from types import SimpleNamespace
from typing import TYPE_CHECKING, Annotated
lazy import json
lazy import stat
lazy import tomllib
lazy import typing

lazy from pathlib import Path

import pytest
lazy import yaml

from frit.config import Config, ConfigError, ConfigKeyError, ListWriteOp, load_config_file
from frit.frontend._common import config as common_config
from frit.frontend._common.config import (
    UNSET,
    ValueKind,
    _classify_annotation,
    _json_compatible,
    _same_toml_config,
    _toml_plugin_settings,
    apply_key_change,
    edit_config_file,
    inspect_target_schema,
    load_raw_config_file,
    parse_cli_value_candidates,
    prepare_toml_document,
    query_config_value,
    redact_plugin_options,
    serialize_config,
    set_config_key,
    target_config_path,
)
lazy from tests.helpers import require_permissions, require_symlinks

if TYPE_CHECKING:
    from typing import Any, Self


class _SampleEnum(Enum):
    ALPHA = 'alpha'


type _AnnotatedInt = Annotated[int | None, 'meta']


@dataclass(frozen=True, kw_only=True, slots=True)
class _PluginConfig:
    option: int = 1
    secret_key: str | None = field(default=None, repr=False)
    items: tuple[str, ...] = field(default_factory=lambda: ('x',))
    nullable_items: list[int] | None = None
    required_val: str
    derived: int = field(init=False, default=99)

    def __post_init__(self: Self) -> None:
        if self.option < 0:
            raise ValueError('negative option')


def test_target_config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''target_config_path MUST prefer explicit path, then discovered file, then config.yaml.'''
    explicit = tmp_path / 'explicit.toml'
    assert target_config_path(explicit) == explicit

    monkeypatch.setattr(common_config, 'config_dir', lambda: tmp_path)
    monkeypatch.setattr(common_config, 'find_config_file', lambda: None)
    assert target_config_path() == tmp_path / 'config.yaml'

    discovered = tmp_path / 'config.json'
    monkeypatch.setattr(common_config, 'find_config_file', lambda: discovered)
    assert target_config_path() == discovered


def test_serialize_and_load_raw(tmp_path: Path) -> None:
    '''Raw config loading and serialization MUST handle YAML, TOML, JSON, empty YAML, and invalid inputs.'''
    assert serialize_config({'version': 1}, 'json') == '{\n  "version": 1\n}\n'
    assert serialize_config({'version': 1}, '.toml') == 'version = 1\n'
    assert serialize_config({'version': 1}, 'yaml', explicit_yaml_start=True).startswith('---\n')

    with pytest.raises(ConfigError, match='Unsupported configuration format: ini'):
        serialize_config({'version': 1}, 'ini')

    bad_ext = tmp_path / 'config.ini'
    bad_ext.write_text('version = 1\n')
    with pytest.raises(ConfigError, match='unsupported configuration file extension'):
        load_raw_config_file(bad_ext)

    empty_yaml = tmp_path / 'empty.yaml'
    empty_yaml.write_text('')
    assert load_raw_config_file(empty_yaml) == {'version': 1}

    bad_yaml = tmp_path / 'bad.yaml'
    bad_yaml.write_text('- 1\n- 2\n')
    with pytest.raises(ConfigError, match='configuration must be a mapping'):
        load_raw_config_file(bad_yaml)

    syntax_err = tmp_path / 'syntax.json'
    syntax_err.write_text('{bad')
    with pytest.raises(ConfigError):
        load_raw_config_file(syntax_err)

    json_file = tmp_path / 'ok.json'
    json_file.write_text('{"version": 1, "dats": "roms"}')
    assert load_raw_config_file(json_file) == {'version': 1, 'dats': 'roms'}

    toml_file = tmp_path / 'ok.toml'
    toml_file.write_text('version = 1\n')
    assert load_raw_config_file(toml_file) == {'version': 1}


def test_redact_and_json_compatible(tmp_path: Path) -> None:
    '''Plugin option dicts MUST collapse to True when redacted, and Python types MUST convert cleanly.'''
    doc = {
        'version': 1,
        'plugins': {
            'mod.a': {'p1': {'api_key': 'secret'}, 'p2': False, 'p3': True},  # pragma: allowlist secret
            'mod.b': False,
        },
    }
    assert redact_plugin_options(doc) == {
        'version': 1,
        'plugins': {
            'mod.a': {'p1': True, 'p2': False, 'p3': True},
            'mod.b': False,
        },
    }
    assert redact_plugin_options({'version': 1}) == {'version': 1}
    assert _json_compatible({'e': _SampleEnum.ALPHA, 'p': tmp_path, 't': (_SampleEnum.ALPHA,)}) == {
        'e': 'ALPHA',
        'p': str(tmp_path),
        't': ['ALPHA'],
    }


def test_classify_and_inspect_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Schema introspection MUST cover model fields, list items, and plugin configuration dataclasses.'''
    assert _classify_annotation(_AnnotatedInt)[0:2] == (ValueKind.VALUE, True)
    assert _classify_annotation(int | str)[0:2] == (ValueKind.VALUE, False)
    assert _classify_annotation(list)[0] is ValueKind.LIST
    assert _classify_annotation(list[int])[0] is ValueKind.LIST
    assert _classify_annotation(tuple[int, str])[0] is ValueKind.LIST
    assert _classify_annotation(dict)[0] is ValueKind.MAPPING

    assert inspect_target_schema(('cache',)).kind is ValueKind.SECTION
    assert inspect_target_schema(('logging', 'level')).kind is ValueKind.CHOICE
    assert inspect_target_schema(('cli', 'autopatch')).kind is ValueKind.BOOL
    assert inspect_target_schema(('hashes',)).kind is ValueKind.LIST
    assert inspect_target_schema(('hashes', 0)).default == 'crc32'
    assert inspect_target_schema(('hashes', 99)).default is UNSET
    assert inspect_target_schema(('exclude-formats', 'rom', 0)).default is UNSET
    assert inspect_target_schema(('plugins', 'unknown.mod')).kind is ValueKind.VALUE

    fake_plugins = {
        'p': SimpleNamespace(config=_PluginConfig),
        'none_cfg': SimpleNamespace(config=None),
    }
    monkeypatch.setattr(common_config, 'describe_module', lambda _m: SimpleNamespace(plugins=fake_plugins))

    secret_schema = inspect_target_schema(('plugins', 'm', 'p', 'secret_key'))
    assert secret_schema.secret
    assert secret_schema.nullable

    req_schema = inspect_target_schema(('plugins', 'm', 'p', 'required_val'))
    assert req_schema.default is UNSET
    assert req_schema.kind is ValueKind.TEXT

    items_schema = inspect_target_schema(('plugins', 'm', 'p', 'items'))
    assert items_schema.default == ['x']
    assert inspect_target_schema(('plugins', 'm', 'p', 'items', 0)).kind is ValueKind.TEXT
    assert inspect_target_schema(('plugins', 'm', 'p', 'option', 'deep')).kind is ValueKind.VALUE
    assert inspect_target_schema(('plugins', 'm', 'none_cfg', 'x')).kind is ValueKind.VALUE
    assert inspect_target_schema(('plugins', 'm', 'p', 'unknown_opt')).kind is ValueKind.VALUE

    def broken_hints(_cls: object) -> dict[str, object]:
        raise NameError('broken')

    monkeypatch.setattr(typing, 'get_type_hints', broken_hints)
    assert inspect_target_schema(('plugins', 'm', 'p', 'option')).default == 1


def test_inspect_non_list_default_index(monkeypatch: pytest.MonkeyPatch) -> None:
    '''Indexing a list field whose default dump is unexpectedly non-sequence or nested MUST fall back cleanly.'''
    orig_dump = Config.model_dump

    def fake_dump(self: Config, **kwargs: Any) -> dict[str, Any]:
        data = orig_dump(self, **kwargs)
        data['hashes'] = 'not-a-list'
        return data

    monkeypatch.setattr(Config, 'model_dump', fake_dump)
    assert inspect_target_schema(('hashes', 0)).default is UNSET
    assert inspect_target_schema(('hashes', 0, 'sub')).kind is ValueKind.VALUE


def test_query_config_value(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''query_config_value MUST support effective, file, and default sources with optional plugin redaction.'''
    fake_plugins = {'p': SimpleNamespace(config=_PluginConfig), 'q': SimpleNamespace(config=None)}
    monkeypatch.setattr(common_config, 'describe_module', lambda _m: SimpleNamespace(plugins=fake_plugins))

    cfg_path = tmp_path / 'config.yaml'
    cfg_path.write_text(
        'version: 1\nlogging:\n  level: INFO\nplugins:\n  m:\n    p:\n      option: 5\n      required_val: ok\n',
    )
    loaded = Config.model_validate({
        'version': 1,
        'logging': {'level': 'DEBUG'},
        'plugins': {'m': {'p': {'option': 5, 'required_val': 'ok'}}},
    })

    assert query_config_value('logging.level', source='effective', effective_config=loaded) == 'DEBUG'
    assert query_config_value('logging.level', source='effective') is None
    assert query_config_value('logging.level', source='file', config_file=cfg_path) == 'INFO'
    assert query_config_value('logging.level', source='default') is None
    assert query_config_value('dats', source='default') is None

    assert query_config_value('plugins["m"].p.option', source='default') == 1
    assert query_config_value('plugins["m"].p', source='effective', effective_config=loaded, redact_plugins=True) is True
    assert query_config_value('plugins', source='file', config_file=cfg_path, redact_plugins=True) == {'m': {'p': True}}

    with pytest.raises(ConfigKeyError, match='Plugin option values are omitted'):
        query_config_value('plugins["m"].p.option', source='effective', effective_config=loaded, redact_plugins=True)

    with pytest.raises(ConfigKeyError, match='Key plugins.m is not set'):
        query_config_value('plugins["m"].q', source='default')

    with pytest.raises(ConfigError, match='No configuration file found at'):
        query_config_value('version', source='file', config_file=tmp_path / 'missing.yaml')

    monkeypatch.setattr(common_config, 'find_config_file', lambda: None)
    with pytest.raises(ConfigError, match='No configuration file found in the user configuration directory'):
        query_config_value('version', source='file')


@pytest.mark.parametrize(('path', 'text', 'expected'), (
    (('cli', 'autopatch'), 'yes', (True,)),
    (('cli', 'autopatch'), 'no', (False,)),
    (('cli', 'autopatch'), '1', ('1',)),
    (('cli', 'autopatch'), '[bad', ('[bad',)),
    (('logging', 'level'), 'info', ('INFO',)),
    (('logging', 'level'), '"info"', ('INFO',)),
    (('logging', 'level'), '"bogus"', ('"bogus"',)),
    (('logging', 'level'), '[bad', ('[bad',)),
    (('dats',), 'null', (None, 'null')),
    (('dats',), 'relative/path', ('relative/path',)),
    (('dats',), '"quoted/path"', ('quoted/path',)),
    (('dats',), '"bad\\escape"', ('"bad\\escape"',)),
    (('dats',), '"123', ('"123',)),
    (('limits', 'max-expanded-size'), 'null', (None,)),
    (('limits', 'max-expanded-size'), '64', (64, '64')),
    (('limits', 'max-expanded-size'), '64MiB', ('64MiB',)),
    (('limits', 'max-expanded-size'), '[bad', ('[bad',)),
    (('hashes',), 'crc32, sha1', (['crc32', 'sha1'],)),
    (('hashes',), '["crc32", "sha1"]', (['crc32', 'sha1'],)),
    (('hashes',), '[bad', ()),
    (('hashes',), '[1', ()),
    (('hashes', ListWriteOp.APPEND), 'blake3', ('blake3',)),
    (('hashes', ListWriteOp.EXTEND), 'blake3, xxh3_64', (['blake3', 'xxh3_64'],)),
    (('cache',), '{path: /tmp/c}', ({'path': '/tmp/c'},)),
    (('cache',), 'plain_string', ()),
    (('cache',), '[bad', ()),
))
def test_parse_cli_value_candidates(path: tuple[Any, ...], text: str, expected: tuple[object, ...]) -> None:
    '''CLI candidate parsing MUST respect target value kinds, list operators, and JSON/YAML literals.'''
    assert parse_cli_value_candidates(path, text) == expected


def test_parse_cli_non_str_json_in_quotes() -> None:
    '''A string starting and ending with quotes that parses as non-str JSON MUST stay literal.'''
    text = '"a", "b"'
    # json.loads fails on '"a", "b"', exercising ValueError fallback.
    assert parse_cli_value_candidates(('dats',), text) == (text,)


def test_apply_key_change_and_list_ops(monkeypatch: pytest.MonkeyPatch) -> None:
    '''apply_key_change MUST support setting, list indexing, list append/extend with defaults, and unset pruning.'''
    fake_plugins = {'p': SimpleNamespace(config=_PluginConfig)}
    monkeypatch.setattr(common_config, 'describe_module', lambda _m: SimpleNamespace(plugins=fake_plugins))

    base = {'version': 1}
    # Appending to unset `hashes` starts from DEFAULT_HASHES.
    with_blake3 = apply_key_change(base, ('hashes', ListWriteOp.APPEND), value='blake3')
    assert with_blake3['hashes'] == ['crc32', 'md5', 'sha1', 'sha256', 'ra_hash', 'lr_crc', 'libretro_derived_id', 'blake3']

    # Extending an already-present list appends the new items.
    extended = apply_key_change(with_blake3, ('hashes', ListWriteOp.EXTEND), value=['xxh3_64', 'xxh3_128'])
    assert extended['hashes'][-2:] == ['xxh3_64', 'xxh3_128']

    # Extending a nullable plugin list whose default is None starts from [].
    plugin_list = apply_key_change(base, ('plugins', 'm', 'p', 'nullable_items', ListWriteOp.APPEND), value=4)
    assert plugin_list['plugins'] == {'m': {'p': {'nullable_items': [4]}}}

    # Setting and unsetting a list item by index.
    replaced = apply_key_change({'version': 1, 'hashes': ['crc32', 'sha1']}, ('hashes', 1), value='md5')
    assert replaced['hashes'] == ['crc32', 'md5']
    popped = apply_key_change(replaced, ('hashes', -1), unset=True)
    assert popped['hashes'] == ['crc32']

    # Nested list traversal when modifying an element inside a list of dicts or extending via list indices.
    nested_list_doc = {'version': 1, 'plugins': {'m': {'p': {'matrix': [{'k': 1, 'sub': [10]}]}}}}
    assert common_config._raw_lookup(nested_list_doc, ('plugins', 'm', 'p', 'matrix', 0, 'sub')) == [10]
    assert common_config._raw_lookup(nested_list_doc, ('plugins', 'm', 'p', 'matrix', 9)) is UNSET
    assert common_config._raw_lookup({'version': 1, 'plugins': {'m': True}}, ('plugins', 'm', 0)) is UNSET
    assert apply_key_change(nested_list_doc, ('plugins', 'm', 'p', 'matrix', 0, 'k'), value=2) == {
        'version': 1,
        'plugins': {'m': {'p': {'matrix': [{'k': 2, 'sub': [10]}]}}},
    }
    assert apply_key_change(nested_list_doc, ('plugins', 'm', 'p', 'matrix', 0, 'k'), unset=True) == {
        'version': 1,
        'plugins': {'m': {'p': {'matrix': [{'sub': [10]}]}}},
    }

    # Unsetting prunes empty intermediate dicts and ignores already-unset paths.
    nested = {'version': 1, 'cache': {'rom': {'max-size': 50}}, 'logging': {'level': 'INFO'}}
    assert apply_key_change(nested, ('cache', 'rom', 'max-size'), unset=True) == {
        'version': 1,
        'logging': {'level': 'INFO'},
    }
    assert apply_key_change(nested, ('cache', 'missing', 'key'), unset=True) == nested
    assert apply_key_change(nested, ('logging', 'missing'), unset=True) == nested
    assert apply_key_change({'version': 1, 'plugins': {'m': True}}, ('plugins', 'm', 0, 'x'), unset=True) == {
        'version': 1,
        'plugins': {'m': True},
    }


def test_field_name_spellings(tmp_path: Path) -> None:
    '''Keys spelled with the field names the model accepts MUST be read, changed, and removed in place.'''
    path = tmp_path / 'config.yaml'
    path.write_text('version: 1\ntemp-files:\n  compression_level: 3\nmcp:\n  disabled_tools: [rom_info]\n')
    assert query_config_value('temp-files.compression-level', source='file', config_file=path) == 3
    assert query_config_value('mcp.disabled_tools[0]', source='file', config_file=path) == 'rom_info'

    set_config_key(path, 'temp-files.compression-level', value=5)
    set_config_key(path, 'mcp.disabled-tools[]', value='rom_verify')
    assert load_raw_config_file(path) == {
        'version': 1, 'temp-files': {'compression_level': 5}, 'mcp': {'disabled_tools': ['rom_info', 'rom_verify']},
    }

    # Unsetting MUST remove every spelling, so that no other one takes effect instead.
    path.write_text('version: 1\ntemp-files:\n  compression_level: 3\n  compression-level: 4\n')
    assert query_config_value('temp-files.compression_level', source='file', config_file=path) == 4
    set_config_key(path, 'temp-files.compression-level', value=6)
    assert load_config_file(path).temp_files.compression_level == 6
    set_config_key(path, 'temp-files.compression-level', unset=True)
    assert load_raw_config_file(path) == {'version': 1}

    # Sections that do not accept field names are left to validation.
    assert apply_key_change({'version': 1, 'temp_files': {}}, ('temp-files', 'compression-level'), value=1) == {
        'version': 1, 'temp_files': {}, 'temp-files': {'compression-level': 1},
    }


def test_apply_key_change_enabled_plugin_selectors() -> None:
    '''Options MUST be settable within modules and plugins enabled with `true`, but not within disabled ones.'''
    option = ('plugins', 'm', 'p', 'opt')
    expected = {'version': 1, 'plugins': {'m': {'p': {'opt': 1}}}}
    assert apply_key_change({'version': 1, 'plugins': {'m': {'p': True}}}, option, value=1) == expected
    assert apply_key_change({'version': 1, 'plugins': {'m': True}}, option, value=1) == expected
    assert apply_key_change({'version': 1, 'plugins': {'m': {'p': True}}}, (*option, ListWriteOp.APPEND), value=1) == {
        'version': 1, 'plugins': {'m': {'p': {'opt': [1]}}},
    }
    for disabled in (False, None):
        with pytest.raises(ConfigKeyError, match=r'plugins\.m\.p is not a mapping'):
            apply_key_change({'version': 1, 'plugins': {'m': {'p': disabled}}}, option, value=1)
    # Other values of true are not selectors.
    with pytest.raises(ConfigKeyError, match='cli is not a mapping'):
        apply_key_change({'version': 1, 'cli': True}, ('cli', 'units'), value='iec')


def test_apply_key_change_errors() -> None:
    '''Invalid mutations, out-of-range indices, and incompatible intermediate containers MUST fail cleanly.'''
    with pytest.raises(ConfigKeyError, match='Cannot unset list write operator'):
        apply_key_change({'version': 1}, ('hashes', ListWriteOp.APPEND), unset=True)

    with pytest.raises(ConfigError, match='Cannot unset required configuration key "version"'):
        apply_key_change({'version': 1}, ('version',), unset=True)

    with pytest.raises(ConfigError, match='A value is required'):
        apply_key_change({'version': 1}, ('dats',))

    with pytest.raises(ConfigKeyError, match='dats is not a list option'):
        apply_key_change({'version': 1}, ('dats', ListWriteOp.APPEND), value='x')

    with pytest.raises(ConfigKeyError, match='hashes is not a list in the configuration file'):
        apply_key_change({'version': 1, 'hashes': 'bad'}, ('hashes', ListWriteOp.APPEND), value='crc32')

    with pytest.raises(ConfigError, match=r'Value for hashes\[\+\] must be a list'):
        apply_key_change({'version': 1}, ('hashes', ListWriteOp.EXTEND), value='crc32')

    with pytest.raises(ConfigKeyError, match='List hashes is not set'):
        apply_key_change({'version': 1}, ('hashes', 0, 'x'), value=1)

    with pytest.raises(ConfigKeyError, match='plugins.m is not a mapping'):
        apply_key_change({'version': 1, 'plugins': {'m': False}}, ('plugins', 'm', 'p'), value=True)

    with pytest.raises(ConfigKeyError, match='plugins.m is not a list'):
        apply_key_change({'version': 1, 'plugins': {'m': False}}, ('plugins', 'm', 0, 'x'), value=1)

    with pytest.raises(ConfigKeyError, match=' is not a mapping'):
        apply_key_change({'version': 1, 'a': [[1]]}, ('a', 0, 'b', 'c'), value=2)

    with pytest.raises(ConfigKeyError, match=' is not a list'):
        apply_key_change({'version': 1, 'a': {'b': 1}}, ('a', 'b', 0), value=2)

    with pytest.raises(ConfigKeyError, match=' is not a mapping'):
        apply_key_change({'version': 1, 'a': [1]}, ('a', 0, 'b'), value=2)

    with pytest.raises(ConfigKeyError, match='List index 3 out of range'):
        apply_key_change({'version': 1, 'a': [{'b': 1}]}, ('a', 3, 'b'), value=2)

    with pytest.raises(ConfigKeyError, match='List index 5 out of range'):
        apply_key_change({'version': 1, 'hashes': ['crc32']}, ('hashes', 5), value='sha1')

    with pytest.raises(ConfigKeyError, match='List index 5 out of range'):
        apply_key_change({'version': 1, 'hashes': ['crc32']}, ('hashes', 5), unset=True)

    with pytest.raises(ConfigKeyError, match='List index 5 out of range'):
        apply_key_change({'version': 1, 'a': [{'b': 1}]}, ('a', 5, 'b'), unset=True)

    with pytest.raises(ConfigKeyError, match='hashes is not a list'):
        apply_key_change({'version': 1, 'hashes': 'bad'}, ('hashes', 0), unset=True)

    # List operators MUST also work on, and report missing, lists that are items of other lists.
    nested = {'version': 1, 'a': [[1], [2]]}
    assert apply_key_change(nested, ('a', 1, ListWriteOp.APPEND), value=3) == {'version': 1, 'a': [[1], [2, 3]]}
    assert apply_key_change(nested, ('a', -2, ListWriteOp.EXTEND), value=[4, 5]) == {'version': 1, 'a': [[1, 4, 5], [2]]}
    with pytest.raises(ConfigKeyError, match='List index 2 out of range for a'):
        apply_key_change(nested, ('a', 2, ListWriteOp.APPEND), value=3)

    # Non-list node encountered mid-path before an integer segment or at leaf integer segment.
    with pytest.raises(ConfigKeyError, match='a is not a list'):
        common_config._ensure_parent_container({'a': 'bad'}, ('a', 0, 0))

    with pytest.raises(ConfigKeyError, match=r'a\[0\] is not a list'):
        common_config._ensure_parent_container({'a': ['bad']}, ('a', 0, 0))

    with pytest.raises(ConfigKeyError, match='configuration is not a list'):
        common_config._ensure_parent_container({'a': 1}, (0, 'b'))


def test_toml_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''TOML preparation MUST omit equivalent nulls, convert null plugin selectors, and reject lossy nulls.'''
    fake_plugins = {'p': SimpleNamespace(config=_PluginConfig), 'q': SimpleNamespace(config=None)}
    monkeypatch.setattr(common_config, 'describe_module', lambda _m: SimpleNamespace(plugins=fake_plugins))

    assert _toml_plugin_settings(None) is None
    assert _same_toml_config({'version': 1, 'plugins': {'m': {'p': {'required_val': 'a'}}}},
                             {'version': 1, 'plugins': {'m': {'p': {'required_val': 'a', 'option': 1}}}})
    assert _same_toml_config({'version': 1, 'plugins': {'m': {'p': {'required_val': 'a'}, 'q': True}}},
                             {'version': 1, 'plugins': {'m': {'p': {'required_val': 'a', 'option': 1}, 'q': True}}})
    assert _same_toml_config({'version': 1, 'plugins': {'m': None}}, {'version': 1, 'plugins': {'m': False}})
    assert not _same_toml_config({'version': 0, 'plugins': {}}, {'version': 1, 'plugins': {}})
    assert not _same_toml_config({'version': 1, 'plugins': {'m': True}}, {'version': 1, 'plugins': {'m': {}}})
    assert not _same_toml_config({'version': 1, 'plugins': {'m': {'p': True}}}, {'version': 1, 'plugins': {'m': {'p': {}}}})
    assert not _same_toml_config({'version': 1, 'plugins': {'m': {'q': {}}}}, {'version': 1, 'plugins': {'m': {'q': {'x': 1}}}})
    assert not _same_toml_config({'version': 1, 'plugins': {'m': {'p': {'required_val': 'a', 'option': 2}}}},
                                 {'version': 1, 'plugins': {'m': {'p': {'required_val': 'a', 'option': 1}}}})
    assert not _same_toml_config({'version': 1, 'plugins': {'m': {'p': {'required_val': 'a', 'option': -1}}}},
                                 {'version': 1, 'plugins': {'m': {'p': {'required_val': 'a'}}}})

    doc_with_nulls: dict[str, Any] = {'version': 1, 'dats': None, 'hashes': ['crc32'], 'plugins': {'m': None}}
    cfg = Config.model_validate(doc_with_nulls)
    assert prepare_toml_document(doc_with_nulls, cfg, tmp_path) == {
        'version': 1,
        'hashes': ['crc32'],
        'plugins': {'m': False},
    }

    with pytest.raises(ConfigError, match=r'TOML cannot represent null at hashes\[0\]'):
        prepare_toml_document({'version': 1, 'hashes': [None]}, cfg, tmp_path)

    unlimited = Config.model_validate({'version': 1, 'limits': {'max-expanded-size': None}})
    with pytest.raises(ConfigError, match=r'TOML cannot represent null at limits\.max-expanded-size'):
        prepare_toml_document({'version': 1, 'limits': {'max-expanded-size': None}}, unlimited, tmp_path)

    orig_validate = Config.model_validate
    first_cfg = orig_validate({'version': 1, 'dats': None})

    def fail_validate(_data: dict[str, Any], **_kwargs: Any) -> Config:
        raise ValueError('bad')

    monkeypatch.setattr(common_config, 'Config', SimpleNamespace(model_validate=fail_validate))
    with pytest.raises(ConfigError, match='TOML cannot represent null at dats'):
        prepare_toml_document({'version': 1, 'dats': None}, first_cfg, tmp_path)


def test_set_config_key_and_edit_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    '''set_config_key and edit_config_file MUST validate, enforce forbid_secrets, and report warnings.'''
    path = tmp_path / 'sub' / 'config.yaml'
    assert set_config_key(path, 'logging.level', cli_text='info', explicit_yaml_start=True) == []
    assert path.read_text().startswith('---\n')
    assert load_config_file(path).logging.level == 'INFO'

    warnings = set_config_key(
        path,
        'cli.units',
        value='MiB',
        extra_warnings=lambda _cfg: ['custom warning'],
    )
    assert warnings == ['custom warning']

    assert load_config_file(path).cli.units == 'MiB'

    # Unset removes `cli.units` and prunes empty `cli` section.
    assert set_config_key(path, 'cli.units', unset=True) == []
    assert 'cli' not in load_raw_config_file(path)

    # TOML file write via set_config_key.
    toml_path = tmp_path / 'config.toml'
    assert set_config_key(toml_path, 'hashes[]', cli_text='sha512') == []
    assert 'sha512' in tomllib.loads(toml_path.read_text())['hashes']

    # Secret protection.
    with pytest.raises(ConfigKeyError, match='Secret option'):
        set_config_key(
            path,
            'plugins["frit.core.dat.databases"].retroachievements.api_key',
            value='secret',  # pragma: allowlist secret
            forbid_secrets=True,
        )

    # CLI parse error (empty candidate list for invalid YAML list).
    with pytest.raises(ConfigError, match='Invalid value for hashes'):
        set_config_key(path, 'hashes', cli_text='[unterminated')

    # Empty transform candidate list.
    with pytest.raises(ConfigError, match='Invalid configuration value'):
        edit_config_file(path, lambda _doc: ())

    # Validation failure on candidate.
    with pytest.raises(ConfigError, match='Invalid configuration: logging.level'):
        set_config_key(path, 'logging.level', value='NOT_A_LEVEL')

    # Plugin validation error.
    with pytest.raises(ConfigError, match='plugins.no_such_module_xyz'):
        set_config_key(path, 'plugins["no_such_module_xyz"]', value=True)

    # Unsupported file extension.
    with pytest.raises(ConfigError, match='Unsupported configuration format'):
        edit_config_file(tmp_path / 'config.ini', lambda doc: (doc,))

    # Serialization TypeError.
    def fail_serialize(*_args: Any, **_kwargs: Any) -> str:
        raise TypeError('unserializable')

    monkeypatch.setattr(common_config, 'serialize_config', fail_serialize)
    with pytest.raises(ConfigError, match='Could not serialize the json configuration'):
        set_config_key(tmp_path / 'config.json', 'dats', value='roms')


def test_set_config_key_symlink(tmp_path: Path) -> None:
    '''set_config_key MUST keep a symbolic link and update the file it points to, even when the link names the format.'''
    require_symlinks(tmp_path)
    real = tmp_path / 'real' / 'settings.txt'
    real.parent.mkdir()
    real.write_text('version: 1\n')
    link = tmp_path / 'linked.yaml'
    link.symlink_to(real)
    assert set_config_key(link, 'cli.units', cli_text='GiB') == []
    assert link.is_symlink()
    assert load_raw_config_file(link)['cli'] == {'units': 'GiB'}

    assert sorted(p.name for p in real.parent.iterdir()) == ['.settings.txt.lock', 'settings.txt']


@pytest.mark.parametrize('linked', (False, True))
def test_set_config_key_keeps_mode(linked: bool, tmp_path: Path) -> None:
    '''set_config_key MUST keep the permissions of the file, also if it is reached through a symbolic link.'''
    require_permissions(tmp_path)
    path = real = tmp_path / 'config.yaml'
    real.write_text('version: 1\n')
    real.chmod(0o640)
    if linked:
        require_symlinks(tmp_path)
        path = tmp_path / 'linked.yaml'
        path.symlink_to(real)
    assert set_config_key(path, 'cli.units', value='MiB') == []
    assert stat.S_IMODE(real.stat().st_mode) == 0o640


def test_concurrent_set_config_key(tmp_path: Path) -> None:
    '''Concurrent set_config_key calls across threads MUST serialize via FileLock without losing updates.'''
    path = tmp_path / 'config.json'
    path.write_text(json.dumps({'version': 1, 'exclude-formats': {'rom': []}}))

    def worker(index: int) -> None:
        set_config_key(path, 'exclude-formats.rom[]', value=f'fmt-{index}')

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(worker, range(18)))

    raw = yaml.safe_load(path.read_text())
    assert sorted(raw['exclude-formats']['rom']) == sorted(f'fmt-{i}' for i in range(18))


def test_contains_secret_ignores_unknown_keys() -> None:
    '''_contains_secret MUST skip keys that do not match the configuration schema.'''
    assert common_config._contains_secret((), {'not-a-valid-key': 'value'}) is False
