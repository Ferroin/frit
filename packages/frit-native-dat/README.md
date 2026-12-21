# frit-native-dat

This optional FRIT extension uses PyO3 to build database entries and items from Logiqx and MAME listxml files, which it
parses with quick-xml, and from FDAT files, which it parses with bufjson. Install the matching version of `frit-core[dat]`
to enable it automatically. FRIT uses its Python parsers when the extension is unavailable, when the input requires XML
features outside the native parser's supported subset, and for FDAT files that are invalid or that the native parser
does not read exactly as the Python parser does.
