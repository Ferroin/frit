# frit-native-dolphin

Optional native helpers for Dolphin disc image formats. The package
currently decodes RVZ packed data and WIA PURGE data, reconstructs encrypted
Wii sectors, decrypts the data of encrypted Wii sectors, and decrypts the
blocks of NFS images.

Wii reconstruction, decryption, and WIA PURGE decoding link a vendored copy of
wolfCrypt. The x86-64 and Arm64 wheels enable wolfCrypt's runtime-selected AES
instructions and retain the portable AES path for processors without those
instructions. ARMv7 wheels use the portable AES path. SHA-1 uses wolfCrypt's portable implementation.
