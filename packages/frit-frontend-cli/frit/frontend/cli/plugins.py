# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CLI command for reporting available plugins and their configuration status.'''

import rich_click as click

lazy from .config.setup._plugins import describe_modules
lazy from .util import emit_output, get_config


@click.command()
def plugins() -> None:
    '''List plugins, their versions, and their configuration status.

    Includes disabled plugins. Reports which options needed for particular functionality were explicitly supplied,
    along with a description of that functionality.
    '''
    settings = get_config().plugins
    report: dict[str, object] = {}

    for module, description in describe_modules(settings, include_options=False).items():
        module_settings = settings.get(module, True)
        enabled = module_settings is not False and module_settings is not None
        entries: dict[str, object] = {}

        for plugin_id, plugin in description.plugins.items():
            plugin_settings = module_settings.get(plugin_id, True) if isinstance(module_settings, frozendict) else enabled
            entries[plugin_id] = {
                'name': plugin.name,
                'status': 'disabled' if plugin_settings is False or plugin_settings is None else 'enabled',
                'config_requirements': {
                    option: {
                        'status': 'specified' if isinstance(plugin_settings, frozendict) and option in plugin_settings else 'unspecified',
                        'description': detail,
                    }
                    for option, detail in plugin.config_requirements.items()
                },
            }

        report[module] = {
            'name': description.name,
            'version': description.version,
            'status': 'enabled' if enabled else 'disabled',
            'plugins': entries,
            **({'error': description.error} if description.error is not None else {}),
        }

    emit_output(report)
