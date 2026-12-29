// BLAKE2/BLAKE2 ref/ at ed1974ea83433eba7b2d95c5dcd9ac33cb847913 (CC0).
// Only expose the one-shot BLAKE2b function used by Minisign ED packets.
#include <stddef.h>
int blake2b(void *out, size_t outlen, const void *in, size_t inlen, const void *key, size_t keylen);
