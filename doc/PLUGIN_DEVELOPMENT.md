# Developing FRIT plugins

This guide is for developers who want to add formats or filename parsers to FRIT from their own Python package. It
assumes you are comfortable with Python packaging and dataclasses, but not that you know FRIT's concepts. For what
plugins are and how users configure them, see the [plugin overview](user/PLUGINS.md) and the
[configuration guide](user/CONFIG.md#plugins). For the formats FRIT already supports, see the
[format catalog](formats/README.md).

## Plugin modules

A plugin module is an ordinary Python module that defines the following names:

- `FRIT_PLUGINS`: a mapping of plugin IDs to plugin classes.
- `FRIT_PLUGIN_API_VERSION`: the version of the plugin API that the module was written for.
- `FRIT_PLUGIN_MODULE_NAME`: the display name of the module.
- `FRIT_PLUGIN_VERSION`: the version of the module.

Packages advertise plugin modules with entry points in the `frit.plugins` group, whose values are module names:

```toml
[project.entry-points."frit.plugins"]
my-plugins = "my_package.frit_plugins"
```

Advertised modules are loaded automatically unless a user disables them in their configuration. Users can also load
modules that are not advertised by listing them in the `plugins` configuration section.

## The plugin API

The plugin API is documented in the docstrings of `frit.core.plugin`, which are the authoritative reference for plugin
base classes, the plugin lifecycle, dependencies between plugins, and how a plugin reports that it is unavailable.

Plugins that accept configuration declare it as a dataclass. Describe each field for users with the `doc` argument of
`dataclasses.field()`, which `frit config setup` shows when the plugin is configured.

When omitting an option leaves part of the plugin's functionality unavailable, give the option a default and declare it
in `config_requirements` on the plugin class. Describe the functionality users will lose when they omit the option.
Frontends can read each description and check whether the option was explicitly supplied through
`PluginInfo.config_requirements`, returned by `PluginManager.plugins()`.

## File format detection

With the same file, plugins, and configuration, autodetection must return the same set of matching formats regardless
of plugin load or format registration order. Keep each format's detection independent of which matcher runs first.
Several formats can match equally well at the same priority, and their relative order in the results can vary.
Choose a format's `priority` from the `PRIORITY_*` constants in `frit.core.types.format`, following the tiers described
in [Format priorities](user/CONFIG.md#format-priorities).

## DAT formats

DAT format classes subclass `frit.core.dat.base.FileDatabase`, whose docstrings describe the methods to implement. A format
that reads its entries from files other than the one it was loaded from, such as files it includes, overrides
`FileDatabase.dependencies` to list them, so that the DAT disk cache parses the database again when one of them changes.

## Filename parsers

Filename parser classes, their parsing hooks, and their registry are documented in `frit.core.file.naming`. Naming
plugins use `PluginKind.NAMING`; parser modules list their `NameInfo` subclasses in `FORMATS` tuples for use with
`FormatPlugin`. Parsers can use a regular expression or implement their own parsing mechanism. Importing a parser does
not register it; plugins register parsers when loaded, and their registrations are removed on unloading or a failed
load.
