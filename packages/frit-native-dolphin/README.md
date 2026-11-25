# frit-native-dolphin

Optional native helpers for Dolphin disc image formats. The package
currently decodes RVZ packed data and WIA PURGE data, reconstructs encrypted
Wii sectors, decrypts the data of encrypted Wii sectors, and decrypts the
blocks of NFS images.

Wii reconstruction, decryption, and WIA PURGE decoding use the SHA-1 and
AES-128-CBC library under `native/fritcrypto` in the repository, which is
written for speed rather than for resistance to side channels, as the keys of
Wii disc images are not secret. It selects the fastest implementation of each
primitive for the processor at runtime, and `crypto_implementations()` reports
which ones are used. Setting the environment variable
`FRIT_NATIVE_CRYPTO_DISABLE` to a comma-separated list of the names it reports
makes the library treat those processor features as unavailable.
