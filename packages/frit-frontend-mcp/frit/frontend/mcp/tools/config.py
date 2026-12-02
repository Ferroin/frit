# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tools reporting the features, plugins and configuration of the server.'''

from typing import TYPE_CHECKING, Any, Literal

lazy from frit.config.features import feature_report

if TYPE_CHECKING:

    from ._context import ToolContext, ToolFunction


def tools(context: ToolContext, /) -> dict[str, ToolFunction]:
    '''Return the config tools, using the state and helpers of `context`.'''
    state = context.state
    submitted_file = context.inputs.file

    def features() -> dict[str, Any]:
        '''Report native extension availability, DAT feature status, supported hashes, and plugin configuration requirements.

        hashes lists the names accepted by the hashes argument of rom_info, which leaves out blake3, xxh3_64, and
        xxh3_128 when the optional packages that provide them are not installed.

        Native extensions that select implementations for the features of the processor have an acceleration
        mapping from each operation to the implementation in use: generic for the portable one, which uses no
        hardware acceleration, or else the name of the processor feature it uses, such as aesni or armv8-sha1.

        The DAT mapping includes the default DAT source status and whether remote database access is installed.
        Plugin options are marked as explicitly supplied or omitted.
        local_files indicates whether tools accept server-local file paths.
        '''
        snap = state.snapshot
        return {'result': {**feature_report(snap.config), 'local_files': snap.local_files}}

    def plugins() -> dict[str, Any]:
        '''List plugin modules and versions, including disabled ones, and the status of required settings.'''
        from frit.frontend._common.plugins import plugin_report

        return {'result': plugin_report(state.snapshot.config)}

    def config_check(file_path: str | None = None, data: str | None = None, filename: str | None = None) -> dict[str, Any]:
        '''Validate the active configuration and plugin options, or check a submitted configuration file.

        Supply a server-local file_path or Base64 data and its filename. Omit all three to check the active settings.
        Submitted files that cannot be loaded report their filename and the parse or validation problem.
        '''
        from frit.config import ConfigError, load_config_file

        from .._configuration import plugin_problems

        if all(value is None for value in (file_path, data, filename)):
            cfg = state.snapshot.config
        else:
            with submitted_file(data, filename, file_path) as (path, name):
                try:
                    cfg = load_config_file(path)
                except ConfigError as error:
                    return {'result': {'valid': False, 'errors': [f'{name}: {error.reason}'], 'warnings': []}}
        errors, warnings = plugin_problems(cfg)
        return {'result': {'valid': not errors, 'errors': errors, 'warnings': warnings}}

    def config_dump(format: Literal['json', 'toml', 'yaml'] = 'json') -> dict[str, Any]:
        '''Return effective configuration text as JSON, TOML or YAML. Configured plugin option values are omitted.'''
        from .._configuration import serialize_config

        cfg = state.snapshot.config.model_dump(mode='json', exclude_none=True, by_alias=True)
        for module, settings in cfg['plugins'].items():
            if isinstance(settings, dict):
                cfg['plugins'][module] = {name: True if isinstance(value, dict) else value for name, value in settings.items()}
        return {'result': serialize_config(cfg, format)}

    return {
        'features': features,
        'plugins': plugins,
        'config_check': config_check,
        'config_dump': config_dump,
    }


__all__ = ('tools',)
