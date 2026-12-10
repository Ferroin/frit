# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared configuration querying, redaction, value parsing, and atomic file editing for frontends.'''

from dataclasses import dataclass
from enum import Enum, unique
from typing import TYPE_CHECKING, Annotated, Any, Literal, TypeAliasType, Union, cast, get_args, get_origin
lazy import copy
lazy import dataclasses
lazy import json
lazy import os
lazy import stat
lazy import tomllib
lazy import types
lazy import typing

lazy from collections.abc import Callable, Iterable, Mapping, Sequence
lazy from pathlib import Path
lazy from tempfile import NamedTemporaryFile

lazy import tomli_w
lazy import yaml

lazy from pydantic import BaseModel, ValidationError
lazy from yaml.error import MarkedYAMLError

lazy from frit.config import (
    CONFIG_FILE_NAMES,
    CONFIG_VERSION,
    Config,
    ConfigError,
    ConfigKeyError,
    ListWriteOp,
    canonicalize_config_key,
    config_dir,
    find_config_file,
    format_config_key,
    parse_config_key,
    resolve_config_key,
)
lazy from frit.config.model import BASE_DIR_KEY
lazy from frit.core.filelock import FileLock
lazy from frit.core.util import read_shared_text, replace_file

lazy from .plugins import describe_module, plugin_problems

if TYPE_CHECKING:
    from typing import Final

    from frit.config import KeyPath, KeySegment, WriteKeyPath

#: Supported configuration query sources.
type ConfigSource = Literal['effective', 'file', 'default']

#: Extensions of supported configuration file formats.
CONFIG_EXTENSIONS: Final = ('.yaml', '.yml', '.toml', '.json')

_TRUE_WORDS: Final = frozenset(('true', 'yes', 'on', 'y'))
_FALSE_WORDS: Final = frozenset(('false', 'no', 'off', 'n'))


@unique
class _Unset(Enum):
    __slots__ = ()
    UNSET = 'unset'


#: Sentinel indicating a missing configuration value or unprovided optional parameter.
UNSET: Final = _Unset.UNSET


@unique
class ValueKind(Enum):
    '''Schema classification guiding CLI text input parsing and list operator validation.'''

    __slots__ = ()
    SECTION = 'section'
    BOOL = 'bool'
    CHOICE = 'choice'
    LIST = 'list'
    MAPPING = 'mapping'
    TEXT = 'text'
    VALUE = 'value'


@dataclass(frozen=True, slots=True, kw_only=True)
class TargetSchema:
    '''Schema metadata for a configuration key path.'''

    kind: ValueKind
    nullable: bool
    default: object = UNSET
    choices: tuple[str, ...] = ()
    item_kind: ValueKind = ValueKind.VALUE
    item_choices: tuple[str, ...] = ()
    secret: bool = False


def target_config_path(config_file: Path | None = None) -> Path:
    '''Return the configuration file path to modify when `config_file` is given or omitted.'''
    if config_file is not None:
        return config_file
    return find_config_file() or (config_dir() / CONFIG_FILE_NAMES[0])


def serialize_config(config: Mapping[str, Any], format: str, *, explicit_yaml_start: bool = False) -> str:
    '''Serialize a configuration mapping in `format` (`json`, `toml`, `yaml`, or `yml`).'''
    match format.lower().removeprefix('.'):
        case 'json':
            return json.dumps(dict(config), indent=2) + '\n'
        case 'toml':
            return tomli_w.dumps(dict(config))
        case 'yaml' | 'yml':
            return yaml.safe_dump(dict(config), default_flow_style=False, explicit_start=explicit_yaml_start, sort_keys=False)
        case _:
            raise ConfigError(f'Unsupported configuration format: {format}')


def load_raw_config_file(path: Path) -> dict[str, Any]:
    '''Read and parse the raw configuration mapping from `path` without applying defaults or validation.'''
    suffix = path.suffix.lower()
    if suffix not in CONFIG_EXTENSIONS:
        raise ConfigError(
            f'{path}: unsupported configuration file extension {path.suffix!r}',
            reason='Unsupported configuration file extension (use YAML, TOML, or JSON)',
        )

    try:
        text = read_shared_text(path, encoding='utf-8')
        match suffix:
            case '.toml':
                data: object = tomllib.loads(text)
            case '.json':
                data = json.loads(text)
            case _:
                data = yaml.safe_load(text)
    except (OSError, UnicodeDecodeError, ValueError, MarkedYAMLError, yaml.YAMLError) as e:
        raise ConfigError(f'{path}: {e}') from e

    if data is None:
        return {'version': CONFIG_VERSION}
    if not isinstance(data, dict):
        raise ConfigError(f'{path}: configuration must be a mapping')
    return cast('dict[str, Any]', data)


