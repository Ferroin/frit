# frit-native-dat

This optional FRIT extension uses quick-xml and PyO3 to build database entries and items from Logiqx and MAME listxml files.
Install the matching version of `frit-core[dat]` to enable it automatically. FRIT uses its Python parser when the
extension is unavailable or the input requires XML features outside the native parser's supported subset.
