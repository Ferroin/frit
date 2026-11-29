# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration inspection and editing for MCP tools.'''

from typing import TYPE_CHECKING
lazy import importlib
lazy import json
lazy import os
lazy import stat
lazy import tomllib

lazy from collections.abc import Mapping
lazy from pathlib import Path
lazy from tempfile import NamedTemporaryFile

lazy import tomli_w
lazy import yaml

lazy from frit.config import Config, ConfigError
lazy from frit.config.model import BASE_DIR_KEY
lazy from frit.core.filelock import FileLock
lazy from frit.core.plugin import PLUGIN_MANAGER, FritPluginModule, discover_plugin_modules

if TYPE_CHECKING:
    from typing import Any


def _module(name: str) -> FritPluginModule:
    module = importlib.import_module(name)
    if not isinstance(module, FritPluginModule) or not isinstance(module.FRIT_PLUGINS, Mapping):
        raise ConfigError(f'{name} is not a FRIT plugin module')
    return module


def plugin_report(config: Config) -> dict[str, Any]:
    '''Describe installed and configured plugin modules without reporting option values.'''
    report: dict[str, Any] = {}
    for name in dict.fromkeys((*PLUGIN_MANAGER.default_modules, *discover_plugin_modules(), *config.plugins)):
        settings = config.plugins.get(name, True)
        enabled = settings is not False and settings is not None
        entry: dict[str, Any] = {'status': 'enabled' if enabled else 'disabled'}
        report[name] = entry
        try:
            module = _module(name)
        except Exception as error:  # noqa: BLE001
            entry['error'] = str(error)
            continue
        plugins = {}
        for identifier, plugin in module.FRIT_PLUGINS.items():
            options = settings.get(identifier, True) if isinstance(settings, Mapping) else settings
            meta = getattr(plugin, 'META', None)
            plugins[identifier] = {
                'name': getattr(meta, 'name', identifier),
                'status': 'disabled' if not enabled or options is False or options is None else 'enabled',
                'config_requirements': {
                    key: {'status': 'specified' if isinstance(options, Mapping) and key in options else 'unspecified',
                          'description': description}
                    for key, description in getattr(meta, 'config_requirements', {}).items()
                },
            }
        entry.update(name=module.FRIT_PLUGIN_MODULE_NAME, version=module.FRIT_PLUGIN_VERSION, plugins=plugins)
    return report


def plugin_problems(config: Config) -> tuple[list[str], list[str]]:
    '''Check configured plugin options without loading the plugins into the manager.'''
    errors = []
    warnings = []
    for name, settings in config.plugins.items():
        if settings is False or settings is None:
            continue
        try:
            plugins = _module(name).FRIT_PLUGINS
        except Exception as error:  # noqa: BLE001
            errors.append(f'plugins.{name}: {error}')
            continue
        if not isinstance(settings, Mapping):
            continue
        for identifier, options in settings.items():
            if identifier not in plugins:
                warnings.append(f'plugins.{name}.{identifier}: the module does not provide this plugin')
                continue
            if not isinstance(options, Mapping) or not options:
                continue
            settings_type = getattr(getattr(plugins[identifier], 'META', None), 'config', None)
            if settings_type is None:
                errors.append(f'plugins.{name}.{identifier}: the plugin does not accept options')
                continue
            try:
                settings_type(**options)
            except Exception:  # noqa: BLE001
                errors.append(f'plugins.{name}.{identifier}: invalid plugin options')
    return errors, warnings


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


def update_config(path: Path, changes: str) -> list[str]:
    '''Apply a JSON object of changes to a configuration file, validating before atomically writing it.'''
    patch = json.loads(changes)
    if not isinstance(patch, dict):
        raise ConfigError('Configuration changes must be a JSON object')
    path.parent.mkdir(parents=True, exist_ok=True)
    format = path.suffix.lower().removeprefix('.')
    with FileLock(path.with_name(f'.{path.name}.lock')):
        try:
            original = path.read_text(encoding='utf-8')
        except FileNotFoundError:
            settings = {'version': 0}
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
        data = serialize_config(settings, format)
        stream = NamedTemporaryFile(dir=path.parent, prefix='.frit-', delete=False)
        temporary = Path(stream.name)
        try:
            with stream:
                stream.write(data.encode('utf-8'))
                stream.flush()
                os.fsync(stream.fileno())
            if mode is not None:
                temporary.chmod(mode)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return warnings