def redact_plugin_options(document: Mapping[str, Any]) -> dict[str, Any]:
    '''Return a copy of `document` with plugin option mappings collapsed to `True`, matching `config_dump`.'''
    redacted = copy.deepcopy(dict(document))
    plugins = redacted.get('plugins')
    if isinstance(plugins, dict):
        redacted['plugins'] = {
            module: (
                {
                    plugin_id: True if isinstance(settings, Mapping) else settings
                    for plugin_id, settings in module_settings.items()
                }
                if isinstance(module_settings, Mapping)
                else module_settings
            )
            for module, module_settings in plugins.items()
        }
    return redacted


def _json_compatible(value: object) -> object:
    '''Convert Python objects (such as `Path`, `Enum`, `tuple`, `frozendict`) to JSON-serializable values.'''
    if isinstance(value, Enum):
        return value.name
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_json_compatible(item) for item in value]
    if isinstance(value, Mapping):
        return {str(k): _json_compatible(v) for k, v in value.items()}
    return value


def _unwrap(annotation: object) -> tuple[object, bool]:
    '''Strip type aliases, `Annotated` metadata, and `None` from `annotation`, returning `(inner, nullable)`.'''
    nullable = False
    while True:
        if isinstance(annotation, TypeAliasType):
            annotation = annotation.__value__
            continue
        origin = get_origin(annotation)
        if origin is Annotated:
            annotation = get_args(annotation)[0]
        elif origin is Union or origin is types.UnionType:
            args = get_args(annotation)
            rest = tuple(x for x in args if x is not type(None))
            nullable = nullable or len(rest) != len(args)
            if len(rest) != 1:
                return Union[rest], nullable  # noqa: UP007
            annotation = rest[0]
        else:
            return annotation, nullable


def _classify_annotation(annotation: object) -> tuple[ValueKind, bool, tuple[str, ...], object]:
    '''Classify `annotation` into `(kind, nullable, choices, item_annotation)`.'''
    unwrapped, nullable = _unwrap(annotation)
    origin = get_origin(unwrapped)

    if isinstance(unwrapped, type) and issubclass(unwrapped, BaseModel):
        return ValueKind.SECTION, nullable, (), object
    if origin is Literal:
        return ValueKind.CHOICE, nullable, tuple(str(x) for x in get_args(unwrapped)), object
    if unwrapped is bool:
        return ValueKind.BOOL, nullable, (), object
    if unwrapped in (list, tuple, Sequence) or origin in (list, Sequence):
        args = get_args(unwrapped)
        return ValueKind.LIST, nullable, (), args[0] if args else object
    if origin is tuple:
        args = get_args(unwrapped)
        item = args[0] if len(args) == 2 and args[1] is Ellipsis else object
        return ValueKind.LIST, nullable, (), item
    if unwrapped in (dict, frozendict, Mapping) or origin in (dict, frozendict, Mapping):
        return ValueKind.MAPPING, nullable, (), object
    if unwrapped in (str, Path):
        return ValueKind.TEXT, nullable, (), object
    return ValueKind.VALUE, nullable, (), object


def _schema_from_annotation(annotation: object, *, default: object = UNSET, secret: bool = False) -> TargetSchema:
    kind, nullable, choices, item_ann = _classify_annotation(annotation)
    item_kind, _, item_choices, _ = _classify_annotation(item_ann)
    return TargetSchema(
        kind=kind,
        nullable=nullable,
        default=default,
        choices=choices,
        item_kind=item_kind,
        item_choices=item_choices,
        secret=secret,
    )


def _plugin_field_schema(module: str, plugin_id: str, option_name: str) -> TargetSchema | None:
    '''Inspect a declared plugin configuration dataclass for `plugins[module][plugin_id][option_name]`.'''
    description = describe_module(module)
    plugin = description.plugins.get(plugin_id)
    if plugin is None or plugin.config is None or not dataclasses.is_dataclass(plugin.config):
        return None
    try:
        hints = typing.get_type_hints(plugin.config)
    except Exception:  # noqa: BLE001
        hints = {}
    for info in dataclasses.fields(plugin.config):
        if info.init and info.name == option_name:
            if info.default is not dataclasses.MISSING:
                default: object = info.default
            else:
                default = UNSET if info.default_factory is dataclasses.MISSING else info.default_factory()
            return _schema_from_annotation(
                hints.get(info.name, object),
                default=_json_compatible(default) if default is not UNSET else UNSET,
                secret=not info.repr,
            )
    return None


