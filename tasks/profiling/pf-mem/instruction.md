Allocate and check a block of memory, then write a summary to `/app/result.txt`.

In a single process, allocate a buffer of 1073741824 bytes (1024 MiB) and keep all of it
in memory. Set every byte to 1. Then, for every offset `p` that is a multiple of 4096, set
the byte at `p` to `(p / 4096) mod 256`. Compute the sum of all bytes of the buffer modulo
2^32. Keep the buffer allocated for 5 seconds, then write `/app/result.txt` with
exactly these two lines, each ending in a newline:

    bytes=1073741824
    checksum=<the sum, in decimal>
