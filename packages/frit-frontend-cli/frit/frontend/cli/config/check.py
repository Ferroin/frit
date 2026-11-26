# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Command for checking that the configuration file can be loaded.'''

lazy from collections.abc import Mapping

import rich_click as click

lazy from frit.config import Config, ConfigError, find_config_file, load_config_file

lazy from .setup._plugins import describe_module, plugin_errors
lazy from ..util import CONFIG_FILE_KEY, ExitStatus, emit_output


def _plugin_problems(config: Config) -> tuple[list[str], list[str]]:
    '''Return the errors and warnings in the `plugins` section of `config`.

       The modules enabled in the section are imported to check it, but
       their plugins are not initialized or loaded. Modules that cannot be
       imported or are not plugin modules, and plugin options that the
       plugins do not accept, are errors, as frit fails to start or to load
       the plugin with them. Plugin IDs that their module does not provide
       are warnings, as frit only warns about them.'''
    modules = {
        module: describe_module(module, include_options=False)
        for module, settings in config.plugins.items() if settings is not False
    }
    errors = [f'plugins.{module}: the module {x.error}' for module, x in modules.items() if x.error is not None]
    errors += plugin_errors({'plugins': config.plugins}, modules)
    warnings = [
        f'plugins.{module}.{plugin_id}: the module does not provide this plugin'
        for module, description in modules.items() if description.error is None
        and isinstance(settings := config.plugins[module], Mapping)
        for plugin_id in settings if plugin_id not in description.plugins
    ]
    return errors, warnings


@click.command(name='check')
@click.pass_context
def check(ctx: click.Context) -> None:
    '''Load and validate the configuration file, including the settings of the plugins in it.

    Checks the file given with --config-file, or else the file that would be loaded from the user configuration
    directory. The plugin modules enabled in the file are imported to check the options of their plugins, but the plugins
    are not loaded. Exits with status 14 and reports the problems on stderr if the file is invalid. Plugins that are
    configured but not provided by their module are reported as warnings on stderr, and do not make the file invalid.
    '''
    given = ctx.meta.get(CONFIG_FILE_KEY)
    path = find_config_file() if given is None else given

    if path is None:
        emit_output('No configuration file found; the default configuration is used')
        return

    try:
        config = load_config_file(path)
    except ConfigError as e:
        click.echo(str(e), err=True)
        ctx.exit(ExitStatus.BAD_CONFIGURATION)

    errors, warnings = _plugin_problems(config)

    for warning in warnings:
        click.echo(f'Warning: {path}: {warning}', err=True)

    if errors:
        for error in errors:
            click.echo(f'{path}: {error}', err=True)
        ctx.exit(ExitStatus.BAD_CONFIGURATION)

    emit_output(f'{path} is valid')