def _plugin_defaults_dict(module: str, plugin_id: str) -> dict[str, Any] | None:
    '''Return a mapping of default option values for `plugins[module][plugin_id]`, or `None` if unknown.'''
    description = describe_module(module)
    plugin = description.plugins.get(plugin_id)
    if plugin is None or plugin.config is None or not dataclasses.is_dataclass(plugin.config):
        return None
    defaults: dict[str, Any] = {}
    for info in dataclasses.fields(plugin.config):
        if not info.init:
            continue
        if info.default is not dataclasses.MISSING:
            defaults[info.name] = _json_compatible(info.default)
        elif info.default_factory is not dataclasses.MISSING:
            defaults[info.name] = _json_compatible(info.default_factory())
    return defaults


def inspect_target_schema(path: Sequence[KeySegment]) -> TargetSchema:
    '''Return `TargetSchema` metadata for canonical `path` without terminal write operators.

    Paths the schema does not describe, such as those with unknown keys, get the metadata of an arbitrary value.
    '''
    if (
        len(path) >= 4
        and path[0] == 'plugins'
        and isinstance(path[1], str)
        and isinstance(path[2], str)
        and isinstance(path[3], str)
    ):
        plugin_schema = _plugin_field_schema(path[1], path[2], path[3])
        if plugin_schema is not None:
            if len(path) == 4:
                return plugin_schema
            if len(path) == 5 and isinstance(path[4], int) and plugin_schema.kind is ValueKind.LIST:
                return TargetSchema(
                    kind=plugin_schema.item_kind,
                    nullable=False,
                    choices=plugin_schema.item_choices,
                    secret=plugin_schema.secret,
                )
            return TargetSchema(kind=ValueKind.VALUE, nullable=True, secret=plugin_schema.secret)

    current: object = Config
    default_doc = Config(version=CONFIG_VERSION).model_dump(mode='json')
    default_node: object = default_doc

    for index, segment in enumerate(path):
        unwrapped, _ = _unwrap(current)
        if isinstance(unwrapped, type) and issubclass(unwrapped, BaseModel) and isinstance(segment, str):
            matched = next(
                (info for name, info in unwrapped.model_fields.items() if (info.alias or name) == segment),
                None,
            )
            if matched is None:
                # Unknown keys are rejected when the document is validated.
                break
            default_node = default_node.get(segment, UNSET) if isinstance(default_node, Mapping) else UNSET
            if index == len(path) - 1:
                return _schema_from_annotation(matched.annotation, default=default_node, secret=not matched.repr)
            current = matched.annotation
            continue

        kind, _, _, item_ann = _classify_annotation(unwrapped)
        if kind is ValueKind.LIST and isinstance(segment, int):
            if isinstance(default_node, Sequence) and not isinstance(default_node, str):
                try:
                    default_node = default_node[segment]
                except IndexError:
                    default_node = UNSET
            else:
                default_node = UNSET
            if index == len(path) - 1:
                return _schema_from_annotation(item_ann, default=default_node)
            current = item_ann
            continue

        default_node = UNSET
        current = object

    return TargetSchema(kind=ValueKind.VALUE, nullable=True)


def query_config_value(
    key: str,
    *,
    source: ConfigSource = 'effective',
    effective_config: Config | None = None,
    config_file: Path | None = None,
    redact_plugins: bool = False,
) -> object:
    '''Resolve `key` from `source` (`effective`, `file`, or `default`), optionally redacting plugin options.'''
    canonical = cast('KeyPath', canonicalize_config_key(parse_config_key(key, allow_list_write_ops=False)))

    if redact_plugins and len(canonical) >= 4 and canonical[0] == 'plugins':
        raise ConfigKeyError('Plugin option values are omitted')

    match source:
        case 'effective':
            cfg = Config(version=CONFIG_VERSION) if effective_config is None else effective_config
            doc: dict[str, Any] = cfg.model_dump(mode='json')
        case 'file':
            path = find_config_file() if config_file is None else config_file
            if path is None or not path.is_file():
                target = 'in the user configuration directory' if path is None else f'at {path}'
                raise ConfigError(f'No configuration file found {target}')
            doc = load_raw_config_file(path)
            canonical = _raw_path(doc, canonical)[0]
        case _:
            doc = Config(version=CONFIG_VERSION).model_dump(mode='json')
            if (
                not redact_plugins
                and len(canonical) >= 3
                and canonical[0] == 'plugins'
                and isinstance(canonical[1], str)
                and isinstance(canonical[2], str)
            ):
                plugin_defaults = _plugin_defaults_dict(canonical[1], canonical[2])
                if plugin_defaults is not None:
                    doc['plugins'] = {canonical[1]: {canonical[2]: plugin_defaults}}

    if redact_plugins:
        doc = redact_plugin_options(doc)

    return _json_compatible(resolve_config_key(doc, canonical))


