# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Configuration inspection and editing for MCP tools.'''

from typing import TYPE_CHECKING
lazy import json
lazy import os
lazy import stat
lazy import tomllib

lazy from pathlib import Path
lazy from tempfile import NamedTemporaryFile

lazy import tomli_w
lazy import yaml

lazy from frit.config import Config, ConfigError
lazy from frit.config.model import BASE_DIR_KEY
lazy from frit.core.filelock import FileLock
lazy from frit.frontend._common.plugins import plugin_problems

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
