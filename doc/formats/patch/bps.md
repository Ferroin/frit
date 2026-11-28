# `bps` plugin

This format is provided by the `bps` plugin in the `frit.core.file.patch` [plugin module](../../user/PLUGINS.md).

## BPS

- **Detect Support**: Yes
- **Read Support**: Yes
- **Write Support**: Yes
- **File Extensions**: `.bps`
- **Generation Flags**: `prune-candidates` (boolean, default `false`)
- **Format ID**: `bps`

Generated patches contain no metadata.

Enable `prune-candidates` to skip match candidates that cannot improve the selected match.
Both settings produce the same patch bytes.
