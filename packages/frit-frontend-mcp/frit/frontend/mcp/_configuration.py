# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration inspection and editing for MCP tools.'''

from typing import TYPE_CHECKING, cast
lazy import json
lazy import os
lazy import stat
lazy import tomllib

lazy from collections.abc import Mapping
lazy from pathlib import Path
lazy from tempfile import NamedTemporaryFile

lazy import tomli_w
lazy import yaml

lazy from frit.config import CONFIG_VERSION, Config, ConfigError
lazy from frit.config.model import BASE_DIR_KEY
lazy from frit.core.filelock import FileLock
lazy from frit.core.util import read_shared_text, replace_file
lazy from frit.frontend._common.plugins import describe_module, plugin_problems

if TYPE_CHECKING:
    from typing import Any


def serialize_config(config: dict[str, Any], format: str) -> str:
    '''Serialize a configuration document in a supported format.'''
    match format:
        case 'json':
            return json.dumps(config, indent=2) + '\n'
        case 'toml':
            return tomli_w.dumps(config)
        case 'yaml' | 'yml':
            return yaml.safe_dump(config, sort_keys=False)
        case _:
            raise ConfigError(f'Unsupported configuration format: {format}')


def _merge(settings: dict[str, Any], changes: dict[str, Any]) -> None:
    for key, value in changes.items():
        current = settings.get(key)
        if isinstance(value, dict) and isinstance(current, dict):
            _merge(current, value)
        else:
            settings[key] = value


def _toml_plugin_settings(settings: object) -> object:
    '''Use the equivalent TOML spelling for disabled module and plugin selectors.'''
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


def _toml_config(settings: dict[str, Any], config: Config, directory: Path) -> dict[str, Any]:
    '''Omit null table entries only when the resulting configuration has the same meaning.'''
    removed: list[str] = []

    def without_nulls(value: Any, path: str) -> Any:
        if value is None:
            raise ConfigError(f'TOML cannot represent null at {path}')
        if isinstance(value, list):
            return [without_nulls(item, f'{path}[{i}]') for i, item in enumerate(value)]
        if not isinstance(value, dict):
            return value
        result = {}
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


def update_config(path: Path, changes: str) -> list[str]:
    '''Apply a JSON object of changes to a configuration file, validating before atomically writing it.'''
    patch = json.loads(changes)
    if not isinstance(patch, dict):
        raise ConfigError('Configuration changes must be a JSON object')
    path.parent.mkdir(parents=True, exist_ok=True)
    format = path.suffix.lower().removeprefix('.')
    with FileLock(path.with_name(f'.{path.name}.lock')):
        try:
            original = read_shared_text(path, encoding='utf-8')
        except FileNotFoundError:
            settings = {'version': CONFIG_VERSION}
            mode = None
        else:
            mode = stat.S_IMODE(path.stat().st_mode)
            match format:
                case 'json':
                    settings = json.loads(original)
                case 'toml':
                    settings = tomllib.loads(original)
                case 'yaml' | 'yml':
                    settings = yaml.safe_load(original)
                case _:
                    raise ConfigError(f'Unsupported configuration format: {format}')
        if not isinstance(settings, dict):
            raise ConfigError('Configuration must be an object')
        _merge(settings, patch)
        try:
            config = Config.model_validate(settings, context={BASE_DIR_KEY: path.parent})
        except ValueError as error:
            raise ConfigError('Configuration changes did not validate') from error
        errors, warnings = plugin_problems(config)
        if errors:
            raise ConfigError('\n'.join(errors))
        if format == 'toml':
            settings = _toml_config(settings, config, path.parent)
        try:
            data = serialize_config(settings, format)
        except TypeError as error:
            raise ConfigError(f'Could not serialize the {format} configuration: {error}') from error
        stream = NamedTemporaryFile(dir=path.parent, prefix='.frit-', delete=False)
        temporary = Path(stream.name)
        try:
            with stream:
                stream.write(data.encode('utf-8'))
                stream.flush()
                os.fsync(stream.fileno())
            if mode is not None:
                temporary.chmod(mode)
            replace_file(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return warnings
