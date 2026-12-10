# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tools reporting and modifying the features, plugins, and configuration of the server.'''

from typing import TYPE_CHECKING, Annotated, Any, Literal

lazy from pydantic import Field

lazy from frit.config import Config, ConfigError
lazy from frit.config.features import feature_report
lazy from frit.frontend._common.config import UNSET, query_config_value, set_config_key, target_config_path
lazy from mcp.server.mcpserver.exceptions import ToolError

if TYPE_CHECKING:

    from ._context import ToolContext, ToolFunction


def _disabled_tools_warnings(config: Config) -> list[str]:
    '''Return warnings about unknown tool names in `config.mcp.disabled_tools`.'''
    from ..server import unknown_disabled_tools

    if unknown := unknown_disabled_tools(config.mcp):
        return [f'mcp.disabled-tools lists unknown tools: {", ".join(unknown)}']
    return []


def _omit_default(schema: dict[str, Any]) -> None:
    '''Leave the default of a parameter out of its JSON schema, for parameters whose default only marks their omission.'''
    schema.pop('default', None)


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

    def config_get(
        key: str,
        source: Literal['effective', 'file', 'default'] = 'effective',
    ) -> dict[str, Any]:
        '''Read a configuration value or section selected by a Python/JSON-style key path. Requires mcp.local-files.

        key accepts dot-separated identifiers (both hyphenated configuration keys such as cache.rom-info.disk-entries
        and underscored Python field names such as cache.rom_info.disk_entries), quoted mapping keys in brackets such
        as plugins["frit.core.formats"].nintendo_wii, and signed integer list indices such as hashes[0].

        source selects effective (the active server configuration, the default), file (the raw value written in the
        configuration file without defaults), or default (the built-in default value). Configured plugin option values
        are omitted in the same way as config_dump.
        '''
        snap = state.snapshot
        try:
            value = query_config_value(
                key,
                source=source,
                effective_config=snap.config,
                config_file=state.config_file,
                redact_plugins=True,
            )
        except (ConfigError, OSError) as error:
            raise ToolError(str(error)) from error
        return {'result': value}

    def config_set(
        key: str,
        # Omitting value is distinguished from null, which is a valid setting for nullable options.
        value: Annotated[Any, Field(json_schema_extra=_omit_default)] = UNSET,
        unset: bool = False,
    ) -> dict[str, Any]:
        '''Set, append, extend, or unset a configuration value in the server configuration file. Requires mcp.local-files.

        key uses the same Python/JSON-style paths as config_get. Suffix a list key with [] (such as hashes[]) to append
        a single element in value, or with [+] (such as hashes[+]) to extend the list with a JSON array in value; unset
        lists start from their default value.

        value is required unless unset is true, and may be null to set a nullable option to null. Set unset to true
        (without passing value) to remove key from the configuration file so its default is used. Do not submit
        passwords, API keys, or encryption keys; secret plugin options are rejected. The updated configuration is
        validated before atomically saving it (creating config.yaml if no file exists). Returns status saved, the file
        path written, and any warnings.
        '''
        if unset and value is not UNSET:
            raise ToolError('value must be omitted when unset is true')
        if not unset and value is UNSET:
            raise ToolError('value is required unless unset is true')

        path = target_config_path(state.config_file)
        try:
            warnings = set_config_key(
                path,
                key,
                value=value,
                unset=unset,
                forbid_secrets=True,
                extra_warnings=_disabled_tools_warnings,
            )
        except (ConfigError, OSError) as error:
            raise ToolError(str(error)) from error
        return {'result': {'status': 'saved', 'path': str(path), 'warnings': warnings}}

    return {
        'features': features,
        'plugins': plugins,
        'config_dump': config_dump,
        'config_get': config_get,
        'config_set': config_set,
    }


__all__ = ('tools',)
