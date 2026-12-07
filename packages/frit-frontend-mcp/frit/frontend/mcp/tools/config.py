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

    def config_dump(format: Literal['json', 'toml', 'yaml'] = 'json') -> dict[str, Any]:
        '''Return effective configuration text as JSON (the default), TOML or YAML. Configured plugin option values are omitted.

        YAML output starts with a --- document marker, as `frit config dump yaml` does.
        '''
        from .._configuration import serialize_config

        cfg = state.snapshot.config.model_dump(mode='json', exclude_none=True, by_alias=True)
        for module, settings in cfg['plugins'].items():
            if isinstance(settings, dict):
                cfg['plugins'][module] = {name: True if isinstance(value, dict) else value for name, value in settings.items()}
        text = serialize_config(cfg, format)
        return {'result': f'---\n{text}' if format == 'yaml' else text}

    return {
        'features': features,
        'plugins': plugins,
        'config_dump': config_dump,
    }


__all__ = ('tools',)