def _yaml_value(text: str) -> tuple[bool, object]:
    '''Parse `text` as a YAML/JSON scalar or collection, returning `(ok, value)`.'''
    try:
        return True, yaml.safe_load(text)
    except yaml.YAMLError:
        return False, None


def _scalar_candidates(kind: ValueKind, choices: tuple[str, ...], text: str) -> tuple[object, ...]:
    '''Return candidate Python values for CLI string `text` given `kind` and `choices`.'''
    stripped = text.strip()
    if stripped == 'null':
        return (None,) if kind is not ValueKind.TEXT else (None, text)

    match kind:
        case ValueKind.BOOL:
            lowered = stripped.lower()
            if lowered in _TRUE_WORDS:
                return (True,)
            if lowered in _FALSE_WORDS:
                return (False,)
            ok, parsed = _yaml_value(stripped)
            return (parsed,) if ok and isinstance(parsed, bool) else (stripped,)
        case ValueKind.CHOICE:
            matched = tuple(choice for choice in choices if choice.lower() == stripped.lower())
            if matched:
                return matched
            ok, parsed = _yaml_value(stripped)
            if ok and isinstance(parsed, str):
                matched = tuple(choice for choice in choices if choice.lower() == parsed.lower())
                if matched:
                    return matched
            return (stripped,)
        case ValueKind.TEXT:
            if len(stripped) >= 2 and stripped[0] == stripped[-1] == '"':
                try:
                    return (cast('str', json.loads(stripped)),)
                except ValueError:
                    pass
            return (text,)
        case ValueKind.LIST:
            if stripped.startswith('['):
                ok, parsed = _yaml_value(stripped)
                return (parsed,) if ok and isinstance(parsed, list) else ()
            return ([item.strip() for item in stripped.split(',') if item.strip()],)
        case ValueKind.MAPPING:
            ok, parsed = _yaml_value(stripped)
            return (parsed,) if ok and not isinstance(parsed, str) else ()
        case _:
            candidates: list[object] = []
            ok, parsed = _yaml_value(stripped)
            if ok and parsed != text:
                candidates.append(parsed)
            candidates.append(text)
            return tuple(candidates)


def parse_cli_value_candidates(path: WriteKeyPath, text: str) -> tuple[object, ...]:
    '''Return candidate values in priority order for CLI `config set` of `text` at canonical `path`.'''
    if path and isinstance(path[-1], ListWriteOp):
        op = path[-1]
        base_path = cast('KeyPath', path[:-1])
        schema = inspect_target_schema(base_path)
        if op is ListWriteOp.EXTEND:
            return _scalar_candidates(ValueKind.LIST, (), text)
        return _scalar_candidates(schema.item_kind, schema.item_choices, text)

    clean_path = cast('KeyPath', path)
    schema = inspect_target_schema(clean_path)
    if schema.kind is ValueKind.SECTION:
        return _scalar_candidates(ValueKind.MAPPING, (), text)
    return _scalar_candidates(schema.kind, schema.choices, text)


def _toml_plugin_settings(settings: object) -> object:
    '''Use the equivalent TOML spelling (`false`) for `null` disabled module and plugin selectors.'''
    if not isinstance(settings, Mapping):
        return settings
    return {
        module: False if value is None else (
            {plugin: False if options is None else options for plugin, options in value.items()}
            if isinstance(value, Mapping) else value
        )
        for module, value in settings.items()
    }


