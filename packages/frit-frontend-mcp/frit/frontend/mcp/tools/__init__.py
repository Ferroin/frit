# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Tool implementations for the frit MCP server frontend.

   The tools are grouped into families, each in its own module, whose
   tools() function returns the tools of the family. create_tools()
   combines them and wraps each for dispatch. The tools that start and
   control jobs run in the server process instead, and are returned by
   create_job_tools().'''

from typing import TYPE_CHECKING, TypedDict

from ._context import ToolContext
from .._dispatch import HASH_TOOL_NAMES, LOCAL_ONLY_TOOLS, TOOL_NAMES, ToolState, wrap_tool
lazy from . import (
    _job,
    config as _config,
    container as _container,
    dat as _dat,
    fixdat as _fixdat,
    generate as _generate,
    hash as _hash,
    lookup as _lookup,
    manage as _manage,
    patch as _patch,
    report as _report,
    rom as _rom,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from typing import Any, Final

    from frit.config import Config

    from ._context import ToolFunction

#: The tools in the order they are registered.
_TOOL_ORDER: Final = (
    'features',
    *HASH_TOOL_NAMES,
    'rom_format_list',
    'rom_format_info',
    'rom_format_detect',
    'rom_info',
    'rom_verify',
    'lr_crc',
    'ra_hash',
    'rom_fs_list',
    'rom_fs_stat',
    'rom_fs_cat',
    'patch_format_list',
    'patch_format_info',
    'patch_format_detect',
    'patch_info',
    'container_format_list',
    'container_format_info',
    'container_format_detect',
    'container_info',
    'container_verify',
    'db_list',
    'db_update',
    'db_clean',
    'db_status',
    'db_export',
    'dat_cache',
    'container_create',
    'container_convert',
    'container_ls',
    'container_stat',
    'container_cat',
    'container_cp',
    'rom_convert',
    'rom_report',
    'dat_report',
    'lr_report',
    'ra_report',
    'rom_fs_cp',
    'cache_stat',
    'plugins',
    'config_dump',
    'config_get',
    'config_set',
    'cache_prune',
    'patch_check',
    'patch_apply',
    'patch_create',
    'patch_convert',
    'patch_auto_list',
    'patch_auto_apply',
    'dat_format_list',
    'dat_format_info',
    'dat_format_detect',
    'dat_info',
    'dat_match',
    'dat_convert',
    'lr_lookup',
    'ra_lookup',
)


class SubmittedPatch(TypedDict, total=False):
    '''One patch submitted to a tool.'''

    data: str
    filename: str
    file_path: str


def create_tools(config: Config, *, state: ToolState | None = None) -> dict[str, ToolFunction]:
    '''Create all MCP tool functions configured with the provided Config.'''
    state = ToolState(config) if state is None else state
    context = ToolContext(state)
    tools: dict[str, ToolFunction] = {}

    for family in (_config, _hash, _rom, _patch, _container, _dat, _report, _lookup):
        tools.update(family.tools(context))

    return {name: wrap_tool(state, name, tools[name]) for name in _TOOL_ORDER}


def create_job_tools(state: ToolState) -> dict[str, Callable[..., Awaitable[dict[str, Any]]]]:
    '''Create the MCP tool functions that start and control the jobs of `state`, which MUST be that of the server process.'''
    context = ToolContext(state)
    return {
        **_manage.job_tools(context), **_generate.job_tools(context), **_fixdat.job_tools(context), **_job.control_tools(context),
    }


__all__: Final = ('LOCAL_ONLY_TOOLS', 'TOOL_NAMES', 'SubmittedPatch', 'ToolState', 'create_job_tools', 'create_tools')
