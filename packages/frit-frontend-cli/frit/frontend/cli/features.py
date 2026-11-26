# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''CLI command for diagnosing optional features.'''

from typing import TYPE_CHECKING

import rich_click as click

lazy from frit.config.features import feature_report
lazy from frit.core.rom.hash import OPTIONAL_HASHES

lazy from .util import emit_output, get_config

if TYPE_CHECKING:
    from typing import Final


_DAT_REMEDIES: Final = frozendict({
    'default_source_available': 'Set dats in the FRIT configuration to a readable DAT file or directory.',
    'libretro_local': 'Run `frit lr fetch` or set libretro.local-db to a directory containing libretro RDB files.',
    'libretro_rdb_supported': 'Install the frit-dat[libretro] extra in the environment running FRIT.',
    'retroachievements_local': 'Run `frit ra offline` with a web API key or point retroachievements.local-db to an existing snapshot.',
    'retroachievements_web_api': 'Obtain a Web API key in your RetroAchievements account settings under Applications, '
                                 'then set retroachievements.api-key in the FRIT configuration.',
})


@click.command()
def features() -> None:
    '''Report optional native features, DAT support, supported hashes, and plugin configuration requirements.

    Includes instructions for enabling unavailable features.
    '''
    report = feature_report(get_config())
    remedies = {
        f'native.{feature}': f'Install the frit-core[{feature}] extra in the environment running FRIT.'
        for feature, status in report['native'].items() if not status['available']
    }
    remedies.update({
        f'hashes.{name}': f'Install the frit-core[{extra}] extra in the environment running FRIT.'
        for name, extra in OPTIONAL_HASHES.items() if name not in report['hashes']
    })

    dat = report['dat']
    if dat['available']:
        remedies.update({f'dat.{feature}': remedy for feature, remedy in _DAT_REMEDIES.items() if not dat.get(feature)})
    else:
        remedies['dat'] = 'Install the frit-frontend-cli[dat] extra in the environment running FRIT.'

    for module, plugins in report['plugins'].items():
        for plugin_id, plugin in plugins.items():
            for option, requirement in plugin['config_requirements'].items():
                if not requirement['specified']:
                    key = f'plugins.{module}.{plugin_id}.{option}'
                    remedies[key] = f'Set {option} for the {plugin_id} plugin in the {module} module in the FRIT configuration.'

    emit_output({**report, 'remedies': remedies})