def _same_toml_config(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    '''Compare validated settings, including the defaults of changed plugin options.'''
    old_plugins = cast('dict[str, Any]', _toml_plugin_settings(expected.pop('plugins')))
    new_plugins = actual.pop('plugins')
    if expected != actual or old_plugins.keys() != new_plugins.keys():
        return False
    for module, old in old_plugins.items():
        new = new_plugins[module]
        if old == new:
            continue
        if not isinstance(old, Mapping) or not isinstance(new, Mapping) or old.keys() != new.keys():
            return False
        description = describe_module(module)
        for plugin, before in old.items():
            after = new[plugin]
            if before == after:
                continue
            declared = description.plugins.get(plugin)
            if declared is None or declared.config is None or not isinstance(before, Mapping) or not isinstance(after, Mapping):
                return False
            try:
                if declared.config(**before) != declared.config(**after):
                    return False
            except Exception:  # noqa: BLE001
                return False
    return True


def prepare_toml_document(settings: dict[str, Any], config: Config, directory: Path) -> dict[str, Any]:
    '''Omit `null` table entries for TOML only when the resulting validated configuration has the same meaning.'''
    removed: list[str] = []

    def without_nulls(value: Any, path: str) -> Any:
        if value is None:
            raise ConfigError(f'TOML cannot represent null at {path}')
        if isinstance(value, list):
            return [without_nulls(item, f'{path}[{i}]') for i, item in enumerate(value)]
        if not isinstance(value, dict):
            return value
        result: dict[str, Any] = {}
        for key, item in value.items():
            at = f'{path}.{key}' if path else str(key)
            if item is None:
                removed.append(at)
            else:
                result[key] = without_nulls(item, at)
        return result

    candidate = dict(settings)
    if 'plugins' in candidate:
        candidate['plugins'] = _toml_plugin_settings(candidate['plugins'])
    candidate = cast('dict[str, Any]', without_nulls(candidate, ''))
    if removed:
        try:
            actual = Config.model_validate(candidate, context={BASE_DIR_KEY: directory})
        except ValueError as error:
            raise ConfigError(f'TOML cannot represent null at {", ".join(removed)}') from error
        if not _same_toml_config(config.model_dump(), actual.model_dump()):
            raise ConfigError(f'TOML cannot represent null at {", ".join(removed)}')
    return candidate


def _raw_path(doc: Mapping[str, Any], path: KeyPath) -> tuple[KeyPath, tuple[str, ...]]:
    '''Return canonical `path` spelled as in the raw document `doc`, and every spelling accepted for its last key.

    Sections of the configuration model that allow population by name accept the Python name of a field, such as
    `compression_level`, as well as its alias, `compression-level`. Each such key is spelled as the one the model reads
    from `doc`: the alias when it is present, as validation prefers it, otherwise a present name, and otherwise the
    alias. The last key's spellings are all those the model accepts, preferred first, or just the key itself outside
    of the model's sections.
    '''
    current: object = Config
    node: object = doc
    spelled: list[KeySegment] = []
    spellings: tuple[str, ...] = ()

    for segment in path:
        unwrapped, _ = _unwrap(current)
        spellings = (segment,) if isinstance(segment, str) else ()
        current = object
        if isinstance(unwrapped, type) and issubclass(unwrapped, BaseModel) and isinstance(segment, str):
            for name, info in unwrapped.model_fields.items():
                if (info.alias or name) == segment:
                    if unwrapped.model_config.get('populate_by_name') and name != segment:
                        spellings = (segment, name)
                    current = info.annotation
                    break
        if isinstance(segment, str):
            present = [key for key in spellings if isinstance(node, Mapping) and key in node]
            key = present[0] if present else segment
            spelled.append(key)
            node = node[key] if present and isinstance(node, Mapping) else UNSET
        else:
            spelled.append(segment)
            try:
                node = node[segment] if isinstance(node, list) else UNSET
            except IndexError:
                node = UNSET

    return tuple(spelled), spellings


def _raw_lookup(doc: Mapping[str, Any], path: Sequence[KeySegment]) -> object:
    node: object = doc
    for segment in path:
        if isinstance(segment, str):
            if not isinstance(node, Mapping) or segment not in node:
                return UNSET
            node = node[segment]
        else:
            if not isinstance(node, list):
                return UNSET
            try:
                node = node[segment]
            except IndexError:
                return UNSET
    return node


def _ensure_parent_container(doc: dict[str, Any], path: Sequence[KeySegment]) -> tuple[dict[str, Any] | list[Any], KeySegment]:
    '''Navigate or create intermediate mapping sections up to `path[-1]`, returning `(container, leaf_segment)`.'''
    node: object = doc
    for depth, segment in enumerate(path[:-1]):
        next_segment = path[depth + 1]
        prefix = format_config_key(path[:depth + 1])
        if isinstance(segment, str):
            if not isinstance(node, dict):
                raise ConfigKeyError(f'{format_config_key(path[:depth]) or "configuration"} is not a mapping')
            if segment not in node:
                if isinstance(next_segment, int):
                    raise ConfigKeyError(f'List {prefix} is not set in the configuration file')
                node[segment] = {}
            child = node[segment]
            if child is True and isinstance(next_segment, str) and path[0] == 'plugins' and depth in (1, 2):
                # A module or plugin enabled without options is enabled with the options set within it.
                child = node[segment] = {}
            if isinstance(next_segment, str) and not isinstance(child, dict):
                raise ConfigKeyError(f'{prefix} is not a mapping and cannot contain {format_config_key(path[:depth + 2])}')
            if isinstance(next_segment, int) and not isinstance(child, list):
                raise ConfigKeyError(f'{prefix} is not a list and cannot be indexed as {format_config_key(path[:depth + 2])}')
            node = child
        else:
            if not isinstance(node, list):
                raise ConfigKeyError(f'{format_config_key(path[:depth]) or "configuration"} is not a list')
            size = len(node)
            try:
                child = node[segment]
            except IndexError as e:
                raise ConfigKeyError(
                    f'List index {segment} out of range for {format_config_key(path[:depth])} (length {size})',
                ) from e
            node = child

    leaf = path[-1]
    if isinstance(leaf, str):
        if not isinstance(node, dict):
            raise ConfigKeyError(f'{format_config_key(path[:-1]) or "configuration"} is not a mapping')
        return node, leaf
    if not isinstance(node, list):
        raise ConfigKeyError(f'{format_config_key(path[:-1]) or "configuration"} is not a list')
    return node, leaf


def _baseline_list(doc: Mapping[str, Any], list_path: KeyPath, schema: TargetSchema) -> list[Any]:
    '''Return a mutable copy of the current or schema-default list at `list_path` for `[]` and `[+]`.'''
    if schema.kind not in (ValueKind.LIST, ValueKind.VALUE):
        raise ConfigKeyError(f'{format_config_key(list_path)} is not a list option')

    existing = _raw_lookup(doc, list_path)
    if isinstance(existing, list):
        return copy.deepcopy(existing)
    if existing is not UNSET and existing is not None:
        raise ConfigKeyError(f'{format_config_key(list_path)} is not a list in the configuration file')

    if isinstance(schema.default, Sequence) and not isinstance(schema.default, str):
        return list(copy.deepcopy(schema.default))
    return []


def apply_key_change(
    doc: Mapping[str, Any],
    path: WriteKeyPath,
    *,
    value: object = UNSET,
    unset: bool = False,
) -> dict[str, Any]:
    '''Return a new raw configuration document with `path` set, appended, extended, or unset.'''
    updated = copy.deepcopy(dict(doc))

    if unset:
        if any(isinstance(seg, ListWriteOp) for seg in path):
            raise ConfigKeyError(f'Cannot unset list write operator path {format_config_key(path)!r}')
        if path == ('version',):
            raise ConfigError('Cannot unset required configuration key "version"')
        clean_path, spellings = _raw_path(updated, cast('KeyPath', path))

        containers: list[tuple[dict[str, Any] | list[Any], KeySegment]] = []
        node: object = updated
        for segment in clean_path[:-1]:
            if isinstance(segment, str):
                if not isinstance(node, dict) or segment not in node:
                    return updated
                containers.append((node, segment))
                node = node[segment]
            else:
                if not isinstance(node, list):
                    return updated
                try:
                    next_node = node[segment]
                except IndexError as e:
                    raise ConfigKeyError(
                        f'List index {segment} out of range for {format_config_key(clean_path[:-1])} (length {len(node)})',
                    ) from e
                containers.append((node, segment))
                node = next_node

        leaf = clean_path[-1]
        if isinstance(leaf, str):
            # Every accepted spelling is removed, as the model would otherwise read the value from another one.
            present = [key for key in spellings if isinstance(node, dict) and key in node]
            if not present:
                return updated
            assert isinstance(node, dict)
            for key in present:
                del node[key]
        else:
            if not isinstance(node, list):
                raise ConfigKeyError(f'{format_config_key(clean_path[:-1])} is not a list')
            size = len(node)
            try:
                del node[leaf]
            except IndexError as e:
                raise ConfigKeyError(
                    f'List index {leaf} out of range for {format_config_key(clean_path[:-1])} (length {size})',
                ) from e

        # Prune empty intermediate mapping sections left behind after unsetting a mapping key.
        if isinstance(leaf, str):
            while containers:
                parent, parent_seg = containers.pop()
                if isinstance(parent, dict) and isinstance(parent_seg, str) and not parent[parent_seg]:
                    del parent[parent_seg]
                    continue
                break
        return updated

    if value is UNSET:
        raise ConfigError('A value is required unless unset is specified')

    if isinstance(path[-1], ListWriteOp):
        op = path[-1]
        schema = inspect_target_schema(cast('KeyPath', path[:-1]))
        list_path = _raw_path(updated, cast('KeyPath', path[:-1]))[0]
        items = _baseline_list(updated, list_path, schema)
        if op is ListWriteOp.APPEND:
            items.append(copy.deepcopy(value))
        else:
            if not isinstance(value, list):
                raise ConfigError(f'Value for {format_config_key(path)} must be a list')
            items.extend(copy.deepcopy(value))
        # The list may itself be an item of another list, such as for `key[0][]`.
        _store(updated, list_path, items)
        return updated

    _store(updated, _raw_path(updated, cast('KeyPath', path))[0], copy.deepcopy(value))
    return updated


def _store(doc: dict[str, Any], path: KeyPath, value: object) -> None:
    '''Store `value` at `path` in `doc`, creating missing mapping sections, but not list items, on the way.'''
    container, leaf = _ensure_parent_container(doc, path)
    if isinstance(container, dict):
        container[cast('str', leaf)] = value
        return
    size = len(container)
    try:
        container[cast('int', leaf)] = value
    except IndexError as e:
        raise ConfigKeyError(
            f'List index {leaf} out of range for {format_config_key(path[:-1])} (length {size})',
        ) from e


def _validate_document(
    settings: dict[str, Any],
    directory: Path,
    extra_warnings: Callable[[Config], Sequence[str]] | None = None,
) -> tuple[Config, list[str]]:
    '''Validate `settings` against `Config` and plugin schemas, returning `(config, warnings)`.'''
    try:
        config = Config.model_validate(settings, context={BASE_DIR_KEY: directory})
    except ValidationError as error:
        details = '; '.join(f'{".".join(map(str, item["loc"])) or "configuration"}: {item["msg"]}' for item in error.errors())
        raise ConfigError(f'Invalid configuration: {details}') from error

    errors, warnings = plugin_problems(config)
    if errors:
        raise ConfigError('\n'.join(errors))
    if extra_warnings is not None:
        warnings.extend(extra_warnings(config))
    return config, warnings


def edit_config_file(
    path: Path,
    transform: Callable[[dict[str, Any]], Sequence[dict[str, Any]]],
    *,
    explicit_yaml_start: bool = False,
    extra_warnings: Callable[[Config], Sequence[str]] | None = None,
) -> list[str]:
    '''Atomically update `path` with the first candidate document from `transform(current_doc)` that validates.

    Holds an advisory cross-process `FileLock` across reading, transforming, validating, and atomically replacing
    `path`. Preserves file permissions when `path` already exists. When `path` is a symbolic link, the file it points
    to is updated and the link is kept.
    '''
    suffix = path.suffix.lower()
    if suffix not in CONFIG_EXTENSIONS:
        raise ConfigError(f'Unsupported configuration format: {path.suffix.removeprefix(".") or path.name}')

    # The format is given by the name `path` is loaded by, but replacing a symbolic link would turn it into a copy of
    # the file it points to, so the file it points to is the one locked and replaced.
    target = Path(os.path.realpath(path))
    target.parent.mkdir(parents=True, exist_ok=True)
    format_name = suffix.removeprefix('.')

    with FileLock(target.with_name(f'.{target.name}.lock')):
        if path.exists():
            mode: int | None = stat.S_IMODE(path.stat().st_mode)
            current = load_raw_config_file(path)
        else:
            mode = None
            current = {'version': CONFIG_VERSION}

        candidates = tuple(transform(current))
        if not candidates:
            raise ConfigError('Invalid configuration value')

        last_error: ConfigError | None = None
        chosen: tuple[dict[str, Any], Config, list[str]] | None = None

        for candidate in candidates:
            try:
                config, warnings = _validate_document(candidate, path.parent, extra_warnings)
                to_write = prepare_toml_document(candidate, config, path.parent) if format_name == 'toml' else candidate
            except ConfigError as error:
                last_error = error
                continue
            chosen = (to_write, config, warnings)
            break

        if chosen is None:
            assert last_error is not None
            raise last_error

        to_write, _, warnings = chosen
        try:
            serialized = serialize_config(to_write, format_name, explicit_yaml_start=explicit_yaml_start)
        except TypeError as error:
            raise ConfigError(f'Could not serialize the {format_name} configuration: {error}') from error

        stream = NamedTemporaryFile(dir=target.parent, prefix=f'.{target.name}.', delete=False)
        temporary = Path(stream.name)
        try:
            with stream:
                stream.write(serialized.encode('utf-8'))
                stream.flush()
                os.fsync(stream.fileno())
            if mode is not None:
                temporary.chmod(mode)
            replace_file(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)

    return warnings


def _contains_secret(path: KeyPath, value: object) -> bool:
    '''Return whether setting canonical `path` to `value` would write a secret option, here or nested in `value`.'''
    if inspect_target_schema(path).secret:
        return True
    children: Iterable[tuple[KeySegment, object]]
    if isinstance(value, Mapping):
        children = ((key, item) for key, item in value.items() if isinstance(key, str))
    elif isinstance(value, list):
        children = enumerate(value)
    else:
        return False
    for segment, item in children:
        try:
            child = cast('KeyPath', canonicalize_config_key((*path, segment)))
        except ConfigKeyError:
            # Keys that do not fit the schema are rejected when the document is validated.
            continue
        if _contains_secret(child, item):
            return True
    return False


def _writes_secret(path: WriteKeyPath, value: object) -> bool:
    '''Return whether writing `value` to canonical `path`, which may end with a `ListWriteOp`, sets a secret option.'''
    match path[-1]:
        case ListWriteOp.APPEND:
            return _contains_secret(cast('KeyPath', path[:-1]), [value])
        case ListWriteOp.EXTEND:
            return _contains_secret(cast('KeyPath', path[:-1]), value)
        case _:
            return _contains_secret(cast('KeyPath', path), value)


def set_config_key(
    path: Path,
    key: str,
    *,
    value: object = UNSET,
    cli_text: str | None = None,
    unset: bool = False,
    forbid_secrets: bool = False,
    explicit_yaml_start: bool = False,
    extra_warnings: Callable[[Config], Sequence[str]] | None = None,
) -> list[str]:
    '''Set, append, extend, or unset `key` in the configuration file at `path` atomically.

    Pass `cli_text` when parsing an unparsed CLI argument string, or `value` when supplying an already-parsed value
    (such as from an MCP tool call). When `forbid_secrets` is `True`, modifying a secret plugin option (one marked
    `repr=False` on its plugin configuration dataclass) raises `ConfigKeyError`, including through a mapping value
    for an enclosing key that contains it.
    '''
    parsed = parse_config_key(key, allow_list_write_ops=not unset)
    canonical = canonicalize_config_key(parsed)

    inspect_path = cast('KeyPath', canonical[:-1] if isinstance(canonical[-1], ListWriteOp) else canonical)
    if forbid_secrets and inspect_target_schema(inspect_path).secret:
        raise ConfigKeyError(f'Secret option {format_config_key(inspect_path)} cannot be modified through this interface')

    def check_secrets(candidates: Sequence[object]) -> None:
        if forbid_secrets and any(_writes_secret(canonical, candidate) for candidate in candidates):
            raise ConfigKeyError(
                f'The value for {format_config_key(canonical)} sets a secret option, which cannot be modified through '
                'this interface',
            )

    if unset:
        return edit_config_file(
            path,
            lambda doc: (apply_key_change(doc, canonical, unset=True),),
            explicit_yaml_start=explicit_yaml_start,
            extra_warnings=extra_warnings,
        )

    if cli_text is not None:
        raw_candidates = parse_cli_value_candidates(canonical, cli_text)
        if not raw_candidates:
            raise ConfigError(f'Invalid value for {format_config_key(canonical)}: {cli_text!r}')
        check_secrets(raw_candidates)
        return edit_config_file(
            path,
            lambda doc: tuple(apply_key_change(doc, canonical, value=candidate) for candidate in raw_candidates),
            explicit_yaml_start=explicit_yaml_start,
            extra_warnings=extra_warnings,
        )

    check_secrets((value,))
    return edit_config_file(
        path,
        lambda doc: (apply_key_change(doc, canonical, value=value),),
        explicit_yaml_start=explicit_yaml_start,
        extra_warnings=extra_warnings,
    )


__all__: Final = (
    'CONFIG_EXTENSIONS',
    'UNSET',
    'ConfigSource',
    'TargetSchema',
    'ValueKind',
    'apply_key_change',
    'edit_config_file',
    'inspect_target_schema',
    'load_raw_config_file',
    'parse_cli_value_candidates',
    'prepare_toml_document',
    'query_config_value',
    'redact_plugin_options',
    'serialize_config',
    'set_config_key',
    'target_config_path',
)
